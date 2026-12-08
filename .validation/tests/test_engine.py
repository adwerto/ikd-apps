import unittest,tempfile,sys,json,threading,sqlite3
from pathlib import Path
from datetime import datetime,timedelta,timezone
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from engine import *
from runtime import Worker,WebSocket

NOW=datetime(2026,10,28,7,tzinfo=timezone.utc)
def forecast(cooling=0):return [dict(datetime=iso(NOW+timedelta(hours=i)),temperature=10-(cooling if i>=6 else 0),wind_speed=5,precipitation=0,precipitation_probability=0,condition='cloudy') for i in range(48)]
def good_states():
    result={}
    def add(e,s,attrs={}):result[e]=dict(entity_id=e,state=str(s),attributes=attrs,last_updated=iso(NOW),last_reported=iso(NOW))
    add(SALON,22);add(CO,30,{'min':20,'max':60,'step':.5});add('sensor.pompa_rotenso_tryb_pracy','heat');add('sensor.pompa_rotenso_kod_bledu',0);add('climate.klima_tcl_dfcgfhfaaae_climate','off')
    for e in ['binary_sensor.pompa_rotenso_flaga_bledu','binary_sensor.pompa_rotenso_tryb_urlopowy','binary_sensor.pompa_rotenso_odszranianie','binary_sensor.pompa_rotenso_ochrona_przeciwzamrozeniowa',*OLD]:add(e,'off')
    return result
class FakeHA:
    def __init__(self):self.data=good_states();self.calls=[];self.fail=False;self.accept=True
    def states(self):return self.data
    def user_can_approve(self,user):return user=='user'
    def set_co(self,value):
        self.calls.append((CO,value))
        if self.fail:raise TimeoutError('communication failure')
        if self.accept:self.data[CO]['state']=str(value)
    def confirm_co(self,expected):return {'entity_id':CO,'state':self.data[CO]['state']} if val(self.data,CO)==expected else None

class Tests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.path=Path(self.tmp.name)/'db.sqlite';self.store=Store(self.path);self.api=FakeHA();self.policy=dict(execution_enabled=True,safe_range_approved=True,safe_min_C=25,safe_max_C=35,conflict_resolution_approved=True,max_delta_C=1)
        self.engine=Engine(self.store,self.api,self.policy)
    def tearDown(self):self.store.close();self.tmp.cleanup()
    def rec(self,delta=.5):return self.engine.create_recommendation({'delta':delta,'reason':'simulation'},self.api.data,'simulation',NOW,{})
    def test_rules_half_and_one(self):
        self.assertEqual(heating_rule(22.5,0,forecast(4),NOW)['delta'],.5)
        self.assertEqual(heating_rule(22,-.5,forecast(6),NOW)['delta'],1)
        self.assertEqual(heating_rule(22.5,0,forecast(-4),NOW)['delta'],-.5)
        self.assertEqual(heating_rule(23,.5,forecast(-6),NOW)['delta'],-1)
    def test_no_rule_when_already_warming(self):self.assertIsNone(heating_rule(22.5,.5,forecast(4),NOW))
    def test_weather_gap_and_empty(self):
        self.assertTrue(forecast_quality([],NOW,NOW));f=forecast();f.pop(5);self.assertTrue(forecast_quality(f,NOW,NOW))
        self.assertFalse(forecast_quality(forecast(),NOW,NOW));self.assertTrue(forecast_quality(forecast(),NOW-timedelta(hours=2),NOW))
    def test_real_production_policy_is_blocked(self):
        self.engine.policy=json.loads((Path(__file__).resolve().parents[1]/'policy.json').read_text());e=self.rec();r=self.engine.approve(e['entry_id'],'user',NOW)
        self.assertFalse(r['ok']);self.assertEqual(self.api.calls,[])
    def test_confirm_exactly_one_entity(self):
        e=self.rec();self.assertTrue(self.engine.approve(e['entry_id'],'user',NOW)['ok']);self.assertEqual(self.api.calls,[(CO,30.5)])
        event=self.store.latest()[e['entry_id']];self.assertEqual(event['status'],'confirmed');self.assertEqual(event['actual_command']['entity_id'],CO)
    def test_double_click(self):
        e=self.rec();threads=[threading.Thread(target=self.engine.approve,args=(e['entry_id'],'user',NOW)) for _ in range(2)]
        for t in threads:t.start()
        for t in threads:t.join()
        self.assertEqual(len(self.api.calls),1)
    def test_manual_change_and_back(self):
        e=self.rec();self.engine.invalidate_setpoint(29,NOW);self.engine.invalidate_setpoint(30,NOW)
        self.assertFalse(self.engine.approve(e['entry_id'],'user',NOW)['ok']);self.assertFalse(self.api.calls)
    def test_expired(self):
        e=self.rec();self.assertFalse(self.engine.approve(e['entry_id'],'user',NOW+timedelta(hours=3))['ok']);self.assertFalse(self.api.calls)
    def test_old_automation_blocks(self):
        self.engine.policy['conflict_audit_verified']=False;self.api.data[OLD[1]]['state']='on';e=self.rec();self.assertFalse(self.engine.approve(e['entry_id'],'user',NOW)['ok']);self.assertFalse(self.api.calls)
    def test_no_cwu_or_defrost_or_unknown(self):
        for eid,v in [('sensor.pompa_rotenso_tryb_pracy','heat_hot_water'),('binary_sensor.pompa_rotenso_odszranianie','on'),('binary_sensor.pompa_rotenso_flaga_bledu','unknown')]:
            with self.subTest(eid=eid):
                self.api.data=good_states();self.api.data[eid]['state']=v;self.assertTrue(self.engine.blockers(self.api.data,NOW))
    def test_stale_room(self):self.api.data[SALON]['last_reported']=iso(NOW-timedelta(hours=4));self.assertTrue(self.engine.blockers(self.api.data,NOW))
    def test_stale_forecast_approval(self):
        e=self.rec();self.assertFalse(self.engine.approve(e['entry_id'],'user',NOW,False)['ok']);self.assertFalse(self.api.calls)
    def test_range_and_step_and_maximum(self):
        self.assertIsNone(self.rec(1.5));e=self.rec();self.engine.event(e,'pending',{'new_C':31.5,'delta_C':1.5},NOW);self.assertFalse(self.engine.approve(e['entry_id'],'user',NOW)['ok']);self.assertFalse(self.api.calls)
        self.api.data[CO]['attributes']['step']=2;e2=self.rec();self.assertIsNone(e2)
        self.assertFalse(self.engine.approve(e['entry_id'],'user',NOW)['ok'])
    def test_safe_range_not_technical(self):
        self.engine.policy['safe_max_C']=30;e=self.rec();self.assertFalse(self.engine.approve(e['entry_id'],'user',NOW)['ok']);self.assertFalse(self.api.calls)
    def test_communication_failure_no_success_or_retry(self):
        self.api.fail=True;e=self.rec();self.assertFalse(self.engine.approve(e['entry_id'],'user',NOW)['ok']);self.assertEqual(self.store.latest()[e['entry_id']]['status'],'error');self.engine.approve(e['entry_id'],'user',NOW);self.assertEqual(len(self.api.calls),1)
    def test_communication_failure_before_read_sends_nothing(self):
        e=self.rec()
        def fail():raise TimeoutError('offline')
        self.api.states=fail
        result=self.engine.approve(e['entry_id'],'user',NOW)
        self.assertFalse(result['ok']);self.assertFalse(self.api.calls);self.assertIn('Nie wysłano komendy',result['error'])
    def test_missing_device_confirmation(self):
        self.api.accept=False;e=self.rec();self.assertFalse(self.engine.approve(e['entry_id'],'user',NOW)['ok']);self.assertEqual(self.store.latest()[e['entry_id']]['status'],'error')
    def test_restart_after_dispatch_never_repeats(self):
        e=self.rec();self.engine.event(e,'dispatching',{},NOW);new=Engine(self.store,self.api,self.policy);self.assertEqual(self.store.latest()[e['entry_id']]['status'],'error');self.assertFalse(self.api.calls)
    def test_ha_restart_or_event_gap_expires_pending(self):
        e=self.rec();self.engine.connection_lost(NOW+timedelta(minutes=2))
        self.assertFalse(self.engine.approve(e['entry_id'],'user',NOW+timedelta(minutes=3))['ok']);self.assertFalse(self.api.calls)
    def test_restart_archive_and_preferences(self):
        e=self.rec();self.engine.reject(e['entry_id'],'user',NOW);self.engine.configure({'morning':'07:15','push':False},'user',NOW)
        self.store.backup(Path(self.tmp.name)/'backup.sqlite');self.store.close();self.store=Store(self.path);new=Engine(self.store,self.api,self.policy)
        self.assertEqual(new.prefs['morning'],'07:15');self.assertEqual(self.store.latest()[e['entry_id']]['status'],'rejected')
    def test_append_only(self):
        self.rec()
        for query in ['DELETE FROM events','UPDATE events SET status="confirmed"']:
            with self.assertRaises(sqlite3.IntegrityError):self.store.db.execute(query)
            self.store.db.rollback()
    def test_preferences_cannot_enable_executor(self):
        with self.assertRaises(ValueError):self.engine.configure({'execution_enabled':True},'user',NOW)
    def test_weather_no_generic_or_unsupported_ice(self):
        self.assertEqual(weather_messages(forecast(),'morning',NOW),[])
        f=forecast();f[1]['temperature']=-1;messages=weather_messages(f,'night',NOW)
        self.assertEqual(messages[0]['code'],'frost');self.assertIn('nie potwierdzenie oblodzenia',messages[0]['text'])
        self.assertFalse(any(m['code']=='storm' for m in messages))
    def test_weather_duplicate_suppression_survives_restart(self):
        w=Worker.__new__(Worker);w.store=self.store;w.engine=self.engine;w.forecast=forecast();w.forecast[1]['temperature']=-2;w.fetched=NOW
        w.notify=lambda *args:None
        w.messages('night','night:2026-10-28',NOW,self.api.data)
        w.messages('night','night:2026-10-28',NOW,self.api.data)
        w.engine=Engine(self.store,self.api,self.policy)
        w.messages('night','night:2026-10-28:changed',NOW+timedelta(minutes=30),self.api.data)
        self.assertEqual(len([e for e in self.store.all() if e.get('kind')=='message']),1)
    def test_separate_technical_step_guard(self):
        self.api.data[CO]['attributes']['step']=2;e=self.rec(.5)
        self.assertFalse(self.engine.approve(e['entry_id'],'user',NOW)['ok']);self.assertFalse(self.api.calls)
    def test_wind_units(self):
        f=forecast()
        for r in f:r['wind_speed']=15
        self.assertFalse(weather_messages(f,'urgent',NOW,'km/h'))
        self.assertTrue(weather_messages(f,'urgent',NOW,'m/s'))
    def test_wind_escalation_changes_dedup_signature(self):
        f=forecast()
        for r in f:r['wind_speed']=55
        a=weather_messages(f,'urgent',NOW)[0]
        for r in f:r['wind_speed']=85
        b=weather_messages(f,'urgent',NOW)[0]
        self.assertNotEqual(a['severity'],b['severity'])
    def test_dst_local_date_filter(self):
        t=datetime(2026,10,24,22,30,tzinfo=timezone.utc);self.store.add('dst','weather','new',{'text':'test'},t)
        rows=self.engine.archive({'from':'2026-10-25','to':'2026-10-25'})['rows'];self.assertEqual(len(rows),1)
        a=datetime(2026,10,25,0,30,tzinfo=timezone.utc).astimezone(ZoneInfo('Europe/Warsaw'));b=datetime(2026,10,25,1,30,tzinfo=timezone.utc).astimezone(ZoneInfo('Europe/Warsaw'))
        self.assertEqual(a.hour,b.hour);self.assertNotEqual(a.utcoffset(),b.utcoffset())
    def test_pv_generation_is_not_surplus(self):
        w=Worker.__new__(Worker);w.engine=self.engine;w.energy_signs_verified=True
        for eid,v in [('sensor.inverter_pv_power',2000),('sensor.inverter_load_power',2500),('sensor.inverter_grid_power',500),('sensor.inverter_battery_power',0),('sensor.inverter_battery',80)]:self.api.data[eid]={'state':str(v),'last_updated':iso(NOW),'attributes':{'unit_of_measurement':'%' if eid=='sensor.inverter_battery' else 'W'}}
        self.assertEqual(w.pv(self.api.data,NOW)['surplus_W'],0)
        self.api.data['sensor.inverter_load_power']['state']='500';self.api.data['sensor.inverter_grid_power']['state']='-1000';self.api.data['sensor.inverter_battery_power']['state']='-500';self.assertEqual(w.pv(self.api.data,NOW)['surplus_W'],1000)
    def test_monitor_all_four_horizons_once(self):
        e=self.rec();self.engine.event(e,'confirmed',{'confirmed_at':iso(NOW)},NOW)
        w=Worker.__new__(Worker);w.store=self.store;w.engine=self.engine
        w.monitor(self.api.data,NOW+timedelta(hours=49));w.monitor(self.api.data,NOW+timedelta(hours=50))
        results=[e for e in self.store.all() if e.get('kind')=='result'];self.assertEqual(sorted(e['horizon_h'] for e in results),[6,12,24,48])
    def test_fragmented_websocket_receive(self):
        w=WebSocket.__new__(WebSocket);w.buffer=b'\x01\x05{"ok"'+b'\x80\x06:true}'
        self.assertEqual(w.recv(),{'ok':True})

if __name__=='__main__':unittest.main(verbosity=2)
