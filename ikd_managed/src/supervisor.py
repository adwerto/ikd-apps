"""Managed prototype process: restart only our worker; no host/service modifications."""
import os,sys,time,json,signal,subprocess,fcntl
from pathlib import Path
ROOT=Path(__file__).resolve().parent
from health import atomic_json,heartbeat_health
from engine import iso,utc
lock=open(ROOT/'supervisor.lock','a+')
try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
except BlockingIOError:raise SystemExit(73)
(ROOT/'supervisor.pid').write_text(str(os.getpid()))
# A dead manager can leave its child alive. Reclaim only verified IKD processes.
for proc in Path('/proc').iterdir():
    if not proc.name.isdigit():continue
    try:
        if (proc/'cmdline').read_bytes().split(b'\0')[1:2]!=[str(ROOT/'runtime.py').encode()]:continue
        pid=int(proc.name);os.kill(pid,signal.SIGTERM)
        for _ in range(100):
            if not proc.exists() or (proc/'stat').read_text().split()[2]=='Z':break
            time.sleep(.1)
        else:os.kill(pid,signal.SIGKILL)
    except (OSError,ProcessLookupError):pass
stopping=False;child=None
def stop(*_):
    global stopping
    stopping=True
    if child and child.poll() is None:child.terminate()
signal.signal(signal.SIGTERM,stop);signal.signal(signal.SIGINT,stop)
with open(ROOT/'worker.log','ab',buffering=0) as log:
    failures=0
    while not stopping:
        child=subprocess.Popen([sys.executable,str(ROOT/'runtime.py')],cwd=str(ROOT),stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT,close_fds=True)
        started=time.monotonic()
        atomic_json(ROOT/'supervisor-status.json',dict(at=iso(utc()),pid=os.getpid(),worker_pid=child.pid,restart_count=failures,state='running'))
        while child.poll() is None:
            if stopping:
                try:child.wait(timeout=40)
                except subprocess.TimeoutExpired:child.kill();child.wait()
                break
            # A deadlocked worker is stopped gracefully before one replacement starts.
            heartbeat=ROOT/'heartbeat.json'
            try:healthy=heartbeat_health(json.loads(heartbeat.read_text()),time.time(),child.pid)
            except (OSError,ValueError):healthy=False
            if time.monotonic()-started>240 and not healthy:
                child.terminate()
                try:child.wait(timeout=40)
                except subprocess.TimeoutExpired:child.kill();child.wait()
                break
            time.sleep(2)
        code=child.returncode
        if code==73:break
        if stopping:break
        failures=0 if time.monotonic()-started>300 else min(5,failures+1)
        delay=min(60,2**failures)
        log.write((f'IKD supervisor: worker exit {code}; restart after {delay}s\n').encode())
        for _ in range(delay):
            if stopping:break
            time.sleep(1)
