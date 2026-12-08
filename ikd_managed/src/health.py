"""Health describes process liveness separately from source freshness and HA outages."""
import json,os,time
from pathlib import Path
from engine import iso,utc,dt,age,number

def error_info(source,error,now=None):
    # Do not expose exception text: URLs or authorization details can be embedded in it.
    code=getattr(error,'code',None)
    return dict(source=source,type=type(error).__name__,http_status=code if isinstance(code,int) else None,time=iso(now or utc()))

def atomic_json(path,data):
    path=Path(path);tmp=path.with_suffix(path.suffix+'.tmp');tmp.write_text(json.dumps(data,ensure_ascii=False,allow_nan=False));tmp.replace(path)

def append_diagnostic(path,event,now,keep_days=14,max_rows=2048):
    """Bound only the new technical journal; never prune user/archive SQLite rows."""
    path=Path(path)
    try:rows=json.loads(path.read_text()) if path.exists() else []
    except (OSError,ValueError):rows=[]
    if not isinstance(rows,list):rows=[]
    kept=[]
    for row in rows:
        try:
            if isinstance(row,dict) and 0<=(now-dt(row['at'])).total_seconds()<=keep_days*86400:kept.append(row)
        except (KeyError,ValueError,TypeError):continue
    kept.append({'at':iso(now),**event})
    atomic_json(path,kept[-max_rows:])

def normalise_states(rows):
    if not isinstance(rows,list):raise ValueError('HA states response must be an array')
    result={};bad=0
    for row in rows:
        if not isinstance(row,dict) or not isinstance(row.get('entity_id'),str) or not isinstance(row.get('state'),str):bad+=1;continue
        if not isinstance(row.get('attributes',{}),dict):bad+=1;row={**row,'attributes':{}}
        result[row['entity_id']]=row
    return result,bad

def source_status(states,ids,now,numeric=True):
    values=[states.get(e,{}) for e in ids]
    available=all(number(r.get('state')) is not None if numeric else r.get('state') not in [None,'unknown','unavailable'] for r in values)
    ages=[age(r,now) for r in values];finite=[a for a in ages if a!=float('inf')]
    return dict(status='unavailable' if not available else 'stale' if any(a>1800 for a in ages) else 'ok',available=available,last_reported=max((r.get('last_reported') or r.get('last_updated') or '' for r in values),default='') or None,oldest_age_seconds=round(max(finite)) if len(finite)==len(ages) and ages else None)

def heartbeat_health(data,now_seconds,pid=None,max_age=240):
    try:
        return bool(data and (pid is None or data['pid']==pid) and 0<=now_seconds-dt(data['at']).timestamp()<=max_age)
    except (KeyError,ValueError,TypeError):return False
