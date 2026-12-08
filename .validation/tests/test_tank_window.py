import unittest,copy,tempfile,sys,json
from pathlib import Path
from datetime import timedelta
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from heating import tank_change_window,HeatingStore,dt,iso
from test_heating import snap,NOW

def frame(minute,temp):
 s=snap(NOW+timedelta(minutes=minute));s['signals']['tank']['value']=temp;s['signals']['supply']['value']=55
 return s
class TankWindowTests(unittest.TestCase):
 def setUp(self):self.frames=[frame(i,40+i/10) for i in [0,5,10]];self.current=frame(15,41.5)
 def result(self):return tank_change_window(self.frames,self.current)
 def test_change_is_observational_and_does_not_mutate(self):
  before=copy.deepcopy(self.frames);r=self.result();self.assertEqual(r['delta_C'],1.5);self.assertEqual(r['window_minutes'],15);self.assertFalse(r['independent_circuit_evidence']);self.assertEqual(before,self.frames)
 def test_future_is_never_used(self):
  self.frames.append(frame(20,99));r=self.result();self.assertEqual(r['delta_C'],1.5);self.assertEqual(r['future_frames_ignored'],1)
 def test_repeated_bucket_does_not_add_coverage(self):
  self.frames += [frame(1,40.1),frame(2,40.2)];self.assertEqual(self.result()['sample_count'],4)
 def test_missing_history(self):self.frames=[];self.assertEqual(self.result()['status'],'unavailable')
 def test_gap_rejected(self):self.frames=[frame(0,40)];self.assertEqual(self.result()['status'],'unavailable')
 def test_stale_current_rejected(self):
  self.current['signals']['tank']['age_seconds']=601;self.assertEqual(self.result()['status'],'unavailable')
 def test_future_source_rejected(self):
  self.current['signals']['tank']['source_time']=iso(NOW+timedelta(minutes=16));self.assertEqual(self.result()['status'],'unavailable')
 def test_old_source_despite_fresh_age_rejected(self):
  self.current['signals']['tank']['source_time']=iso(NOW);self.assertEqual(self.result()['status'],'unavailable')
 def test_sentinel_rejected(self):
  self.current['signals']['tank']['value']=-3276.8;self.assertEqual(self.result()['status'],'unavailable')
 def test_clock_adjustment_rejected(self):
  self.frames[1]['time_quality']={'status':'clock_adjustment'};self.assertEqual(self.result()['status'],'unavailable')
 def test_store_classifies_probable_only_and_clears_old_derived(self):
  with tempfile.TemporaryDirectory() as folder:
   store=HeatingStore(Path(folder)/'h.sqlite3')
   try:
    for f in self.frames:store.observe(f)
    store.enrich_mode(self.current,{})
    self.assertEqual(self.current['mode']['mode'],'cwu');self.assertEqual(self.current['mode']['confidence'],'probable');self.assertFalse(self.current['mode']['executor_eligible']);self.assertIsNone(self.current['mode']['active_circuit_evidence'])
    self.current['signals']['tank']['quality']='stale';store.enrich_mode(self.current,{})
    self.assertNotIn('rise_C',self.current['signals']['tank']);self.assertEqual(self.current['mode']['mode'],'unknown')
   finally:store.close()
