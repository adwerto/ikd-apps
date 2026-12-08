import unittest,sys,copy
from pathlib import Path
from datetime import timedelta
from unittest.mock import Mock
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from freshness import merge_live_rotenso
from runtime import HA
from adviser import assess
from decision import build_decision,PUMP
from engine import iso
from test_v025 import inputs,NOW,CO

class LiveFreshnessTests(unittest.TestCase):
 def fixture(self):
  x=inputs();rows=[]
  for eid,r in x['states'].items():
   if '.pompa_rotenso_' not in eid:continue
   row=copy.deepcopy(r);row.update(entity_id=eid,last_changed=iso(NOW-timedelta(hours=8)),last_updated=iso(NOW-timedelta(hours=8)),last_reported=iso(NOW-timedelta(seconds=10)));row.setdefault('attributes',{})
   if eid==PUMP['compressor']:row['state']='0'
   rows.append(row)
   r.update(last_changed=row['last_changed'],last_updated=row['last_updated'],last_reported=row['last_updated'])
  return x,rows
 def decision(self,x,rows):
  x['states']=merge_live_rotenso(x['states'],rows)
  return build_decision(assess(**x),NOW)
 def test_unchanged_setpoint_and_zero_hz_do_not_block(self):
  x,rows=self.fixture();self.assertEqual(build_decision(assess(**x),NOW)['status'],'insufficient_data')
  d=self.decision(x,rows);self.assertEqual(d['code'],'review_increase');self.assertFalse(d['executable']);self.assertFalse(d['approvable'])
 def test_report_age_still_expires(self):
  x,rows=self.fixture()
  for row in rows:row['last_reported']=iso(NOW-timedelta(hours=2))
  self.assertEqual(self.decision(x,rows)['status'],'insufficient_data')
 def test_future_report_blocks(self):
  x,rows=self.fixture()
  for row in rows:row['last_reported']=iso(NOW+timedelta(seconds=30))
  self.assertEqual(self.decision(x,rows)['status'],'insufficient_data')
 def test_unavailable_stays_unavailable(self):
  x,rows=self.fixture();next(r for r in rows if r['entity_id']==CO)['state']='unavailable'
  self.assertEqual(self.decision(x,rows)['status'],'insufficient_data')
 def test_restored_stays_unavailable(self):
  x,rows=self.fixture();next(r for r in rows if r['entity_id']==CO)['attributes']['restored']=True
  self.assertEqual(self.decision(x,rows)['status'],'insufficient_data')
 def test_missing_entity_does_not_keep_cached_value(self):
  x,rows=self.fixture();rows=[r for r in rows if r['entity_id']!=CO]
  self.assertEqual(self.decision(x,rows)['status'],'insufficient_data');self.assertNotIn(CO,x['states'])
 def test_atomic_value_context_and_change_time(self):
  x,rows=self.fixture();row=next(r for r in rows if r['entity_id']==CO);row.update(state='33',context={'id':'new'})
  result=merge_live_rotenso(x['states'],rows)
  self.assertEqual(result[CO]['state'],'33');self.assertEqual(result[CO]['context'],{'id':'new'});self.assertEqual(result[CO]['last_changed'],row['last_changed'])
  self.assertIn('not independent physical',result[CO]['_ikd_report_semantics'])
 def test_sibling_freshness_cannot_refresh_old_co(self):
  x,rows=self.fixture();next(r for r in rows if r['entity_id']==CO)['last_reported']=iso(NOW-timedelta(hours=8))
  self.assertEqual(self.decision(x,rows)['status'],'insufficient_data')
 def test_malformed_live_response_fails_closed(self):
  x,rows=self.fixture()
  for bad in [None,{},'[]',[{}],rows+rows]:
   with self.subTest(bad=str(bad)[:30]),self.assertRaises((ValueError,KeyError,TypeError)):merge_live_rotenso(x['states'],bad)
 def test_api_uses_read_template_and_propagates_failure(self):
  x,rows=self.fixture();api=HA.__new__(HA);api.request=Mock(side_effect=[list(x['states'].values()),rows]);api.service=Mock(side_effect=AssertionError('No command allowed'))
  result=api.states();self.assertEqual(result[CO]['last_reported'],iso(NOW-timedelta(seconds=10)));self.assertEqual(api.request.call_args.args[0],'template');api.service.assert_not_called()
  api.request=Mock(side_effect=[[],TimeoutError()])
  with self.assertRaises(TimeoutError):api.states()
