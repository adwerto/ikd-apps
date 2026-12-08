"""Managed App launcher. Writes only private /data and its own public /config.

Legacy configuration is mounted read-only. Existing kernel locks are shared across
containers, so PID namespaces are never used to infer ownership of legacy PIDs.
"""
import os,sys,json,sqlite3,hashlib,shutil,time,signal,subprocess,threading,logging,platform,uuid
from pathlib import Path
from contextlib import closing
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from datetime import datetime,timezone
from lifecycle import LoopWatch
LOG=logging.getLogger('ikd.app')
_progress={}
_progress_lock=threading.Lock()

def digest(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def records_digest(connection,limit=None):
    cursor=connection.execute('SELECT * FROM events ORDER BY seq'+(' LIMIT ?' if limit is not None else ''), (limit,) if limit is not None else ())
    h=hashlib.sha256();count=0
    for row in cursor:h.update((json.dumps(row,ensure_ascii=False,separators=(',',':'))+'\n').encode());count+=1
    return count,h.hexdigest()

def validate_policy(policy):
    assert policy['execution_enabled'] is False and policy['safe_range_approved'] is False
    assert policy['safe_min_C'] is None and policy['safe_max_C'] is None and policy['max_delta_C']==1

def prepare_data(legacy,data,export):
    """Only imports a stopped-worker snapshot with explicit, verified cutover gate."""
    legacy=Path(legacy);data=Path(data);export=Path(export)
    if not os.environ.get('SUPERVISOR_TOKEN'):raise RuntimeError('Missing Supervisor credential')
    destination=data/'archive.sqlite3'
    if destination.exists():
        # Existing production data always wins; never re-import an older snapshot.
        receipt=data/'migration.json'
        if not receipt.exists():raise RuntimeError('Existing database has no verified migration receipt')
        imported=json.loads(receipt.read_text())
        with closing(sqlite3.connect(destination)) as db:
            assert db.execute('PRAGMA integrity_check').fetchone()[0]=='ok'
            count,prefix_hash=records_digest(db,imported['events'])
            assert count==imported['events'] and prefix_hash==imported['records_sha256']
        validate_policy(json.loads((data/'policy.json').read_text()))
        return {'imported':False,'database':str(destination)}
    gate=legacy/'migration-v023/cutover.json'
    if not gate.exists():raise RuntimeError('Cutover gate missing; old worker must be stopped first')
    meta=json.loads(gate.read_text());assert meta.get('ready') is True
    snapshot=gate.parent/'archive.final.sqlite3'
    assert snapshot.exists() and digest(snapshot)==meta['sha256']
    with closing(sqlite3.connect('file:'+str(snapshot)+'?mode=ro&immutable=1',uri=True)) as db:
        assert db.execute('PRAGMA integrity_check').fetchone()[0]=='ok'
        count,rows_hash=records_digest(db)
        assert count==meta['events'] and rows_hash==meta['records_sha256']
    policy=json.loads((gate.parent/'policy.json').read_text());validate_policy(policy)
    assert all((gate.parent/n).exists() for n in ['policy.json','audit.json'])
    data.mkdir(parents=True,exist_ok=True);export.mkdir(parents=True,exist_ok=True)
    temp=data/'archive.import.tmp';shutil.copyfile(snapshot,temp)
    assert digest(temp)==meta['sha256']
    for name in ['policy.json','audit.json']:shutil.copyfile(gate.parent/name,data/name)
    temp.replace(destination)
    result=dict(imported=True,source_sha256=meta['sha256'],events=count,records_sha256=rows_hash)
    (data/'migration.json').write_text(json.dumps(result));(export/'migration.json').write_text(json.dumps(result))
    return result

def acquire_lease(path):
    import fcntl
    # flock LOCK_EX works with a read-only descriptor. The shared inode is unchanged.
    fd=open(path,'rb')
    try:fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
    except BaseException:fd.close();raise
    return fd

def healthy(root,runtime,now=None):
    try:
        h=json.loads((Path(root)/'heartbeat.json').read_text());pid=h['pid']
        if not isinstance(pid,int) or pid<=1 or h.get('cycle_sequence',0)<1:return False
        stamp=datetime.fromisoformat(h['at'].replace('Z','+00:00')).timestamp()
        current=time.time() if now is None else now
        if not 0<=current-stamp<=240:return False
        if h.get('api_connected') is True:
            success=h.get('last_successful_cycle')
            if not success or not 0<=current-datetime.fromisoformat(success.replace('Z','+00:00')).timestamp()<=240:return False
        os.kill(pid,0)
        args=(Path('/proc')/str(pid)/'cmdline').read_bytes().split(b'\0')
        if args[1:2]!=[str(runtime).encode()]:return False
        key=(str(runtime),pid);sequence=h['cycle_sequence'];clock=time.monotonic()
        with _progress_lock:
            previous=_progress.get(key)
            if previous and (sequence<previous[0] or sequence==previous[0] and clock-previous[1]>240):return False
            if previous is None or sequence>previous[0]:_progress[key]=(sequence,clock)
            for old in list(_progress):
                if old!=key and clock-_progress[old][1]>480:_progress.pop(old,None)
        return True
    except (OSError,ValueError,TypeError,KeyError):return False

def export_snapshot(data,export):
    source=sqlite3.connect(Path(data)/'archive.sqlite3',timeout=15)
    temporary=Path(export)/'archive.latest.tmp';target=sqlite3.connect(temporary)
    try:
        source.backup(target);assert target.execute('PRAGMA integrity_check').fetchone()[0]=='ok'
    finally:target.close();source.close()
    temporary.replace(Path(export)/'archive.latest.sqlite3')
    with closing(sqlite3.connect(Path(export)/'archive.latest.sqlite3')) as check:
        count,rows_hash=records_digest(check)
    meta=dict(at=datetime.now(timezone.utc).isoformat(),events=count,records_sha256=rows_hash,sha256=digest(Path(export)/'archive.latest.sqlite3'))
    temporary_meta=Path(export)/'archive.latest.json.tmp';temporary_meta.write_text(json.dumps(meta));temporary_meta.replace(Path(export)/'archive.latest.json')
    if (Path(data)/'heating.sqlite3').exists():
        with closing(sqlite3.connect('file:'+str(Path(data)/'heating.sqlite3')+'?mode=ro',uri=True)) as src,closing(sqlite3.connect(Path(export)/'heating.latest.tmp')) as dst:src.backup(dst)
        (Path(export)/'heating.latest.tmp').replace(Path(export)/'heating.latest.sqlite3')

def run():
    logging.basicConfig(level=logging.INFO,format='%(asctime)s %(levelname)s %(message)s')
    source=Path(__file__).resolve().parent;data=Path(os.environ.get('IKD_DATA_DIR','/data/ikd'))
    config=Path(os.environ.get('IKD_CONFIG_DIR','/legacy'));legacy=config/'ikd_v020'
    export=Path(os.environ.get('IKD_EXPORT_DIR','/config'))
    options_path=data.parent/'options.json'
    options=json.loads(options_path.read_text()) if options_path.exists() else {}
    recovery_mode=options.get('recovery_mode') is True
    runtime=source/'fallback-v023/runtime.py' if recovery_mode else source/'runtime.py'
    if not os.environ.get('SUPERVISOR_TOKEN'):raise RuntimeError('Missing Supervisor credential')
    # Both leases survive a manager failure in its worker; no cross-namespace kills.
    leases=[]
    try:
        for name in ['supervisor.lock','worker.lock']:leases.append(acquire_lease(legacy/name))
    except BlockingIOError:
        for lease in leases:lease.close()
        LOG.error('Existing IKD instance holds a migration lease');return 73
    from repository_migration import import_data, site_environment
    if not (data/'archive.sqlite3').exists():import_data(export/'migration',data)
    os.environ.update(site_environment(data/'site.json'))
    prepare_data(legacy,data,export)
    export_snapshot(data,export)
    stopping=threading.Event();child=None;last_fault_test=0;watch=None
    def stdin_control():
        nonlocal last_fault_test
        for line in sys.stdin:
            try:
                request=json.loads(line)
                if request!={'action':'test_worker_failure','confirm':'IKD_ONLY'}:continue
                target=child
                if (last_fault_test and time.monotonic()-last_fault_test<300) or target is None or target.poll() is not None:continue
                validate_policy(json.loads((data/'policy.json').read_text()))
                # Popen identifies only our child in this PID namespace; never addresses a legacy PID.
                last_fault_test=time.monotonic();pid=target.pid
                (export/'fault-test.json').write_text(json.dumps({'at':datetime.now(timezone.utc).isoformat(),'old_worker_pid':pid,'action':'own_worker_kill','policy_execution_enabled':False}))
                LOG.warning('Operator test: terminating own worker pid=%s',pid);target.kill()
            except (ValueError,OSError,AssertionError):LOG.warning('Rejected maintenance input')
    def stop(*_):
        stopping.set()
        if child and child.poll() is None:child.terminate()
    signal.signal(signal.SIGTERM,stop);signal.signal(signal.SIGINT,stop)
    def current_lifecycle():
        if stopping.is_set():return dict(state='stopping',live=False,ready=False)
        if child is None or watch is None:return dict(state='initializing',live=True,ready=False)
        if recovery_mode:
            good=child.poll() is None and healthy(data,runtime)
            return dict(state='online' if good else 'initializing',live=good,ready=good,mode='legacy_recovery')
        try:h=json.loads((data/'heartbeat.json').read_text())
        except (OSError,ValueError):h=None
        return watch.state(h,child.poll() is None,time.monotonic())
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path.split('?')[0]=='/diagnostics':
                try:
                    with closing(sqlite3.connect('file:'+str(data/'archive.sqlite3')+'?mode=ro',uri=True)) as db:
                        db.execute('BEGIN')
                        count,rows_hash=records_digest(db);integrity=db.execute('PRAGMA integrity_check').fetchone()[0]
                        prefix=None
                        if self.path.startswith('/diagnostics?prefix='):
                            requested=int(self.path.split('=',1)[1]);assert 0<=requested<=1000000
                            prefix=records_digest(db,requested)
                        physical=db.execute("SELECT count(*) FROM events WHERE status IN ('dispatching','confirmed')").fetchone()[0]
                        sent=db.execute("SELECT entry_id,count(*) FROM events WHERE status='sent' GROUP BY entry_id").fetchall()
                    workers=[]
                    for entry in Path('/proc').iterdir():
                        if not entry.name.isdigit():continue
                        try:
                            if (entry/'cmdline').read_bytes().split(b'\0')[1:2]==[str(runtime).encode()]:workers.append(int(entry.name))
                        except OSError:pass
                    mounts=[line.split()[3] for line in Path('/proc/mounts').read_text().splitlines() if line.split()[1]==str(config)]
                    payload={'version':'0.2.9','python':sys.version,'arch':platform.machine(),'source_hashes':{f.relative_to(source).as_posix():digest(f) for f in source.rglob('*') if f.is_file() and f.suffix in ['.py','.json']},'database':str(data/'archive.sqlite3'),'events':count,'records_sha256':rows_hash,'integrity':integrity,'physical_events':physical,'sent_reports':sent,'worker_pids':workers,'manager_pid':os.getpid(),'worker_alive':child is not None and child.poll() is None,'legacy_configuration_mount_options':mounts,'heartbeat':json.loads((data/'heartbeat.json').read_text()) if (data/'heartbeat.json').exists() else None,'policy':{k:json.loads((data/'policy.json').read_text()).get(k) for k in ['execution_enabled','safe_range_approved','safe_min_C','safe_max_C','max_delta_C']}}
                    payload.update(recovery_mode=recovery_mode,runtime_path=str(runtime),lifecycle=current_lifecycle())
                    if prefix is not None:payload.update(prefix_events=prefix[0],prefix_records_sha256=prefix[1])
                    encoded=json.dumps(payload).encode();self.send_response(200);self.send_header('Content-Type','application/json');self.end_headers();self.wfile.write(encoded);return
                except Exception:
                    self.send_response(503);self.end_headers();return
            state=current_lifecycle();good=state['live'] if self.path=='/health' else state['ready'] if self.path=='/ready' else True if self.path=='/status' else False
            self.send_response(200 if good else 503);self.send_header('Content-Type','application/json');self.end_headers();self.wfile.write(json.dumps(state).encode())
        def log_message(self,*_):pass
    server=ThreadingHTTPServer((os.environ.get('IKD_HEALTH_BIND','0.0.0.0'),int(os.environ.get('IKD_HEALTH_PORT','8099'))),Handler)
    threading.Thread(target=server.serve_forever,daemon=True).start()
    threading.Thread(target=stdin_control,daemon=True).start()
    failures=0
    try:
        while not stopping.is_set():
            run_id=uuid.uuid4().hex
            child=subprocess.Popen([sys.executable,str(runtime)],cwd=data,env={**os.environ,'IKD_RUN_ID':run_id},pass_fds=tuple(f.fileno() for f in leases))
            watch=LoopWatch(run_id,child.pid,time.monotonic())
            started=time.monotonic();LOG.info('IKD 0.2.9 worker started pid=%s',child.pid)
            temp=export/'manager-state.tmp';temp.write_text(json.dumps({'at':datetime.now(timezone.utc).isoformat(),'version':'0.2.9','mode':'recovery_v023' if recovery_mode else 'managed_app','runtime_path':str(runtime),'pid_namespace':'app','manager_pid':os.getpid(),'worker_pid':child.pid,'run_id':run_id,'legacy_leases_held':True}));temp.replace(export/'manager-state.json')
            while child.poll() is None and not stopping.is_set():
                if time.monotonic()-started>240 and not current_lifecycle()['live']:
                    LOG.error('Worker loop stopped progressing');child.terminate();break
                stopping.wait(2)
            if child.poll() is None:
                child.terminate()
                try:child.wait(timeout=40)
                except subprocess.TimeoutExpired:child.kill();child.wait()
            export_snapshot(data,export)
            if stopping.is_set():break
            if child.returncode==73:raise RuntimeError('Duplicate worker detected; stopping App')
            failures=0 if time.monotonic()-started>300 else min(5,failures+1)
            delay=min(60,2**failures);LOG.warning('Worker exit=%s; retry in %ss',child.returncode,delay)
            stopping.wait(delay)
    finally:
        stopping.set();server.shutdown();server.server_close()
        for lease in leases:lease.close()
    return 0

if __name__=='__main__':raise SystemExit(run())
