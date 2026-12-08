"""Read live HA report timestamps, never manufacture physical device evidence."""
from datetime import datetime

LIVE_ROTENSO_TEMPLATE="""{% set ns=namespace(rows=[]) %}{% for s in states if s.entity_id.split('.')[1].startswith('pompa_rotenso_') %}{% set ns.rows=ns.rows+[dict(entity_id=s.entity_id,state=s.state,attributes=dict(s.attributes),last_changed=s.last_changed.isoformat(),last_updated=s.last_updated.isoformat(),last_reported=s.last_reported.isoformat(),context=dict(id=s.context.id,parent_id=s.context.parent_id,user_id=s.context.user_id))] %}{% endfor %}{{ ns.rows | to_json }}"""

def is_rotenso(eid):
 return isinstance(eid,str) and '.' in eid and eid.split('.',1)[1].startswith('pompa_rotenso_')

def merge_live_rotenso(states,rows):
 """A failed/malformed live read fails the cycle, without refreshing old advice.

 Replace complete records to keep values, context and timestamps consistent.
 No polling timestamp, sibling DP or last_changed is used as a report proof.
 The timestamp proves an HA integration report, not a physical individual DP.
 """
 if not isinstance(rows,list):raise ValueError('Live HA report response must be an array')
 live={}
 for row in rows:
  if not isinstance(row,dict):raise ValueError('Malformed live HA report')
  eid=row.get('entity_id')
  if not is_rotenso(eid) or eid in live or not isinstance(row.get('state'),str) or not isinstance(row.get('attributes'),dict):raise ValueError('Invalid live HA entity')
  for key in ['last_changed','last_updated','last_reported']:
   stamp=datetime.fromisoformat(row[key])
   if stamp.tzinfo is None:raise ValueError('Naive live HA timestamp')
  live[eid]={**row,'_ikd_report_semantics':'live HA State.last_reported; integration report, not independent physical DP proof'}
 result={eid:row for eid,row in states.items() if not is_rotenso(eid)}
 result.update(live)
 return result
