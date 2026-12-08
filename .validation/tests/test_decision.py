import unittest,sys,copy
from pathlib import Path
from datetime import timedelta
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from decision import build_decision,PUMP
from adviser import assess
from test_v025 import inputs,NOW,CO
from engine import iso
class DecisionTests(unittest.TestCase):
 def decision(self,x=None):return build_decision(assess(**(x or inputs())),NOW)
 def test_cold_falling_manual_review_only(self):
  d=self.decision();self.assertEqual(d['code'],'review_increase');self.assertEqual(d['ttl_seconds'],300);self.assertFalse(d['executable']);self.assertFalse(d['approvable']);self.assertIsNone(d['delta_C']);self.assertIsNone(d['target_C']);self.assertTrue(d['checks'])
 def test_comfort_hold(self):self.assertEqual(self.decision(inputs(22.5,0))['code'],'hold')
 def test_recovery_hold(self):self.assertEqual(self.decision(inputs(21,.5))['code'],'hold')
 def test_hot_manual_review(self):self.assertEqual(self.decision(inputs(23,.5))['code'],'review_decrease')
 def test_missing_pump_preserves_comfort_but_no_suggestion(self):
  x=inputs();x['states'][PUMP['compressor']]['state']='unavailable';a=assess(**x);d=build_decision(a,NOW);self.assertEqual(a['comfort']['state'],'below_target');self.assertEqual(d['status'],'insufficient_data');self.assertIsNone(d['valid_until'])
 def test_stale_room(self):
  x=inputs();x['temperature_quality']['last_confirmed_report_at']=iso(NOW-timedelta(hours=4));self.assertEqual(self.decision(x)['status'],'insufficient_data')
 def test_future_room(self):
  x=inputs();x['temperature_quality']['last_confirmed_report_at']=iso(NOW+timedelta(minutes=1));self.assertEqual(self.decision(x)['status'],'insufficient_data')
 def test_source_deadline_shortens_lease(self):
  x=inputs();x['states'][PUMP['supply']]['last_reported']=iso(NOW-timedelta(seconds=580));self.assertEqual(self.decision(x)['ttl_seconds'],20)
 def test_stale_weather_blocks_review(self):
  x=inputs();x['forecast_fetched']=iso(NOW-timedelta(hours=3));self.assertEqual(self.decision(x)['status'],'insufficient_data')
 def test_recent_change_waits(self):
  x=inputs();x['change_context']={'at':iso(NOW-timedelta(hours=2)),'from_C':30,'to_C':31};self.assertEqual(self.decision(x)['code'],'observe_change')
 def test_known_cwu_waits(self):
  x=inputs();x['active_mode_evidence']={'verified':True,'semantic':'active_circuit','source':'fixture','reported_at':iso(NOW),'mode':'cwu'};self.assertEqual(self.decision(x)['code'],'wait_cwu')
 def test_unknown_circuit_is_not_confirmation(self):
  d=self.decision();self.assertTrue(any('potwierdź obieg' in a for a in d['checks']));self.assertIsNone(d['delta_C'])
 def test_future_change_blocks(self):
  x=inputs();x['change_context']={'at':iso(NOW+timedelta(minutes=1))};self.assertEqual(self.decision(x)['status'],'insufficient_data')
 def test_history_missing_blocks_direction_not_comfort(self):
  x=inputs();x['trend_details']['age_minutes']=121;self.assertEqual(self.decision(x)['status'],'insufficient_data')

 def test_clock_adjustment_invalidates_backend_decision(self):
  d=build_decision(assess(**inputs()),NOW,{'status':'clock_adjustment'});self.assertEqual(d['status'],'insufficient_data');self.assertIsNone(d['valid_until'])
