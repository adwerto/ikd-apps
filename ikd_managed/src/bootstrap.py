"""Run via MCP/File editor; never store the App environment or its credentials."""
import os,subprocess,sys,json
from pathlib import Path
root=Path(__file__).resolve().parent
with open(root/'worker.log','ab',buffering=0) as log:
    child=subprocess.Popen([sys.executable,str(root/'supervisor.py')],cwd=str(root),stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT,start_new_session=True,close_fds=True)
print(json.dumps({'started_pid':child.pid,'execution_enabled':False,'root':str(root)}))
