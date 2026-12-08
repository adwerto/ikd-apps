"""Validate the exact source shipped to HA; fixtures stay hidden from its store."""
from pathlib import Path
import os,shutil,subprocess,sys,tempfile,json
root=Path(__file__).resolve().parents[1]
app=root/'ikd_managed'
assert 'slug: ikd_managed' in (app/'config.yaml').read_text()
assert (root/'repository.yaml').exists()
assert not list(root.rglob('*.sqlite3'))
assert json.loads((app/'src/rotenso-profile.json').read_text())['device_id'] is None
assert not (app/'src/site.json').exists()
with tempfile.TemporaryDirectory(prefix='ikd-validation-') as name:
 work=Path(name)
 shutil.copytree(app/'src',work/'src')
 shutil.copytree(app,work/'managed-app')
 (work/'policy.json').write_text(json.dumps(dict(execution_enabled=False,safe_range_approved=False,safe_min_C=None,safe_max_C=None,max_delta_C=1,conflict_resolution_approved=False)))
 for item in ['tests','test-fixtures']:shutil.copytree(root/'.validation'/item,work/item)
 result=subprocess.run([sys.executable,'-m','unittest','discover','-s',str(work/'tests')],env={**os.environ,'IKD_THERMOSTAT_IEEE':'0x0000000000000001','IKD_ROTENSO_DEVICE_ID':'example-rotenso-device'})
 sys.exit(result.returncode)
