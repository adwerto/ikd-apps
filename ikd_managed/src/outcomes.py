"""Outcomes of recorded advice, using five-minute observations of salon comfort."""
import json
import sqlite3
from datetime import timedelta
from domain import dt, iso

POINTS = "advice_room_points"

def install(db):
    # The trigger and historical backfill share the same quality criteria.
    expression = """CASE WHEN json_extract(payload,'$.signals.room.confirmed')=1
        AND json_extract(payload,'$.signals.room.available')=1
        AND json_extract(payload,'$.signals.room.quality') IN ('fresh','stable_confirmed')
        AND json_type(payload,'$.signals.room.value') IN ('real','integer')
        AND coalesce(json_extract(payload,'$.time_quality.status'),'')!='clock_adjustment'
        THEN json_extract(payload,'$.signals.room.value') END"""
    with db:
        db.execute(f"CREATE TABLE IF NOT EXISTS {POINTS}(at REAL PRIMARY KEY,temp REAL)")
        db.execute("CREATE TABLE IF NOT EXISTS advice_feedback(entry TEXT PRIMARY KEY, answer TEXT, updated TEXT)")
        db.execute("CREATE TABLE IF NOT EXISTS advice_feedback_requests(id TEXT PRIMARY KEY)")
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='trigger' AND name='record_advice_room'").fetchone():
            db.execute(f"INSERT OR IGNORE INTO {POINTS} SELECT at,{expression} FROM frames")
            db.execute(f"""CREATE TRIGGER record_advice_room AFTER INSERT ON frames BEGIN
                INSERT OR IGNORE INTO {POINTS} VALUES(NEW.at,{expression.replace('payload','NEW.payload')}); END""")

def plan(a):
    obs=a.get('observations',{})
    decision=a.get('decision') or {}
    room=obs.get('room',{})
    change=decision.get('change_context') or {}
    at=dt(a['generated_at'])
    recent=False
    if all(isinstance(change.get(k),(float,int)) for k in ('from_C','to_C')) and change['from_C']!=change['to_C'] and change.get('at'):
        due=dt(change['at'])+timedelta(hours=6)
        recent=dt(change['at'])<=at<due
    if not recent: due=at+timedelta(hours=3)
    trend=obs.get('trends',{})
    weather=obs.get('weather',{})
    state=a.get('comfort',{}).get('state')
    if decision.get('status')=='current':
        label=decision['label']
        manual=decision['code'] in ('review_increase','review_decrease')
    elif a.get('comfort',{}).get('upper_limit_risk'):label,manual='Oceń ograniczenie ogrzewania przy górnej granicy komfortu',False
    elif state=='above_target':label,manual='Sprawdź, czy salon nadal się nagrzewa',False
    elif recent:label,manual='Poczekaj na efekt zmiany CO',False
    elif state=='below_target' and trend.get('direction')=='rising':label,manual='Pozostaw nastawę i obserwuj wzrost temperatury',False
    elif state=='below_target' and obs.get('active_circuit',{}).get('value')=='cwu':label,manual='Sprawdź ogrzewanie po zakończeniu CWU',False
    elif state=='below_target':
        label='Sprawdź ogrzewanie domu'
        manual=trend.get('quality')=='available' and weather.get('quality')=='available' and bool(weather.get('cold_next24h') or weather.get('cooling_next18h'))
        if manual:label+=' i rozważ korektę po sprawdzeniu CO'
    else:label,manual='Utrzymaj nastawę CO',False
    return dict(label=label,review_at=iso(due),manual=manual,start_C=room.get('value_C') if room.get('usable') else None)

def outcome(db,assessment,now,entry):
    saved=assessment.get('outcome_plan')
    p=saved or plan(assessment)
    result=dict(p, historical=saved is None)
    due=dt(p['review_at']).timestamp()
    stamp=now.timestamp()
    result['review_state']='pending' if stamp<due else 'missing'
    low,high=assessment['observations'].get('comfort_band_C',[22.2,22.8])
    result['comfort_band_C']=[low,high]
    issued=dt(assessment['generated_at']).timestamp()
    if stamp>=due:
        row=db.execute(f"SELECT at,temp FROM {POINTS} WHERE at BETWEEN ? AND ? AND temp IS NOT NULL ORDER BY at LIMIT 1",(due,min(stamp,due+300))).fetchone()
        if row:result.update(review_state='measured',review_C=row[1],review_measured_at=iso(now.fromtimestamp(row[0],now.tzinfo)))
        elif stamp<due+300:result['review_state']='pending'
    risk=assessment['evening_risk']
    start,end=(dt(risk[k]).timestamp() for k in ('target_start','target_end'))
    first=db.execute(f'SELECT min(at) FROM {POINTS} WHERE at BETWEEN ? AND ? AND temp BETWEEN ? AND ?', (issued,min(stamp,end),low,high)).fetchone()[0]
    result['first_in_band']=iso(now.fromtimestamp(first,now.tzinfo)) if first is not None else None
    covered=inside=0
    until=min(stamp,end)
    rows=db.execute(f"SELECT at,temp FROM {POINTS} WHERE at BETWEEN ? AND ? ORDER BY at",(start-300,min(stamp,end+300)))
    previous=None
    for at,temp in rows:
        if previous:
            t,value=previous
            if value is not None and temp is not None and 0<at-t<=360:
                # Hold the earlier observed value for at most one five-minute interval.
                length=max(0,min(until,at,t+300)-max(start,t))
                covered+=length
                if low<=value<=high:inside+=length
        previous=(at,temp)
    result.update(window_start=risk['target_start'],window_end=risk['target_end'],
                  comfort_min=round(inside/60),covered_min=round(covered/60),
                  missing_min=round(max(0,until-start-covered)/60),window_finished=stamp>=end)
    row=db.execute('SELECT answer FROM advice_feedback WHERE entry=?',(entry,)).fetchone()
    result['answer']=row[0] if row else None
    return result

def for_entry(store,path,entry,now,answer=None,request_id=None):
    if not isinstance(entry,str) or len(entry)>80:raise ValueError('Nieprawidłowy wpis')
    row=store.db.execute('SELECT payload FROM events WHERE entry_id=? ORDER BY seq LIMIT 1',(entry,)).fetchone()
    event=json.loads(row[0]) if row else {}
    if event.get('kind')!='comfort_assessment':raise ValueError('Brak zapisanej porady')
    a=event['assessment']
    # Older archives may lack a generated_at inside the assessment.
    a.setdefault('generated_at',event['created_at'])
    db=sqlite3.connect(path)
    try:
        r=outcome(db,a,now,entry)
        if answer is not None:
            if not r['manual'] or answer not in ('yes','no','unknown'):raise ValueError('Nieprawidłowa odpowiedź')
            with db:
                if request_id and not db.execute('INSERT OR IGNORE INTO advice_feedback_requests VALUES(?)',(request_id,)).rowcount:return dict(ok=True,outcome=r)
                db.execute('INSERT OR REPLACE INTO advice_feedback VALUES(?,?,?)',(entry,answer,iso(now)))
            r['answer']=answer
        return dict(ok=True,outcome=r)
    finally:db.close()
