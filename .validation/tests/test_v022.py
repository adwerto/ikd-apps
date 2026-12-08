import unittest,tempfile,sys,json,time,copy
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError,URLError
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
import runtime
from health import *
from engine import *
from domain import PumpMonitor
from test_engine import FakeHA,NOW,forecast,good_states
from test_v021 import pump_states

class ReadAPI(FakeHA):
    def __init__(self):super().__init__();self.data=pump_states(NOW);self.published={};self.failure=None
    def states(self):
        if self.failure:raise self.failure
        return copy.deepcopy(self.data)
    def forecast(self):return forecast()
    def hourly_history(self,now):return [{'start':(now-timedelta(hours=i+1)).timestamp()*1000,'mean':22} for i in range(20)]
    def request(self,path):return {} if path=='config' else []
    def publish(self,eid,status,attrs):self.published[eid]=copy.deepcopy(attrs)
    def service(self,*args):pass

class FailureTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        (self.root/'policy.json').write_text(json.dumps({'execution_enabled':False,'safe_range_approved':False}))
        self.api=ReadAPI();self.r=patch.object(runtime,'ROOT',self.root);self.r.start();self.h=patch.object(runtime,'HA',return_value=self.api);self.h.start();self.now=patch.object(runtime,'utc',return_value=NOW);self.now.start()
        self.worker=runtime.Worker();self.worker.last_location_check=time.monotonic();self.worker.location={'verified':True};self.worker.ws_connected=True
    def tearDown(self):self.worker.heating.close();self.worker.store.close();self.now.stop();self.h.stop();self.r.stop();self.temp.cleanup()
    def test_live_fields_without_optional_sources(self):
        self.api.data['sensor.inverter_battery']={'state':'unavailable','last_updated':iso(NOW)};self.worker.tick()
        s=self.api.published['sensor.ikd_status'];self.assertEqual(s['temperature_C'],22);self.assertEqual(s['co_C'],30);self.assertEqual(s['trends']['12'],0);self.assertIsNone(s['pv']['soc_percent']);self.assertFalse(self.api.calls)
    def test_single_source_error_isolated(self):
        for source in ['pump','pv','summaries']:
            with self.subTest(source=source):
                target,attribute=(self.worker.pump,'update') if source=='pump' else (self.worker,'pv') if source=='pv' else (runtime,'summaries')
                with patch.object(target,attribute,side_effect=ValueError('private URL token must not leak')):self.worker.tick()
                self.assertEqual(self.api.published['sensor.ikd_status']['temperature_C'],22)
                self.assertNotIn('private URL',json.dumps(self.worker.last_error))
    def test_owm_error_does_not_stop_room(self):
        with patch.object(self.api,'forecast',side_effect=URLError('offline')):self.worker.tick()
        self.assertEqual(self.api.published['sensor.ikd_status']['temperature_C'],22)
        self.assertTrue(self.worker.last_error)
    def test_api_auth_bad_json_and_recovery(self):
        for failure in [HTTPError('private',401,'unauthorized',{},None),URLError('offline'),ValueError('bad JSON')]:
            self.api.failure=failure;self.worker.cycle();h=json.loads((self.root/'heartbeat.json').read_text());self.assertFalse(h['api_connected']);self.assertIsNone(h['last_successful_cycle'])
        self.api.failure=None;self.worker.cycle();h=json.loads((self.root/'heartbeat.json').read_text());self.assertTrue(h['api_connected']);self.assertEqual(h['last_successful_cycle'],iso(NOW));self.assertFalse(self.api.calls)
    def test_heartbeat_does_not_claim_success_for_exception(self):
        with patch.object(self.worker,'tick',side_effect=RuntimeError('test')):self.worker.cycle()
        h=json.loads((self.root/'heartbeat.json').read_text());self.assertIsNone(h['last_successful_cycle']);self.assertIsNotNone(h['last_error'])
    def test_mode_unknown_is_partial_not_communications_outage(self):
        self.api.data['sensor.pompa_rotenso_tryb_pracy']['state']='unavailable';self.worker.tick();p=self.worker.snapshot['pump'];self.assertEqual(p['status'],'partial');self.assertTrue(p['available']);self.assertFalse(p['stable']);self.assertEqual(p['outages_today'],0)
    def test_missing_one_record_does_not_break_tick(self):
        del self.api.data[CO];self.worker.tick();self.assertIsNone(self.worker.snapshot['co_C']);self.assertEqual(self.worker.snapshot['temperature_C'],22)
    def test_delta_limit_at_recommendation_boundary(self):
        rule={'delta':2,'reason':'bad'};self.assertIsNone(self.worker.engine.create_recommendation(rule,self.api.data,'test',NOW,{}));self.assertFalse(self.api.calls)
    def test_reports_do_not_replay_previous_days(self):
        self.worker.forecast=forecast();self.worker.fetched=NOW;self.worker.reports(NOW,self.api.data)
        reports=[e for e in self.worker.store.all() if e.get('kind')=='weather_report'];self.assertTrue(all(e['period_key'].endswith(NOW.astimezone(ZoneInfo('Europe/Warsaw')).date().isoformat()) for e in reports))
    def test_state_schema_isolation(self):
        result,bad=normalise_states([None,{'entity_id':'sensor.ok','state':'22','attributes':[]},{'entity_id':'sensor.next','state':'1'}]);self.assertEqual(bad,2);self.assertEqual(result['sensor.ok']['attributes'],{});self.assertIn('sensor.next',result)
        with self.assertRaises(ValueError):normalise_states({'message':'unauthorized'})
    def test_stale_heartbeat_bad_pid_and_bad_time(self):
        h={'at':iso(NOW),'pid':17};self.assertTrue(heartbeat_health(h,NOW.timestamp(),17));self.assertFalse(heartbeat_health(h,NOW.timestamp(),18));self.assertFalse(heartbeat_health(h,NOW.timestamp()+241,17));self.assertFalse(heartbeat_health({'at':'bad'},NOW.timestamp()))
    def test_websocket_disconnect_and_reconnect(self):
        worker=self.worker
        class Socket:
            def settimeout(self,*args):pass
        class Stream:
            def __init__(self,fail):self.sock=Socket();self.count=0;self.fail=fail
            def send(self,*args):pass
            def close(self):pass
            def recv(self):
                self.count+=1
                if self.count<=5:return {'type':'result','id':self.count,'success':True}
                if self.fail:raise ConnectionError('disconnect')
                worker.stop.set();return {'type':'ping'}
        with patch.object(self.api,'ws',create=True,return_value=Stream(True)),patch.object(worker.stop,'wait',side_effect=lambda _:worker.stop.set()):worker.listen()
        self.assertFalse(worker.ws_connected);worker.stop.clear()
        with patch.object(self.api,'ws',create=True,return_value=Stream(False)):worker.listen()
        self.assertTrue(worker.ws_connected);self.assertFalse(self.api.calls)
    def test_unavailable_is_not_zero_or_stop(self):
        s=source_status({CO:{'state':'unavailable'}},[CO],NOW);self.assertFalse(s['available']);self.assertEqual(s['status'],'unavailable')
    def test_pv_surplus_with_missing_soc_does_not_raise(self):
        for e,value in [('sensor.inverter_pv_power','2000'),('sensor.inverter_load_power','1000'),('sensor.inverter_grid_power','-1000'),('sensor.inverter_battery','unavailable')]:self.api.data[e]={'state':value,'last_updated':iso(NOW)}
        result=self.worker.pv(self.api.data,NOW)
        self.assertEqual(result['surplus_W'],0)
        self.assertFalse(result['balance_verified'])
if __name__=='__main__':unittest.main()
