import json
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from radar.model_config import MODEL_DEFAULTS
from radar.server import RadarServer, URI, VERSION


class ServerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        (self.root/'ui').mkdir()
        (self.root/'ui'/'app.html').write_text('<html>test</html>', encoding='utf-8')
        self.server = RadarServer(home=self.root/'home', root=self.root,
                                  runner=lambda *a, **k: subprocess.CompletedProcess([], 0, '{"items": []}', ''))

    def tearDown(self):
        self.server.close()
        self.temp.cleanup()

    def call(self, method, params=None):
        return self.server.handle({'jsonrpc':'2.0','id':1,'method':method,'params':params or {}})

    def wait_job(self, ident):
        for _ in range(100):
            job = self.server.job(ident)
            if job['status'] in ('completed','failed'): return job
            time.sleep(.01)
        self.fail('job timeout')

    def test_initialization_and_ui_metadata(self):
        self.assertEqual('2025-06-18',self.call('initialize',{'protocolVersion':'unknown'})['result']['protocolVersion'])
        opening = self.call('tools/list')['result']['tools'][0]
        self.assertEqual([{'type':'global'}],opening['_meta']['openai/ui']['entrypoints'])
        self.assertIn('<html>',self.call('resources/read',{'uri':URI})['result']['contents'][0]['text'])

    def test_legacy_panel_can_reopen_and_entrypoint_is_lightweight(self):
        entry = self.call('tools/list')['result']['tools'][0]
        self.assertEqual(entry['_meta']['ui']['resourceUri'], URI)
        self.assertEqual(entry['_meta']['openai/outputTemplate'], URI)
        for uri in (URI, 'ui://tool-radar/app.html', 'ui://tool-radar/0.4.1/app.html', 'ui://tool-radar/0.5.0/app.html', 'ui://tool-radar/0.5.3/app.html', 'ui://tool-radar/0.6.0/app.html', 'ui://tool-radar/0.6.1/app.html', 'ui://tool-radar/0.6.2/app.html', 'ui://tool-radar/0.7.0/app.html', 'ui://tool-radar/0.7.1/app.html', 'ui://tool-radar/0.7.2/app.html', 'ui://tool-radar/0.8.0/app.html', 'ui://tool-radar/0.8.1/app.html', 'ui://tool-radar/0.8.2/app.html'):
            resource = self.call('resources/read', {'uri': uri})['result']['contents'][0]
            self.assertEqual(resource['uri'], uri)
            self.assertEqual(resource['mimeType'], 'text/html;profile=mcp-app')
        self.server.snapshot = lambda: self.fail('Opening the dashboard must not load reports')
        result = self.call('tools/call', {'name': 'radar_open'})['result']
        self.assertEqual(result['structuredContent'], {'version': VERSION})

    def test_panel_remount_after_package_replacement_does_not_start_a_worker(self):
        self.call('tools/call', {'name':'radar_open'})
        self.call('tools/call', {'name':'radar_snapshot'})
        self.call('resources/read', {'uri':URI})
        (self.root/'ui'/'app.html').unlink()
        remount=self.call('resources/read', {'uri':'ui://tool-radar/0.5.2/app.html'})
        self.assertEqual(remount['result']['contents'][0]['text'],'<html>test</html>')
        self.assertIsNone(self.server.executor)

    def test_corrupt_reports_and_runs_do_not_reset_valid_settings(self):
        directory = self.server.report_dir
        directory.mkdir(parents=True)
        (directory/'recommend.json').write_bytes(bytes(4620))
        (directory.parent/'schedule-runs.json').write_bytes(bytes(488))
        settings = dict(use_codex_model=True, recommendation_count=11, recommend_hours=0, updates_hours=24)
        (directory.parent/'settings.json').write_text(json.dumps(settings))
        (directory/'inventory.json').write_text('{"items":[{"kind":"skill","path":"private-path"}]}')
        (directory/'context.json').write_text('{"recent_threads":[{"title":"private-title"}],"usage_evidence":[]}')
        result = self.call('tools/call', {'name': 'radar_snapshot'})['result']
        data = result['structuredContent']
        self.assertEqual(settings | MODEL_DEFAULTS | {'min_stars':0,'work_days':7,'repeat_days':0}, data['settings'])
        self.assertIsNone(data['reports']['recommend'])
        self.assertEqual([{'kind': 'skill'}], data['reports']['inventory']['items'])
        self.assertNotIn('private-', json.dumps(result))
        self.assertEqual(2, len(data['warnings']))
        (directory.parent/'settings.json').write_bytes(bytes(32))
        self.assertIsNone(self.server.snapshot()['settings'])

    def test_busy_different_action_cannot_be_mistaken_for_success(self):
        self.server.jobs['test'] = {'status': 'running', 'action': 'updates', 'job_id': 'test'}
        same = self.server.start('updates')
        self.assertTrue(same['already_running'])
        self.assertEqual(same['job_id'], 'test')
        result = self.call('tools/call', {'name': 'radar_run', 'arguments': {'action': 'recommend'}})
        self.assertTrue(result['result']['isError'])

    def test_resource_and_argument_validation(self):
        for params in ({'uri':'file:///private'}, {'uri':'../../secret'}):
            self.assertIn('error',self.call('resources/read',params))
        self.assertIn('error',self.call('tools/call',{'name':'radar_run','arguments':{'action':'inventory','path':'private'}}))
        self.assertIn('error',self.call('tools/call',{'name':'radar_run','arguments':{'action':'discover','query':'https://secret'}}))
        self.assertIn('error',self.call('tools/call',{'name':'radar_run','arguments':{'action':'delete'}}))

    def test_persistent_results_and_fixed_command(self):
        commands = []
        def run(cmd, **kwargs):
            commands.append(cmd)
            return subprocess.CompletedProcess(cmd,0,'{"results":[],"deferred_ids":["x"]}','')
        self.server.runner = run
        job = self.wait_job(self.server.start('updates')['job_id'])
        self.assertEqual('completed',job['status'])
        self.assertEqual(['--limit','4'],commands[0][-2:])
        self.assertEqual(['x'],self.server.snapshot()['reports']['updates']['deferred_ids'])

    def test_failures_do_not_leak_secrets_or_replace_report(self):
        self.wait_job(self.server.start('inventory')['job_id'])
        def fail(*a,**k): raise RuntimeError('secret-token-value')
        self.server.runner = fail
        job = self.wait_job(self.server.start('inventory')['job_id'])
        self.assertEqual('failed',job['status'])
        self.assertNotIn('secret',json.dumps(job))
        self.assertEqual([],self.server.snapshot()['reports']['inventory']['items'])

    def test_recommend_and_settings_exposed(self):
        self.assertIn('recommend',self.call('tools/list')['result']['tools'][3]['inputSchema']['properties']['action']['enum'])
        self.assertEqual({'recommend_hours':0,'updates_hours':0,'use_codex_model':True,'recommendation_count':8,'min_stars':0,'work_days':7,'repeat_days':0,**MODEL_DEFAULTS}, self.server.snapshot()['settings'])
        self.assertIn('error',self.call('tools/call',{'name':'radar_settings','arguments':{'recommend_hours':True,'updates_hours':24}}))
        self.assertIn('error',self.call('tools/call',{'name':'radar_settings','arguments':{'recommend_hours':0,'updates_hours':0,'use_codex_model':None}}))
        for count in (None, True, 0, 31, 1.5, '8'):
            self.assertIn('error',self.call('tools/call',{'name':'radar_settings','arguments':{'recommend_hours':0,'updates_hours':0,'recommendation_count':count}}))

    def test_notifications_no_response(self):
        self.assertIsNone(self.server.handle({'jsonrpc':'2.0','method':'notifications/initialized'}))


if __name__ == '__main__': unittest.main()
