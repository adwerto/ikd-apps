import unittest,tempfile,sys,copy,json
from pathlib import Path
from datetime import datetime,timedelta,timezone
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from engine import *
from domain import *
from runtime import Worker
from test_engine import FakeHA,good_states,NOW,forecast

def pump_states(when):
    s=good_states()
    for e,v in [('sensor.pompa_rotenso_temperatura_wody_wyjsciowej','29'),('sensor.pompa_rotenso_temperatura_wody_wejsciowej','25'),('sensor.pompa_rotenso_czestotliwosc_sprezarki','40')]:s[e]={'state':v,'last_updated':iso(when)}
    for r in s.values():r['last_updated']=iso(when);r['last_reported']=iso(when)
    return s

class V021Tests(unittest.TestCase):
    def setUp(self):self.temp=tempfile.TemporaryDirectory();self.store=Store(Path(self.temp.name)/'archive.sqlite3')
    def tearDown(self):self.store.close();self.temp.cleanup()
    def test_location_exact(self):
        a={'latitude':50.0,'longitude':15.0};r=location_quality(a,a);self.assertTrue(r['verified']);self.assertEqual(r['distance_m'],0)
    def test_location_mismatch_and_missing(self):
        a={'latitude':51.67,'longitude':17.73};b={'latitude':52.23,'longitude':21.01};self.assertFalse(location_quality(a,b)['verified']);self.assertGreater(distance_m(a,b),100000);self.assertFalse(location_quality(a,{})['verified'])
    def test_hourly_trends_restart_independent_of_samples(self):
        rows=[{'start':(NOW-timedelta(hours=20-i)).timestamp()*1000,'mean':20+i*.1,'min':20+i*.1,'max':20+i*.1} for i in range(20)]
        a,meta=hourly_trends(rows,NOW);self.assertAlmostEqual(a['3'],.3);self.assertAlmostEqual(a['6'],.6);self.assertAlmostEqual(a['12'],1.2);self.assertEqual(meta['source'],'hourly_statistics')
        self.store.add('history','system','new',{'kind':'hourly_history','rows':rows},NOW);restored=self.store.all()[0]['rows'];self.assertEqual(hourly_trends(restored,NOW)[0],a)
    def test_history_gap_not_interpolated(self):
        rows=[{'start':(NOW-timedelta(hours=i+1)).timestamp()*1000,'mean':22} for i in range(18) if i!=7]
        a,_=hourly_trends(rows,NOW);self.assertIsNotNone(a['3']);self.assertIsNone(a['6']);self.assertIsNone(a['12'])
    def test_single_hour_spike_suppressed(self):
        rows=[{'start':(NOW-timedelta(hours=i+1)).timestamp()*1000,'mean':22+(1 if i==0 else 0)} for i in range(18)]
        a,_=hourly_trends(rows,NOW);self.assertEqual(a['3'],0)
    def test_old_statistics_rejected(self):
        a,_=hourly_trends([{'start':(NOW-timedelta(hours=i+4)).timestamp()*1000,'mean':22} for i in range(18)],NOW);self.assertTrue(all(v is None for v in a.values()))
    def test_pump_outages_5_15_60_minutes(self):
        for minutes in [5,15,60]:
            with self.subTest(minutes=minutes):
                store=Store(':memory:');monitor=PumpMonitor(store);monitor.update(pump_states(NOW),NOW)
                unavailable=pump_states(NOW);unavailable[CO]['state']='unavailable';monitor.update(unavailable,NOW+timedelta(minutes=1));r=monitor.update(unavailable,NOW+timedelta(minutes=1+minutes))
                self.assertEqual(r['status'],'offline');self.assertEqual(r['outages_today'],1);self.assertEqual(r['current_outage_seconds'],minutes*60);self.assertEqual(r['last_valid'][CO]['state'],'30');self.assertNotEqual(r['last_valid'][CO]['source_time'],iso(NOW+timedelta(minutes=minutes)))
                self.assertEqual(PumpMonitor(store).update(unavailable,NOW+timedelta(minutes=minutes+2))['outages_today'],1);store.close()
    def test_reconnection_requires_fresh_stable_data(self):
        m=PumpMonitor(self.store);s=pump_states(NOW);s[CO]['state']='unavailable';m.update(s,NOW)
        for i in [1,2]:self.assertEqual(m.update(pump_states(NOW+timedelta(minutes=i)),NOW+timedelta(minutes=i))['status'],'recovering')
        r=m.update(pump_states(NOW+timedelta(minutes=3)),NOW+timedelta(minutes=3));self.assertTrue(r['stable']);self.assertEqual(r['total_unavailable_seconds'],180)
    def test_stale_values_do_not_complete_recovery(self):
        m=PumpMonitor(self.store);s=pump_states(NOW);s[CO]['state']='unavailable';m.update(s,NOW)
        for i in [31,32,33]:r=m.update(pump_states(NOW),NOW+timedelta(minutes=i))
        self.assertFalse(r['stable'])
    def test_reports_exist_for_normal_weather(self):
        r=regular_report(forecast(),'morning',NOW);self.assertIn('Rano',r['text']);self.assertEqual(r['report_type'],'morning');self.assertIsNone(r['morning']['apparent_min_C'])
        n=regular_report(forecast(),'night',NOW.replace(hour=19));self.assertIsNotNone(n)
    def test_missing_fields_never_become_zero(self):
        r=summarise([{'datetime':iso(NOW),'temperature':8}],NOW,NOW+timedelta(hours=1));self.assertIsNone(r['precipitation_sum_mm']);self.assertIsNone(r['wind_max_kmh']);self.assertIsNone(r['precipitation_probability_max'])
    def test_four_forecast_windows_and_dst(self):
        now=datetime(2026,10,24,19,tzinfo=timezone.utc);w=forecast_windows(now);self.assertEqual(set(w),{'12h','24h','morning','night'});self.assertEqual(w['morning'][0].astimezone(TZ).hour,6);self.assertEqual(w['morning'][0].utcoffset(),timedelta(0))
    def test_catchup_window(self):
        now=datetime(2026,10,28,7,tzinfo=timezone.utc);self.assertTrue(due_report('06:30',now)['due']);self.assertFalse(due_report('06:30',now+timedelta(hours=3))['due'])
    def test_regular_report_dedup_after_restart(self):
        api=FakeHA();engine=Engine(self.store,api,{})
        w=Worker.__new__(Worker);w.store=self.store;w.engine=engine;w.forecast=forecast();w.fetched=NOW;w.location={'verified':True};sent=[];w.notify=lambda e,*_:sent.append(e)
        w.reports(NOW,api.data);w.reports(NOW,api.data)
        self.assertEqual(len(sent),1)
        w.engine=Engine(self.store,api,{});w.reports(NOW+timedelta(minutes=1),api.data);self.assertEqual(len(sent),1)
    def test_startup_log_separated_without_deleting(self):
        self.store.add('start','system','new',{'kind':'startup','text':'old startup'},NOW);self.store.add('message','weather','sent',{'kind':'weather_report','text':'report'},NOW)
        e=Engine(self.store,FakeHA(),{});self.assertEqual(len(e.archive({})['rows']),1);self.assertEqual(len(e.archive({'scope':'technical'})['rows']),1);self.assertEqual(len(self.store.all()),2)
    def test_permission_denied_even_with_synthetic_policy_approval(self):
        api=FakeHA();engine=Engine(self.store,api,{'execution_enabled':True,'safe_range_approved':True,'safe_min_C':25,'safe_max_C':35,'conflict_audit_verified':True})
        e=engine.create_recommendation({'delta':.5,'reason':'simulation'},api.data,'simulation',NOW,{})
        self.assertFalse(engine.approve(e['entry_id'],'different-user',NOW)['ok']);self.assertFalse(api.calls)
    def test_browser_value_is_not_execution_input(self):
        api=FakeHA();engine=Engine(self.store,api,{});e=engine.create_recommendation({'delta':.5,'reason':'simulation'},api.data,'simulation',NOW,{})
        w=Worker.__new__(Worker);w.store=self.store;w.engine=engine;w.api=api;w.forecast=forecast();w.fetched=NOW;w.snapshot={};api.publish=lambda *args:None
        w.command({'action':'approve','request_id':'browser-test','entry_id':e['entry_id'],'new_C':60},'user');self.assertFalse(api.calls)
    def test_snooze_does_not_change_co_or_expiry(self):
        api=FakeHA();engine=Engine(self.store,api,{});e=engine.create_recommendation({'delta':.5,'reason':'simulation'},api.data,'simulation',NOW,{})
        r=engine.snooze(e['entry_id'],'user',NOW);self.assertTrue(r['ok']);self.assertEqual(self.store.latest()[e['entry_id']]['expires_at'],e['expires_at']);self.assertFalse(api.calls)

if __name__=='__main__':unittest.main(verbosity=2)
