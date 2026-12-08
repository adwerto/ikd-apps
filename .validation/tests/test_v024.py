import unittest,sys,copy
from pathlib import Path
from datetime import datetime,timedelta,timezone
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from quality import TemperatureQuality,IEEE
from energy import energy_quality,IDS
from engine import iso

class TemperatureEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.now=datetime(2026,11,5,8,tzinfo=timezone.utc)
        self.ha={'state':'22','last_changed':iso(self.now-timedelta(hours=6)),'last_updated':iso(self.now-timedelta(hours=6)),'last_reported':iso(self.now-timedelta(hours=6))}
    def report(self,value=22,at=None,**extras):
        return {'schema':1,'ieee':IEEE,'kind':'temperature_report','provenance':'zigbee_tuya_dp16','temperature_C':value,'raw_dp':16,'raw_type':2,'reported_at':iso(at or self.now),'session':'A','sequence':1,**extras}
    def test_unchanged_value_real_report_and_worker_restart(self):
        q=TemperatureQuality();q.ingest(self.report(at=self.now-timedelta(minutes=2)),self.now);q.ingest(self.report(at=self.now-timedelta(minutes=1)),self.now)
        r=q.evaluate(self.ha,self.now,True);self.assertEqual(r['status'],'stable_confirmed');self.assertTrue(r['usable_for_recommendation']);self.assertEqual(r['report_age_seconds'],60)
        self.assertEqual(TemperatureQuality(q.saved).evaluate(self.ha,self.now,True),r)
    def test_contact_and_retained_cannot_refresh_old_report(self):
        q=TemperatureQuality();q.ingest(self.report(at=self.now-timedelta(hours=5)),self.now,retained=True)
        q.ingest({'schema':1,'ieee':IEEE,'kind':'device_contact','contact_at':iso(self.now)},self.now)
        self.assertEqual(q.evaluate(self.ha,self.now,True)['status'],'stale')
        self.assertFalse(q.ingest(self.report(at=self.now-timedelta(hours=5)),self.now,retained=True))
        self.assertEqual(q.evaluate(self.ha,self.now,True)['report_age_seconds'],18000)
    def test_uncertain_missing_timestamp_wrong_source_and_future(self):
        q=TemperatureQuality();self.assertEqual(q.evaluate(self.ha,self.now)['status'],'uncertain')
        for report in [self.report(reported_at=None),self.report(provenance='cached_json'),self.report(ieee='other'),self.report(at=self.now+timedelta(minutes=1)),self.report(value=float('nan'))]:
            with self.subTest(report=report):self.assertFalse(q.ingest(report,self.now))
        self.assertFalse(q.evaluate(self.ha,self.now)['usable_for_recommendation'])
    def test_offline_reconnect_half_degree_and_quarantine(self):
        q=TemperatureQuality();q.ingest(self.report(at=self.now-timedelta(minutes=2)),self.now)
        self.assertEqual(q.evaluate(self.ha,self.now,False)['status'],'unavailable')
        q.ingest(self.report(value=22.5,at=self.now-timedelta(minutes=1)),self.now)
        self.assertEqual(q.evaluate({**self.ha,'state':'22.5'},self.now,True)['status'],'fresh')
        q.ingest(self.report(value=28),self.now)
        self.assertEqual(q.evaluate({**self.ha,'state':'28'},self.now,True)['status'],'uncertain')
        q.ingest(self.report(value=28,at=self.now+timedelta(minutes=2)),self.now+timedelta(minutes=2))
        self.assertTrue(q.evaluate({**self.ha,'state':'28'},self.now+timedelta(minutes=2),True)['usable_for_recommendation'])
    def test_retained_evidence_before_final_subscription_ack(self):
        import runtime,tempfile,json,threading
        from types import SimpleNamespace
        from unittest.mock import patch
        worker=runtime.Worker.__new__(runtime.Worker);worker.engine=SimpleNamespace(lock=threading.RLock());worker.temperature_quality=TemperatureQuality();worker.bridge_online=None
        message={'type':'event','id':3,'event':{'payload':json.dumps(self.report(at=self.now-timedelta(minutes=5))),'retain':True}}
        with tempfile.TemporaryDirectory() as directory,patch.object(runtime,'ROOT',Path(directory)),patch.object(runtime,'utc',return_value=self.now):
            self.assertTrue(worker.handle_mqtt_evidence(message));self.assertTrue((Path(directory)/'temperature-quality.json').exists())
            worker.handle_mqtt_evidence({'type':'event','id':5,'event':{'payload':'{"state":"online"}'}})
            quality=worker.temperature_quality.evaluate(self.ha,self.now,worker.bridge_online)
            self.assertTrue(quality['usable_for_recommendation']);self.assertEqual(quality['report_age_seconds'],300)
            self.assertEqual(quality['ha_last_reported'],self.ha['last_reported'])

class EnergyEvidenceTests(unittest.TestCase):
    def setUp(self):self.now=datetime(2026,11,5,8,tzinfo=timezone.utc)
    def states(self,pv=5000,load=2000,grid=-2000,battery=-1000,soc=70):
        return {IDS[k]:{'state':str(v),'last_reported':iso(self.now),'attributes':{'unit_of_measurement':'%' if k=='soc' else 'W'}} for k,v in dict(pv=pv,load=load,grid=grid,battery=battery,soc=soc).items()}
    def test_balanced_solar_charge_export_and_import_discharge(self):
        for fields,surplus,flow in [({},2000,'export_W'),({'pv':500,'load':2000,'grid':500,'battery':1000},0,'import_W'),({'pv':5000,'load':2000,'grid':-4000,'battery':1000},0,'export_W'),({'pv':1000,'load':2000,'grid':1500,'battery':-500},0,'import_W')]:
            with self.subTest(fields=fields):
                q=energy_quality(self.states(**fields),self.now,signs_verified=True);self.assertTrue(q['balance_verified']);self.assertEqual(q['surplus_W'],surplus);self.assertGreater(q[flow],0)
    def test_incomplete_stale_skew_units_reverse_sign_and_uncertain_balance(self):
        base=self.states();kw=copy.deepcopy(base)
        for k in ['pv','load','grid','battery']:kw[IDS[k]]['state']=str(float(kw[IDS[k]]['state'])/1000);kw[IDS[k]]['attributes']['unit_of_measurement']='kW'
        self.assertEqual(energy_quality(kw,self.now,signs_verified=True)['surplus_W'],2000)
        missing=copy.deepcopy(base);missing.pop(IDS['soc'])
        skew=copy.deepcopy(base);skew[IDS['grid']]['last_reported']=iso(self.now-timedelta(seconds=25))
        stale=copy.deepcopy(base);stale[IDS['pv']]['last_reported']=iso(self.now-timedelta(hours=1))
        wrongunit=copy.deepcopy(base);wrongunit[IDS['battery']]['attributes']['unit_of_measurement']='A'
        reverse=self.states(grid=2000)
        for states,signs in [(missing,True),(skew,True),(stale,True),(wrongunit,True),(reverse,True),(base,False)]:
            with self.subTest(states=states,signs=signs):
                q=energy_quality(states,self.now,signs_verified=signs);self.assertFalse(q['balance_verified']);self.assertEqual(q['surplus_W'],0)
        self.assertNotIn('Potwierdzony eksport',energy_quality(self.states(pv=200,load=2000,grid=1800,battery=0),self.now,signs_verified=True)['flow_label'])

class DiagnosticRetentionTests(unittest.TestCase):
    def test_new_technical_journal_has_age_and_count_limits(self):
        import tempfile,json
        from health import append_diagnostic
        now=datetime(2026,11,5,8,tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'quality.json';archive=Path(directory)/'archive.sqlite3';archive.write_bytes(b'existing history must stay byte identical')
            path.write_text(json.dumps([{'at':iso(now-timedelta(days=15)),'kind':'expired'},{'at':iso(now-timedelta(days=2)),'kind':'valid'},{'at':'invalid'},{'at':iso(now+timedelta(days=1)),'kind':'future'}]))
            append_diagnostic(path,{'kind':'new'},now)
            self.assertEqual([x['kind'] for x in json.loads(path.read_text())],['valid','new'])
            path.write_text(json.dumps([{'at':iso(now),'index':n} for n in range(2048)]))
            append_diagnostic(path,{'index':2048},now)
            rows=json.loads(path.read_text());self.assertEqual(len(rows),2048);self.assertEqual(rows[0]['index'],1);self.assertEqual(rows[-1]['index'],2048)
            self.assertEqual(archive.read_bytes(),b'existing history must stay byte identical')

class PhysicalBoundaryTests(unittest.TestCase):
    def test_production_adapter_cannot_send_co_command(self):
        import runtime
        from unittest.mock import Mock
        api=runtime.HA.__new__(runtime.HA);api.service=Mock(side_effect=AssertionError('A live service must not be called'))
        with self.assertRaises(PermissionError):api.set_co(30)
        api.service.assert_not_called()
        import subprocess
        folder=Path(__file__).resolve().parents[1]/'managed-app/src/fallback-v023'
        script="from runtime import HA; a=HA.__new__(HA); a.service=lambda *x: (_ for _ in ()).throw(AssertionError('Live call'));\ntry:a.set_co(30)\nexcept PermissionError:print('blocked')"
        result=subprocess.run([sys.executable,'-c',script],cwd=folder,capture_output=True,text=True,timeout=5)
        self.assertEqual(result.returncode,0,result.stderr);self.assertIn('blocked',result.stdout)

if __name__=='__main__':unittest.main()
