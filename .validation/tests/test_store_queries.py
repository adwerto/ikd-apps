import unittest,tempfile,json,sys
from pathlib import Path
from zoneinfo import ZoneInfo
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from engine import Store,Engine,dt
scope={'dt':dt,'ZoneInfo':ZoneInfo}
exec((Path(__file__).resolve().parents[1]/'test-fixtures/archive-before-optimization.py').read_text(),scope)
class Queries(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.s=Store(Path(self.temp.name)/'db')
  for i in range(8):self.s.add(str(i%4),'weather' if i%2 else 'heating','sent' if i>3 else 'pending',{'kind':'sample' if i==7 else 'message','text':str(i)},dt(f'2026-11-06T{10+i}:00:00+00:00'))
 def tearDown(self):self.s.close();self.temp.cleanup()
 def test_latest_filters_apply_after_latest_selection(self):
  expected={e['entry_id']:e for e in self.s.all()}
  for kinds,status in [(['message'],None),(None,['pending']),(['sample'],['sent'])]:
   want={k:e for k,e in expected.items() if (not kinds or e['kind'] in kinds) and (not status or e['status'] in status)}
   self.assertEqual(self.s.latest(kinds,status),want)
 def test_real_sql_archive_preserves_history_and_filters(self):
  e=Engine.__new__(Engine);e.store=self.s
  for f in [{},{'limit':1},{'offset':1,'limit':2},{'scope':'technical'},{'category':'weather'},{'status':'sent'},{'from':'2026-11-07'}]:
   self.assertEqual(e.archive(f),scope['reference_archive'](e,f))
 def test_limited_history_is_latest_in_chronological_order(self):
  want=[e for e in self.s.all() if e['kind']=='message'][-2:]
  self.assertEqual(self.s.all(['message'],2),want)
 def test_indexed_lookup_does_not_decode_all(self):
  self.s.all=lambda *a,**k:(_ for _ in ()).throw(AssertionError('full scan'))
  self.assertEqual(len(self.s.latest(status=['sent'])),4)
  self.assertFalse(self.s.contains_payload('schedule_key','missing'))
