import json
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from engine import Store
from outcomes import install,for_entry,plan

class Outcomes(unittest.TestCase):
    def test_history_feedback_and_gaps(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'heating.db'
            archive=Store(Path(folder)/'archive.db')
            db=sqlite3.connect(path)
            try:
                t=datetime(2026,11,8,18,tzinfo=timezone.utc)
                def at(minutes):return t+timedelta(minutes=minutes)
                def frame(minutes,value,valid=True):
                    room=dict(confirmed=valid,available=valid,quality='fresh',value=value)
                    db.execute('INSERT INTO frames VALUES(?,?)',(at(minutes).timestamp(),json.dumps({'signals':{'room':room}})))
                    db.commit()
                db.execute('CREATE TABLE frames(at REAL,payload TEXT)')
                frame(0,22.5);install(db);install(db)
                frame(5,22.6);frame(10,21);frame(15,21,False);frame(25,21);frame(30,21)
                a=dict(generated_at=t.isoformat(),decision={'code':'review_increase','label':'Sprawdź CO','status':'current'},observations={'room':{'usable':True,'value_C':21}},evening_risk={'target_start':t.isoformat(),'target_end':at(30).isoformat()})
                archive.add('abc','heating','new',dict(kind='comfort_assessment',assessment=a,created_at=t.isoformat()),t)
                def get(minute,answer=None):return for_entry(archive,path,'abc',at(minute),answer)['outcome']
                self.assertEqual(get(1)['review_state'],'pending')
                r=get(190)
                self.assertEqual((r['covered_min'],r['comfort_min'],r['missing_min']),(15,10,15))
                self.assertEqual(r['review_state'],'missing')
                frame(182,21.5)
                self.assertEqual(get(190,'yes')['review_C'],21.5)
                self.assertEqual(get(190)['answer'],'yes')
                self.assertEqual(get(190,'no')['answer'],'no')
                with self.assertRaises(ValueError):get(190,'anything')
                with self.assertRaises(ValueError):for_entry(archive,path,'missing',at(190))
                a['decision']['change_context']={'at':at(-120).isoformat(),'from_C':30,'to_C':31}
                self.assertEqual(plan(a)['review_at'],at(240).isoformat())
            finally:db.close();archive.close()
