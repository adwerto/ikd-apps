import unittest,sys,sqlite3,json,tempfile
from pathlib import Path
from datetime import timedelta
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from test_v025 import inputs,NOW
from adviser import assess,AdviceJournal
from decision import build_decision
from engine import Store
from comfort_risk import evaluate
from outcomes import outcome,install

class UserComfortBand(unittest.TestCase):
 def test_edges_and_no_increase_inside_band(self):
  for temperature in [22.0,22.25,22.5]:
   for trend in [-.5,0,.5]:
    a=assess(**inputs(temperature,trend))
    self.assertEqual(a['observations']['comfort_band_C'],[22.0,22.5])
    self.assertNotEqual(a['comfort']['state'],'below_target')
    self.assertEqual(a['comfort']['deviation_C'],0)
    self.assertNotEqual(build_decision(a,NOW)['code'],'review_increase')
    self.assertNotEqual(a['conditional_suggestion']['kind'],'conditional_increase_review')
  self.assertEqual(assess(**inputs(21.9))['comfort']['state'],'below_target')
  self.assertEqual(assess(**inputs(22.6))['comfort']['state'],'above_target')
 def test_upper_limit_precedes_wait_after_recent_change(self):
  x=inputs(22.5,.5);x['change_context']={'at':NOW.isoformat(),'from_C':31,'to_C':32}
  a=assess(**x)
  self.assertTrue(a['comfort']['upper_limit_risk'])
  self.assertEqual(build_decision(a,NOW)['code'],'review_decrease')
  self.assertEqual(evaluate(a,NOW)['level'],'overheating')
 def test_historical_band_and_new_band_count_separately(self):
  db=sqlite3.connect(':memory:');db.execute('CREATE TABLE frames(at REAL,payload TEXT)')
  install(db)
  for minute in [0,5,10]:
   at=NOW+timedelta(minutes=minute)
   db.execute('INSERT INTO frames VALUES(?,?)',(at.timestamp(),json.dumps({'signals':{'room':{'value':22.0,'confirmed':True,'available':True,'quality':'fresh'}}})))
  a=assess(**inputs(22,0))
  a['evening_risk'].update(target_start=NOW.isoformat(),target_end=(NOW+timedelta(minutes=10)).isoformat())
  self.assertEqual(outcome(db,a,NOW+timedelta(minutes=10),'x')['comfort_min'],10)
  a['observations']['comfort_band_C']=[22.2,22.8]
  self.assertEqual(outcome(db,a,NOW+timedelta(minutes=10),'x')['comfort_min'],0)
  self.assertEqual(outcome(db,a,NOW+timedelta(minutes=10),'x')['comfort_band_C'],[22.2,22.8])
 def test_new_band_is_recorded_even_with_recent_old_advice(self):
  with tempfile.TemporaryDirectory() as folder:
   store=Store(Path(folder)/'archive.db');journal=AdviceJournal(store)
   old=assess(**inputs());old['observations']['comfort_band_C']=[22.2,22.8]
   self.assertIsNotNone(journal.record(old,NOW))
   self.assertIsNotNone(journal.record(assess(**inputs()),NOW+timedelta(minutes=1)))
   store.close()
