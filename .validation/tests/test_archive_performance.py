import unittest,json,copy,sys
from pathlib import Path
from zoneinfo import ZoneInfo
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from engine import Engine,dt
scope={'dt':dt,'ZoneInfo':ZoneInfo}
exec((Path(__file__).resolve().parents[1]/'test-fixtures/archive-before-optimization.py').read_text(encoding='utf-8'),scope)
class FakeStore:
 def __init__(self,rows):self.rows=rows;self.calls=0
 def all(self):self.calls+=1;return copy.deepcopy(self.rows)
 def latest(self):return {e['entry_id']:e for e in self.all()}
class ArchiveRegression(unittest.TestCase):
 def worker(self):
  e=Engine.__new__(Engine);e.store=FakeStore([dict(entry_id=str(i%4),id=str(i),seq=i,time=f'2026-11-06T{10+i:02d}:00:00+00:00',category='weather' if i%2 else 'heating',status='sent' if i>3 else 'new',kind='sample' if i==7 else 'message',text='old/new '+str(i)) for i in range(8)]);return e
 def test_identical_rows_latest_history_filters_order_and_dates(self):
  for filters in [{},{'limit':1},{'offset':1,'limit':2},{'scope':'technical'},{'category':'weather'},{'status':'sent'},{'from':'2026-11-06','to':'2026-11-06'},{'from':'2026-11-07'}]:
   with self.subTest(filters=filters):
    e=self.worker();expected=scope['reference_archive'](e,filters);actual=e.archive(filters);self.assertEqual(json.dumps(actual,sort_keys=True),json.dumps(expected,sort_keys=True))
 def test_one_snapshot_regardless_of_page_size_and_no_input_mutation(self):
  e=self.worker();before=copy.deepcopy(e.store.rows);result=e.archive({'limit':100});self.assertEqual(e.store.calls,1);self.assertEqual(e.store.rows,before);json.dumps(result)
