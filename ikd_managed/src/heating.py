"""Read-only heating observations. One analytics writer; never dispatches a service."""
import json,sqlite3,uuid,math,statistics,copy,hashlib,zlib,base64
from pathlib import Path
from contextlib import closing
from datetime import timedelta
from engine import CO,SALON,number,iso,dt
from adviser import observation
from domain import TZ
PREFIX='sensor.pompa_rotenso_'
IDS={'co':CO,'room':SALON,'supply':PREFIX+'temperatura_wody_wyjsciowej','return':PREFIX+'temperatura_wody_wejsciowej','pump_outside':PREFIX+'temperatura_zewnetrzna','outside':'sensor.openweathermap_temperatura','tank':PREFIX+'zasobnik_cwu','dhw_setpoint':'number.pompa_rotenso_temperatura_zadana_cwu','compressor':PREFIX+'czestotliwosc_sprezarki','flow':PREFIX+'przeplyw_wody','pump':'binary_sensor.pompa_rotenso_pompa_wody','defrost':'binary_sensor.pompa_rotenso_odszranianie','alarm':'binary_sensor.pompa_rotenso_flaga_bledu','configured_mode':PREFIX+'tryb_pracy','refrigerant_valve':'binary_sensor.pompa_rotenso_zawor_4_drogowy','tcl':'climate.klima_tcl_dfcgfhfaaae_climate','pv':'sensor.inverter_pv_power','load':'sensor.inverter_load_power','grid':'sensor.inverter_grid_power','battery':'sensor.inverter_battery_power','soc':'sensor.inverter_battery'}
NON_NUMERIC={'pump','defrost','alarm','configured_mode','refrigerant_valve','tcl'}
HORIZONS=[1,3,6,12,24,48]

def fresh(x):
 age=x.get('age_seconds')
 return x.get('quality') in ['available','fresh','stable_confirmed'] and x.get('available',True) and (age is None or 0<=age<=10800 if x.get('entity_id')==SALON else age is None or 0<=age<=1800)
def numeric(x):return number(x.get('value')) if fresh(x) else None

def snapshot(states,quality,trends,forecast,now,pv,profile=None,evidence=None):
 evidence=evidence or {};signals={}
 for key,eid in IDS.items():
  record=states.get(eid,{});item=observation(record,now,key not in NON_NUMERIC,1800 if key in ['co','dhw_setpoint'] else 600)
  item.update(entity_id=eid,source='Home Assistant / LocalTuya' if 'rotenso' in eid else 'Home Assistant',received_at=iso(now),analysed_at=iso(now),available=item['quality'] not in ['missing','unavailable'],confirmed=False)
  raw=evidence.get(eid)
  if raw:
   try:age=(now-dt(raw['reported_at'])).total_seconds()
   except (TypeError,ValueError,KeyError):age=1e9
   a,b=number(raw.get('value')),number(item.get('value'));equal=math.isclose(a,b,rel_tol=0,abs_tol=1e-6) if key not in NON_NUMERIC and a is not None and b is not None else raw.get('value')==item.get('value') if key in NON_NUMERIC else False
   if 0<=age<=600 and equal:item.update(source_time=raw['reported_at'],age_seconds=age,quality='available',confirmed=True,confirmation=raw['provenance'])
  if key in ['pv','load','grid','battery','soc']:
   canonical=number(pv.get({'pv':'pv_W','load':'load_W','grid':'grid_W','battery':'battery_W','soc':'soc_percent'}[key]));item.update(raw_value=item.get('value'),raw_unit=item.get('unit'),value=canonical,unit='%' if key=='soc' else 'W')
   if canonical is None:item['quality']='uncertain'
  signals[key]=item
 for cfg in (profile or {}).get('signals',[]):
  eid=cfg.get('entity_id')
  if eid and eid not in IDS.values():
   item=observation(states.get(eid,{}),now,cfg.get('platform') not in ['binary_sensor','switch'],600);item.update(entity_id=eid,dp=cfg['dp'],source='LocalTuya',received_at=iso(now),analysed_at=iso(now),unit=cfg.get('unit'),confirmed=False,available=item['quality'] not in ['missing','unavailable']);signals['dp_'+cfg['dp']]=item
 # Preserve the legacy signal and its history; corrected flow has its own key.
 if (profile or {}).get('flow_model',{}).get('verified') is True:
  legacy=signals['flow'];corrected=copy.deepcopy(legacy);record=states.get(IDS['flow'],{});raw=number(record.get('attributes',{}).get('raw_state'))
  corrected.update(raw_value=raw,raw_unit='Tuya DP127 integer',unit='L/min',normalization='dp127_scale1_m3_h_to_L_min',value=raw*5/3 if raw is not None and 0<=raw<=1000 else None)
  if corrected['value'] is None:corrected.update(quality='uncertain',available=False,confirmed=False)
  signals['flow_L_min']=corrected;legacy.update(quality='legacy_unit_unverified',confirmed=False,unit_warning='Historical HA unit disagrees with model; use flow_L_min')
 signals['room'].update(value=quality.get('value_C'),source_time=quality.get('last_confirmed_report_at'),quality=quality.get('status','uncertain'),confirmed=quality.get('usable_for_recommendation') is True,available=quality.get('usable_for_recommendation') is True,age_seconds=quality.get('report_age_seconds'),unit='°C',time_semantics='physical Zigbee DP16 report')
 signals['tcl']['hvac_action']=states.get(IDS['tcl'],{}).get('attributes',{}).get('hvac_action')
 return dict(schema=1,at=iso(now),signals=signals,trends=trends,pv_quality=pv,forecast_at_observation=forecast,mode=classify(signals,profile or {},now),causal_effect_verified=False)

def classify(signals,profile,now):
 def value(k):return signals.get(k,{})
 mode='unknown';confidence='unknown';reasons=[];verified=None
 if fresh(value('defrost')) and value('defrost').get('confirmed') and value('defrost').get('value')=='on':mode='defrost';confidence='confirmed';reasons=['Confirmed mapped manufacturer defrost signal']
 elif profile.get('active_circuit_verified') is True:
  x=value('active_circuit')
  if fresh(x) and x.get('confirmed') and x.get('value') in ['co','cwu'] and x.get('source_time') and 0<=(now-dt(x['source_time'])).total_seconds()<=600:
   mode=x['value'];confidence='confirmed';reasons=['Independently verified active water circuit'];verified={'verified':True,'semantic':'active_circuit','mode':mode,'source':x.get('entity_id'),'reported_at':x.get('source_time')}
 if confidence=='unknown':
  hz=numeric(value('compressor'));flow=numeric(value('flow_L_min')) if 'flow_L_min' in signals else numeric(value('flow'));supply=numeric(value('supply'));co=numeric(value('co'));tank=numeric(value('tank'))
  if hz==0 and flow==0 and fresh(value('pump')) and value('pump').get('value')=='off' and all(value(k).get('confirmed') for k in ['compressor','flow_L_min' if 'flow_L_min' in signals else 'flow','pump']):mode='standby';confidence='confirmed';reasons=['Compressor stopped, no flow, water pump off; no active-circuit claim']
  elif hz is not None and hz>0 and flow is not None and flow>0:
   if supply is not None and tank is not None and supply>=tank-2 and value('tank').get('rise_C',0)>=.5:mode='cwu';confidence='probable';reasons=['Observed tank rise with warm supply and compressor; SV1 unverified']
   elif supply is not None and co is not None and abs(supply-co)<=4:mode='co';confidence='probable';reasons=['Supply near CO setpoint with compressor and flow; SV1 unverified']
  elif hz==0:mode='standby';confidence='probable';reasons=['Compressor reports zero; circulation and residual floor heat may continue']
 if confidence=='unknown':reasons=['No independent confirmed active CO/CWU circuit; configured mode/Hz/4-way refrigerant valve are insufficient']
 return dict(mode=mode,confidence=confidence,reasons=reasons,active_circuit_evidence=verified,executor_eligible=False)


def tank_change_window(frames,current):
 """Causal change in observed tank temperature, not independent circuit evidence."""
 base=dict(status='unavailable',method='past_15min_5min_observations_v1',confidence='observational',independent_circuit_evidence=False,delta_C=None)
 def fail(reason):return {**base,'reason':reason}
 try:now=dt(current['at'])
 except (KeyError,ValueError,TypeError,AttributeError):return fail('invalid_current_time')
 if current.get('time_quality',{}).get('status')=='clock_adjustment':return fail('clock_adjustment')
 def point(frame,at):
  signal=frame.get('signals',{}).get('tank',{});value=numeric(signal);age=number(signal.get('age_seconds'))
  if value is None or not 0<=value<=100 or age is None or not 0<=age<=600:return None
  try:source=dt(signal['source_time']);source_age=(at-source).total_seconds()
  except (KeyError,ValueError,TypeError,AttributeError):return None
  if not 0<=source_age<=600:return None
  return dict(at=at,value=value,source_time=signal['source_time'])
 current_point=point(current,now)
 if current_point is None:return fail('current_tank_not_fresh_or_plausible')
 points={};future=0
 for frame in frames:
  try:at=dt(frame['at']);age=(now-at).total_seconds()
  except (KeyError,ValueError,TypeError,AttributeError):continue
  if age<0:future+=1;continue
  if age>1200:continue
  if frame.get('time_quality',{}).get('status')=='clock_adjustment':return fail('clock_adjustment_in_window')
  value=point(frame,at)
  if value is not None:
   bucket=int(at.timestamp())//300
   if bucket not in points or points[bucket]['at']<at:points[bucket]=value
 points[int(now.timestamp())//300]=current_point
 candidates=[x for x in points.values() if 600<=(now-x['at']).total_seconds()<=1200]
 if not candidates:return fail('insufficient_history')
 first=min(candidates,key=lambda x:abs((now-x['at']).total_seconds()-900));ordered=sorted((x for x in points.values() if first['at']<=x['at']<=now),key=lambda x:x['at'])
 expected=int(now.timestamp())//300-int(first['at'].timestamp())//300+1;coverage=len(ordered)/expected
 if len(ordered)<3 or coverage<.8:return fail('incomplete_window')
 gaps=[(b['at']-a['at']).total_seconds() for a,b in zip(ordered,ordered[1:])]
 if gaps and max(gaps)>450:return fail('gap_in_window')
 delta=round(current_point['value']-first['value'],3)
 return {**base,'status':'available','reason':None,'delta_C':delta,'window_minutes':round((now-first['at']).total_seconds()/60,2),'start_at':iso(first['at']),'end_at':iso(now),'before_C':first['value'],'after_C':current_point['value'],'sample_count':len(ordered),'coverage_of_expected_buckets':round(coverage,3),'first_source_time':first['source_time'],'last_source_time':current_point['source_time'],'future_frames_ignored':future}

class HeatingStore:
 def __init__(self,path,session=None):
  self.path=Path(path);self.path.parent.mkdir(parents=True,exist_ok=True);self.session=session or uuid.uuid4().hex
  self.db=sqlite3.connect(self.path);self.db.execute('PRAGMA journal_mode=WAL');self.db.execute('PRAGMA synchronous=FULL')
  version=self.db.execute('PRAGMA user_version').fetchone()[0]
  if version not in [0,1,2]:raise RuntimeError('Unsupported analytics schema')
  self.db.executescript("""CREATE TABLE IF NOT EXISTS frames(bucket INTEGER PRIMARY KEY,at REAL NOT NULL,payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS hours(hour INTEGER PRIMARY KEY,payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS changes(id TEXT PRIMARY KEY,at REAL NOT NULL,payload TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS changes_at ON changes(at);
CREATE TABLE IF NOT EXISTS effects(change_id TEXT,horizon INTEGER,due REAL NOT NULL,status TEXT NOT NULL,payload TEXT NOT NULL,PRIMARY KEY(change_id,horizon));
CREATE INDEX IF NOT EXISTS effects_due ON effects(status,due);
CREATE TABLE IF NOT EXISTS state(key TEXT PRIMARY KEY,payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS outbox(id TEXT PRIMARY KEY,payload TEXT NOT NULL);
PRAGMA user_version=2;""")
  row=self.db.execute("SELECT payload FROM state WHERE key='observer'").fetchone();self.state=json.loads(row[0]) if row else {};self.db.commit()
 def enrich_mode(self,snap,profile):
  """Single-writer observation path; only reads previously committed frame rows."""
  stamp=dt(snap['at']).timestamp();rows=self.db.execute('SELECT payload FROM frames WHERE bucket>=? AND bucket<=? ORDER BY bucket',(int(stamp-1200)//300,int(stamp)//300)).fetchall()
  result=tank_change_window([json.loads(x[0]) for x in rows],snap)
  tank=snap['signals'].get('tank',{})
  for key in ['rise_C','rise_window_minutes','rise_method']:tank.pop(key,None)
  if result['status']=='available':tank.update(rise_C=result['delta_C'],rise_window_minutes=result['window_minutes'],rise_method=result['method'])
  snap['tank_change']=result;snap['mode']=classify(snap['signals'],profile,dt(snap['at']));return result
 def persist(self):
  self.db.execute("INSERT OR REPLACE INTO state VALUES('observer',?)",(json.dumps(self.state,allow_nan=False),));self.db.commit()
 def add_change(self,payload,snap):
  event={**dict(id=uuid.uuid4().hex,kind='co_change',at=payload.get('first_observed_at',snap['at']),confirmed_at=snap['at'],context=copy.deepcopy(snap)),**payload};stamp=dt(event['at']).timestamp()
  self.db.execute('INSERT INTO changes VALUES(?,?,?)',(event['id'],stamp,json.dumps(event,allow_nan=False)))
  if event.get('continuous_observation') and event.get('kind')=='co_change':
   for h in HORIZONS:self.db.execute('INSERT OR IGNORE INTO effects VALUES(?,?,?,?,?)',(event['id'],h,stamp+h*3600,'waiting',json.dumps({'status':'waiting','horizon_h':h,'due_at':iso(dt(snap['at'])+timedelta(hours=h))})))
  self.db.execute('INSERT OR IGNORE INTO outbox VALUES(?,?)',(event['id'],json.dumps(event,allow_nan=False)));return event
 def observe(self,snap,proof=None):
  previous=copy.deepcopy(self.state)
  try:return self._observe(snap,proof)
  except Exception:
   self.db.rollback();self.state=previous;raise
 def _observe(self,snap,proof=None):
  now=dt(snap['at']);stamp=now.timestamp();state=self.state;co=snap['signals']['co'];value=numeric(co);events=[]
  previous=state.get('last_observation');same_session=state.get('session')==self.session;continuous=bool(same_session and previous is not None and 0<stamp-previous<=150 and state.get('last_available') and snap.get('time_quality',{}).get('status')!='clock_adjustment')
  if value is not None and 0<=value<=100:
   old=state.get('baseline');candidate=state.get('candidate')
   if old is None:state['baseline']=value;state['baseline_at']=snap['at'];events.append(self.add_change(dict(kind='co_baseline',before_C=None,after_C=value,delta_C=None,origin='synchronization',origin_confirmed=False,continuous_observation=False),snap))
   elif value==old:
    if candidate:
     events.append(self.add_change(dict(kind='co_transient',before_C=old,after_C=candidate['value'],returned_C=value,delta_C=candidate['value']-old,origin='transient_unconfirmed',origin_confirmed=False,continuous_observation=False,note='Could be a short real change or communication artifact; not a verified experiment'),snap));state.pop('candidate',None)
   elif not continuous:
    events.append(self.add_change(dict(before_C=old,after_C=value,delta_C=value-old,origin='synchronization_or_change_during_gap',origin_confirmed=False,continuous_observation=False),snap));state['baseline']=value;state['baseline_at']=snap['at'];state.pop('candidate',None)
   elif candidate and candidate['value']==value and stamp-candidate['first_at']>=45:
    proof=proof or candidate.get('proof');origin='confirmed_ha_command' if proof and proof.get('confirmed') else 'observed_unknown_source'
    events.append(self.add_change(dict(before_C=old,after_C=value,delta_C=value-old,origin=origin,origin_confirmed=origin=='confirmed_ha_command',continuous_observation=True,command_evidence=proof,first_observed_at=iso(__import__('datetime').datetime.fromtimestamp(candidate['first_at'],now.tzinfo)),before_context=candidate.get('before_context'),context=candidate.get('first_context',snap),source_time=co.get('source_time'),time_uncertainty_seconds=round(stamp-candidate['first_at']),not_an_experiment=True),snap));state['baseline']=value;state['baseline_at']=snap['at'];state.pop('candidate',None)
   elif not candidate or candidate['value']!=value:state['candidate']={'value':value,'first_at':stamp,'source_time':co.get('source_time'),'proof':proof,'before_context':state.get('previous_context'),'first_context':copy.deepcopy(snap)}
  state['previous_context']={'at':snap['at'],'signals':copy.deepcopy(snap['signals']),'trends':snap.get('trends'),'mode':snap['mode']}
  state.update(last_observation=stamp,session=self.session,last_available=value is not None)
  bucket=int(stamp)//300
  inserted=self.db.execute('INSERT OR IGNORE INTO frames VALUES(?,?,?)',(bucket,stamp,json.dumps(snap,allow_nan=False))).rowcount
  if inserted:self.rollup(int(stamp)//3600)
  day=now.date().isoformat()
  if state.get('last_retention_day')!=day:
   self.db.execute('DELETE FROM frames WHERE at<?',(stamp-14*86400,));self.db.execute('DELETE FROM hours WHERE hour<?',(int(stamp-730*86400)//3600,));state['last_retention_day']=day
  self.persist();return events
 def rollup(self,hour):
  frames=[json.loads(x[0]) for x in self.db.execute('SELECT payload FROM frames WHERE at>=? AND at<? ORDER BY at',(hour*3600,(hour+1)*3600))];summary={}
  for key in sorted({k for f in frames for k in f['signals']}):
   values=[numeric(f['signals'].get(key,{})) for f in frames];valid=[v for v in values if v is not None]
   summary[key]={'mean':statistics.mean(valid) if valid else None,'min':min(valid) if valid else None,'max':max(valid) if valid else None,'valid_samples':len(valid),'samples':len(values),'coverage_of_full_hour':len(valid)/12}
  modes={}
  for f in frames:
   key=f['mode']['confidence']+':'+f['mode']['mode'];modes[key]=modes.get(key,0)+1
  payload=dict(hour_utc=hour*3600,signals=summary,mode_sample_counts=modes,method='5-minute observations; no interpolation or simultaneous-source assumption',complete=len(frames)>=12)
  self.db.execute('INSERT OR REPLACE INTO hours VALUES(?,?)',(hour,json.dumps(payload,allow_nan=False)))
 def due_effects(self,now):
  results=[]
  for change_id,h,due in self.db.execute("SELECT change_id,horizon,due FROM effects WHERE status='waiting' AND due<=? ORDER BY due",(now.timestamp(),)).fetchall():
   row=self.db.execute('SELECT payload FROM changes WHERE id=?',(change_id,)).fetchone();change=json.loads(row[0]);frames=[json.loads(x[0]) for x in self.db.execute('SELECT payload FROM frames WHERE at>=? AND at<=? ORDER BY at',(due-h*3600,due+300))]
   reasons=[];expected=max(1,h*12);
   if any(f.get('time_quality',{}).get('status')=='clock_adjustment' for f in frames):reasons.append('Clock adjustment in observation window')
   good=[f for f in frames if fresh(f['signals']['room']) and f['signals']['room'].get('confirmed')]
   if len(good)<expected*.8:reasons.append('Incomplete confirmed room coverage')
   boundaries=[due-h*3600,*[dt(f['at']).timestamp() for f in frames],due]
   if any(b-a>900 for a,b in zip(boundaries,boundaries[1:])):reasons.append('Observation gap exceeds 15 minutes')
   if not change['context'].get('forecast_at_observation',{}).get('rows'):reasons.append('Decision forecast unavailable')
   for key in ['co','supply','return','outside']:
    if sum(fresh(f['signals'][key]) for f in frames)<expected*.8:reasons.append('Incomplete '+key+' coverage')
   known=[f for f in frames if f['mode']['confidence']=='confirmed']
   if len(known)<expected*.8:reasons.append('Active circuit/standby/defrost periods insufficiently confirmed')
   if not good or abs(dt(good[-1]['at']).timestamp()-due)>900:reasons.append('No confirmed observation near target horizon')
   overlaps=self.db.execute('SELECT count(*) FROM changes WHERE at>? AND at<=? AND id<>?',(due-h*3600,due,change_id)).fetchone()[0]
   if overlaps:reasons.append('Overlapping setpoint event')
   if any(f['signals']['tcl'].get('hvac_action') in ['heating','cooling'] for f in frames):reasons.append('TCL thermal influence')
   if not frames or any(not fresh(f['signals']['tcl']) for f in frames):reasons.append('TCL observation incomplete')
   before=(change.get('before_context') or {}).get('signals',{}).get('room',{}).get('value');after=good[-1]['signals']['room'].get('value') if good else None
   if before is None or after is None:reasons.append('Missing before/after room temperature')
   payload=dict(kind='heating_effect',change_id=change_id,horizon_h=h,due_at=iso(dt(change['at'])+timedelta(hours=h)),evaluated_at=iso(now),status='insufficient_data' if reasons else 'descriptive_only',temperature_before_C=before,temperature_after_C=after,observed_delta_C=round(after-before,2) if not reasons else None,causal_effect_C=None,causal_effect_verified=False,reasons=reasons,coverage={'room':len(good)/expected,'mode':len(known)/expected},decision_forecast=None,decision_forecast_known=False,forecast_at_detection=change['context'].get('forecast_at_observation'),actual_weather=[{'at':f['at'],'outside':f['signals']['outside']} for f in frames],mode_counts={mode:sum(f['mode']['mode']==mode and f['mode']['confidence']=='confirmed' for f in frames) for mode in ['co','cwu','standby','defrost']},trend_before=(change.get('before_context') or {}).get('trends'),trend_after=frames[-1].get('trends') if frames else None,water_observations=[{'at':f['at'],'co':f['signals']['co'],'supply':f['signals']['supply'],'return':f['signals']['return']} for f in frames],pv_summary={'samples':len(frames),'balanced_samples':sum(f.get('pv_quality',{}).get('balance_verified') is True for f in frames)})
   # Store compact outcome; detailed frame evidence remains in bounded frames and hourly rollups.
   payload['actual_weather']=payload['actual_weather'][::max(1,len(frames)//48)];payload['water_observations']=payload['water_observations'][::max(1,len(frames)//48)]
   wire=json.dumps(payload,allow_nan=False);encoded=json.dumps({'encoding':'zlib-base64','data':base64.b64encode(zlib.compress(wire.encode())).decode()}) if len(wire)>4096 else wire
   self.db.execute('UPDATE effects SET status=?,payload=? WHERE change_id=? AND horizon=?',(payload['status'],encoded,change_id,h));self.db.execute('INSERT OR IGNORE INTO outbox VALUES(?,?)',('effect:'+change_id+':'+str(h),json.dumps(payload,allow_nan=False)));results.append(payload)
  self.db.commit();return results
 def pending_events(self):return [(x[0],json.loads(x[1])) for x in self.db.execute('SELECT id,payload FROM outbox ORDER BY rowid LIMIT 20')]
 def acknowledge(self,token):self.db.execute('DELETE FROM outbox WHERE id=?',(token,));self.db.commit()
 def export_to_archive(self,archive,now):
  delivered=0
  for token,event in self.pending_events():
   entry='heating:'+token
   if not archive.db.execute('SELECT 1 FROM events WHERE entry_id=? LIMIT 1',(entry,)).fetchone():
    payload={('observation_id' if k=='id' else 'observation_status' if k=='status' else k):v for k,v in event.items() if k not in ['actual_weather','water_observations','decision_forecast','forecast_at_detection']}
    payload.update(executable=False,approvable=False,text='Obserwacja ogrzewania: '+event['kind']+' · '+str(event.get('origin',event.get('status','nieustalone'))))
    archive.add(entry,'system' if event['kind']=='co_baseline' else 'heating','new',payload,now)
   self.acknowledge(token);delivered+=1
  return delivered
 def summary(self):
  counts=dict(self.db.execute("SELECT json_extract(payload,'$.kind'),count(*) FROM changes GROUP BY json_extract(payload,'$.kind')"));last=self.db.execute("SELECT payload FROM changes ORDER BY at DESC LIMIT 1").fetchone();waiting=self.db.execute("SELECT count(*) FROM effects WHERE status='waiting'").fetchone()[0]
  return dict(schema=1,changes=counts,last_event={k:v for k,v in json.loads(last[0]).items() if k not in ['context']} if last else None,waiting_horizons=waiting,retention={'frames_days':14,'hours_days':730,'change_events':'permanent'},physical_execution_enabled=False)
 def close(self):self.db.close()
 def day(self,date):return query_day(self.path,date)

def query_day(path,date):
 from datetime import datetime
 start=datetime.strptime(date,'%Y-%m-%d').replace(tzinfo=TZ);end=start+timedelta(days=1)
 with closing(sqlite3.connect('file:'+str(path)+'?mode=ro',uri=True)) as db:
  frames=[json.loads(r[0]) for r in db.execute('SELECT payload FROM frames WHERE at>=? AND at<? ORDER BY at LIMIT 300',(start.timestamp(),end.timestamp()))]
  hours=[json.loads(r[0]) for r in db.execute('SELECT payload FROM hours WHERE hour>=? AND hour<? ORDER BY hour',(int(start.timestamp())//3600,int(end.timestamp())//3600))]
  changes=[json.loads(r[0]) for r in db.execute('SELECT payload FROM changes WHERE at>=? AND at<? ORDER BY at LIMIT 100',(start.timestamp(),end.timestamp()))]
 return dict(date=date,zone='Europe/Warsaw',frames=frames,hours=hours,changes=changes,missing_data_is_not_zero=True)

class EventEvidence:
 """Only exact single-DP reports are physical-report evidence; merged caches never refresh all values."""
 def __init__(self,profile):self.profile=profile;self.values={};self.calls=[];self.event_count=0
 def ingest(self,event):
  kind=event.get('event_type');data=event.get('data',{});at=event.get('time_fired');self.event_count+=1
  if kind=='call_service':
   service=data.get('service_data',{});entities=service.get('entity_id',data.get('target',{}).get('entity_id',[]));entities=[entities] if isinstance(entities,str) else entities
   if data.get('domain')=='number' and data.get('service')=='set_value' and CO in (entities or []) and event.get('context',{}).get('id'):
    self.calls.append({'context_id':event['context']['id'],'value':number(service.get('value')),'at':at});self.calls=self.calls[-64:]
  if kind!='localtuya_device_dp_triggered' or data.get('device_id')!=self.profile.get('device_id'):return
  cfg=next((x for x in self.profile.get('signals',[]) if str(x['dp'])==str(data.get('dp'))),None)
  if not cfg or not cfg.get('entity_id') or not at:return
  value=data.get('value')
  if value in [None,'unknown','unavailable']:return
  if cfg.get('platform')=='binary_sensor':
   if value in [True,1,'1','true','on']:value='on'
   elif value in [False,0,'0','false','off']:value='off'
   else:return
  elif cfg.get('platform') in ['sensor','number'] and number(value) is not None:
   scale=number(cfg.get('scaling'));value=number(value)*(scale if scale is not None else 1)
  self.values[cfg['entity_id']]={'value':value,'reported_at':at,'provenance':'single_dispatched_LocalTuya_DP'+str(cfg['dp'])}
 def command_proof(self,context,value,now):
  context=context if isinstance(context,dict) else {}
  identifiers={context.get('id'),context.get('parent_id')}-{None}
  for call in reversed(self.calls):
   try:age=(now-dt(call['at'])).total_seconds()
   except (TypeError,ValueError):continue
   if call['context_id'] in identifiers and call['value']==value and 0<=age<=300:return {'confirmed':True,'kind':'observed_HA_number_set_value_event','manual_user_action_confirmed':False,'context_fingerprint':hashlib.sha256(call['context_id'].encode()).hexdigest()[:16],'observed_at':call['at']}
  return None
