import unittest,sys,tempfile,json,copy
from pathlib import Path
from datetime import datetime,timezone,timedelta
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from heating import snapshot,HeatingStore,IDS,NON_NUMERIC,numeric,classify
from engine import iso
NOW=datetime(2026,11,6,18,tzinfo=timezone.utc)
def make(t=NOW,verified=True,raw=27,state='27'):
 states={eid:{'state':'off' if key in NON_NUMERIC else '20','last_reported':iso(t-timedelta(seconds=300)),'attributes':{}} for key,eid in IDS.items()}
 for key,v in [('co',30),('supply',30),('return',26),('tank',47),('compressor',45),('pump','on')]:states[IDS[key]]['state']=str(v)
 states[IDS['flow']]={'state':state,'last_reported':iso(t-timedelta(seconds=300)),'attributes':{'raw_state':raw,'unit_of_measurement':'L/min'}}
 q={'value_C':21,'last_confirmed_report_at':iso(t),'status':'stable_confirmed','usable_for_recommendation':True,'report_age_seconds':0}
 return snapshot(states,q,{}, {},t,{}, {'flow_model':{'verified':True}} if verified else {})
class FlowCorrectionTests(unittest.TestCase):
 def test_raw_27_becomes_45_and_source_time_is_not_laundered(self):
  s=make();x=s['signals']['flow_L_min'];self.assertEqual(x['value'],45);self.assertEqual(x['raw_value'],27);self.assertEqual(x['unit'],'L/min');self.assertEqual(x['age_seconds'],300);self.assertEqual(x['source_time'],iso(NOW-timedelta(seconds=300)));self.assertIsNone(numeric(s['signals']['flow']));self.assertEqual(s['signals']['flow']['value'],27)
 def test_unavailable_parent_does_not_promote_cached_raw(self):
  x=make(state='unavailable')['signals']['flow_L_min'];self.assertIsNone(numeric(x));self.assertFalse(x['available']);self.assertFalse(x['confirmed'])
 def test_missing_or_out_of_range_raw_is_not_zero_or_ha_value(self):
  for raw in [None,'unknown',-1,1001]:
   x=make(raw=raw)['signals']['flow_L_min'];self.assertIsNone(x['value']);self.assertFalse(x['available']);self.assertIsNone(numeric(x))
 def test_mixed_hour_preserves_legacy_and_aggregates_only_new_flow(self):
  with tempfile.TemporaryDirectory() as folder:
   store=HeatingStore(Path(folder)/'h.sqlite3','unit-test');a=make(verified=False);b=make(NOW+timedelta(minutes=5));store.observe(a);store.observe(b);hour=json.loads(store.db.execute('select payload from hours').fetchone()[0]);x=hour['signals']['flow_L_min'];self.assertEqual(x['mean'],45);self.assertEqual(x['valid_samples'],1);self.assertEqual(x['samples'],2);self.assertEqual(x['coverage_of_full_hour'],1/12);rawframes=[json.loads(r[0]) for r in store.db.execute('select payload from frames order by bucket')];self.assertNotIn('flow_L_min',rawframes[0]['signals']);self.assertEqual(rawframes[0]['signals']['flow']['value'],27);store.close()
 def test_classifier_requires_corrected_flow_when_model_verified(self):
  s=make();self.assertEqual(s['mode']['mode'],'co');self.assertEqual(s['mode']['confidence'],'probable');s['signals']['flow_L_min']['quality']='stale';self.assertEqual(classify(s['signals'],{},NOW)['mode'],'unknown');self.assertFalse(s['mode']['executor_eligible'])
