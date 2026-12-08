"""v0.2.1 data quality, historical trends, local weather and connection diagnostics."""
import math,statistics,uuid
from datetime import datetime,timedelta,timezone
from zoneinfo import ZoneInfo
from engine import number,dt,iso,age,val,state,SALON,CO
TZ=ZoneInfo('Europe/Warsaw')

def display_temperature(value,digits=0):
    if value is None:return 'brak danych'
    text=f'{value:.{digits}f}'
    return text.lstrip('-') if float(text)==0 else text

def distance_m(a,b):
    lat1,lon1,lat2,lon2=map(math.radians,[a['latitude'],a['longitude'],b['latitude'],b['longitude']])
    h=math.sin((lat2-lat1)/2)**2+math.cos(lat1)*math.cos(lat2)*math.sin((lon2-lon1)/2)**2
    return 6371008.8*2*math.asin(min(1,math.sqrt(h)))

def location_quality(home,forecast):
    if any(number(v.get(k)) is None for v in [home,forecast] for k in ['latitude','longitude']):return dict(verified=False,status='Brak potwierdzonych współrzędnych',distance_m=None)
    distance=distance_m(home,forecast)
    return dict(verified=distance<=1000,status='Zgodna z lokalizacją domu' if distance<=1000 else 'Rozbieżność lokalizacji',distance_m=round(distance,1),home=home,forecast=forecast,time_zone='Europe/Warsaw',place='Świeligów — lokalizacja domu wskazana przez użytkownika')

def hourly_trends(rows,now):
    indexed={}
    for r in rows:
        start=r.get('start');mean=number(r.get('mean'))
        if start is None or mean is None:continue
        t=datetime.fromtimestamp(start/(1000 if start>10**11 else 1),timezone.utc) if isinstance(start,(float,int)) else dt(start)
        end=t+timedelta(hours=1)
        if end>now:continue
        if not 10<=mean<=35:continue
        lo=number(r.get('min'));hi=number(r.get('max'))
        if lo is not None and hi is not None and hi-lo>2:continue
        indexed[end]=mean
    result={str(h):None for h in [3,6,12]};details={}
    if not indexed:return result,dict(source='hourly_statistics',reason='Brak poprawnych statystyk godzinowych')
    latest=max(indexed)
    for h in [3,6,12]:
        needed=[latest-timedelta(hours=k) for k in range(h+3)]
        missing=sum(t not in indexed for t in needed)
        if now-latest>timedelta(hours=2):reason='Statystyki starsze niż 2 h'
        elif missing:reason=f'Brak {missing} z {h+3} wymaganych godzin; bez interpolacji'
        else:
            current=statistics.median(indexed[latest-timedelta(hours=k)] for k in range(3))
            past=statistics.median(indexed[latest-timedelta(hours=h+k)] for k in range(3))
            result[str(h)]=round(current-past,2);reason='Różnica median z 3 średnich godzinowych'
        details[str(h)]=dict(reason=reason,required_hours=h+3,missing_hours=missing,end_utc=iso(latest))
    return result,dict(source='hourly_statistics',reference=SALON,method='median_of_three_hourly_means',sensor_resolution_C=.5,latest_hour_end=iso(latest),age_minutes=round((now-latest).total_seconds()/60),windows=details)

def next_schedule(slot,now):
    hour,minute=map(int,slot.split(':'));local=now.astimezone(TZ);candidate=local.replace(hour=hour,minute=minute,second=0,microsecond=0)
    if candidate<=local:candidate+=timedelta(days=1)
    return candidate.astimezone(timezone.utc)

def due_report(slot,now,catchup_minutes=180):
    local=now.astimezone(TZ);hour,minute=map(int,slot.split(':'));scheduled=local.replace(hour=hour,minute=minute,second=0,microsecond=0).astimezone(timezone.utc)
    delay=(now-scheduled).total_seconds()/60
    return dict(due=0<=delay<=catchup_minutes,scheduled_at=iso(scheduled),period_date=local.date().isoformat(),delay_minutes=round(delay,1))

def forecast_windows(now):
    local=now.astimezone(TZ);morning=local.replace(hour=6,minute=0,second=0,microsecond=0)
    if morning<=local:morning+=timedelta(days=1)
    night=local.replace(hour=20,minute=0,second=0,microsecond=0)
    if local.hour<6:night-=timedelta(days=1)
    night_start=max(now,night.astimezone(timezone.utc))
    night_end=(night+timedelta(days=1)).replace(hour=6).astimezone(timezone.utc)
    return {'12h':(now,now+timedelta(hours=12)),'24h':(now,now+timedelta(hours=24)),'morning':(morning.astimezone(timezone.utc),(morning+timedelta(hours=4)).astimezone(timezone.utc)),'night':(night_start,night_end)}

def summarise(rows,start,end,wind_unit='km/h'):
    rs=sorted([r for r in rows if start<=dt(r['datetime'])<end],key=lambda r:dt(r['datetime']))
    def values(key):return [v for r in rs if (v:=number(r.get(key))) is not None]
    temps=values('temperature');rain=values('precipitation');winds=values('wind_speed');gusts=values('wind_gust_speed');feels=values('apparent_temperature');factor={'km/h':1,'m/s':3.6}.get(wind_unit)
    expected=max(1,math.floor((end-start).total_seconds()/3600));coverage=len(rs)>=expected and all(dt(b['datetime'])-dt(a['datetime'])==timedelta(hours=1) for a,b in zip(rs,rs[1:]))
    info=dict(start_utc=iso(start),end_utc=iso(end),hours=len(rs),temperature_min_C=min(temps) if temps else None,temperature_max_C=max(temps) if temps else None,apparent_min_C=min(feels) if feels else None,apparent_max_C=max(feels) if feels else None,precipitation_sum_mm=round(sum(rain),2) if rain else None,precipitation_complete=coverage and len(rain)==len(rs),precipitation_probability_max=max(values('precipitation_probability'),default=None),wind_max_kmh=round(max(winds)*factor,1) if winds and factor else None,gust_max_kmh=round(max(gusts)*factor,1) if gusts and factor else None,frost_risk=True if temps and min(temps)<0 else False if coverage and len(temps)==len(rs) else None,source='OpenWeatherMap hourly',complete=coverage and len(temps)==len(rs))
    if not temps:advice='Brak danych temperatury dla tego okresu.'
    elif min(temps)<0:advice='Możliwe oszronienie szyb; przygotuj skrobaczkę. Brak potwierdzenia oblodzenia drogi.'
    elif info['wind_max_kmh'] is not None and info['wind_max_kmh']>=50:advice='Silny wiatr — zabezpiecz lekkie przedmioty na zewnątrz.'
    elif (info['precipitation_sum_mm'] or 0)>=.2 or (info['precipitation_probability_max'] or 0)>=60:advice='Możliwy deszcz — przyda się parasol.'
    elif min(temps)<10:advice='Chłodno — wybierz cieplejszą warstwę odzieży.'
    elif max(temps)>=28:advice='Bardzo ciepło — zabierz wodę.'
    elif max(temps)-min(temps)>=5:advice='Duża różnica temperatur — ubierz się warstwowo.'
    else:advice='Warunki umiarkowane według dostępnej prognozy.'
    info['advice']=advice;return info

def summaries(rows,now,wind_unit='km/h'):
    return {name:summarise(rows,a,b,wind_unit) for name,(a,b) in forecast_windows(now).items()}

def regular_report(rows,kind,now,wind_unit='km/h'):
    local=now.astimezone(TZ)
    if kind=='morning':
        a=now;b=local.replace(hour=20,minute=0,second=0,microsecond=0).astimezone(timezone.utc)
        main=summarise(rows,a,b,wind_unit);early=summarise(rows,a,min(b,a+timedelta(hours=3)),wind_unit)
    else:
        a=now;b=(local+timedelta(days=1)).replace(hour=10,minute=0,second=0,microsecond=0).astimezone(timezone.utc)
        main=summarise(rows,a,b,wind_unit);morning=(local+timedelta(days=1)).replace(hour=6,minute=0,second=0,microsecond=0).astimezone(timezone.utc);early=summarise(rows,morning,morning+timedelta(hours=4),wind_unit)
    if main['temperature_min_C'] is None:return None
    def temp(s):
        lo=s['temperature_min_C'];hi=s['temperature_max_C'];return 'brak danych' if lo is None else f'{display_temperature(lo)}–{display_temperature(hi)}°C'
    wind='brak danych wiatru' if main['wind_max_kmh'] is None else f"wiatr do {main['wind_max_kmh']:.0f} km/h"
    rain='brak pełnych danych opadów' if not main['precipitation_complete'] else f"opady około {main['precipitation_sum_mm']:.1f} mm"
    feels='' if early['apparent_min_C'] is None else f" (odczuwalna od {display_temperature(early['apparent_min_C'])}°C)"
    text=(f"Rano {temp(early)}{feels}. W ciągu dnia {temp(main)}, {wind}; {rain}. " if kind=='morning' else f"Noc i poranek: {temp(main)}, {wind}; {rain}. Jutro rano {temp(early)}{feels}. ")+main['advice']
    return dict(text=text,summary=main,morning=early,report_type=kind,source='OpenWeatherMap hourly',actual_generated_at=iso(now))

class PumpMonitor:
    REQUIRED=[CO,'sensor.pompa_rotenso_tryb_pracy','sensor.pompa_rotenso_temperatura_wody_wyjsciowej','sensor.pompa_rotenso_temperatura_wody_wejsciowej','sensor.pompa_rotenso_czestotliwosc_sprezarki','sensor.pompa_rotenso_kod_bledu','binary_sensor.pompa_rotenso_flaga_bledu','binary_sensor.pompa_rotenso_odszranianie','binary_sensor.pompa_rotenso_tryb_urlopowy']
    def __init__(self,store):
        self.store=store;self.last={};self.active=None;self.stable_since=None;self.samples=0;self.last_snapshot=None
        for e in store.all(kinds=['pump_snapshot','pump_offline','pump_recovered']):
            if e.get('kind')=='pump_snapshot':self.last=e['values'];self.last_snapshot=dt(e['time'])
            elif e.get('kind')=='pump_offline':self.active=e;self.last=e.get('last_valid',self.last)
            elif e.get('kind')=='pump_recovered':self.active=None
    def update(self,states,now):
        available=all(state(states,e) not in [None,'unknown','unavailable'] for e in [CO,'sensor.pompa_rotenso_temperatura_wody_wyjsciowej','sensor.pompa_rotenso_temperatura_wody_wejsciowej','sensor.pompa_rotenso_czestotliwosc_sprezarki'])
        safety_known=all(state(states,e) not in [None,'unknown','unavailable'] for e in self.REQUIRED)
        if not available:
            self.stable_since=None;self.samples=0
            if not self.active:
                eid=str(uuid.uuid4());payload=dict(kind='pump_offline',started_at=iso(now),last_valid=self.last,text='Przerwa łączności LocalTuya — nie jest dowodem awarii pompy.')
                self.store.add(eid,'system','new',payload,now);self.active=dict(entry_id=eid,**payload)
        else:
            values={e:dict(state=state(states,e),source_time=states.get(e,{}).get('last_reported') or states.get(e,{}).get('last_updated'),observed_at=iso(now)) for e in self.REQUIRED}
            if self.last_snapshot is None or now-self.last_snapshot>=timedelta(minutes=5):
                self.store.add(str(uuid.uuid4()),'system','new',dict(kind='pump_snapshot',values=values),now);self.last_snapshot=now
            self.last=values
            if self.stable_since is None:self.stable_since=now
            self.samples+=1
            telemetry_fresh=all(age(states.get(e,{}),now)<=1800 for e in [CO,'sensor.pompa_rotenso_temperatura_wody_wyjsciowej','sensor.pompa_rotenso_temperatura_wody_wejsciowej','sensor.pompa_rotenso_czestotliwosc_sprezarki'])
            if self.active and telemetry_fresh and self.samples>=3 and now-self.stable_since>=timedelta(seconds=120):
                self.store.add(self.active['entry_id'],'system','new',dict(kind='pump_recovered',started_at=self.active['started_at'],recovered_at=iso(now),duration_seconds=max(0,(now-dt(self.active['started_at'])).total_seconds()),text='Połączenie LocalTuya odzyskane; odczyty stabilne. Bez zaległych komend.'),now);self.active=None
        events=self.store.all(kinds=['pump_offline','pump_recovered']);day=now.astimezone(TZ).date();starts={e['entry_id']:e for e in events if e.get('kind')=='pump_offline'};ends={e['entry_id']:e for e in events if e.get('kind')=='pump_recovered'}
        total=sum(max(0,((dt(ends[k]['recovered_at']) if k in ends else now)-dt(e['started_at'])).total_seconds()) for k,e in starts.items())
        offline_today=sum(dt(e['started_at']).astimezone(TZ).date()==day for e in starts.values());last_start=max((e['started_at'] for e in starts.values()),default=None)
        fresh=available and all(age(states.get(e,{}),now)<=1800 for e in [CO,'sensor.pompa_rotenso_temperatura_wody_wyjsciowej','sensor.pompa_rotenso_temperatura_wody_wejsciowej','sensor.pompa_rotenso_czestotliwosc_sprezarki'])
        stable=available and fresh and self.samples>=3 and self.stable_since is not None and now-self.stable_since>=timedelta(seconds=120)
        historical={e:{**r,'age_seconds':max(0,(now-dt(r['source_time'] or r['observed_at'])).total_seconds())} for e,r in self.last.items()}
        return dict(status='offline' if not available else 'partial' if not safety_known else 'online' if stable else 'recovering',available=available,stable=stable and safety_known,safety_known=safety_known,stable_samples=self.samples,outages_today=offline_today,last_outage_started=last_start,total_unavailable_seconds=round(total),current_outage_seconds=round((now-dt(self.active['started_at'])).total_seconds()) if self.active else 0,last_valid=historical,last_valid_observed_at=max((r['observed_at'] for r in self.last.values()),default=None),note='Czas dotyczy obserwowanej niedostępności HA/LocalTuya, nie awarii fizycznej pompy.')
