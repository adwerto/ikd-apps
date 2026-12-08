"""Short-lived manual review guidance. Never creates a CO command or target."""
from datetime import timedelta
from engine import dt,iso,number,CO,SALON

PUMP={'supply':'sensor.pompa_rotenso_temperatura_wody_wyjsciowej','return':'sensor.pompa_rotenso_temperatura_wody_wejsciowej','compressor':'sensor.pompa_rotenso_czestotliwosc_sprezarki'}

def build_decision(a,now,time_quality=None):
 o=a['observations'];room=o['room'];reasons=[];deadlines=[now+timedelta(minutes=5)];bindings={}
 if (time_quality or {}).get('status')=='clock_adjustment':reasons.append('Korekta zegara unieważnia poprzednią ocenę.')
 def deadline(at,seconds,label):
  try:
   t=dt(at);age=(now-t).total_seconds()
   if not 0<=age<seconds:raise ValueError()
   deadlines.append(t+timedelta(seconds=seconds))
  except (ValueError,TypeError,AttributeError):reasons.append(label)
 if not room.get('usable'):reasons.append('Brak potwierdzonej bieżącej temperatury salonu.')
 deadline(room.get('confirmed_report_at'),10800,'Potwierdzenie temperatury salonu jest za stare lub ma błędną datę.')
 bindings[SALON]=room.get('value_C')
 co=o['setpoint'];bindings[CO]=co.get('value')
 if co.get('quality')!='available':reasons.append('Brak aktualnego odczytu nastawy CO.')
 deadline(co.get('source_time'),1800,'Odczyt nastawy CO utracił świeżość.')
 for key,eid in PUMP.items():
  signal=o['pump'][key];bindings[eid]=signal.get('value')
  if signal.get('quality')!='available':reasons.append('Brak bieżącej telemetrii pompy: '+key+'.')
  deadline(signal.get('source_time'),600,'Telemetria pompy utraciła świeżość: '+key+'.')
 state=a['comfort']['state'];direction=a['comfort']['trend_direction'];change=a['conditional_suggestion'].get('change_context') or {};recent=False
 try:
  age=(now-dt(change['at'])).total_seconds()
  if age<0:reasons.append('Data ostatniej zmiany CO wymaga wyjaśnienia.')
  recent=0<=age<6*3600
 except (KeyError,ValueError,TypeError,AttributeError):pass
 code='insufficient_data';label='Brak podstaw do oceny zmiany CO';checks=[]
 if not reasons:
  if o['active_circuit']['value']=='cwu':code='wait_cwu';label='Poczekaj na zakończenie CWU'
  elif a['comfort'].get('upper_limit_risk'):code='review_decrease';label='Oceń ograniczenie ogrzewania przy górnej granicy komfortu'
  elif recent:code='observe_change';label='Poczekaj na efekt ostatniej zmiany CO'
  elif state=='comfort_ok' or (state=='below_target' and direction=='rising'):code='hold';label='Utrzymaj obecną nastawę CO'
  elif state in ['below_target','above_target','at_risk']:
   if o['trends']['quality']!='available':reasons.append('Brak aktualnego trendu temperatury salonu.')
   else:
    age=number(o['trends'].get('source',{}).get('age_minutes'))
    if age is None or not 0<=age<120:reasons.append('Trend temperatury utracił świeżość.')
    else:deadlines.append(now+timedelta(minutes=120-age))
   if o['weather']['quality']!='available':reasons.append('Brak wiarygodnej prognozy do oceny zmiany CO.')
   deadline(o['weather'].get('fetched_at'),7200,'Prognoza utraciła świeżość.')
   if not reasons:
    if state=='above_target':code='review_decrease';label='Rozważ obniżenie CO'
    elif state=='below_target' and direction=='falling':code='review_increase';label='Rozważ podniesienie CO'
    else:code='review_evening';label='Oceń ogrzewanie przed wieczorem'
    checks=['Przed ręczną zmianą potwierdź obieg CO i oceń wcześniejsze nagrzanie posadzki.','Uwzględnij TCL i inne źródła ciepła. Wielkość korekty nie została wyznaczona.']
 if reasons:code='insufficient_data';label='Brak podstaw do oceny zmiany CO'
 return dict(schema=1,code=code,label=label,reason=a['comfort']['heating_assessment'],blockers=list(dict.fromkeys(reasons)),checks=checks,generated_at=iso(now),valid_until=iso(min(deadlines)) if not reasons else None,ttl_seconds=max(0,int((min(deadlines)-now).total_seconds())) if not reasons else 0,status='current' if not reasons else 'insufficient_data',source_bindings=bindings,delta_C=None,target_C=None,manual_review_only=True,executable=False,approvable=False,max_review_step_C=1,step_note='1°C to limit pojedynczego rozważanego kroku, nie wyliczona ani zatwierdzona korekta.',change_context=change)
