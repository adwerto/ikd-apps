"""Offline model inputs use completed hours only. No live actuator or trained model."""
import math,statistics
from datetime import timedelta

def causal_features(rows,issue,weather=True):
 values=[]
 for lag in [0,1,3,6,12,24]:
  value=rows.get(issue-timedelta(hours=lag),{}).get('room')
  if value is None:return None
  values.append(value)
 if weather:
  outside=[rows.get(issue-timedelta(hours=k),{}).get('outside') for k in range(6)]
  if any(x is None for x in outside):return None
  values.extend([outside[0],statistics.mean(outside)])
 values.extend([math.sin(2*math.pi*issue.hour/24),math.cos(2*math.pi*issue.hour/24)])
 return values

def chronological_examples(rows,horizon,cutoff):
 train=[];test=[]
 for issue in sorted(rows):
  target=issue+timedelta(hours=horizon);y=rows.get(target,{}).get('room');features=causal_features(rows,issue)
  if y is None or features is None:continue
  item=(issue,target,features,y)
  if target<=cutoff:train.append(item)
  elif issue>cutoff:test.append(item)
 return train,test

def errors(actual,predicted):
 pairs=list(zip(actual,predicted))
 return {'n':len(pairs),'mae_C':statistics.mean(abs(a-p) for a,p in pairs) if pairs else None,'rmse_C':math.sqrt(statistics.mean((a-p)**2 for a,p in pairs)) if pairs else None}
