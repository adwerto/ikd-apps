import unittest,sys,queue,threading,time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from runtime import BaseWorker
class EventIngressTests(unittest.TestCase):
 def worker(self):
  w=BaseWorker.__new__(BaseWorker);w.stop=threading.Event();w.application_events=queue.Queue(256);w.connection_generation=2;w.ws_connected=True;w.handle_mqtt_evidence=lambda m:False;return w
 def test_ingress_is_nonblocking_while_handler_waits(self):
  w=self.worker();entered=threading.Event();release=threading.Event();calls=[]
  def command(data,user):entered.set();release.wait(2);calls.append(data['request_id'])
  w.command=command;t=threading.Thread(target=w.process_application_events);t.start()
  try:
   request=lambda rid:{'type':'event','event':{'event_type':'ikd_request','context':{'user_id':'test'},'data':{'request_id':rid,'action':'archive'}}}
   w.enqueue_application_event(request('one'));self.assertTrue(entered.wait(1));before=time.monotonic();w.enqueue_application_event(request('two'));self.assertLess(time.monotonic()-before,.1);self.assertEqual(w.application_events.qsize(),1)
  finally:release.set();w.stop.set();t.join(2)
 def test_old_generation_is_not_replayed_after_reconnection(self):
  w=self.worker();calls=[];w.command=lambda *a:calls.append(a);w.application_events.put((1,{'type':'event','event':{'event_type':'ikd_request','data':{'action':'approve'}}}));t=threading.Thread(target=w.process_application_events);t.start();time.sleep(.02);w.stop.set();t.join(1);self.assertFalse(calls)
 def test_unrelated_global_state_events_do_not_fill_queue(self):
  w=self.worker()
  for i in range(1000):w.enqueue_application_event({'type':'event','id':2,'event':{'event_type':'state_changed','data':{'entity_id':'sensor.unrelated'}}})
  self.assertTrue(w.application_events.empty())
