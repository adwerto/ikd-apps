import unittest,sys,tempfile
from pathlib import Path
from unittest.mock import Mock,patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
import runtime
from engine import iso
from test_heating import NOW
class ReadHandlerTests(unittest.TestCase):
 def worker(self):
  w=runtime.Worker.__new__(runtime.Worker);w.api=Mock();w.api.service.side_effect=AssertionError('No control service permitted');w.api_ok=True;w.ws_connected=True;w.snapshot={'updated_at':iso(NOW),'backend_state':{'state':'partial_data'}};return w
 def test_clock_is_authenticated_read_only_and_uses_server_time(self):
  w=self.worker()
  with patch.object(runtime,'utc',return_value=NOW):w.read_heating({'request_id':'clock','action':'clock','execution_enabled':True},'user')
  args=w.api.publish.call_args.args;self.assertEqual(args[0],'sensor.ikd_heating_response');self.assertTrue(args[2]['backend_alive']);self.assertEqual(args[2]['analysis_age_seconds'],0);w.api.service.assert_not_called()
 def test_no_user_no_id_and_control_action_cannot_dispatch(self):
  w=self.worker();w.read_heating({'request_id':'x','action':'clock'},None);w.read_heating({'request_id':99,'action':'clock'},'user');w.api.publish.assert_not_called();w.read_heating({'request_id':'x','action':'approve'},'user');self.assertFalse(w.api.publish.call_args.args[2]['ok']);w.api.service.assert_not_called()
 def test_bad_day_is_not_a_path_or_sql_query(self):
  w=self.worker();w.read_heating({'request_id':'x','action':'day','date':'../archive.sqlite3'},'user');self.assertFalse(w.api.publish.call_args.args[2]['ok']);w.api.service.assert_not_called()
