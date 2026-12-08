import unittest,sys,copy,tempfile,json,ast
from pathlib import Path
from datetime import datetime,timedelta,timezone
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from engine import SALON,CO,iso,Store,Engine,DEFAULTS
from adviser import assess,AdviceJournal,MODE
from continuity import Continuity,telemetry_state,CORE
from domain import display_temperature,summarise,regular_report
NOW=datetime(2026,11,6,5,48,tzinfo=timezone.utc)

def inputs(temp=21,trend=-.5):
    states={e:{'state':str(value),'last_reported':iso(NOW),'last_changed':iso(NOW-timedelta(hours=8)),'attributes':{}} for e,value in [(SALON,temp),(CO,30),*[(e,29 if 'wody' in e else 47) for e in CORE if e!=CO]]}
    states[MODE]={'state':'unavailable','last_reported':iso(NOW),'attributes':{'restored':True}}
    return dict(states=states,temperature_quality={'value_C':temp,'status':'stable_confirmed','usable_for_recommendation':True,'last_confirmed_report_at':iso(NOW-timedelta(seconds=10)),'ha_last_reported':iso(NOW-timedelta(hours=3))},trends={'3':trend,'6':-.5,'12':-.5},trend_details={'source':'hourly_statistics','age_minutes':30},forecast=[{'datetime':iso(NOW+timedelta(hours=i)),'temperature':7 if i<5 else 1 if i<15 else -.2,'precipitation':0,'wind_speed':4} for i in range(48)],forecast_errors=[],forecast_fetched=iso(NOW),now=NOW,pv={'balance_verified':True,'surplus_W':0,'battery_discharge_W':1500,'soc_percent':23},prefs=DEFAULTS,execution_blockers=['Test: physical executor disabled'])

class ComfortTests(unittest.TestCase):
    def test_user_case_and_independent_four_layers(self):
        a=assess(**inputs());self.assertEqual(a['comfort']['state'],'below_target');self.assertEqual(a['comfort']['urgency'],'high');self.assertEqual(a['comfort']['deviation_C'],-1.0)
        self.assertEqual(a['comfort']['trend_direction'],'falling');self.assertFalse(a['blocking']['temperature_analysis']);self.assertFalse(a['blocking']['forecast'])
        self.assertIn('21,0',a['comfort']['text']);self.assertIn('1,0',a['comfort']['text']);self.assertIn('kontrola',a['comfort']['heating_assessment'])
        self.assertEqual(a['conditional_suggestion']['kind'],'conditional_increase_review');self.assertIsNone(a['conditional_suggestion']['delta_C']);self.assertFalse(a['execution']['enabled']);self.assertFalse(a['conditional_suggestion']['approvable'])
        self.assertEqual(a['observations']['trends']['values_C'],{'3':-.5,'6':-.5,'12':-.5});self.assertNotIn('trend_total_C',a)
    def test_below_rising_in_band_and_overheating(self):
        cases=[(21,.5,'below_target','observe_recovery'),(22.5,0,'comfort_ok','none'),(23,.5,'above_target','review_overheating'),(22.5,-.5,'at_risk','review_before_evening')]
        for temp,trend,state,suggestion in cases:
            with self.subTest(temp=temp,trend=trend):
                a=assess(**inputs(temp,trend));self.assertEqual(a['comfort']['state'],state);self.assertEqual(a['conditional_suggestion']['kind'],suggestion);self.assertFalse(a['execution']['enabled']);self.assertIsNone(a['evening_risk']['probability_percent']);self.assertIsNone(a['evening_risk']['temperature_prediction_C'])
    def test_missing_stale_and_confirmed_identical_temperature(self):
        for state,usable in [('fresh',True),('stable_confirmed',True),('stale',False),('unavailable',False),('uncertain',False)]:
            x=inputs();x['temperature_quality'].update(status=state,usable_for_recommendation=usable);x['last_good']={'value_C':21,'reported_at':iso(NOW-timedelta(hours=6))};a=assess(**x)
            with self.subTest(state=state):self.assertEqual(a['comfort']['state']=='insufficient_data',not usable);self.assertEqual(bool(a['blocking']['temperature_analysis']),not usable)
            if not usable:self.assertIsNone(a['comfort']['deviation_C']);self.assertEqual(a['observations']['room']['last_good']['value_C'],21)
    def test_forecast_missing_and_cooling_without_future_leakage(self):
        a=assess(**inputs());self.assertTrue(a['observations']['weather']['cooling_next18h']);self.assertTrue(a['observations']['weather']['frost_risk'])
        for replacement in [[],[{'datetime':iso(NOW-timedelta(hours=2)),'temperature':-15}]]:
            x=inputs();x['forecast']=replacement;a=assess(**x);self.assertEqual(a['comfort']['state'],'below_target');self.assertTrue(a['blocking']['forecast']);self.assertFalse(a['observations']['weather']['cold_next24h']);self.assertNotEqual(a['conditional_suggestion']['kind'],'conditional_increase_review')
        x=inputs();x['forecast_errors']=['Stara prognoza'];a=assess(**x);self.assertTrue(a['blocking']['forecast']);self.assertFalse(a['blocking']['temperature_analysis'])
    def test_pv_affects_timing_not_size_and_tcl_is_not_room_reference(self):
        for surplus,verified in [(0,True),(1500,True),(1500,False)]:
            x=inputs();x['pv'].update(surplus_W=surplus,balance_verified=verified);a=assess(**x)
            with self.subTest(surplus=surplus,verified=verified):self.assertIsNone(a['conditional_suggestion']['delta_C']);self.assertEqual('Potwierdzona nadwyżka' in a['energy_text'],verified and surplus>50)
        x=inputs();x['states']['climate.klima_tcl_dfcgfhfaaae_climate']={'state':'heat','last_reported':iso(NOW),'attributes':{'hvac_action':'heating','current_temperature':28}};a=assess(**x);self.assertEqual(a['observations']['room']['value_C'],21);self.assertIn('czynnik',a['tcl_note'])
    def test_missing_history_does_not_invent_trend(self):
        x=inputs();x['trends']={'3':None,'6':None,'12':None};a=assess(**x);self.assertEqual(a['comfort']['state'],'below_target');self.assertEqual(a['comfort']['trend_direction'],'unknown');self.assertNotEqual(a['conditional_suggestion']['kind'],'conditional_increase_review')
    def test_mode_compressor_and_setpoint_scenarios(self):
        for frequency in [0,47]:
            x=inputs();x['states']['sensor.pompa_rotenso_czestotliwosc_sprezarki']['state']=str(frequency);a=assess(**x);self.assertEqual(a['observations']['active_circuit']['value'],'unknown');self.assertFalse(a['execution']['enabled'])
        for mode in ['co','cwu','standby']:
            x=inputs();x['active_mode_evidence']={'mode':mode,'verified':True,'semantic':'active_circuit','source':'verified-manufacturer-cycle-fixture','reported_at':iso(NOW)};a=assess(**x)
            with self.subTest(mode=mode):self.assertEqual(a['observations']['active_circuit']['value'],mode);self.assertFalse(a['execution']['enabled'])
            if mode=='cwu':self.assertNotEqual(a['conditional_suggestion']['kind'],'conditional_increase_review')
        for value in ['unavailable','30']:
            x=inputs();x['states'][CO]['state']=value;x['states'][CO]['last_reported']=iso(NOW-timedelta(hours=3));a=assess(**x);self.assertEqual(a['comfort']['state'],'below_target');self.assertTrue(any('nastawy' in s for s in a['blocking']['correction']))
        x=inputs();x['states'][MODE]={'state':'heat','last_reported':iso(NOW),'attributes':{}};a=assess(**x);self.assertEqual(a['observations']['active_circuit']['value'],'unknown')
    def test_recent_possible_changes_prevent_stacking(self):
        for delta in [.5,1,-.5,-1]:
            x=inputs();x['change_context']={'at':iso(NOW-timedelta(minutes=30)),'from_C':30,'to_C':30+delta,'origin':'authenticated_or_external_command_fixture'};a=assess(**x)
            self.assertNotEqual(a['conditional_suggestion']['kind'],'conditional_increase_review');self.assertIsNone(a['conditional_suggestion']['delta_C']);self.assertLessEqual(a['conditional_suggestion']['max_single_step_C'],1)
        x=inputs();x['change_context']={'at':iso(NOW-timedelta(hours=8))};self.assertEqual(assess(**x)['conditional_suggestion']['kind'],'conditional_increase_review')
    def test_journal_dedup_cooldown_schedule_and_no_executor_bypass(self):
        from test_engine import FakeHA,good_states
        with tempfile.TemporaryDirectory() as directory:
            store=Store(Path(directory)/'db.sqlite3');journal=AdviceJournal(store);a=assess(**inputs());first=journal.record(a,NOW);self.assertIsNotNone(first)
            for minutes in [1,15,90,180]:self.assertIsNone(AdviceJournal(store).record(a,NOW+timedelta(minutes=minutes)))
            changed=assess(**inputs(23,.5));self.assertIsNone(journal.record(changed,NOW+timedelta(minutes=30)));self.assertIsNotNone(journal.record(changed,NOW+timedelta(hours=2)))
            self.assertIsNotNone(journal.record(a,NOW,'07:00'));self.assertIsNone(AdviceJournal(store).record(a,NOW+timedelta(minutes=1),'07:00'))
            api=FakeHA();api.data=good_states();engine=Engine(store,api,dict(execution_enabled=True,safe_range_approved=True,safe_min_C=25,safe_max_C=35,max_delta_C=1,conflict_resolution_approved=True))
            result=engine.approve(first['entry_id'],'user',NOW);self.assertFalse(result['ok']);self.assertFalse(api.calls);self.assertFalse(engine.pending())
            store.close()
    def test_old_approval_and_service_adapter_are_unchanged(self):
        import hashlib
        root=Path(__file__).resolve().parents[1];expected=json.loads((root/'test-fixtures/v024-handler-hashes.json').read_text(encoding='utf-8'))
        for key,sha in expected.items():
            file,cls,name=key.split('|');text=(root/'src'/file).read_text(encoding='utf-8');tree=ast.parse(text);c=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name==cls);node=next(n for n in c.body if isinstance(n,ast.FunctionDef) and n.name==name)
            self.assertEqual(hashlib.sha256(ast.get_source_segment(text,node).encode()).hexdigest(),sha)

class ContinuityTests(unittest.TestCase):
    def test_worker_gap_api_and_unavailable_are_different(self):
        c=Continuity(session='A');c.observe(NOW,True,'unavailable');c.observe(NOW+timedelta(minutes=1),True,'unavailable');self.assertEqual(c.summary(NOW)['totals_seconds']['telemetry_unavailable'],60)
        c.observe(NOW+timedelta(minutes=2),False);c.observe(NOW+timedelta(minutes=3),False);self.assertEqual(c.summary(NOW)['totals_seconds']['api_unavailable'],60)
        restarted=Continuity(json.loads(json.dumps(c.saved)),session='B');s=restarted.observe(NOW+timedelta(days=3),True,'unavailable');self.assertGreater(s['totals_seconds']['unobserved'],2*86400);self.assertEqual(s['totals_seconds']['telemetry_unavailable'],60);self.assertIsNone(s['backend_outage_seconds'])
    def test_missing_mode_is_not_full_telemetry_outage(self):
        x=inputs();self.assertEqual(telemetry_state(x['states'],NOW),'available')
        del x['states'][CO];self.assertEqual(telemetry_state(x['states'],NOW),'missing_or_stale')
        for e in CORE:x['states'][e]={'state':'unavailable','attributes':{}}
        self.assertEqual(telemetry_state(x['states'],NOW),'unavailable')
    def test_possible_setpoint_change_survives_restart_without_manual_claim(self):
        c=Continuity(session='A');co=inputs()['states'][CO];c.observe(NOW,True,'available',co);co={**co,'state':'31'};c.observe(NOW+timedelta(minutes=1),True,'available',co)
        s=Continuity(json.loads(json.dumps(c.saved)),session='B');self.assertEqual(s.saved['last_co_change']['to_C'],31);self.assertIn('not_proof_of_manual',s.saved['last_co_change']['origin'])
    def test_backward_clock_and_daily_retention(self):
        c=Continuity(session='A');c.observe(NOW,True,'available');c.observe(NOW-timedelta(seconds=20),True,'available');self.assertIn('clock_warning',c.saved);self.assertTrue(all(v>=0 for v in c.saved['totals_seconds'].values()))
        c.observe(NOW+timedelta(days=30),True,'available');self.assertLessEqual(len(c.saved['daily']),14)

class PresentationTests(unittest.TestCase):
    def test_negative_zero_only_changes_display_not_frost_analysis(self):
        self.assertEqual(display_temperature(-.2),'0');self.assertEqual(display_temperature(-0.0),'0');self.assertEqual(display_temperature(-.6),'-1')
        rows=[{'datetime':iso(NOW+timedelta(hours=i)),'temperature':-.2,'precipitation':0,'wind_speed':1} for i in range(48)];summary=summarise(rows,NOW,NOW+timedelta(hours=12));self.assertTrue(summary['frost_risk']);self.assertEqual(summary['temperature_min_C'],-.2)
        report=regular_report(rows,'morning',NOW);self.assertNotIn('-0',report['text']);self.assertIn('oszronienie',report['text']);self.assertIn('Brak potwierdzenia oblodzenia',report['text'])

if __name__=='__main__':unittest.main()
