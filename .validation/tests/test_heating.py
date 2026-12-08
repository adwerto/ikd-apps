import unittest,tempfile,copy,json,sys,sqlite3
from pathlib import Path
from datetime import datetime,timezone,timedelta
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from heating import *
from comfort_risk import evaluate
from adviser import assess
from engine import DEFAULTS
NOW=datetime(2026,11,6,10,tzinfo=timezone.utc)
def snap(t=NOW,co=30):
 states={eid:{'state':str(20 if k not in ['co','room','compressor','flow'] else {'co':co,'room':21,'compressor':45,'flow':20}[k]),'last_reported':iso(t),'attributes':{'unit_of_measurement':'°C'}} for k,eid in IDS.items() if k not in NON_NUMERIC}
 for k in NON_NUMERIC:states[IDS[k]]={'state':'off','last_reported':iso(t),'attributes':{'hvac_action':'idle'}}
 q=dict(value_C=21,status='stable_confirmed',usable_for_recommendation=True,last_confirmed_report_at=iso(t),report_age_seconds=0)
 f={'fetched_at':iso(t),'rows':[{'datetime':iso(t+timedelta(hours=i)),'temperature':3} for i in range(49)]}
 return snapshot(states,q,{'3':-.5,'6':-.5,'12':0},f,t,{'balance_verified':True})
class ClassificationTests(unittest.TestCase):
 def test_unknown_and_probable_never_become_confirmed(self):
  s=snap();s['signals']['supply']['value']=30;s['signals']['configured_mode']['value']='heat_hot_water';c=classify(s['signals'],{},NOW);self.assertEqual(c['confidence'],'probable');self.assertEqual(c['mode'],'co');self.assertIsNone(c['active_circuit_evidence']);self.assertFalse(c['executor_eligible'])
  for key in ['flow','compressor','supply']:
   x=copy.deepcopy(s);x['signals'][key]['quality']='stale';self.assertEqual(classify(x['signals'],{},NOW)['confidence'],'unknown')
 def test_confirmed_circuit_and_stale_evidence(self):
  for mode in ['co','cwu']:
   s=snap()['signals'];s['active_circuit']={'entity_id':'verified_valve','value':mode,'quality':'available','confirmed':True,'source_time':iso(NOW),'age_seconds':0}
   c=classify(s,{'active_circuit_verified':True},NOW);self.assertEqual(c['confidence'],'confirmed');self.assertEqual(c['active_circuit_evidence']['mode'],mode)
   self.assertIsNone(classify(s,{},NOW)['active_circuit_evidence']);s['active_circuit']['source_time']=iso(NOW-timedelta(hours=1));self.assertIsNone(classify(s,{'active_circuit_verified':True},NOW)['active_circuit_evidence'])
 def test_defrost_standby_and_unconfirmed_compressor(self):
  s=snap()['signals'];s['defrost'].update(value='on',confirmed=True);self.assertEqual(classify(s,{},NOW)['mode'],'defrost');s['defrost']['confirmed']=False;self.assertNotEqual(classify(s,{},NOW)['confidence'],'confirmed')
  for k,v in [('compressor',0),('flow',0),('pump','off')]:s[k].update(value=v,confirmed=True)
  self.assertEqual(classify(s,{},NOW)['confidence'],'confirmed');s['flow']['value']=10;self.assertEqual(classify(s,{},NOW)['confidence'],'probable')
 def test_merged_cache_does_not_refresh_raw_proof(self):
  e=EventEvidence({'device_id':'pump','signals':[{'dp':'109','entity_id':IDS['configured_mode'],'platform':'sensor'}]});e.ingest({'event_type':'localtuya_status_update','data':{'device_id':'pump','new_status':{'109':'heat'}}});self.assertFalse(e.values)
  e.ingest({'event_type':'localtuya_device_dp_triggered','time_fired':iso(NOW),'data':{'device_id':'pump','dp':109,'value':'heat_hot_water'}});self.assertEqual(e.values[IDS['configured_mode']]['value'],'heat_hot_water')
 def test_service_context_is_not_automatic_manual_origin(self):
  e=EventEvidence({});self.assertIsNone(e.command_proof({'user_id':'a'},31,NOW))
  e.ingest({'event_type':'call_service','time_fired':iso(NOW),'context':{'id':'ctx','user_id':'user'},'data':{'domain':'number','service':'set_value','service_data':{'entity_id':CO,'value':31}}})
  p=e.command_proof({'parent_id':'ctx'},31,NOW);self.assertTrue(p['confirmed']);self.assertFalse(p['manual_user_action_confirmed']);self.assertIsNone(e.command_proof({'parent_id':'other'},31,NOW));self.assertIsNone(e.command_proof({'parent_id':'ctx'},31,NOW+timedelta(minutes=6)))
class RegistryTests(unittest.TestCase):
 def setUp(self):self.tmp=tempfile.TemporaryDirectory();self.path=Path(self.tmp.name)/'heating.sqlite3';self.store=HeatingStore(self.path,'A')
 def tearDown(self):self.store.close();self.tmp.cleanup()
 def test_baseline_repeat_debounce_and_unknown_origin(self):
  self.assertEqual(self.store.observe(snap())[0]['kind'],'co_baseline');self.assertFalse(self.store.observe(snap(NOW+timedelta(minutes=1))))
  self.assertFalse(self.store.observe(snap(NOW+timedelta(minutes=2),31)));e=self.store.observe(snap(NOW+timedelta(minutes=3),31))[0];self.assertEqual(e['origin'],'observed_unknown_source');self.assertEqual(e['delta_C'],1);self.assertTrue(e['not_an_experiment']);self.assertEqual(self.store.summary()['waiting_horizons'],6)
 def test_transient_is_not_experiment(self):
  self.store.observe(snap());self.store.observe(snap(NOW+timedelta(minutes=1),31));e=self.store.observe(snap(NOW+timedelta(minutes=2)))[0];self.assertEqual(e['kind'],'co_transient');self.assertEqual(self.store.summary()['waiting_horizons'],0)
 def test_restart_or_unavailability_does_not_invent_manual_change(self):
  self.store.observe(snap());self.store.close();self.store=HeatingStore(self.path,'B');e=self.store.observe(snap(NOW+timedelta(minutes=2),31))[0];self.assertEqual(e['origin'],'synchronization_or_change_during_gap');self.assertEqual(self.store.summary()['waiting_horizons'],0)
 def test_missing_temperature_forecast_and_circuit_preserved(self):
  x=snap();x['signals']['room'].update(value=None,quality='unavailable',confirmed=False);x['forecast_at_observation']['rows']=[];self.store.observe(x);self.store.observe(snap(NOW+timedelta(minutes=1),31));e=self.store.observe(snap(NOW+timedelta(minutes=2),31))[0];self.assertIsNone(e['context']['mode']['active_circuit_evidence']);self.assertFalse(self.store.due_effects(NOW+timedelta(minutes=59)))
  results=self.store.due_effects(NOW+timedelta(hours=2));self.assertTrue(all(x['observed_delta_C'] is None and x['causal_effect_C'] is None for x in results));self.assertFalse(self.store.due_effects(NOW+timedelta(hours=2)))
 def test_no_duplicate_frame_and_bounded_retention(self):
  self.store.observe(snap());self.store.observe(snap(NOW+timedelta(minutes=1)));self.assertEqual(self.store.db.execute('select count(*) from frames').fetchone()[0],1)
  self.store.observe(snap(NOW+timedelta(days=15)));self.assertEqual(self.store.db.execute('select count(*) from frames').fetchone()[0],1);self.assertGreater(self.store.db.execute('select count(*) from changes').fetchone()[0],0)
 def test_dst_day_is_real_local_day_not_24_fixed_hours(self):
  d=query_day(self.path,'2026-10-25');self.assertEqual(d['zone'],'Europe/Warsaw');self.assertFalse(d['frames']);self.assertTrue(d['missing_data_is_not_zero'])
 def test_migration_and_integrity(self):
  self.assertEqual(self.store.db.execute('pragma user_version').fetchone()[0],2);self.assertEqual(self.store.db.execute('pragma integrity_check').fetchone()[0],'ok');self.assertEqual(self.store.summary()['physical_execution_enabled'],False)

class HorizonAndRiskTests(unittest.TestCase):
 def test_complete_window_is_descriptive_and_never_causal(self):
  with tempfile.TemporaryDirectory() as folder:
   store=HeatingStore(Path(folder)/'h.sqlite3','A')
   try:
    store.observe(snap());store.observe(snap(NOW+timedelta(minutes=1),31));change=store.observe(snap(NOW+timedelta(minutes=2),31))[0]
    for minute in range(5,65,5):
     x=snap(NOW+timedelta(minutes=minute),31);x['mode'].update(mode='co',confidence='confirmed');x['signals']['room']['value']=21+minute/120;store.observe(x)
    self.assertFalse(store.due_effects(NOW+timedelta(minutes=60)));result=store.due_effects(NOW+timedelta(minutes=63));self.assertEqual(len(result),1);self.assertEqual(result[0]['status'],'descriptive_only');self.assertIsNotNone(result[0]['observed_delta_C']);self.assertIsNone(result[0]['causal_effect_C'])
   finally:store.close()
 def test_incomplete_all_horizons_and_restart_dedup(self):
  with tempfile.TemporaryDirectory() as folder:
   path=Path(folder)/'h.sqlite3';store=HeatingStore(path,'A');store.observe(snap());store.observe(snap(NOW+timedelta(minutes=1),31));store.observe(snap(NOW+timedelta(minutes=2),31));results=store.due_effects(NOW+timedelta(hours=49));self.assertEqual([x['horizon_h'] for x in results],HORIZONS);self.assertTrue(all(x['status']=='insufficient_data' and x['observed_delta_C'] is None for x in results));store.close();store=HeatingStore(path,'B');self.assertFalse(store.due_effects(NOW+timedelta(hours=50)));store.close()
 def test_risk_distinguishes_now_from_future_and_missing_forecast(self):
  from test_v025 import inputs
  x=inputs();a=assess(**x);risk=evaluate(a,x['now']);self.assertEqual(risk['current_comfort_state'],'below_target');self.assertEqual(risk['level'],'high');self.assertIsNone(risk['temperature_prediction_C'])
  x['forecast']=[];a=assess(**x);risk=evaluate(a,x['now']);self.assertEqual(a['comfort']['state'],'below_target');self.assertEqual(risk['level'],'insufficient_data')
 def test_data_quality_and_dst_boundaries(self):
  from domain import TZ
  start=datetime(2026,10,25,tzinfo=TZ);end=start+timedelta(days=1);self.assertEqual((end.timestamp()-start.timestamp())/3600,25)
  start=datetime(2026,3,29,tzinfo=TZ);end=start+timedelta(days=1);self.assertEqual((end.timestamp()-start.timestamp())/3600,23)
  x=snap();x['signals']['flow']['quality']='unavailable';self.assertEqual(classify(x['signals'],{},NOW)['confidence'],'unknown')

class OutboxTests(unittest.TestCase):
 def test_failure_before_analytics_commit_rolls_back_state_and_event(self):
  from unittest.mock import patch
  with tempfile.TemporaryDirectory() as folder:
   store=HeatingStore(Path(folder)/'h.sqlite3','A')
   try:
    with patch.object(store,'rollup',side_effect=RuntimeError('fixture')):
     with self.assertRaises(RuntimeError):store.observe(snap())
    self.assertFalse(store.pending_events());self.assertNotIn('baseline',store.state);store.observe(snap());self.assertEqual(len(store.pending_events()),1)
   finally:store.close()
 def test_archive_commit_before_ack_does_not_duplicate_after_restart(self):
  from unittest.mock import patch
  from engine import Store
  with tempfile.TemporaryDirectory() as folder:
   path=Path(folder);heating=HeatingStore(path/'h.sqlite3','A');archive=Store(path/'a.sqlite3')
   try:
    heating.observe(snap())
    with patch.object(heating,'acknowledge',side_effect=RuntimeError('simulated crash after archive commit')):
     with self.assertRaises(RuntimeError):heating.export_to_archive(archive,NOW)
    self.assertEqual(len(archive.all()),1);heating.close();heating=HeatingStore(path/'h.sqlite3','B');heating.export_to_archive(archive,NOW);self.assertEqual(len(archive.all()),1);self.assertFalse(heating.pending_events())
   finally:heating.close();archive.close()
