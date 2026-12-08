"""Information-only comfort assessment; it never creates an executable decision."""
import hashlib,json,uuid
from datetime import timedelta
from engine import SALON,CO,number,dt,iso
from domain import TZ
from comfort import LOW_C,HIGH_C,band_deviation
MODE='sensor.pompa_rotenso_tryb_pracy'

def c(value):
    text=f'{value:.1f}'
    return ('0.0' if float(text)==0 else text).replace('.',',')

def observation(record,now,numeric=True,max_age=1800):
    value=number(record.get('state')) if numeric else record.get('state')
    at=record.get('last_reported') or record.get('last_updated');age=None
    try:age=(now-dt(at)).total_seconds()
    except (ValueError,TypeError,AttributeError):pass
    if not record:quality='missing'
    elif record.get('attributes',{}).get('restored') or value in [None,'unknown','unavailable']:quality='unavailable'
    elif age is None or age<0:quality='uncertain'
    elif age>max_age:quality='stale'
    else:quality='available'
    return dict(value=value,source_time=at,observed_at=iso(now),quality=quality,age_seconds=round(age,1) if age is not None else None,last_value_change_at=record.get('last_changed'),time_semantics=record.get('_ikd_report_semantics','HA last_reported/last_updated; not independent physical-report proof'),unit=record.get('attributes',{}).get('unit_of_measurement'))

def verified_mode(evidence,now):
    if not isinstance(evidence,dict) or evidence.get('verified') is not True or evidence.get('semantic')!='active_circuit':return 'unknown'
    try:
        if not 0<=(now-dt(evidence['reported_at'])).total_seconds()<=1800:return 'unknown'
    except (KeyError,ValueError,TypeError,AttributeError):return 'unknown'
    return evidence.get('mode') if evidence.get('mode') in ['co','cwu','standby'] and evidence.get('source') else 'unknown'

def assess(states,temperature_quality,trends,trend_details,forecast,forecast_errors,forecast_fetched,now,pv,prefs,execution_blockers,change_context=None,active_mode_evidence=None,last_good=None):
    quality=temperature_quality or {};temp=number(quality.get('value_C'));usable=quality.get('status') in ['fresh','stable_confirmed'] and quality.get('usable_for_recommendation') is True and temp is not None
    target=LOW_C;low=LOW_C;high=HIGH_C;trend=number(trends.get('3'));trend_age=number(trend_details.get('age_minutes'));trend_ok=trend is not None and trend_details.get('source')=='hourly_statistics' and trend_age is not None and 0<=trend_age<=120
    direction='falling' if trend_ok and trend<=-.25 else 'rising' if trend_ok and trend>=.25 else 'stable' if trend_ok else 'unknown'
    room=dict(value_C=temp,confirmed_report_at=quality.get('last_confirmed_report_at'),quality=quality.get('status','uncertain'),usable=usable,ha_last_changed=quality.get('ha_last_changed'),ha_last_reported=quality.get('ha_last_reported'),last_good=last_good or {})
    co=observation(states.get(CO,{}),now);mode=observation(states.get(MODE,{}),now,False);active_mode=verified_mode(active_mode_evidence,now)
    observations=dict(room=room,target_C=target,target_semantics='comfort_lower_bound',comfort_band_C=[low,high],trends={'values_C':trends,'primary_hours':3,'direction':direction,'quality':'available' if trend_ok else 'insufficient','method':'Difference of medians of three completed hourly means; 3/6/12h windows overlap and must not be added','source':trend_details},setpoint=co,configured_pump_mode=mode,active_circuit={'value':active_mode,'evidence':active_mode_evidence if active_mode!='unknown' else None},outside=observation(states.get('sensor.openweathermap_temperatura',{}),now),pump={k:observation(states.get(eid,{}),now) for k,eid in [('supply','sensor.pompa_rotenso_temperatura_wody_wyjsciowej'),('return','sensor.pompa_rotenso_temperatura_wody_wejsciowej'),('compressor','sensor.pompa_rotenso_czestotliwosc_sprezarki')]},energy=pv)
    weather_block=list(forecast_errors or [])
    if not forecast:weather_block.append('Brak godzinowej prognozy')
    temperatures=[]
    for row in forecast:
        try:
            at=dt(row['datetime']);value=number(row.get('temperature'))
            if now<=at<now+timedelta(hours=24) and value is not None:temperatures.append((at,value))
        except (KeyError,ValueError,TypeError,AttributeError):continue
    temperatures.sort()
    if not temperatures:weather_block.append('Brak poprawnych przyszłych temperatur')
    weather_block=list(dict.fromkeys(weather_block));weather_ok=not weather_block
    cold=weather_ok and min(v for _,v in temperatures)<=5
    cooling=weather_ok and any(b-a>=3 and tb>ta for ta,b in temperatures for tb,a in temperatures if 0<(tb-ta).total_seconds()<=18*3600)
    frost=weather_ok and min(v for _,v in temperatures)<0
    local=now.astimezone(TZ);start=local.replace(hour=int(prefs.get('evening_start','18:00').split(':')[0]),minute=int(prefs.get('evening_start','18:00').split(':')[1]),second=0,microsecond=0)
    end=local.replace(hour=int(prefs.get('evening_end','22:00').split(':')[0]),minute=int(prefs.get('evening_end','22:00').split(':')[1]),second=0,microsecond=0)
    if end<=start:end+=timedelta(days=1)
    if local>=end:start+=timedelta(days=1);end+=timedelta(days=1)
    weather=dict(quality='available' if weather_ok else 'insufficient',fetched_at=forecast_fetched,cold_next24h=cold,cooling_next18h=cooling,frost_risk=frost,minimum_next24h_C=min((v for _,v in temperatures),default=None),source='OpenWeatherMap hourly',blocking_reasons=weather_block)
    observations['weather']=weather
    analysis_block=[] if usable else [quality.get('reason') or 'Brak potwierdzonej bieżącej temperatury salonu']
    correction_block=[]
    if not usable:correction_block.extend(analysis_block)
    if not trend_ok:correction_block.append('Niepełna lub stara historia trendu')
    if not weather_ok:correction_block.append('Brak wiarygodnej prognozy do rozważenia korekty')
    if co['quality']!='available':correction_block.append('Brak świeżego potwierdzenia nastawy CO')
    if active_mode=='unknown':correction_block.append('Aktywny obieg CO/CWU nie został potwierdzony')
    elif active_mode=='cwu':correction_block.append('Potwierdzony cykl CWU; nie oceniać go jako ogrzewania salonu')
    recent=False;change=change_context or {}
    try:recent=0<=(now-dt(change['at'])).total_seconds()<6*3600
    except (KeyError,ValueError,TypeError,AttributeError):pass
    if recent:correction_block.append('Od obserwowanej lub możliwej zmiany nastawy minęło mniej niż 6 h; uwzględnij bezwładność posadzki')
    correction_block.append('Brak skalibrowanej zależności korekty temperatury wody od temperatury salonu; bez liczby stopni')
    if not usable:
        state='insufficient_data';urgency='unknown';text='Brak wiarygodnego bieżącego pomiaru — nie oceniam aktualnego komfortu.';heating='Sprawdź źródło temperatury. Ostatni pomiar pokazano jako historyczny.';risk='unknown'
    else:
        deviation=round(temp-target,2)
        if temp<low:
            state='below_target';urgency='high' if temp<=target-1 and direction=='falling' else 'attention';risk='high' if direction=='falling' else 'moderate' if direction!='rising' else 'recovering'
            text=f'Salon {c(temp)}°C — o {c(target-temp)}°C poniżej dolnej granicy komfortu. '
            if direction=='falling':text+='W ostatnich godzinach temperatura spadała.';heating='Zalecana kontrola ogrzewania: sprawdź obieg i czy obecne warunki pozwolą osiągnąć komfort wieczorem.'
            elif direction=='rising':text+='Temperatura obecnie rośnie.';heating='Obserwuj powrót do komfortu; nie zwiększaj ponownie ogrzewania bez oceny nagrzanej posadzki i czasu od ostatniej zmiany.'
            else:text+='Trend jest stabilny.' if direction=='stable' else 'Brak wiarygodnego trendu.';heating='Warto sprawdzić ogrzewanie i dalszy przebieg temperatury; sam błąd temperatury nie wyznacza korekty CO.'
        elif temp>high:
            state='above_target';urgency='attention';risk='overheating';text=f'Salon {c(temp)}°C — powyżej pasma komfortu.';heating='Nie zwiększaj CO. Oceń ryzyko przegrzania, wcześniejsze nagrzanie posadzki i inne źródła ciepła.'
        else:
            state='at_risk' if direction=='falling' and (cold or cooling) else 'comfort_ok';urgency='attention' if state=='at_risk' else 'normal';risk='moderate' if state=='at_risk' else 'low'
            text=f'Salon {c(temp)}°C — w paśmie komfortu.'
            if direction=='falling':text+=' Temperatura spada w ostatnich godzinach.'
            elif direction=='rising':text+=' Temperatura rośnie.'
            heating='Sprawdź przebieg przed wieczorem: trend i chłodna prognoza mogą pogorszyć komfort.' if state=='at_risk' else 'Obserwuj dalszy przebieg; brak podstaw do zwiększania ogrzewania.'
    upper_risk=usable and temp>=high and direction=='rising'
    if upper_risk:
        risk='overheating';urgency='attention'
        heating='Salon osiągnął górną granicę i nadal się nagrzewa. Sprawdź możliwość ograniczenia ogrzewania.'
    factors=[]
    if usable and temp<low:factors.append('Temperatura poniżej pasma 22,0–22,5°C')
    if direction=='falling':factors.append('Spadkowy trend 3 h; dłuższe okna są nakładającym się potwierdzeniem, nie sumą spadków')
    if cold:factors.append('Chłodne warunki w prognozie zwiększają potrzebę uwagi')
    if cooling:factors.append('Prognozowane ochłodzenie o co najmniej 3°C w ciągu 18 h')
    energy_text='Brak potwierdzonej nadwyżki PV; nie odkładaj potrzebnego ogrzewania wyłącznie w oczekiwaniu na PV.'
    if pv.get('balance_verified') and (number(pv.get('surplus_W')) or 0)>50:energy_text='Potwierdzona nadwyżka PV może sprzyjać wcześniejszemu działaniu; nie wyznacza wielkości korekty CO.'
    if recent:factors.append('Możliwa niedawna zmiana CO — podłogówka reaguje z opóźnieniem')
    tcl=observation(states.get('climate.klima_tcl_dfcgfhfaaae_climate',{}),now,False)
    tcl_action=states.get('climate.klima_tcl_dfcgfhfaaae_climate',{}).get('attributes',{}).get('hvac_action')
    tcl_note='Wpływ TCL niepotwierdzony; nie przypisuj zmian temperatury wyłącznie pompie.'
    if tcl['quality']=='available' and tcl_action in ['heating','cooling']:tcl_note='TCL raportuje aktywne '+('grzanie' if tcl_action=='heating' else 'chłodzenie')+'; to możliwy czynnik zakłócający ocenę pompy.'
    suggestion='none';suggestion_text='Brak podstaw do propozycji zmiany nastawy.'
    if usable and trend_ok:
        if temp<low and direction=='rising':suggestion='observe_recovery';suggestion_text='Pozwól ocenić efekt wcześniejszego grzania; bez kolejnego zwiększania nastawy na podstawie samego niedogrzania.'
        elif temp<low and direction=='falling':
            suggestion='check_heating';suggestion_text=heating
            if weather_ok and co['quality']=='available' and not recent and active_mode!='cwu':suggestion='conditional_increase_review';suggestion_text='Można rozważyć niewielkie podniesienie nastawy CO, ale dopiero po potwierdzeniu aktywnego obiegu i ocenie wcześniejszych zmian. Nie wyznaczono liczby stopni.'
        elif temp>high or upper_risk:suggestion='review_overheating';suggestion_text='Nie zwiększaj nastawy. Ewentualne ograniczenie ogrzewania wymaga sprawdzenia obiegu, wcześniejszych zmian i źródeł ciepła.'
        elif state=='at_risk':suggestion='review_before_evening';suggestion_text=heating
    execution=list(dict.fromkeys(['Wykonawca CO wyłączony w v0.2.5','Bezwzględny zakres CO niezatwierdzony',*execution_blockers]))
    return dict(schema=1,generated_at=iso(now),kind='information_only',observations=observations,comfort={'state':state,'urgency':urgency,'text':text,'deviation_C':band_deviation(temp) if usable else None,'heating_assessment':heating,'trend_direction':direction,'upper_limit_risk':upper_risk},evening_risk={'level':risk,'method':'explicit_heuristic_rules_not_statistical_probability','target_start':iso(start),'target_end':iso(end),'factors':factors,'temperature_prediction_C':None,'probability_percent':None},conditional_suggestion={'kind':suggestion,'text':suggestion_text,'delta_C':None,'executable':False,'approvable':False,'max_single_step_C':1,'change_context':change,'limitations':list(dict.fromkeys(correction_block))},energy_text=energy_text,tcl_note=tcl_note,blocking={'temperature_analysis':analysis_block,'forecast':weather_block,'correction':list(dict.fromkeys(correction_block)),'execution':execution},execution={'enabled':False,'approvable':False,'requires_separate_future_approval':True})

class AdviceJournal:
    """Sparse user messages: scheduled snapshots and meaningful transitions, not samples."""
    def __init__(self,store):self.store=store
    def record(self,assessment,now,slot=None):
        if assessment['blocking']['temperature_analysis']:return None
        body={k:assessment[k] for k in ['comfort','evening_risk','conditional_suggestion','blocking']}
        fingerprint=hashlib.sha256(json.dumps([body['comfort']['state'],body['comfort']['trend_direction'],body['evening_risk']['level'],body['conditional_suggestion']['kind'],assessment.get('outcome_plan',{}).get('label'),assessment['observations']['comfort_band_C']],separators=(',',':')).encode()).hexdigest()
        previous=[e for e in self.store.latest(kinds=['comfort_assessment']).values() if e.get('kind')=='comfort_assessment']
        key='advice:'+now.astimezone(TZ).date().isoformat()+':'+slot if slot else None
        if key and any(e.get('schedule_key')==key and e.get('assessment',{}).get('observations',{}).get('comfort_band_C')==assessment['observations']['comfort_band_C'] for e in previous):return None
        if not slot and previous:
            last=max(previous,key=lambda e:e['time'])
            same_band=last.get('assessment',{}).get('observations',{}).get('comfort_band_C')==assessment['observations']['comfort_band_C']
            if same_band and (last.get('assessment_signature')==fingerprint or (now-dt(last['time'])).total_seconds()<5400):return None
        eid=str(uuid.uuid4());text=assessment['comfort']['text']+' '+assessment['comfort']['heating_assessment']
        if assessment.get('outcome_plan'):text=assessment['outcome_plan']['label']
        payload=dict(kind='comfort_assessment',text=text,created_at=iso(now),schedule_key=key,assessment_signature=fingerprint,assessment=assessment,executable=False,approvable=False,decision_type='information_only')
        self.store.add(eid,'heating','new',payload,now)
        return dict(entry_id=eid,category='heating',status='new',**payload)
