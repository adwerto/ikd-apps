import unittest,tempfile,sys,json,sqlite3,hashlib,os,shutil,time,socket,subprocess,urllib.request,signal
from pathlib import Path
from contextlib import closing
from unittest.mock import patch
from datetime import datetime,timezone
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
import managed
from engine import Store,DEFAULTS

class MigrationTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        self.legacy=self.root/'legacy';self.data=self.root/'data';self.export=self.root/'export';self.gate=self.legacy/'migration-v023';self.gate.mkdir(parents=True)
        self.policy={'execution_enabled':False,'safe_range_approved':False,'safe_min_C':None,'safe_max_C':None,'max_delta_C':1}
        (self.gate/'policy.json').write_text(json.dumps(self.policy));(self.gate/'audit.json').write_text('{}')
        self.env=patch.dict(os.environ,{'SUPERVISOR_TOKEN':'test-only'});self.env.start()
        s=Store(self.gate/'archive.final.sqlite3');s.add('prefs','system','new',{'kind':'preferences','preferences':DEFAULTS},datetime.now(timezone.utc));s.close()
        with closing(sqlite3.connect(self.gate/'archive.final.sqlite3')) as db:count,h=managed.records_digest(db)
        self.meta={'ready':True,'sha256':managed.digest(self.gate/'archive.final.sqlite3'),'events':count,'records_sha256':h}
        (self.gate/'cutover.json').write_text(json.dumps(self.meta))
    def tearDown(self):self.env.stop();self.temp.cleanup()
    def test_copy_preserves_all_rows_and_preferences(self):
        result=managed.prepare_data(self.legacy,self.data,self.export);self.assertTrue(result['imported']);self.assertEqual(managed.digest(self.data/'archive.sqlite3'),self.meta['sha256'])
        with closing(sqlite3.connect(self.data/'archive.sqlite3')) as db:self.assertEqual(managed.records_digest(db),(self.meta['events'],self.meta['records_sha256']))
    def test_restart_never_overwrites_newer_database(self):
        managed.prepare_data(self.legacy,self.data,self.export);s=Store(self.data/'archive.sqlite3');s.add('new','system','new',{'kind':'sample','temperature':23},datetime.now(timezone.utc));s.close();h=managed.digest(self.data/'archive.sqlite3')
        self.assertFalse(managed.prepare_data(self.legacy,self.data,self.export)['imported']);self.assertEqual(h,managed.digest(self.data/'archive.sqlite3'))
    def test_missing_gate_never_creates_empty_database(self):
        (self.gate/'cutover.json').unlink()
        with self.assertRaises(RuntimeError):managed.prepare_data(self.legacy,self.data,self.export)
        self.assertFalse((self.data/'archive.sqlite3').exists())
    def test_unverified_existing_database_is_not_accepted(self):
        self.data.mkdir();s=Store(self.data/'archive.sqlite3');s.close()
        with self.assertRaises(RuntimeError):managed.prepare_data(self.legacy,self.data,self.export)
    def test_missing_token_fails_without_data_writes(self):
        with patch.dict(os.environ,{},clear=True):
            with self.assertRaises(RuntimeError):managed.prepare_data(self.legacy,self.data,self.export)
        self.assertFalse(self.data.exists())
    def test_wrong_backup_hash_fails_closed(self):
        self.meta['sha256']='wrong';(self.gate/'cutover.json').write_text(json.dumps(self.meta))
        with self.assertRaises(AssertionError):managed.prepare_data(self.legacy,self.data,self.export)
        self.assertFalse(self.data.exists())
    def test_unsafe_policy_fails_closed(self):
        for key,value in [('execution_enabled',True),('safe_range_approved',True),('safe_min_C',20),('max_delta_C',2)]:
            with self.subTest(key=key):
                bad={**self.policy,key:value};(self.gate/'policy.json').write_text(json.dumps(bad))
                with self.assertRaises(AssertionError):managed.prepare_data(self.legacy,self.data,self.export)
    def test_export_is_consistent_backup_not_second_writer(self):
        managed.prepare_data(self.legacy,self.data,self.export);managed.export_snapshot(self.data,self.export)
        with closing(sqlite3.connect(self.export/'archive.latest.sqlite3')) as db:self.assertEqual(managed.records_digest(db),(self.meta['events'],self.meta['records_sha256']))
    def test_health_requires_real_loop_progress_and_process_identity(self):
        self.data.mkdir();h={'pid':42,'at':datetime.now(timezone.utc).isoformat(),'cycle_sequence':1,'api_connected':False,'ha_connected':False};(self.data/'heartbeat.json').write_text(json.dumps(h))
        with patch.object(managed.os,'kill'),patch.object(Path,'read_bytes',return_value=b'python\0'+str(Path('/opt/ikd/runtime.py')).encode()+b'\0'):
            self.assertTrue(managed.healthy(self.data,Path('/opt/ikd/runtime.py')))
            self.assertFalse(managed.healthy(self.data,Path('/wrong/runtime.py')))
            self.assertFalse(managed.healthy(self.data,Path('/opt/ikd/runtime.py'),now=datetime.now(timezone.utc).timestamp()+300))
            h['cycle_sequence']=0;(self.data/'heartbeat.json').write_text(json.dumps(h));self.assertFalse(managed.healthy(self.data,Path('/opt/ikd/runtime.py')))
            h['cycle_sequence']=1;managed._progress.clear()
            first=datetime.now(timezone.utc).timestamp();h['at']=datetime.fromtimestamp(first,timezone.utc).isoformat();(self.data/'heartbeat.json').write_text(json.dumps(h))
            with patch.object(managed.time,'monotonic',return_value=1000):self.assertTrue(managed.healthy(self.data,Path('/opt/ikd/runtime.py'),now=first))
            h['at']=datetime.fromtimestamp(first+300,timezone.utc).isoformat();(self.data/'heartbeat.json').write_text(json.dumps(h))
            with patch.object(managed.time,'monotonic',return_value=1300):self.assertFalse(managed.healthy(self.data,Path('/opt/ikd/runtime.py'),now=first+300))
            h['cycle_sequence']=2;h['api_connected']=True;h['last_successful_cycle']=None;(self.data/'heartbeat.json').write_text(json.dumps(h));self.assertFalse(managed.healthy(self.data,Path('/opt/ikd/runtime.py'),now=first+300))
    def test_new_manifest_has_no_ha_configuration_write(self):
        folder=Path(__file__).resolve().parents[1]/'managed-app';text=(folder/'config.yaml').read_text(encoding='utf-8')
        self.assertIn('path: /legacy\n    read_only: true',text);self.assertNotIn('hassio_api: true',text);self.assertNotIn('host_network: true',text);self.assertNotIn('\nports:',text)
        docker=(folder/'Dockerfile').read_text(encoding='utf-8');self.assertIn('@sha256:',docker);self.assertIn('io.hass.type="app"',docker)
    @unittest.skipIf(os.name=='nt','Real Linux processes/signals; runs in isolated Linux fixture')
    def test_real_launcher_restart_sigterm_and_shared_leases(self):
        code=self.root/'code';code.mkdir();shutil.copy2(Path(managed.__file__),code/'managed.py');shutil.copy2(Path(managed.__file__).parent/'lifecycle.py',code/'lifecycle.py')
        shutil.copy2(Path(managed.__file__).parent/'repository_migration.py',code/'repository_migration.py')
        managed.prepare_data(self.legacy,self.data,self.export)
        (self.data/'site.json').write_text(json.dumps({'thermostat_ieee':'0x0000000000000001','rotenso_device_id':'exampledevice0001'}))
        config=self.root/'config';config.mkdir();shutil.copytree(self.legacy,config/'ikd_v020')
        for name in ['worker.lock','supervisor.lock']:(config/'ikd_v020'/name).touch()
        fake='''import os,json,time,signal,sqlite3,uuid
from pathlib import Path
from datetime import datetime,timezone
root=Path(os.environ['IKD_DATA_DIR']);running=True
def stop(*_):
 global running
 running=False
signal.signal(signal.SIGTERM,stop)
db=sqlite3.connect(root/'archive.sqlite3');u=str(uuid.uuid4());db.execute('INSERT INTO events(id,entry_id,time,category,status,payload) VALUES(?,?,?,?,?,?)',(u,u,datetime.now(timezone.utc).isoformat(),'system','new','{"kind":"test_sample"}'));db.commit()
n=0
while running:
 n+=1;temp=root/'fake.tmp';temp.write_text(json.dumps({'at':datetime.now(timezone.utc).isoformat(),'pid':os.getpid(),'run_id':os.environ.get('IKD_RUN_ID'),'loop_monotonic':time.monotonic(),'cycle_sequence':n,'api_connected':False,'ha_connected':False}));temp.replace(root/'heartbeat.json');time.sleep(.05)
db.close();(root/'fake-stopped').write_text('SIGTERM')
'''
        (code/'runtime.py').write_text(fake)
        with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
        env={**os.environ,'IKD_DATA_DIR':str(self.data),'IKD_CONFIG_DIR':str(config),'IKD_EXPORT_DIR':str(self.export),'IKD_HEALTH_BIND':'127.0.0.1','IKD_HEALTH_PORT':str(port),'SUPERVISOR_TOKEN':'test-only'}
        with open(self.root/'launcher.log','wb') as log:
            manager=subprocess.Popen([sys.executable,str(code/'managed.py')],env=env,stdout=log,stderr=log,stdin=subprocess.PIPE,text=True)
            try:
                def wait_healthy(excluding=None):
                    for _ in range(160):
                        self.assertIsNone(manager.poll(),(self.root/'launcher.log').read_text())
                        try:
                            with urllib.request.urlopen(f'http://127.0.0.1:{port}/health',timeout=.2) as response:good=response.status==200
                            h=json.loads((self.data/'heartbeat.json').read_text())
                            launch=json.loads((self.export/'manager-state.json').read_text())
                            if good and h['pid']!=excluding and launch['manager_pid']==manager.pid and launch['worker_pid']==h['pid'] and launch['run_id']==h.get('run_id') and h.get('cycle_sequence',0)>=1:return h['pid']
                        except (OSError,ValueError):pass
                        time.sleep(.05)
                    self.fail('Managed fixture did not recover')
                pid=wait_healthy()
                with urllib.request.urlopen(f'http://127.0.0.1:{port}/diagnostics?prefix=1',timeout=2) as response:diag=json.load(response)
                self.assertEqual(diag['worker_pids'],[pid]);self.assertEqual(diag['prefix_events'],1);self.assertEqual(diag['prefix_records_sha256'],self.meta['records_sha256']);self.assertFalse(diag['policy']['execution_enabled'])
                second=subprocess.run([sys.executable,str(code/'managed.py')],env=env,capture_output=True,timeout=5);self.assertEqual(second.returncode,73)
                self.assertEqual((Path('/proc')/str(pid)/'cmdline').read_bytes().split(b'\0')[1],str(code/'runtime.py').encode())
                os.kill(pid,signal.SIGKILL);new=wait_healthy(excluding=pid);self.assertNotEqual(new,pid)
                manager.stdin.write(json.dumps({'action':'test_worker_failure','confirm':'IKD_ONLY'})+'\n');manager.stdin.flush()
                third=wait_healthy(excluding=new);self.assertNotEqual(third,new);self.assertEqual(json.loads((self.export/'fault-test.json').read_text())['old_worker_pid'],new)
                manager.terminate();manager.wait(timeout=8);self.assertEqual(manager.returncode,0)
                self.assertEqual((self.data/'fake-stopped').read_text(),'SIGTERM')
                meta=json.loads((self.export/'archive.latest.json').read_text());self.assertGreaterEqual(meta['events'],4)
                self.assertEqual(meta['sha256'],managed.digest(self.export/'archive.latest.sqlite3'))
                before_recovery=meta['events'];manager.stdin.close()
                (code/'fallback-v023').mkdir();(code/'fallback-v023/runtime.py').write_text(fake)
                (self.data.parent/'options.json').write_text(json.dumps({'recovery_mode':True}))
                manager=subprocess.Popen([sys.executable,str(code/'managed.py')],env=env,stdout=log,stderr=log,stdin=subprocess.PIPE,text=True)
                recovered=wait_healthy()
                self.assertEqual((Path('/proc')/str(recovered)/'cmdline').read_bytes().split(b'\0')[1],str(code/'fallback-v023/runtime.py').encode())
                with urllib.request.urlopen(f'http://127.0.0.1:{port}/diagnostics?prefix=1',timeout=2) as response:diag=json.load(response)
                self.assertTrue(diag['recovery_mode']);self.assertGreater(diag['events'],before_recovery);self.assertEqual(diag['prefix_records_sha256'],self.meta['records_sha256'])
                manager.terminate();manager.wait(timeout=8)
            finally:
                if manager.poll() is None:manager.terminate();manager.wait(timeout=8)
                manager.stdin.close()

@unittest.skipIf(os.name=='nt','Kernel flock test runs on Linux only; not a Windows simulation')
class KernelLeaseTests(unittest.TestCase):
    def test_readonly_cross_process_lock(self):
        import subprocess
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'lock';p.touch();lease=managed.acquire_lease(p)
            script='import fcntl,sys;f=open(sys.argv[1],"rb");fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)'
            result=subprocess.run([sys.executable,'-c',script,str(p)],capture_output=True);self.assertNotEqual(result.returncode,0);lease.close()
            result=subprocess.run([sys.executable,'-c',script,str(p)],capture_output=True);self.assertEqual(result.returncode,0)
if __name__=='__main__':unittest.main()
