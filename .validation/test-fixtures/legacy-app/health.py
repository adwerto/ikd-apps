"""Proposal only. Internal health endpoint; no entity data or credentials returned."""
import json,time,sys,os
from pathlib import Path
from http.server import BaseHTTPRequestHandler,HTTPServer
ROOT=Path('/homeassistant/ikd_v020')
def healthy():
    try:
        p=ROOT/'heartbeat.json';data=json.loads(p.read_text())
        pid=data.get('pid')
        if not isinstance(pid,int) or pid<=1:return False
        os.kill(pid,0)
        command=(Path('/proc')/str(pid)/'cmdline').read_bytes().split(b'\0')
        return command[1:2]==[b'/homeassistant/ikd_v020/runtime.py'] and 0<=time.time()-p.stat().st_mtime<240
    except (OSError,ValueError,KeyError):return False
class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        ok=self.path=='/health' and healthy();self.send_response(200 if ok else 503);self.end_headers();self.wfile.write(b'OK' if ok else b'NOT_READY')
    def log_message(self,*args):pass
if __name__=='__main__':
    if '--check' in sys.argv:raise SystemExit(0 if healthy() else 1)
    HTTPServer(('0.0.0.0',8099),Handler).serve_forever()
