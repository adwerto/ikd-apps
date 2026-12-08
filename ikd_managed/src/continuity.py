"""Classify observed intervals. Absence of an observer is never pump downtime."""
from datetime import timedelta
from engine import dt,iso,number,CO
from domain import TZ
from adviser import observation
CORE=[CO,'sensor.pompa_rotenso_temperatura_wody_wyjsciowej','sensor.pompa_rotenso_temperatura_wody_wejsciowej','sensor.pompa_rotenso_czestotliwosc_sprezarki']
CATEGORIES=['telemetry_unavailable','api_unavailable','missing_or_stale_data','observed_available','unobserved','transition_unknown']

def telemetry_state(states,now):
    qualities=[observation(states.get(e,{}),now)['quality'] for e in CORE]
    if all(q=='available' for q in qualities):return 'available'
    if all(q=='unavailable' for q in qualities):return 'unavailable'
    return 'missing_or_stale'

class Continuity:
    def __init__(self,saved=None,session=None):
        self.saved=saved if isinstance(saved,dict) else {};self.session=session
        self.saved.setdefault('totals_seconds',{k:0 for k in CATEGORIES});self.saved.setdefault('daily',{})
    def observe(self,now,api_ok,pump_state=None,co=None):
        s=self.saved;s.setdefault('started_at',iso(now));previous=s.get('last')
        if previous:
            try:elapsed=(now-dt(previous['at'])).total_seconds()
            except (ValueError,TypeError,KeyError):elapsed=None
            if elapsed is not None and elapsed>0:
                if elapsed>150 or previous.get('session')!=self.session:kind='unobserved'
                elif not previous['api_ok'] and not api_ok:kind='api_unavailable'
                elif previous['api_ok'] and api_ok and previous.get('pump_state')==pump_state:
                    kind={'available':'observed_available','unavailable':'telemetry_unavailable','missing_or_stale':'missing_or_stale_data'}.get(pump_state,'missing_or_stale_data')
                else:kind='transition_unknown'
                s['totals_seconds'][kind]=s['totals_seconds'].get(kind,0)+elapsed
                # Daily figures are only a rolling 14-day display; the cumulative total is retained.
                start=max(dt(previous['at']),now-timedelta(days=14));end=now
                while start<end:
                    local=start.astimezone(TZ);boundary=(local.replace(hour=0,minute=0,second=0,microsecond=0)+timedelta(days=1)).astimezone(start.tzinfo)
                    stop=min(end,boundary);day=local.date().isoformat();bucket=s['daily'].setdefault(day,{k:0 for k in CATEGORIES});bucket[kind]+=max(0,(stop-start).total_seconds());start=stop
            elif elapsed is not None and elapsed<0:s['clock_warning']='Clock moved backwards; interval not classified'
        old=number(s.get('last_co'))
        value=number(co.get('state')) if co else None
        if value is not None:
            if old is not None and old!=value:
                s['last_co_change']={'at':iso(now),'from_C':old,'to_C':value,'origin':'observed_numeric_change_not_proof_of_manual_command'}
            elif old is None and co.get('last_changed'):
                s['last_co_change']={'at':co['last_changed'],'to_C':value,'origin':'ha_state_change_may_include_synchronization'}
            s['last_co']=value
        cutoff=(now.astimezone(TZ).date()-timedelta(days=13)).isoformat();s['daily']={day:values for day,values in s['daily'].items() if day>=cutoff}
        s['last']={'at':iso(now),'api_ok':bool(api_ok),'pump_state':pump_state,'session':self.session}
        return self.summary(now)
    def summary(self,now):
        return dict(schema=1,started_at=self.saved.get('started_at'),last_observation_at=self.saved.get('last',{}).get('at'),totals_seconds={k:round(v) for k,v in self.saved['totals_seconds'].items()},today_seconds={k:round(v) for k,v in self.saved['daily'].get(now.astimezone(TZ).date().isoformat(),{}).items()},backend_outage_seconds=None,backend_outage_note='No complete process-down measurement; gaps/restarts are unobserved intervals, not pump outages',method='Only same-session consecutive observations <=150s are attributed to API or telemetry; long gaps/restarts are unobserved',last_co_change=self.saved.get('last_co_change'),legacy_counter=self.saved.get('legacy_counter'))
