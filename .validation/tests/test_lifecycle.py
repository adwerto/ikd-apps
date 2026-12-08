import unittest,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from lifecycle import LoopWatch,TimeQuality
class LifecycleTests(unittest.TestCase):
 def h(self,run='new',pid=16,seq=1,t=100,api=True,ws=True):return dict(run_id=run,pid=pid,cycle_sequence=seq,loop_monotonic=t,analysis_monotonic=t,api_connected=api,ha_connected=ws,data_quality={'rotenso':'partial','owm':'ok'})
 def test_old_heartbeat_same_pid_never_marks_new_launch_ready(self):
  w=LoopWatch('new',16,100);s=w.state(self.h('old',seq=10000),True,101);self.assertEqual(s['state'],'initializing');self.assertTrue(s['live']);self.assertFalse(s['ready']);self.assertTrue(w.state(self.h(t=102),True,102)['ready'])
 def test_initialization_timeout_and_process_exit(self):
  w=LoopWatch('new',16,100);self.assertFalse(w.state(None,True,341)['live']);self.assertFalse(w.state(self.h(),False,101)['live'])
 def test_source_outage_does_not_restart_progressing_worker(self):
  w=LoopWatch('new',16,100)
  for seq,t in enumerate([101,161,221,281,341,401],1):
   s=w.state(self.h(seq=seq,t=t,api=False),True,t);self.assertTrue(s['live']);self.assertFalse(s['ready']);self.assertEqual(s['state'],'waiting_source')
  self.assertEqual(w.state(self.h(seq=7,t=461),True,461)['state'],'partial_data')
 def test_stopped_sequence_not_hidden_by_updated_timestamp(self):
  w=LoopWatch('new',16,100);self.assertTrue(w.state(self.h(),True,100)['live']);self.assertFalse(w.state(self.h(t=341),True,341)['live'])
 def test_clock_jump_is_quality_not_fabricated_time(self):
  q=TimeQuality();self.assertEqual(q.observe(1000,100)['status'],'consistent_within_session');self.assertEqual(q.observe(800,160)['status'],'clock_adjustment');self.assertEqual(q.observe(1160,520)['status'],'consistent_within_session')

class LifecycleRaceTests(unittest.TestCase):
 def test_older_parallel_read_does_not_reverse_newer_progress(self):
  from lifecycle import LoopWatch
  w=LoopWatch('new',16,100);base=dict(run_id='new',pid=16,api_connected=True,ha_connected=True,data_quality={},analysis_monotonic=150)
  self.assertTrue(w.state(dict(base,cycle_sequence=2,loop_monotonic=150),True,150)['ready']);self.assertTrue(w.state(dict(base,cycle_sequence=1,loop_monotonic=100),True,151)['ready'])

class ReadinessTests(unittest.TestCase):
 def test_api_connected_without_completed_analysis_is_not_ready(self):
  w=LoopWatch('new',16,100);h=dict(run_id='new',pid=16,cycle_sequence=1,loop_monotonic=101,api_connected=True,ha_connected=True,data_quality={})
  result=w.state(h,True,101);self.assertEqual(result['state'],'initializing');self.assertTrue(result['live']);self.assertFalse(result['ready'])
 def test_stale_analysis_fails_but_source_outage_does_not_restart_loop(self):
  w=LoopWatch('new',16,100);h=dict(run_id='new',pid=16,cycle_sequence=1,loop_monotonic=400,analysis_monotonic=100,api_connected=True,ha_connected=True,data_quality={})
  self.assertFalse(w.state(h,True,400)['live']);h['api_connected']=False;h['cycle_sequence']=2;h['loop_monotonic']=401;self.assertTrue(w.state(h,True,401)['live'])
