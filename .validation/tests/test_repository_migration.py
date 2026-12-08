import unittest,tempfile,json,sqlite3,sys,hashlib,copy
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from repository_migration import import_data,site_environment

class RepositoryMigrationTests(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name);self.bundle=self.root/'bundle';self.bundle.mkdir();self.dest=self.root/'new-data'
  with sqlite3.connect(self.bundle/'archive.sqlite3') as db:db.execute('CREATE TABLE events(seq INTEGER PRIMARY KEY,payload TEXT)');db.execute("INSERT INTO events VALUES(1,'history')")
  db.close()
  with sqlite3.connect(self.bundle/'heating.sqlite3') as db:db.execute('CREATE TABLE frames(id INTEGER PRIMARY KEY,value TEXT)');db.execute("INSERT INTO frames VALUES(1,'heating history')")
  db.close()
  data={'migration.json':{'events':1,'records_sha256':hashlib.sha256(b'[1,"history"]\n').hexdigest()},'site.json':{'thermostat_ieee':'0x0000000000000001','rotenso_device_id':'exampledevice0001'},'policy.json':{'execution_enabled':False,'safe_range_approved':False,'safe_min_C':None,'safe_max_C':None,'max_delta_C':1},'audit.json':{},'continuity.json':{'preserve':'yes'},'temperature-quality.json':{'value_C':22.5}}
  for name,value in data.items():(self.bundle/name).write_text(json.dumps(value))
  self.manifest={'schema':1,'source_slug':'local_ikd_managed','source_stopped':True,'files':{p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in self.bundle.iterdir()}}
  self.save()
 def save(self):(self.bundle/'manifest.json').write_text(json.dumps(self.manifest))
 def tearDown(self):self.temp.cleanup()
 def test_complete_import_and_no_overwrite_on_retry(self):
  self.assertTrue(import_data(self.bundle,self.dest)['imported'])
  for name,digest in self.manifest['files'].items():self.assertEqual(hashlib.sha256((self.dest/name).read_bytes()).hexdigest(),digest)
  with self.assertRaises(FileExistsError):import_data(self.bundle,self.dest)
 def test_tampering_does_not_create_destination(self):
  (self.bundle/'continuity.json').write_text('{}')
  with self.assertRaises(ValueError):import_data(self.bundle,self.dest)
  self.assertFalse(self.dest.exists())
 def test_live_source_refused(self):
  self.manifest['source_stopped']=False;self.save()
  with self.assertRaises(ValueError):import_data(self.bundle,self.dest)
 def test_missing_heating_refused(self):
  del self.manifest['files']['heating.sqlite3'];self.save()
  with self.assertRaises(ValueError):import_data(self.bundle,self.dest)
 def test_path_escape_refused(self):
  self.manifest['files']['../outside.json']='0'*64;self.save()
  with self.assertRaises(ValueError):import_data(self.bundle,self.dest)
 def test_unsafe_policy_refused_even_with_correct_hash(self):
  p=self.bundle/'policy.json';v=json.loads(p.read_text());v['execution_enabled']=True;p.write_text(json.dumps(v));self.manifest['files'][p.name]=hashlib.sha256(p.read_bytes()).hexdigest();self.save()
  with self.assertRaises(ValueError):import_data(self.bundle,self.dest)
  self.assertFalse(self.dest.exists())
 def test_receipt_mismatch_refused(self):
  p=self.bundle/'migration.json';p.write_text(json.dumps({'events':2,'records_sha256':'0'*64}));self.manifest['files'][p.name]=hashlib.sha256(p.read_bytes()).hexdigest();self.save()
  with self.assertRaises(ValueError):import_data(self.bundle,self.dest)
 def test_private_identity_required(self):
  p=self.bundle/'site.json';p.write_text('{}')
  with self.assertRaises(ValueError):site_environment(p)
