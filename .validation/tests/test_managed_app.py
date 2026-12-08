import unittest,importlib.util,tempfile,json,time,sys
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('managed_health',ROOT/'test-fixtures/legacy-app/health.py');health=importlib.util.module_from_spec(spec);spec.loader.exec_module(health)
class ManagedAppTests(unittest.TestCase):
    def test_ha_outage_does_not_make_a_live_worker_unhealthy(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);(p/'heartbeat.json').write_text(json.dumps({'pid':42,'ha_connected':False,'api_connected':False}))
            original=Path.read_bytes
            def read(path):return b'python\0/homeassistant/ikd_v020/runtime.py\0' if str(path).replace('\\','/').endswith('/42/cmdline') else original(path)
            with patch.object(health,'ROOT',p),patch.object(health.os,'kill'),patch.object(Path,'read_bytes',read):self.assertTrue(health.healthy())
    def test_missing_bad_pid_and_dead_process(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)
            with patch.object(health,'ROOT',p):
                self.assertFalse(health.healthy());(p/'heartbeat.json').write_text('{bad');self.assertFalse(health.healthy())
                (p/'heartbeat.json').write_text(json.dumps({'pid':None}));self.assertFalse(health.healthy())
                (p/'heartbeat.json').write_text(json.dumps({'pid':42}))
                with patch.object(health.os,'kill',side_effect=ProcessLookupError):self.assertFalse(health.healthy())
    def test_stale_worker_is_unhealthy(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);(p/'heartbeat.json').write_text(json.dumps({'pid':42}))
            with patch.object(health,'ROOT',p),patch.object(health.os,'kill'),patch.object(Path,'read_bytes',return_value=b'python\0/homeassistant/ikd_v020/runtime.py\0'),patch.object(health.time,'time',return_value=time.time()+300):self.assertFalse(health.healthy())
    def test_manifest_does_not_publish_ports_or_grant_host_api(self):
        text=(ROOT/'test-fixtures/legacy-app/config.yaml').read_text(encoding='utf-8');self.assertIn('boot: auto',text);self.assertIn('homeassistant_api: true',text);self.assertNotIn('host_network: true',text);self.assertNotIn('hassio_api: true',text);self.assertNotIn('\nports:',text)
if __name__=='__main__':unittest.main()
