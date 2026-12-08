"""One-time import from an operator-verified, stopped App backup. No network I/O."""
import hashlib,json,re,sqlite3,tempfile,shutil,os
from pathlib import Path
from contextlib import closing

REQUIRED={'archive.sqlite3','heating.sqlite3','migration.json','policy.json','audit.json','site.json','continuity.json','temperature-quality.json'}

def site_environment(path):
 site=json.loads(Path(path).read_text(encoding='utf-8'))
 ieee=site.get('thermostat_ieee','');device=site.get('rotenso_device_id','')
 if not isinstance(ieee,str) or not re.fullmatch(r'0x[0-9a-f]{16}',ieee):raise ValueError('Missing thermostat identity')
 if not isinstance(device,str) or not re.fullmatch(r'[A-Za-z0-9]{10,40}',device):raise ValueError('Missing Rotenso identity')
 return {'IKD_THERMOSTAT_IEEE':ieee,'IKD_ROTENSO_DEVICE_ID':device}

def validate_data(root):
 site_environment(root/'site.json')
 policy=json.loads((root/'policy.json').read_text())
 if not (policy.get('execution_enabled') is False and policy.get('safe_range_approved') is False and policy.get('safe_min_C') is None and policy.get('safe_max_C') is None and policy.get('max_delta_C')==1):raise ValueError('Unsafe policy')
 for name in ['audit.json','continuity.json','temperature-quality.json']:
  if not isinstance(json.loads((root/name).read_text()),dict):raise ValueError('Malformed private state')
 for path in root.glob('*.sqlite3'):
  with closing(sqlite3.connect(path)) as db:
   if db.execute('PRAGMA integrity_check').fetchone()[0]!='ok':raise ValueError('Corrupt SQLite')
 receipt=json.loads((root/'migration.json').read_text());count=receipt.get('events')
 if not isinstance(count,int) or isinstance(count,bool) or count<0:raise ValueError('Invalid receipt')
 h=hashlib.sha256();seen=0
 with closing(sqlite3.connect(root/'archive.sqlite3')) as db:
  for row in db.execute('SELECT * FROM events ORDER BY seq LIMIT ?',(count,)):
   h.update((json.dumps(row,ensure_ascii=False,separators=(',',':'))+'\n').encode());seen+=1
 if seen!=count or h.hexdigest()!=receipt.get('records_sha256'):raise ValueError('Archive receipt mismatch')

def import_data(bundle,destination):
 bundle=Path(bundle);destination=Path(destination)
 if destination.exists():raise FileExistsError('Refusing to overwrite existing App data')
 manifest=json.loads((bundle/'manifest.json').read_text())
 if manifest.get('schema')!=1 or manifest.get('source_slug')!='local_ikd_managed' or manifest.get('source_stopped') is not True:raise ValueError('Stopped source backup required')
 files=manifest.get('files')
 if not isinstance(files,dict) or not REQUIRED<=files.keys():raise ValueError('Incomplete migration bundle')
 for name,digest in files.items():
  if not re.fullmatch(r'[A-Za-z0-9_-]+\.(json|sqlite3)',name) or not isinstance(digest,str) or not re.fullmatch(r'[a-f0-9]{64}',digest):raise ValueError('Invalid manifest entry')
  path=bundle/name
  if path.is_symlink() or not path.is_file():raise ValueError('Unsafe source file')
 destination.parent.mkdir(parents=True,exist_ok=True)
 with tempfile.TemporaryDirectory(prefix='ikd-import-',dir=destination.parent) as temp:
  staged=Path(temp)/'data';staged.mkdir()
  for name,digest in files.items():
   shutil.copyfile(bundle/name,staged/name)
   if hashlib.sha256((staged/name).read_bytes()).hexdigest()!=digest:raise ValueError('Migration checksum mismatch')
  validate_data(staged)
  (staged/'repository-migration.json').write_text(json.dumps({'schema':1,'source_slug':manifest['source_slug'],'files':files}))
  # Same filesystem, atomic commit; existing data is never merged or replaced.
  if destination.exists():raise FileExistsError('Destination appeared during import')
  os.rename(staged,destination)
 return {'imported':True,'files':len(files)}
