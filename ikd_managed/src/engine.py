"""IKD 0.2.0: deterministic decisions and durable, append-only event journal."""
import json, sqlite3, threading, uuid, math
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo
VERSION='0.2.9'
SALON='sensor.salon_termostat_local_temperature'
CO='number.pompa_rotenso_temperatura_zadana_ogrzewania'
OLD=['automation.pompa_rekomendacja_temperatury_zasilania_z_prognozy','automation.pompa_zatwierdzenie_rekomendacji_temperatury_zasilania']
DEFAULTS=dict(evening_start='18:00',evening_end='22:00',morning='06:30',night='20:00',heat_morning='07:00',heat_review='14:00',pv_start='09:00',pv_end='12:00',heat_notifications=True,morning_weather=True,night_weather=True,urgent_weather=True,push=False)
def utc():return datetime.now(timezone.utc)
def iso(t):return t.isoformat()
def dt(t):return datetime.fromisoformat(t.replace('Z','+00:00'))
def number(x):
    try:
        n=float(x);return n if math.isfinite(n) else None
    except (ValueError,TypeError):return None
def state(states,e):return states.get(e,{}).get('state')
def val(states,e):return number(state(states,e))
def age(record,now):
    try:return (now-dt(record.get('_ikd_confirmed_report_at') or record.get('last_reported') or record['last_updated'])).total_seconds()
    except (KeyError,ValueError,TypeError,AttributeError,OverflowError):return float('inf')

class Store:
    def __init__(self,path):
        self.path=str(path);self.db=sqlite3.connect(self.path,check_same_thread=False)
        self.db.execute('PRAGMA journal_mode=WAL');self.db.execute('PRAGMA synchronous=FULL')
        self.db.executescript('''CREATE TABLE IF NOT EXISTS events(seq INTEGER PRIMARY KEY,id TEXT UNIQUE NOT NULL,entry_id TEXT NOT NULL,time TEXT NOT NULL,category TEXT NOT NULL,status TEXT NOT NULL,payload TEXT NOT NULL);
        CREATE TRIGGER IF NOT EXISTS immutable_update BEFORE UPDATE ON events BEGIN SELECT RAISE(ABORT,'append-only'); END;
        CREATE TRIGGER IF NOT EXISTS immutable_delete BEFORE DELETE ON events BEGIN SELECT RAISE(ABORT,'append-only'); END;
        CREATE INDEX IF NOT EXISTS entry_events ON events(entry_id,seq);
        CREATE INDEX IF NOT EXISTS ikd_kind_seq ON events(json_extract(payload,'$.kind'),seq);
        CREATE INDEX IF NOT EXISTS ikd_status_seq ON events(status,seq);''');self.db.commit()
    def add(self,entry,category,status,payload,now):
        payload={**payload,'algorithm_version':VERSION}
        self.db.execute('INSERT INTO events(id,entry_id,time,category,status,payload) VALUES(?,?,?,?,?,?)',(str(uuid.uuid4()),entry,iso(now),category,status,json.dumps(payload,ensure_ascii=False,allow_nan=False)));self.db.commit()
    def all(self,kinds=None,limit=None):
        where=''; args=[]
        if kinds:
            where=" WHERE json_extract(payload,'$.kind') IN ("+','.join('?' for _ in kinds)+')';args=list(kinds)
        sql='SELECT * FROM events'+where+' ORDER BY seq'
        if limit is not None:
            sql='SELECT * FROM (SELECT * FROM events'+where+' ORDER BY seq DESC LIMIT ?) ORDER BY seq';args.append(limit)
        return [dict(seq=r[0],id=r[1],entry_id=r[2],time=r[3],category=r[4],status=r[5],**json.loads(r[6])) for r in self.db.execute(sql,args)]
    def latest(self,kinds=None,status=None):
        clauses=['NOT EXISTS (SELECT 1 FROM events newer WHERE newer.entry_id=e.entry_id AND newer.seq>e.seq)'];args=[]
        if kinds:
            clauses.append("json_extract(e.payload,'$.kind') IN ("+','.join('?' for _ in kinds)+')');args.extend(kinds)
        if status:
            clauses.append('e.status IN ('+','.join('?' for _ in status)+')');args.extend(status)
        rows=self.db.execute('SELECT e.* FROM events e WHERE '+' AND '.join(clauses)+' ORDER BY e.seq',args)
        return {r[2]:dict(seq=r[0],id=r[1],entry_id=r[2],time=r[3],category=r[4],status=r[5],**json.loads(r[6])) for r in rows}
    def contains_payload(self,key,value):
        if key not in ('schedule_key','request_id'):raise ValueError('Unsupported lookup')
        return self.db.execute("SELECT 1 FROM events WHERE json_extract(payload,?)=? LIMIT 1",('$.'+key,value)).fetchone() is not None
    def archive_candidates(self,technical,want_technical):
        op='IN' if want_technical else 'NOT IN'
        sql="SELECT * FROM events WHERE entry_id IN (SELECT e.entry_id FROM events e WHERE NOT EXISTS (SELECT 1 FROM events n WHERE n.entry_id=e.entry_id AND n.seq>e.seq) AND coalesce(json_extract(e.payload,'$.kind'),'') "+op+' ('+','.join('?' for _ in technical)+')) ORDER BY seq'
        return [dict(seq=r[0],id=r[1],entry_id=r[2],time=r[3],category=r[4],status=r[5],**json.loads(r[6])) for r in self.db.execute(sql,list(technical))]
    def backup(self,path):
        path=Path(path);temporary=path.with_suffix(path.suffix+'.tmp')
        target=sqlite3.connect(str(temporary))
        try:self.db.backup(target)
        finally:target.close()
        temporary.replace(path)
    def close(self):self.db.close()

def forecast_quality(rows,fetched,now):
    if not fetched or (now-fetched).total_seconds()>5400:return ['Nieaktualna prognoza OWM']
    try:
        future=sorted([r for r in rows if dt(r['datetime'])>=now-timedelta(minutes=65)],key=lambda r:dt(r['datetime']))
        if len(future)<25:return ['Prognoza nie obejmuje pełnych 24 h']
        if any(number(r.get('temperature')) is None for r in future[:25]):return ['Pusta temperatura prognozy']
        if any(abs((dt(b['datetime'])-dt(a['datetime'])).total_seconds()-3600)>1 for a,b in zip(future[:24],future[1:25])):return ['Luki lub niegodzinowa prognoza']
        return []
    except (KeyError,ValueError,TypeError):return ['Niewiarygodna prognoza']

def heating_rule(temperature,trend,rows,now):
    """Compare first 3 future hours against mean 6–12 h, never daily extrema."""
    future=sorted([r for r in rows if dt(r['datetime'])>=now],key=lambda r:dt(r['datetime']))
    if len(future)<12 or temperature is None or trend is None:return None
    early=sum(float(r['temperature']) for r in future[:3])/3
    later=sum(float(r['temperature']) for r in future[6:12])/6
    change=later-early;delta=0
    if change<=-6 and (temperature<=22 or trend<=-.5):delta=1
    elif change<=-4 and temperature<=22.5 and trend<=0:delta=.5
    elif change>=6 and temperature>=23 and trend>0:delta=-1
    elif change>=4 and temperature>=22.5 and trend>=0:delta=-.5
    if not delta or delta>0 and temperature>=22.8:return None
    return dict(delta=delta,weather_change_C=round(change,2),early_mean_C=round(early,2),later_mean_C=round(later,2),reason=f"Średnia prognozy 6–12 h zmienia się o {change:+.1f}°C względem pierwszych 3 h. Salon {temperature:.1f}°C, trend 3 h {trend:+.1f}°C. Wstępna reguła; skutek korekty CO nie jest skalibrowany.")

def weather_messages(rows,kind,now,wind_unit='km/h'):
    hours=12 if kind=='morning' else 16 if kind=='night' else 6
    # Night includes the following morning; morning includes the useful daytime window.
    rs=[r for r in rows if now<=dt(r['datetime'])<now+timedelta(hours=hours)]
    if not rs:return []
    temps=[number(r.get('temperature')) for r in rs];temps=[x for x in temps if x is not None]
    if not temps:return []
    wind=[number(r.get('wind_speed')) for r in rs];wind=[x for x in wind if x is not None]
    windmax=max(wind,default=0)*(3.6 if wind_unit=='m/s' else 1 if wind_unit=='km/h' else 0)
    rain=any((number(r.get('precipitation')) or 0)>=.2 or (number(r.get('precipitation_probability')) or 0)>=60 for r in rs)
    out=[]
    def add(code,text,severity=1):out.append(dict(code=code,text=text,severity=severity))
    if min(temps)<0:add('frost',f"Prognoza wskazuje spadek do {min(temps):.0f}°C — możliwe oszronienie szyb samochodu. To nie potwierdzenie oblodzenia drogi.",int(abs(min(temps))//5))
    if windmax>=50:add('wind',f"Prognozowany silny wiatr, do {windmax:.0f} km/h — zabezpiecz lekkie przedmioty na zewnątrz.",int(windmax//20))
    elif kind=='morning' and min(temps)<10 and windmax>=20:add('cold_wind','Chłodny i wietrzny poranek — przyda się cieplejsza kurtka i czapka.')
    if any(r.get('condition') in ['lightning','lightning-rainy'] for r in rs):add('storm','OWM prognozuje burzę — sprawdź warunki przed wyjściem.')
    if kind!='urgent' and rain:add('rain','Prognozowany deszcz — warto zabrać parasol.' if kind=='morning' else 'Nocą lub nad ranem możliwe opady deszczu.')
    if any((number(r.get('precipitation')) or 0)>=5 for r in rs):add('heavy_rain','OWM prognozuje silne opady w najbliższych godzinach.',int(max(number(r.get('precipitation')) or 0 for r in rs)//5))
    if kind=='morning' and max(temps)>=28:add('heat','Dziś bardzo ciepło — zabierz wodę.'+(' Przy wysokim UV pamiętaj o ochronie przeciwsłonecznej.' if any((number(r.get('uv_index')) or 0)>=6 for r in rs) else ''))
    return out

class Engine:
    def __init__(self,store,api,policy=None):
        self.store=store;self.api=api;self.lock=threading.RLock();self.policy=policy or {}
        self.prefs=dict(DEFAULTS);self.initialized=False
        for e in store.all(kinds=['preferences']):
            if e.get('kind')=='preferences':self.prefs.update(e['preferences'])
        # A crash after dispatch is never replayed. Pending decisions do not cross a restart.
        for e in list(store.latest(status=['dispatching','pending']).values()):
            if e['status']=='dispatching':self.event(e,'error',{'error':'Nieznany wynik po restarcie. Brak automatycznego ponowienia.'},utc())
            elif e['status']=='pending':self.event(e,'expired',{'reason':'Restart zaplecza; wymagana nowa propozycja.'},utc())
    def event(self,e,status,extra,now):self.store.add(e['entry_id'],e['category'],status,{**{k:v for k,v in e.items() if k not in ['seq','id','time','status','entry_id','category']},**extra},now)
    def pending(self):return [e for e in self.store.latest(status=['pending']).values() if e['status']=='pending']
    def blockers(self,states,now):
        b=[]
        if not self.policy.get('execution_enabled'):b.append('Wykonywanie CO wyłączone w prototypie')
        if not self.policy.get('safe_range_approved') or not self.policy.get('safe_min_C') or not self.policy.get('safe_max_C'):b.append('Zakres bezpiecznych nastaw niezatwierdzony')
        if not self.policy.get('conflict_audit_verified',self.policy.get('conflict_resolution_approved',False)):
            b.append(self.policy.get('conflict_audit_note','Audyt wykonawców CO wymaga weryfikacji; nie jest to dowód wysłania komendy'))
        if self.policy.get('pump_stable') is False:b.append('LocalTuya: brak świeżych i stabilnych odczytów po przerwie')
        if state(states,'sensor.pompa_rotenso_tryb_pracy')!='heat':b.append('Brak jednoznacznego aktywnego trybu CO (CO/CWU nieznane lub niezgodne)')
        for eid in ['binary_sensor.pompa_rotenso_flaga_bledu','binary_sensor.pompa_rotenso_tryb_urlopowy','binary_sensor.pompa_rotenso_odszranianie','binary_sensor.pompa_rotenso_ochrona_przeciwzamrozeniowa']:
            if state(states,eid)!='off':b.append('Aktywna lub nieznana blokada: '+eid)
        if val(states,'sensor.pompa_rotenso_kod_bledu')!=0:b.append('Błąd lub nieznany kod pompy')
        if state(states,'climate.klima_tcl_dfcgfhfaaae_climate')!='off':b.append('Działająca lub nieznana klimatyzacja TCL')
        if self.policy.get('temperature_quality') is not None:
            if not self.policy['temperature_quality'].get('usable_for_recommendation'):b.append('Niepotwierdzona jakość temperatury salonu: '+self.policy['temperature_quality'].get('reason','brak dowodu'))
        elif age(states.get(SALON,{}),now)>10800 or val(states,SALON) is None:b.append('Nieaktualna lub nieznana temperatura salonu')
        if age(states.get(CO,{}),now)>1800 or val(states,CO) is None:b.append('Nieaktualna lub nieznana nastawa CO')
        return b
    def invalidate_setpoint(self,new,now):
        with self.lock:
            for e in self.pending():
                if number(new)!=e['old_C']:self.event(e,'manual_changed',{'reason':'Nastawa zmieniona poza rekomendacją.'},now)
    def connection_lost(self,now):
        with self.lock:
            for e in self.pending():self.event(e,'expired',{'reason':'Przerwa połączenia HA; zmiany w czasie przerwy są nieznane. Wymagana nowa propozycja.'},now)
    def create_recommendation(self,rule,states,quality,now,pv):
        with self.lock:
            if rule.get('delta') not in [-1,-.5,.5,1] or self.pending() or val(states,CO) is None:return None
            # Suppress similar proposals and give the slab time after a confirmed correction.
            for e in self.store.latest().values():
                if e['category']=='heating' and (now-dt(e.get('created_at') or e['time'])).total_seconds()<21600:return None
            old=val(states,CO);entry=str(uuid.uuid4())
            data=dict(kind='recommendation',created_at=iso(now),expires_at=iso(now+timedelta(hours=2)),old_C=old,new_C=old+rule['delta'],delta_C=rule['delta'],reason=rule['reason'],quality=quality,target_C=22.5,temperature_C=rule.get('inputs',{}).get('temperature_C'),trends=rule.get('inputs',{}).get('trends'),data_quality={'temperature':self.policy.get('temperature_quality'),'pv':{'quality':pv.get('quality'),'reasons':pv.get('reasons',[])}},confidence=None,confidence_note='Nie skalibrowano prawdopodobieństwa skutku korekty CO',risk_note='Możliwe wychłodzenie lub przegrzanie; wpływ korekty i zakłóceń niepotwierdzony przyczynowo',source='OpenWeatherMap hourly',forecast_summary=rule,pv=pv,blockers=self.blockers(states,now),preferred_time=pv.get('preferred_time'),uncertainty='Wpływ korekty CO niezweryfikowany; model ARX eksperymentalny')
            self.store.add(entry,'heating','pending',data,now)
            return dict(entry_id=entry,category='heating',status='pending',**data)
    def approve(self,entry_id,user_id,now,forecast_ok=True):
        with self.lock:
            e=self.store.latest().get(entry_id)
            if not e or e['status']!='pending':return {'ok':False,'error':'Rekomendacja nie oczekuje na decyzję'}
            if not user_id:return {'ok':False,'error':'Brak uwierzytelnionego użytkownika HA'}
            permission=getattr(self.api,'user_can_approve',None)
            if not permission or not permission(user_id):return {'ok':False,'error':'Nie potwierdzono uprawnień użytkownika do zatwierdzania CO'}
            if now>=dt(e['expires_at']):self.event(e,'expired',{},now);return {'ok':False,'error':'Rekomendacja wygasła'}
            try:states=self.api.states()
            except Exception:
                self.event(e,'pending',{'last_attempt':iso(now),'blocked_reasons':['Brak komunikacji podczas ponownego odczytu nastawy']},now)
                return {'ok':False,'error':'Brak komunikacji podczas ponownego odczytu nastawy. Nie wysłano komendy.'}
            current=val(states,CO)
            if current!=e['old_C']:self.event(e,'manual_changed',{},now);return {'ok':False,'error':'Aktualna nastawa różni się od zapisanej'}
            b=self.blockers(states,now)
            if not forecast_ok:b.append('Prognoza nieaktualna lub niewiarygodna')
            attrs=states.get(CO,{}).get('attributes',{});step=number(attrs.get('step'));lo=number(attrs.get('min'));hi=number(attrs.get('max'))
            if not step or lo is None or hi is None:b.append('Niepotwierdzony aktualny krok lub zakres techniczny CO')
            elif not lo<=e['new_C']<=hi or abs((e['new_C']-lo)/step-round((e['new_C']-lo)/step))>1e-6:b.append('Nastawa niezgodna z krokiem lub zakresem technicznym')
            delta=e['new_C']-current
            if abs(delta)>min(1,float(self.policy.get('max_delta_C',1))) or delta not in [-1,-.5,.5,1] or delta!=e['delta_C']:b.append('Niedopuszczalna korekta względna')
            safe_min=number(self.policy.get('safe_min_C'));safe_max=number(self.policy.get('safe_max_C'))
            if safe_min is None or safe_max is None or not safe_min<=e['new_C']<=safe_max:b.append('Nastawa poza zatwierdzonym zakresem eksploatacyjnym')
            if b:
                self.event(e,'pending',{'last_attempt':iso(now),'blocked_reasons':b,'decision_attempt_user':user_id},now)
                return {'ok':False,'error':'; '.join(b)}
            self.event(e,'approved',{'approved_at':iso(now),'user_id':user_id},now)
            self.event(e,'dispatching',{'approved_at':iso(now),'user_id':user_id,'actual_command':{'service':'number.set_value','entity_id':CO,'value':e['new_C']}},now)
            try:
                self.api.set_co(e['new_C'])
                after=self.api.confirm_co(e['new_C'])
                if after is None:raise RuntimeError('Brak potwierdzenia przyjęcia nastawy; nie ponowiono komendy')
                self.event(e,'confirmed',{'approved_at':iso(now),'user_id':user_id,'confirmed_at':iso(utc()),'confirmed_state':after,'actual_command':{'service':'number.set_value','entity_id':CO,'value':e['new_C']}},now)
                return {'ok':True}
            except Exception as err:
                self.event(e,'error',{'error':str(err),'approved_at':iso(now),'user_id':user_id,'actual_command':{'service':'number.set_value','entity_id':CO,'value':e['new_C']}},now)
                return {'ok':False,'error':str(err)}
    def reject(self,entry,user,now):
        with self.lock:
            e=self.store.latest().get(entry)
            if not e or e['status']!='pending':return {'ok':False,'error':'Brak oczekującej rekomendacji'}
            self.event(e,'rejected',{'decision_at':iso(now),'user_id':user},now);return {'ok':True}
    def snooze(self,entry,user,now):
        with self.lock:
            e=self.store.latest().get(entry)
            if not e or e['status']!='pending' or dt(e['expires_at'])<=now+timedelta(minutes=1):return {'ok':False,'error':'Brak ważnej rekomendacji do przypomnienia'}
            reminder=min(now+timedelta(minutes=30),dt(e['expires_at'])-timedelta(minutes=1))
            self.event(e,'pending',{'remind_at':iso(reminder),'reminder_requested_by':user},now);return {'ok':True,'remind_at':iso(reminder)}
    def configure(self,prefs,user,now):
        clean={}
        for k,v in prefs.items():
            if k not in DEFAULTS:raise ValueError('Niedozwolone ustawienie: '+k)
            if isinstance(DEFAULTS[k],bool):
                if not isinstance(v,bool):raise ValueError('Oczekiwano przełącznika')
            else:
                datetime.strptime(v,'%H:%M')
            clean[k]=v
        with self.lock:
            self.prefs.update(clean);self.store.add(str(uuid.uuid4()),'system','new',dict(kind='preferences',preferences=self.prefs,user_id=user),now)
    def expire(self,states,now):
        with self.lock:
            for e in self.pending():
                if now>=dt(e['expires_at']):self.event(e,'expired',{},now)
            self.invalidate_setpoint(state(states,CO),now)
    def archive(self,filters):
        technical={'sample','forecast','schedule','request','startup','technical_start','source_quality','worker_restart','continuity_methodology','co_baseline','hourly_history','pump_snapshot','pump_offline','pump_recovered','heartbeat','shutdown'}
        want_technical=filters.get('scope')=='technical'
        history=self.store.archive_candidates(technical,want_technical) if hasattr(self.store,'archive_candidates') else self.store.all();latest={};by_entry={}
        for event in history:
            latest[event['entry_id']]=event;by_entry.setdefault(event['entry_id'],[]).append(event)
        entries=[dict(e) for e in latest.values() if (e.get('kind') in technical)==want_technical];entries.sort(key=lambda e:e['time'],reverse=True)
        for field in ['category','status']:
            if filters.get(field):entries=[e for e in entries if e[field]==filters[field]]
        if filters.get('from'):entries=[e for e in entries if dt(e['time']).astimezone(ZoneInfo('Europe/Warsaw')).date().isoformat()>=filters['from']]
        if filters.get('to'):entries=[e for e in entries if dt(e['time']).astimezone(ZoneInfo('Europe/Warsaw')).date().isoformat()<=filters['to']]
        total=len(entries);offset=max(0,int(filters.get('offset',0)));limit=min(100,max(1,int(filters.get('limit',25))))
        page=entries[offset:offset+limit]
        for e in page:e['events']=by_entry[e['entry_id']]
        return dict(rows=page,total=total,offset=offset,limit=limit)
