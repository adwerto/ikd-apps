import unittest,sys,copy
from pathlib import Path
from datetime import datetime,timedelta,timezone
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from prediction_data import *
class PredictionTests(unittest.TestCase):
 def rows(self):
  start=datetime(2026,10,1,tzinfo=timezone.utc);return {start+timedelta(hours=i):{'room':21+i/100,'outside':5-i/100} for i in range(150)}
 def test_features_ignore_future_observed_weather_and_temperature(self):
  rows=self.rows();issue=sorted(rows)[75];before=causal_features(rows,issue)
  for key in rows:
   if key>issue:rows[key]={'room':1000,'outside':-1000}
  self.assertEqual(before,causal_features(rows,issue))
 def test_chronological_split_all_horizons(self):
  rows=self.rows();cutoff=sorted(rows)[80]
  for h in [6,12,24]:
   train,test=chronological_examples(rows,h,cutoff);self.assertTrue(train and test);self.assertTrue(all(x[1]<=cutoff for x in train));self.assertTrue(all(x[0]>cutoff for x in test));self.assertTrue(all((x[1]-x[0]).total_seconds()==h*3600 for x in train+test))
 def test_missing_covariate_is_not_zero(self):
  rows=self.rows();issue=sorted(rows)[75];rows[issue]['outside']=None;self.assertIsNone(causal_features(rows,issue));self.assertIsNotNone(causal_features(rows,issue,False))
 def test_score_and_no_calibrated_claim(self):
  self.assertEqual(errors([1,2],[2,1])['mae_C'],1);self.assertIsNone(errors([],[])['mae_C'])
