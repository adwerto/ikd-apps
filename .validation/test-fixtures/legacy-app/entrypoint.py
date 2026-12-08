"""Proposal only: installed code and SQLite remain in the existing persistent path."""
import subprocess,sys,os
subprocess.Popen([sys.executable,'/opt/ikd/health.py'])
os.execv(sys.executable,[sys.executable,'/homeassistant/ikd_v020/supervisor.py'])
