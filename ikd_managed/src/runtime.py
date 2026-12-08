from decision import build_decision
from freshness import LIVE_ROTENSO_TEMPLATE, merge_live_rotenso
"""Independent prototype worker. Credentials come only from the App environment.
No HTTP listener or exposed port. UI uses authenticated HA events and HA states.
"""
import os,json,time,threading,urllib.request,urllib.parse,base64,hashlib,socket,struct,logging,signal,queue
from pathlib import Path
from datetime import timedelta
from engine import *
from managed import export_snapshot
from quality import TemperatureQuality
from energy import energy_quality
from health import atomic_json,append_diagnostic,error_info,normalise_states,source_status
from adviser import assess,AdviceJournal
from continuity import Continuity,telemetry_state
from lifecycle import TimeQuality
from comfort import LOW_C,HIGH_C
from outcomes import for_entry, install as install_outcomes, plan as outcome_plan
from heating import HeatingStore,EventEvidence,snapshot as heating_snapshot,query_day
from comfort_risk import evaluate as evaluate_comfort_risk
from domain import PumpMonitor,hourly_trends,location_quality,summaries,regular_report,due_report,next_schedule
SOURCE_ROOT=Path(__file__).resolve().parent
ROOT=Path(os.environ.get('IKD_DATA_DIR',str(SOURCE_ROOT)))
CONFIG_ROOT=Path(os.environ.get('IKD_CONFIG_DIR',str(ROOT.parent)))
LOG=logging.getLogger('ikd');logging.basicConfig(level=logging.INFO,format='%(asctime)s %(levelname)s %(message)s')

class WebSocket:
    """Small RFC6455 client, supporting masked sends, pings and fragmented receives."""
    def __init__(self,host='supervisor',path='/core/websocket'):
        self.sock=socket.create_connection((host,80),timeout=15)
        key=base64.b64encode(os.urandom(16)).decode();self.buffer=b''
        self.sock.sendall((f'GET {path} HTTP/1.1\r\nHost: {host}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n').encode())
        data=b''
        while b'\r\n\r\n' not in data:
            chunk=self.sock.recv(4096)
            if not chunk:raise ConnectionError('Closed handshake')
            data+=chunk
            if len(data)>65536:raise ValueError('Oversize handshake')
        head,self.buffer=data.split(b'\r\n\r\n',1)
        expected=base64.b64encode(hashlib.sha1((key+'258EAFA5-E914-47DA-95CA-C5AB0DC85B11').encode()).digest()).decode()
        if b'101' not in head.split(b'\r\n')[0] or expected.encode() not in head:raise RuntimeError('HA websocket handshake failed')
        self.lock=threading.Lock()
        self.sock.setsockopt(socket.SOL_SOCKET,socket.SO_KEEPALIVE,1)
        for name,value in [('TCP_KEEPIDLE',60),('TCP_KEEPINTVL',20),('TCP_KEEPCNT',3)]:
            if hasattr(socket,name):self.sock.setsockopt(socket.IPPROTO_TCP,getattr(socket,name),value)
        self.sock.settimeout(None)
    def read(self,n):
        while len(self.buffer)<n:
            chunk=self.sock.recv(max(4096,n-len(self.buffer)))
            if not chunk:raise ConnectionError('HA websocket closed')
            self.buffer+=chunk
        result,self.buffer=self.buffer[:n],self.buffer[n:];return result
    def send(self,data,opcode=1):
        raw=json.dumps(data).encode() if isinstance(data,dict) else data
        mask=os.urandom(4);n=len(raw);h=bytes([0x80|opcode])
        h+=bytes([0x80|n]) if n<126 else bytes([0x80|126])+struct.pack('!H',n) if n<65536 else bytes([0x80|127])+struct.pack('!Q',n)
        with self.lock:self.sock.sendall(h+mask+bytes(x^mask[i%4] for i,x in enumerate(raw)))
    def recv(self):
        parts=b''
        while True:
            a,b=self.read(2);op=a&15;n=b&127
            if n==126:n=struct.unpack('!H',self.read(2))[0]
            elif n==127:n=struct.unpack('!Q',self.read(8))[0]
            if n>16_000_000:raise ValueError('Oversize websocket frame')
            mask=self.read(4) if b&128 else None;raw=self.read(n)
            if mask:raw=bytes(x^mask[i%4] for i,x in enumerate(raw))
            if op==8:raise ConnectionError('HA closed connection')
            if op==9:self.send(raw,10);continue
            if op==10:continue
            if op not in [0,1]:raise ValueError('Unsupported websocket opcode')
            parts+=raw
            if a&128:return json.loads(parts)
    def close(self):self.sock.close()

class HA:
    def __init__(self):
        self.token=os.environ.get('SUPERVISOR_TOKEN')
        if not self.token:raise RuntimeError('Missing App HA API credential')
    def request(self,path,data=None):
        req=urllib.request.Request('http://supervisor/core/api/'+path,data=json.dumps(data,ensure_ascii=False).encode() if data is not None else None,headers={'Authorization':'Bearer '+self.token,'Content-Type':'application/json'})
        with urllib.request.urlopen(req,timeout=15) as r:return json.load(r)
    def states(self):
        states,self.invalid_state_rows=normalise_states(self.request('states'))
        # REST may cache last_reported until a value changes. Read the live State
        # objects atomically, retaining their real report and change timestamps.
        return merge_live_rotenso(states,self.request('template',{'template':LIVE_ROTENSO_TEMPLATE}))
    def publish(self,eid,status,attrs):self.request('states/'+eid,{'state':status,'attributes':{'friendly_name':eid.split('.')[1].replace('_',' ').title(),**attrs}})
    def service(self,domain,name,data):return self.request('services/'+domain+'/'+name,data)
    def set_co(self,value):
        # Production execution is disabled; command simulation belongs to the test adapter.
        raise PermissionError('Adapter produkcyjny IKD 0.2.4 nie wysyła komend CO; symulacje są dostępne wyłącznie w adapterze testowym')
    def confirm_co(self,expected):
        for _ in range(6):
            time.sleep(2);r=self.request('states/'+CO)
            if number(r['state'])==expected:return {'entity_id':CO,'state':r['state'],'last_updated':r.get('last_updated')}
        return None
    def ws(self):
        ws=WebSocket();ws.sock.settimeout(20);ws.recv();ws.send({'type':'auth','access_token':self.token})
        if ws.recv().get('type')!='auth_ok':ws.close();raise RuntimeError('HA websocket authentication failed')
        return ws
    def forecast(self):
        r=self.request('services/weather/get_forecasts?return_response',{'entity_id':'weather.openweathermap','type':'hourly'})
        rows=r['service_response']['weather.openweathermap']['forecast']
        if not isinstance(rows,list):raise ValueError('Forecast must be an array')
        for row in rows:
            if not isinstance(row,dict):raise ValueError('Malformed forecast row')
            dt(row['datetime'])
        return rows
    def ws_query(self,command,**data):
        ws=self.ws();ws.sock.settimeout(20)
        try:
            ws.send({'id':1,'type':command,**data})
            while True:
                response=ws.recv()
                if response.get('id')==1 and response.get('type')=='result':
                    if not response.get('success'):raise RuntimeError('HA websocket query failed: '+command)
                    return response.get('result')
        finally:ws.close()
    def hourly_history(self,now):
        result=self.ws_query('recorder/statistics_during_period',start_time=iso(now-timedelta(hours=20)),end_time=iso(now),statistic_ids=[SALON],period='hour',types=['mean','min','max'])
        return result.get(SALON,[])
    def user_can_approve(self,user_id):
        try:
            users=self.ws_query('config/auth/list')
            return any(u.get('id')==user_id and u.get('is_active') and (u.get('is_owner') or 'system-admin' in u.get('group_ids',[])) for u in users)
        except Exception:return False

class BaseWorker:
    def __init__(self):
        self.stop=threading.Event();self.active_ws=None
        self.api=HA();self.store=Store(ROOT/'archive.sqlite3')
        policy=json.loads((ROOT/'policy.json').read_text())
        policy['execution_enabled']=False;policy['safe_range_approved']=False
        self.engine=Engine(self.store,self.api,policy);self.forecast=[];self.fetched=None;self.snapshot={};self.ws_connected=False
        self.samples=[];self.last_forecast=0;self.last_backup=None
        # Rehydrate observations, schedules and deduplication across a worker restart.
        for e in self.store.all(kinds=['sample'],limit=3000):
            if e.get('kind')=='sample':self.samples.append((dt(e['time']),e['temperature']))
        self.samples=self.samples[-3000:]
        self.store.add(str(uuid.uuid4()),'system','new',{'kind':'technical_start','text':'Start procesu IKD '+VERSION,'pid':os.getpid()},utc())
    def trend(self,h,now,current):
        target=now-timedelta(hours=h);old=[(t,v) for t,v in self.samples if target-timedelta(hours=1)<=t<=target]
        return round(current-old[-1][1],2) if old and current is not None else None
    def bootstrap_history(self,now):
        if self.samples:return
        path='history/period/'+urllib.parse.quote(iso(now-timedelta(hours=15)))+'?filter_entity_id='+SALON+'&minimal_response&no_attributes'
        try:
            raw=self.api.request(path)
            for records in raw:
                for r in records:
                    v=number(r.get('state'));t=r.get('last_changed') or r.get('last_updated')
                    if v is not None and t:self.samples.append((dt(t),v))
            self.samples.sort()
        except Exception:LOG.warning('No bootstrap history; waiting for new observations')
    def pv(self,states,now):
        return energy_quality(states,now,self.engine.prefs,getattr(self,'energy_signs_verified',False))
    def once(self,key):return not self.store.contains_payload('schedule_key',key)
    def notify(self,e,enabled):
        if not enabled:return
        try:
            self.api.service('persistent_notification','create',{'notification_id':'ikd_'+e['entry_id'],'title':'Inteligentny Komfort','message':e.get('text') or e.get('reason')})
            if self.engine.prefs['push']:
                receiver=self.engine.policy.get('push_service')
                services=self.api.request('services');available=next((x.get('services',{}) for x in services if x['domain']=='notify'),{})
                if receiver and receiver in available:self.api.service('notify',receiver,{'title':'Inteligentny Komfort','message':e.get('text') or e.get('reason'),'data':{'url':'/analiza-domu/inteligentny-komfort','tag':'ikd_'+e['entry_id']}})
            self.engine.event(e,'sent' if e.get('kind') in ['message','weather_report','connection_notice'] else e['status'],{'notification_sent':True,'notified_at':iso(utc())},utc())
        except Exception as err:self.engine.event(e,e['status'],{'notification_error':str(err)},utc())
    def messages(self,kind,key,now,states):
        if not self.once(key):return
        # Record evaluated slots even if there is no useful advice; no generic daily filler.
        self.store.add(str(uuid.uuid4()),'system','new',{'kind':'schedule','schedule_key':key},now)
        unit=states.get('weather.openweathermap',{}).get('attributes',{}).get('wind_speed_unit','unknown')
        for msg in weather_messages(self.forecast,kind,now,unit):
            signature=kind+':'+msg['code']+':'+str(msg['severity'])
            recent=[e for e in self.store.latest(kinds=['message']).values() if e.get('message_signature')==signature and (now-dt(e['created_at'])).total_seconds()<21600]
            if recent:continue
            eid=str(uuid.uuid4());category='warning' if kind=='urgent' else 'weather'
            data=dict(kind='message',text=msg['text'],created_at=iso(now),source='OpenWeatherMap hourly',message_signature=signature,forecast_fetched_at=iso(self.fetched),inputs=self.forecast[:16])
            self.store.add(eid,category,'new',data,now);e=dict(entry_id=eid,category=category,status='new',**data)
            self.notify(e,True)
    def monitor(self,states,now):
        all_events=self.store.all(kinds=['result'])
        for e in self.store.latest(status=['confirmed']).values():
            if e['status']!='confirmed':continue
            for h in [6,12,24,48]:
                if now<dt(e['confirmed_at'])+timedelta(hours=h):continue
                if any(x.get('kind')=='result' and x.get('recommendation_id')==e['entry_id'] and x.get('horizon_h')==h for x in all_events):continue
                target=dt(e['confirmed_at'])+timedelta(hours=h);late=(now-target).total_seconds()/3600
                self.store.add(str(uuid.uuid4()),'heating','new',dict(kind='result',recommendation_id=e['entry_id'],horizon_h=h,text=f'Pomiar po korekcie: {h} h'+(' — pominięte okno' if late>1 else ''),temperature=val(states,SALON) if late<=1 else None,late_observed_temperature=val(states,SALON) if late>1 else None,target_time=iso(target),delay_h=round(late,2),co_C=val(states,CO),sampled_at=iso(now),source_time=states.get(SALON,{}).get('last_updated'),data_fresh=late<=1 and age(states.get(SALON,{}),now)<=10800,causal_effect_verified=False),now)
    def command(self,data,user):
        if not user:return
        rid=data.get('request_id');action=data.get('action');now=utc()
        if not isinstance(rid,str) or len(rid)>80:return
        with self.engine.lock:
            if any(e.get('request_id')==rid for e in self.store.all()):return
            self.store.add(str(uuid.uuid4()),'system','new',{'kind':'request','request_id':rid,'action':action,'user_id':user},now)
            try:
                if action=='archive':result=self.engine.archive(data.get('filters',{}))
                elif action=='reject':result=self.engine.reject(data.get('entry_id'),user,now)
                elif action=='snooze':result=self.engine.snooze(data.get('entry_id'),user,now)
                elif action=='approve':result=self.engine.approve(data.get('entry_id'),user,now,not forecast_quality(self.forecast,self.fetched,now))
                elif action=='preferences':self.engine.configure(data.get('preferences',{}),user,now);result={'ok':True}
                else:result={'ok':False,'error':'Nieobsługiwana operacja'}
            except Exception as err:result={'ok':False,'error':'Żądanie nie zostało wykonane: '+str(err)}
            self.api.publish('sensor.ikd_response','ready',{'request_id':rid,'user_id':user,'action':action,**result})
            self.api.publish('sensor.ikd_archive','ready',self.engine.archive({'limit':25}))
            if self.snapshot:
                self.snapshot['recommendations']=self.engine.pending();self.snapshot['preferences']=self.engine.prefs
                self.api.publish('sensor.ikd_status','observation',self.snapshot)
    def handle_mqtt_evidence(self,message):
        if message.get('type')!='event' or message.get('id') not in [3,4,5]:return False
        event=message.get('event',{})
        try:
            payload=json.loads(event.get('payload','null'))
            with self.engine.lock:
                if message['id']==5:self.bridge_online=payload.get('state')=='online'
                elif self.temperature_quality.ingest(payload,utc(),bool(event.get('retain'))):atomic_json(ROOT/'temperature-quality.json',self.temperature_quality.saved)
        except (ValueError,TypeError,AttributeError):LOG.warning('Invalid thermostat evidence ignored')
        return True
    def enqueue_application_event(self,message):
        if message.get('type')!='event':return
        event=message.get('event',{});kind=event.get('event_type');data=event.get('data',{})
        if message.get('id') not in [3,4,5] and kind not in ['ikd_request','ikd_read_request','localtuya_device_dp_triggered','call_service'] and not (kind=='state_changed' and data.get('entity_id')==CO):return
        if kind=='call_service' and not (data.get('domain')=='number' and data.get('service')=='set_value'):return
        if kind=='localtuya_device_dp_triggered' and data.get('device_id')!=getattr(self,'heating_profile',{}).get('device_id'):return
        try:self.application_events.put_nowait((self.connection_generation,message))
        except queue.Full:raise BufferError('IKD event queue full; no action retry')
    def process_application_events(self):
        while not self.stop.is_set():
            try:generation,message=self.application_events.get(timeout=.5)
            except queue.Empty:continue
            if generation!=self.connection_generation:continue
            try:
                event=message['event'];data=event.get('data',{})
                if self.handle_mqtt_evidence(message):continue
                if event.get('event_type') in ['localtuya_device_dp_triggered','call_service'] and hasattr(self,'heating_events'):
                    try:self.heating_events.put_nowait(event)
                    except queue.Full:LOG.warning('Heating evidence queue full; no confirmed origin for dropped evidence')
                if event.get('event_type') in ['ikd_request','ikd_read_request'] and not self.ws_connected:continue
                if event.get('event_type')=='ikd_read_request' and hasattr(self,'read_heating'):self.read_heating(data,event.get('context',{}).get('user_id'))
                elif event.get('event_type')=='ikd_request':self.command(data,event.get('context',{}).get('user_id'))
                elif data.get('entity_id')==CO:
                    new=data.get('new_state') or {};self.engine.invalidate_setpoint(new.get('state'),utc())
            except Exception as err:LOG.warning('Application event failed: %s',type(err).__name__)
    def listen(self):
        while not self.stop.is_set():
            ws=None
            try:
                self.connection_generation=getattr(self,'connection_generation',0)+1
                ws=self.api.ws();self.active_ws=ws;ws.send({'id':1,'type':'subscribe_events','event_type':'ikd_request'});ws.send({'id':2,'type':'subscribe_events','event_type':'state_changed'});
                for subid,topic in [(3,'zigbee2mqtt/ikd/thermostat/report'),(4,'zigbee2mqtt/ikd/thermostat/contact'),(5,'zigbee2mqtt/bridge/state')]:ws.send({'id':subid,'type':'mqtt/subscribe','topic':topic})
                for sid,kind in [(6,'localtuya_device_dp_triggered'),(7,'call_service'),(8,'ikd_read_request')]:ws.send({'id':sid,'type':'subscribe_events','event_type':kind})
                ack=set()
                ws.sock.settimeout(20)
                while len(ack)<5 and not self.stop.is_set():
                    response=ws.recv()
                    if response.get('type')=='result' and response.get('id') in [1,2,3,4,5]:
                        if not response.get('success'):raise PermissionError('Subscription rejected')
                        ack.add(response['id'])
                    elif response.get('type')=='event':self.enqueue_application_event(response)
                if self.stop.is_set():return
                ws.sock.settimeout(None);self.ws_connected=True
                while not self.stop.is_set():
                    message=ws.recv()
                    if message.get('type')!='event':continue
                    self.enqueue_application_event(message)
            except Exception as err:
                self.ws_connected=False
                if not self.stop.is_set():self.engine.connection_lost(utc());LOG.warning('Event connection interrupted: %s',type(err).__name__);self.stop.wait(15)
            finally:
                if ws:ws.close()
    def run(self):
        self.application_events=queue.Queue(maxsize=256);self.connection_generation=0
        event_worker=threading.Thread(target=self.process_application_events,daemon=True);event_worker.start()
        listener=threading.Thread(target=self.listen,daemon=True);listener.start()
        try:
            while not self.stop.is_set():
                started=time.monotonic()
                self.cycle()
                self.stop.wait(max(1,60-(time.monotonic()-started)))
        finally:
            self.stop.set()
            if self.active_ws:
                try:self.active_ws.sock.shutdown(socket.SHUT_RDWR);self.active_ws.close()
                except OSError:pass
            listener.join(timeout=10);event_worker.join(timeout=20)
            if event_worker.is_alive():
                LOG.warning('Event shutdown exceeded grace; manager will export committed SQLite after process exit');return
            with self.engine.lock:
                self.store.backup(ROOT/'archive.backup.sqlite3')
                if hasattr(self,'heating'):self.heating.persist();self.heating.close()
                if os.environ.get('IKD_EXPORT_DIR'):export_snapshot(ROOT,Path(os.environ['IKD_EXPORT_DIR']))
                self.store.close()

class Worker(BaseWorker):
    def __init__(self):
        super().__init__();self.pump=PumpMonitor(self.store);self.hourly=[];self.last_history=0;self.next_forecast=0;self.temperature_quality=TemperatureQuality(json.loads((ROOT/'temperature-quality.json').read_text()) if (ROOT/'temperature-quality.json').exists() else None);self.bridge_online=None;self.last_quality_event=None;self.energy_signs_verified=False
        profile=SOURCE_ROOT/'energy-profile.json'
        if profile.exists():
            config=json.loads(profile.read_text());source=CONFIG_ROOT/config.get('source_path','MISSING');battery_source=CONFIG_ROOT/config.get('battery_source_path','MISSING')
            self.energy_signs_verified=config.get('grid_sign')=='positive_import' and config.get('battery_sign')=='positive_discharge' and source.is_file() and hashlib.sha256(source.read_bytes()).hexdigest()==config.get('source_sha256') and battery_source.is_file() and hashlib.sha256(battery_source.read_bytes()).hexdigest()==config.get('battery_source_sha256')
        self.audit=json.loads((ROOT/'audit.json').read_text()) if (ROOT/'audit.json').exists() else {};self.last_location_check=0;self.sources={};self.last_error=None;self.last_success=None;self.api_ok=False
        self.location=self.audit.get('location',{'verified':False,'status':'Lokalizacja wymaga audytu'})
        for e in self.store.all(kinds=['hourly_history'],limit=1):
            if e.get('kind')=='hourly_history':self.hourly=e['rows']
        saved=ROOT/'continuity.json'
        try:continuity=json.loads(saved.read_text()) if saved.exists() else None
        except (OSError,ValueError):continuity=None
        self.continuity=Continuity(continuity,str(uuid.uuid4()));self.advice_journal=AdviceJournal(self.store)
        if not self.continuity.saved.get('legacy_counter'):
            for e in self.store.all(kinds=['continuity_methodology'],limit=1):
                if e.get('kind')=='continuity_methodology':self.continuity.saved['legacy_counter']=e.get('legacy_counter')
        self.continuity_snapshot=self.continuity.summary(utc());self.time_quality=TimeQuality()
        self.heating_profile=json.loads((SOURCE_ROOT/'rotenso-profile.json').read_text());self.heating_profile['device_id']=os.environ.get('IKD_ROTENSO_DEVICE_ID','');self.heating=HeatingStore(ROOT/'heating.sqlite3',os.environ.get('IKD_RUN_ID'));install_outcomes(self.heating.db);self.heating_evidence=EventEvidence(self.heating_profile);self.heating_events=queue.Queue(maxsize=256)
    def command(self,data,user):
        if data.get('action')!='advice_feedback':
            return super().command(data,user)
        rid=data.get('request_id')
        if not user or not isinstance(rid,str) or not 1<=len(rid)<=80:return
        try:
            answer=data.get('answer')
            if answer not in ('yes','no','unknown'):raise ValueError('Nieprawidłowa odpowiedź')
            result=for_entry(self.store,ROOT/'heating.sqlite3',data.get('entry_id'),utc(),answer,rid)
        except (ValueError,sqlite3.Error):result={'ok':False,'error':'Nie udało się zapisać odpowiedzi'}
        self.api.publish('sensor.ikd_response','ready',{'request_id':rid,'action':'advice_feedback',**result})
    def read_heating(self,data,user):
        if not user:return
        rid=data.get('request_id');action=data.get('action')
        if not isinstance(rid,str) or len(rid)>80:return
        try:
            if action=='clock':result={'ok':True,'server_utc':iso(utc()),'run_id':os.environ.get('IKD_RUN_ID'),'backend_alive':True,'ready':self.api_ok and self.ws_connected,'analysis_age_seconds':(utc()-dt(self.snapshot['updated_at'])).total_seconds() if self.snapshot.get('updated_at') else None,'backend_state':self.snapshot.get('backend_state',{'state':'initializing'})}
            elif action=='advice_outcome':
                result=for_entry(self.store,ROOT/'heating.sqlite3',data.get('entry_id'),utc())
            elif action=='day':
                day=query_day(ROOT/'heating.sqlite3',str(data.get('date','')))
                result={'ok':True,'date':day['date'],'zone':day['zone'],'hours':[{'at':iso(__import__('datetime').datetime.fromtimestamp(x['hour_utc'],ZoneInfo('Europe/Warsaw'))),'signals':{k:{'mean':v['mean'],'valid_samples':v['valid_samples'],'coverage':v['coverage_of_full_hour']} for k,v in x['signals'].items() if k in ['room','co','supply','return','tank','compressor','flow_L_min','outside','load','pv','soc']},'mode_counts':x['mode_sample_counts'],'complete':x['complete']} for x in day['hours']],'changes':[{k:v for k,v in x.items() if k not in ['context']} for x in day['changes']],'frames_retention_days':14,'hours_retention_days':730,'causal_effect_verified':False}
            else:result={'ok':False,'error':'Unsupported read action'}
        except (ValueError,OSError,sqlite3.Error):result={'ok':False,'error':'Dane obserwacji niedostępne lub nieprawidłowa data'}
        self.api.publish('sensor.ikd_heating_response','ready',{'request_id':rid,**result})
    def stage(self,name,callback,fallback):
        try:
            result=callback();self.sources[name]={'status':'ok','checked_at':iso(utc())};return result
        except sqlite3.Error:raise
        except Exception as err:
            self.last_error=error_info(name,err);self.sources[name]={'status':'error','error':self.last_error}
            LOG.warning('Source %s failed: %s',name,type(err).__name__)
            return fallback
    def cycle(self):
        try:
            self.tick();self.last_success=iso(utc());self.last_analysis_monotonic=time.monotonic()
        except Exception as err:
            if isinstance(err,(urllib.error.HTTPError,urllib.error.URLError,TimeoutError,ConnectionError)):self.api_ok=False
            self.last_error=error_info('ha_api' if not self.api_ok else 'cycle',err)
            LOG.warning('Cycle failed: %s HTTP=%s',type(err).__name__,getattr(err,'code',None))
            if not self.api_ok:
                self.continuity_snapshot=self.continuity.observe(utc(),False)
                atomic_json(ROOT/'continuity.json',self.continuity.saved)
                self.heating.state['last_available']=False;self.heating.persist()
        heartbeat=dict(at=iso(utc()),pid=os.getpid(),run_id=os.environ.get('IKD_RUN_ID'),loop_monotonic=time.monotonic(),analysis_monotonic=getattr(self,'last_analysis_monotonic',None),data_quality={'rotenso':self.snapshot.get('pump',{}).get('status','unknown'),'thermostat':self.snapshot.get('temperature_quality',{}).get('status','unknown'),'owm':'ok' if not self.snapshot.get('forecast_errors',['missing']) else 'unavailable','pv':self.snapshot.get('pv',{}).get('quality','unknown')},pid_namespace='app' if os.environ.get('IKD_DATA_DIR') else 'legacy',version=VERSION,ha_connected=self.ws_connected,api_connected=self.api_ok,last_successful_cycle=self.last_success,last_error=self.last_error,sources=self.sources,cycle_sequence=getattr(self,'cycle_sequence',0)+1)
        atomic_json(ROOT/'heartbeat.json',heartbeat)
        if os.environ.get('IKD_EXPORT_DIR'):atomic_json(Path(os.environ['IKD_EXPORT_DIR'])/'heartbeat.json',heartbeat)
        self.cycle_sequence=getattr(self,'cycle_sequence',0)+1
    def system_status(self,states,now,pump,quality):
        return dict(backend='online',ha_api='ok' if self.api_ok else 'unavailable',websocket='connected' if self.ws_connected else 'disconnected',rotenso=pump.get('status','unavailable'),thermostat=self.engine.policy.get('temperature_quality',{}),owm={'status':'unavailable' if quality else 'ok','fetched_at':iso(self.fetched) if self.fetched else None},deye={'status':'ok' if self.snapshot.get('pv',{}).get('balance_verified') else 'uncertain','reasons':self.snapshot.get('pv',{}).get('reasons',[])},heartbeat_at=iso(now),last_successful_cycle=iso(now),version=VERSION,last_error=self.last_error,sources=self.sources)
    def reports(self,now,states):
        unit=states.get('weather.openweathermap',{}).get('attributes',{}).get('wind_speed_unit','unknown')
        for kind,slot,toggle in [('morning',self.engine.prefs['morning'],'morning_weather'),('night',self.engine.prefs['night'],'night_weather')]:
            due=due_report(slot,now,int(self.engine.policy.get('report_catchup_minutes',180)))
            key=f"weather-report:{kind}:{due['period_date']}"
            if not self.engine.prefs[toggle] or not due['due'] or key in self.store.latest():continue
            report=regular_report(self.forecast,kind,now,unit)
            if report is None:continue
            payload=dict(kind='weather_report',created_at=iso(now),period_key=key,scheduled_at=due['scheduled_at'],catchup_delay_minutes=due['delay_minutes'],forecast_fetched_at=iso(self.fetched),location=self.location,inputs=self.forecast,**report)
            self.store.add(key,'weather','new',payload,now)
            self.notify(dict(entry_id=key,category='weather',status='new',**payload),True)
    def report_status(self,now):
        result={}
        reports=[e for e in self.store.latest(kinds=['weather_report']).values() if e.get('kind')=='weather_report']
        for kind,slot in [('morning',self.engine.prefs['morning']),('night',self.engine.prefs['night'])]:
            candidates=[e for e in reports if e.get('report_type')==kind]
            last=max(candidates,key=lambda e:e['time']) if candidates else None
            result[kind]={'last':{k:last.get(k) for k in ['entry_id','time','text','report_type','scheduled_at','catchup_delay_minutes']} if last else None,'next':iso(next_schedule(slot,now))}
        return result
    def check_audit(self):
        valid=self.audit.get('conflict_audit_verified',False)
        for name,digest in self.audit.get('config_hashes',{}).items():
            p=CONFIG_ROOT/name
            if digest and (not p.exists() or hashlib.sha256(p.read_bytes()).hexdigest()!=digest):valid=False
        self.engine.policy['conflict_audit_verified']=valid
        self.engine.policy['conflict_audit_note']=self.audit.get('conflict_note','Audyt wykonawców CO niepotwierdzony') if not valid else ''
    def tick(self):
        self.api_ok=False;states=self.api.states();now=utc();self.api_ok=True
        self.continuity_snapshot=self.continuity.observe(now,True,telemetry_state(states,now),states.get(CO,{}))
        atomic_json(ROOT/'continuity.json',self.continuity.saved)
        time_quality=self.time_quality.observe(time.time(),time.monotonic())
        with self.engine.lock:
            temperature_quality=self.temperature_quality.evaluate(states.get(SALON,{}),now,self.bridge_online)
            self.engine.policy['temperature_quality']=temperature_quality
        if temperature_quality['usable_for_recommendation']:
            states={**states,SALON:{**states[SALON],'_ikd_confirmed_report_at':temperature_quality['last_confirmed_report_at']}}
        self.stage('audit',self.check_audit,None)
        if time.monotonic()-self.last_location_check>3600:
            try:
                home=self.api.request('config');entries=json.loads((CONFIG_ROOT/'.storage/core.config_entries').read_text())['data']['entries']
                entry=next(e for e in entries if e['entry_id']==self.audit.get('owm_entry_id') and e['domain']=='openweathermap')
                self.location=location_quality({k:home.get(k) for k in ['latitude','longitude']},{k:entry['data'].get(k) for k in ['latitude','longitude']});self.location['checked_at']=iso(now);self.last_location_check=time.monotonic()
                if home.get('time_zone')!='Europe/Warsaw':self.location['verified']=False;self.location['status']='Niezgodna strefa czasowa HA'
            except Exception:self.location={'verified':False,'status':'Nie udało się potwierdzić aktualnych współrzędnych'}
        if time.monotonic()-self.last_history>900 or not self.hourly:
            try:
                rows=self.api.hourly_history(now);self.hourly=rows;self.last_history=time.monotonic()
                self.store.add(str(uuid.uuid4()),'system','new',{'kind':'hourly_history','rows':rows,'source':SALON},now)
            except Exception as err:self.last_error=error_info('history',err);LOG.warning('History failed: %s',type(err).__name__)
        if time.monotonic()>=self.next_forecast:
            self.next_forecast=time.monotonic()+300
            try:
                rows=self.api.forecast();self.forecast=rows;self.fetched=now;self.next_forecast=time.monotonic()+1800
                self.store.add(str(uuid.uuid4()),'system','new',{'kind':'forecast','source':'OpenWeatherMap hourly','weather_entity':'weather.openweathermap','fetched_at':iso(now),'location':self.location,'forecast':rows,'provider_issue_time':None},now)
            except Exception as err:self.last_error=error_info('owm',err);LOG.warning('Forecast failed: %s',type(err).__name__)
        quality=forecast_quality(self.forecast,self.fetched,now)
        if not self.location.get('verified'):quality.append('Niepotwierdzona lokalizacja prognozy')
        temp=val(states,SALON);trends,trend_details=self.stage('history',lambda:hourly_trends(self.hourly,now),({str(h):None for h in [3,6,12]},{'reason':'Błąd źródła statystyk'}))
        with self.engine.lock:
            previous_pump=self.snapshot.get('pump',{}).get('status');pump=self.stage('rotenso',lambda:self.pump.update(states,now),{'status':'unavailable','available':False,'stable':False,'last_valid':{}})
            if not self.continuity.saved.get('legacy_counter'):
                legacy={'as_of':iso(now),'total_unavailable_seconds':pump.get('total_unavailable_seconds'),'outages_today':pump.get('outages_today'),'interpretation':'Legacy extrapolation includes periods without observations; not confirmed pump downtime'}
                self.continuity.saved['legacy_counter']=legacy
                self.store.add('continuity-methodology-v025','system','new',{'kind':'continuity_methodology','text':'Nowa metoda liczenia obserwowanych przerw; dawny licznik zachowany jako nieporównywalny, bez zmian starych rekordów.','legacy_counter':legacy},now)
                atomic_json(ROOT/'continuity.json',self.continuity.saved)
            self.continuity_snapshot=self.continuity.summary(now)
            self.engine.policy['pump_stable']=pump['stable']
            if not pump['stable'] and self.engine.pending():self.engine.connection_lost(now)
            self.engine.expire(states,now);pv=self.stage('deye',lambda:self.pv(states,now),dict(pv_W=None,load_W=None,grid_W=None,soc_percent=None,surplus_W=None,data_fresh=False,forecast='Brak danych PV',preferred_time='Deye/Solarman niedostępny'))
            while not self.heating_events.empty():self.heating_evidence.ingest(self.heating_events.get_nowait())
            hs=heating_snapshot(states,temperature_quality,trends,{'fetched_at':iso(self.fetched) if self.fetched else None,'rows':self.forecast[:48]},now,pv,self.heating_profile,self.heating_evidence.values)
            hs['time_quality']=time_quality
            self.heating.enrich_mode(hs,self.heating_profile)
            proof=self.heating_evidence.command_proof(states.get(CO,{}).get('context',{}),val(states,CO),now)
            self.heating.observe(hs,proof);self.heating.due_effects(now);self.heating.export_to_archive(self.store,now)
            adviser=assess(states,temperature_quality,trends,trend_details,self.forecast,quality,iso(self.fetched) if self.fetched else None,now,pv,self.engine.prefs,self.engine.blockers(states,now),self.continuity.saved.get('last_co_change'),active_mode_evidence=hs['mode']['active_circuit_evidence'],last_good={'value_C':self.temperature_quality.saved.get('value_C'),'reported_at':self.temperature_quality.saved.get('last_report_at')})
            adviser['decision']=build_decision(adviser,now,time_quality)
            adviser['outcome_plan']=outcome_plan(adviser)
            heating_status={'source_quality':{k:{f:hs['signals'][k].get(f) for f in ['quality','source_time','age_seconds','confirmed','unit']} for k in ['co','supply','return','tank','compressor','flow','tcl']},'mode':hs['mode'],'history':self.heating.summary(),'comfort_risk':evaluate_comfort_risk(adviser,now,hs['mode'])} 
            if 'flow_L_min' in hs['signals']:heating_status['source_quality']['flow']={f:hs['signals']['flow_L_min'].get(f) for f in ['quality','source_time','age_seconds','confirmed','unit','normalization']}
            heating_status['tank_change']=hs['tank_change']
            # A/B/C do not create Engine.pending entries. The approval handler and adapter stay unchanged.
            if temp is not None:self.store.add(str(uuid.uuid4()),'system','new',{'kind':'sample','temperature':temp,'source_time':temperature_quality['last_confirmed_report_at'],'age_seconds':temperature_quality['report_age_seconds'],'quality':temperature_quality['status'],'co_C':val(states,CO),'outside_C':val(states,'sensor.openweathermap_temperatura'),'target_C':LOW_C,'comfort_band_C':[LOW_C,HIGH_C],'pump_observation':telemetry_state(states,now),'co_source_time':states.get(CO,{}).get('last_reported') or states.get(CO,{}).get('last_updated'),'co_last_changed':states.get(CO,{}).get('last_changed'),'co_change_context':self.continuity.saved.get('last_co_change')},now)
            local=now.astimezone(ZoneInfo('Europe/Warsaw'));hhmm=local.strftime('%H:%M');day=local.date().isoformat()
            reason=adviser['comfort']['heating_assessment']
            slots=[self.engine.prefs['heat_morning'],self.engine.prefs['heat_review'],self.engine.prefs['pv_start']]
            due=[slot for slot in slots if due_report(slot,now,10)['due']]
            if due:
                key='heat:'+day+':'+due[0]
                if self.once(key):
                    self.store.add(str(uuid.uuid4()),'system','new',{'kind':'schedule','schedule_key':key},now)
                # Separate schedule key from the older executable-rule slot. No duplicate live + scheduled entry.
                e=self.advice_journal.record(adviser,now,due[0])
                if e:self.notify(e,self.engine.prefs['heat_notifications'])
            else:self.advice_journal.record(adviser,now)
            if not quality:
                self.stage('reports',lambda:self.reports(now,states),None)
                if self.engine.prefs['urgent_weather'] and 6<=local.hour<23:self.stage('warnings',lambda:self.messages('urgent','urgent:'+iso(self.fetched),now,states),None)
            start=self.engine.prefs['evening_start'];end=self.engine.prefs['evening_end'];evening=start<=hhmm<=end if start<=end else hhmm>=start or hhmm<=end
            if evening and local.minute==0 and self.once('comfort:'+day+':'+hhmm):
                self.store.add(str(uuid.uuid4()),'heating','new',{'kind':'comfort_review','created_at':iso(now),'schedule_key':'comfort:'+day+':'+hhmm,'temperature':temp,'source_time':states.get(SALON,{}).get('last_updated'),'data_fresh':age(states.get(SALON,{}),now)<=10800,'text':'Ocena komfortu wieczornego: '+(f'{temp:.1f}°C' if temp is not None else 'brak danych')},now)
            for e in self.engine.pending():
                if e.get('remind_at') and dt(e['remind_at'])<=now and e.get('reminder_sent_for')!=e['remind_at']:
                    e['reminder_sent_for']=e['remind_at'];self.engine.event(e,'pending',{'reminder_sent_for':e['remind_at']},now);self.notify(e,self.engine.prefs['heat_notifications'])
            self.stage('monitor',lambda:self.monitor(states,now),None)
            unit=states.get('weather.openweathermap',{}).get('attributes',{}).get('wind_speed_unit','unknown')
            self.snapshot=dict(updated_at=iso(now),heartbeat_at=iso(now),version=VERSION,reference=SALON,target_C=LOW_C,comfort_band_C=[LOW_C,HIGH_C],target_semantics='comfort_lower_bound',temperature_C=temp,temperature_source_time=temperature_quality['last_confirmed_report_at'],temperature_age_seconds=temperature_quality['report_age_seconds'],temperature_quality=temperature_quality,trends=trends,trend_details=trend_details,co_C=val(states,CO),supply_C=val(states,'sensor.pompa_rotenso_temperatura_wody_wyjsciowej'),return_C=val(states,'sensor.pompa_rotenso_temperatura_wody_wejsciowej'),compressor_Hz=val(states,'sensor.pompa_rotenso_czestotliwosc_sprezarki'),pump_mode=state(states,'sensor.pompa_rotenso_tryb_pracy'),outside_C=val(states,'sensor.openweathermap_temperatura'),pump=pump,location=self.location,forecast=self.forecast[:48],forecast_fetched_at=iso(self.fetched) if self.fetched else None,forecast_errors=quality,weather_summaries=self.stage('weather_summary',lambda:summaries(self.forecast,now,unit),{}),reports=self.stage('reports_status',lambda:self.report_status(now),{}),blockers=self.stage('safety',lambda:self.engine.blockers(states,now),['Błąd danych blokad; wykonawca niedostępny'])+quality,pv=pv,preferences=self.engine.prefs,recommendations=self.engine.pending(),no_recommendation_reason=reason,evening_prediction=None,evening_prediction_reason='ARX eksperymentalny; brak skalibrowanej niepewności wyniku wieczornego.',websocket_connected=self.ws_connected,worker_lifecycle='Managed App: proces nadzorowany przez Supervisor',managed_app={'mode':'managed_app','worker_pid':os.getpid(),'version':VERSION})
            self.snapshot['system_status']=self.system_status(states,now,pump,quality)
            self.snapshot.update(adviser=adviser,continuity=self.continuity_snapshot,heating_observation=heating_status,time_quality=time_quality,backend_state={'state':'waiting_source' if not self.ws_connected else 'partial_data' if pump.get('status')!='online' or quality or not temperature_quality['usable_for_recommendation'] or pv.get('quality')!='ok' else 'online','run_id':os.environ.get('IKD_RUN_ID'),'api_ready':self.api_ok,'websocket_ready':self.ws_connected})
            self.api.publish('sensor.ikd_status','observation',self.snapshot);self.api.publish('sensor.ikd_archive','ready',self.engine.archive({'limit':25}));self.api.publish('sensor.ikd_temperature_quality',temperature_quality['status'],temperature_quality)
            quality_key=(temperature_quality['status'],pv.get('quality'),now.strftime('%Y-%m-%dT%H:')+str(now.minute//15))
            if self.last_quality_event!=quality_key:
                append_diagnostic(ROOT/'source-quality-log.json',{'kind':'source_quality','temperature':temperature_quality,'energy':pv},now);self.last_quality_event=quality_key
            slot=now.strftime('%Y-%m-%dT%H')
            if self.last_backup!=slot:
                self.store.backup(ROOT/'archive.backup.sqlite3')
                if os.environ.get('IKD_EXPORT_DIR'):export_snapshot(ROOT,Path(os.environ['IKD_EXPORT_DIR']))
                self.last_backup=slot

if __name__=='__main__':
    import fcntl
    assert (ROOT/'archive.sqlite3').exists() and (ROOT/'archive.sqlite3').stat().st_size>0,'Existing database required'
    lock=open(ROOT/'worker.lock','a+')
    try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    except BlockingIOError:raise SystemExit(73)
    (ROOT/'worker.pid').write_text(str(os.getpid()))
    worker=Worker()
    def stop(*_):worker.stop.set()
    signal.signal(signal.SIGTERM,stop);signal.signal(signal.SIGINT,stop)
    worker.run()
