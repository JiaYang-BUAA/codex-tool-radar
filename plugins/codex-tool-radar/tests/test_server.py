import json
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch
from radar.scheduler import process_lock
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

    def test_planning_selection_and_report_visible_in_snapshot(self):
        spec = next(t for t in self.call('tools/list')['result']['tools'] if t['name']=='radar_settings')
        for prefix in ('api','codex'):
            for field in ('model','effort'):
                self.assertIn(prefix+'_planning_'+field,spec['inputSchema']['properties'])
        args = dict(recommend_hours=0,updates_hours=0,model_provider='openai',api_model='gpt-6.3-astra',
                    reasoning_effort='max',api_planning_model='planning-v1',api_planning_effort='low')
        reply = self.call('tools/call',{'name':'radar_settings','arguments':args})
        self.assertEqual(reply['result']['structuredContent']['settings']['api_planning_model'],'planning-v1')
        self.server.report_dir.mkdir(parents=True,exist_ok=True)
        (self.server.report_dir/'recommend.json').write_text(json.dumps(dict(candidates=[],
            planning_model='planning-v1',planning_effort='low',search_stats={'plan_reused':True})),encoding='utf-8')
        snapshot = self.server.snapshot()
        self.assertEqual(snapshot['settings']['api_planning_effort'],'low')
        self.assertEqual(snapshot['reports']['recommend']['planning_model'],'planning-v1')
        self.assertTrue(snapshot['reports']['recommend']['search_stats']['plan_reused'])

    def test_initialization_and_ui_metadata(self):
        self.assertEqual('2025-06-18',self.call('initialize',{'protocolVersion':'unknown'})['result']['protocolVersion'])
        opening = self.call('tools/list')['result']['tools'][0]
        self.assertEqual([{'type':'global'}],opening['_meta']['openai/ui']['entrypoints'])
        self.assertIn('<html>',self.call('resources/read',{'uri':URI})['result']['contents'][0]['text'])

    def test_legacy_panel_can_reopen_and_entrypoint_is_lightweight(self):
        entry = self.call('tools/list')['result']['tools'][0]
        self.assertEqual(entry['_meta']['ui']['resourceUri'], URI)
        self.assertEqual(entry['_meta']['openai/outputTemplate'], URI)
        for uri in (URI, 'ui://tool-radar/app.html', 'ui://tool-radar/0.4.1/app.html', 'ui://tool-radar/0.5.0/app.html', 'ui://tool-radar/0.5.3/app.html', 'ui://tool-radar/0.6.0/app.html', 'ui://tool-radar/0.6.1/app.html', 'ui://tool-radar/0.6.2/app.html', 'ui://tool-radar/0.7.0/app.html', 'ui://tool-radar/0.7.1/app.html', 'ui://tool-radar/0.7.2/app.html', 'ui://tool-radar/0.8.0/app.html', 'ui://tool-radar/0.8.1/app.html', 'ui://tool-radar/0.8.2/app.html', 'ui://tool-radar/0.8.3/app.html'):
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
        self.assertEqual(settings | MODEL_DEFAULTS | {'min_stars':0,'work_days':7,'repeat_days':0,'auto_update':False,'notify_recommendations':True}, data['settings'])
        self.assertIsNone(data['reports']['recommend'])
        self.assertEqual([{'kind': 'skill'}], data['reports']['inventory']['items'])
        self.assertNotIn('private-', json.dumps(result))
        self.assertEqual(2, len(data['warnings']))
        (directory.parent/'settings.json').write_bytes(bytes(32))
        self.assertIsNone(self.server.snapshot()['settings'])

    def test_interest_updates_are_app_only_partial_and_serialized(self):
        spec = next(t for t in self.call('tools/list')['result']['tools'] if t['name']=='radar_interests')
        self.assertEqual(spec['_meta']['ui']['visibility'], ['app'])
        self.assertFalse(spec['annotations']['readOnlyHint'])
        self.assertFalse(spec['annotations']['openWorldHint'])
        self.assertEqual(spec['inputSchema']['required'], ['modes'])

        def save(modes):
            return self.call('tools/call', {'name':'radar_interests','arguments':{'modes':modes}})

        def current():
            return self.call('tools/call', {'name':'radar_snapshot'})['result']['structuredContent']['interests']

        initial = current()
        self.assertGreaterEqual(len(initial), 2)
        schema = spec['inputSchema']['properties']['modes']
        self.assertFalse(schema['additionalProperties'])
        self.assertEqual(set(schema['properties']), {item['id'] for item in initial})
        a, b = (item['id'] for item in initial[:2])
        self.assertTrue(all(item['mode']=='auto' for item in initial))
        save({a:'pin'})
        options = save({b:'off'})['result']['structuredContent']['interests']
        self.assertEqual({item['id']:item['mode'] for item in options},
                         {item['id']:{a:'pin', b:'off'}.get(item['id'],'auto') for item in initial})
        for bad in (None, [], {}, {a:False}, {a:'bad'}, {a:'auto','missing-topic':'pin'}):
            self.assertIn('error', save(bad))
        with process_lock(self.server.report_dir.parent/'interests.lock'):
            self.assertTrue(save({a:'auto'})['result']['isError'])
        self.assertEqual(current(), options)
        self.assertEqual(save({a:'auto',b:'auto'})['result']['structuredContent']['interests'], initial)
        self.assertFalse((self.server.report_dir.parent/'settings.json').exists())

    def test_unavailable_interests_leave_snapshot_usable(self):
        with patch('radar.server.interests.interest_options', side_effect=ValueError('private')):
            result = self.server.snapshot()
        self.assertEqual(result['interests'], [])
        self.assertTrue(any('长期关注' in w for w in result['warnings']))
        self.assertNotIn('private', str(result['warnings']))
        self.assertEqual(result['settings']['work_days'], 7)

    def test_github_quota_uses_safe_cached_fields_and_refresh_is_explicit(self):
        resource = 'ui://tool-radar/0.9.7/app.html'
        self.assertEqual(self.call('resources/read', {'uri':resource})['result']['contents'][0]['uri'],resource)
        specs = {tool['name']:tool for tool in self.call('tools/list')['result']['tools']}
        for name in ('radar_github_quota','radar_github_token'):
            self.assertEqual(specs[name]['_meta']['ui']['visibility'], ['app'])
        self.assertTrue(specs['radar_github_quota']['annotations']['openWorldHint'])
        self.assertFalse(specs['radar_github_token']['annotations']['readOnlyHint'])
        clean = {'auth':'gh', 'status':'limited', 'checked_at':'2026-12-19T07:00:00+00:00',
                 'core':{'limit':5000, 'remaining':4984, 'reset':1797668400},
                 'search':{'limit':30, 'remaining':0, 'reset':1797664260},
                 'retry_at':1797664260, 'cache_hits':5}
        dirty = dict(clean, token='private-token', core=dict(clean['core'], request='private-header'))
        path = self.server.report_dir.parent/'github-quota.json'
        with patch('radar.github.GitHub') as client:
            self.assertIsNone(self.server.snapshot()['github_quota'])
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_text(json.dumps(dirty),encoding='utf-8')
            self.assertEqual(self.server.snapshot()['github_quota'],clean)
            path.write_bytes(b'bad data')
            self.assertIsNone(self.server.snapshot()['github_quota'])
            client.assert_not_called()
            client.return_value.preflight.return_value = dirty
            result = self.call('tools/call', {'name':'radar_github_quota'})['result']['structuredContent']
            self.assertEqual(result,{'github_token_saved':False,'github_quota':clean})
            client.return_value.configure.assert_called_once_with(self.server.home)
            client.return_value.preflight.side_effect = OSError('private-token')
            result = self.call('tools/call', {'name':'radar_github_quota'})['result']['structuredContent']
            self.assertEqual(result['github_quota']['status'],'unavailable')
            self.assertNotIn('private',str(result))

    def test_github_secret_rejects_plaintext_and_conflicting_actions(self):
        for args in ({}, {'remove_github_token':False}, {'remove_github_token':1}, {'token':'private-secret'},
                     {'github_token_encrypted':'private-secret'}, {'remove_github_token':True,'github_token_encrypted':'x'*512}):
            result = self.call('tools/call', {'name':'radar_github_token','arguments':args})
            self.assertIn('error',result)
            self.assertNotIn('private',str(result))
        self.assertIn('error',self.call('tools/call',{'name':'radar_key_public','arguments':{'purpose':'invalid'}}))
        self.assertIn('error',self.call('tools/call',{'name':'radar_github_quota','arguments':{'token':'x'}}))

    def test_only_latest_partial_attempt_can_show_a_validated_preview(self):
        folder = self.server.report_dir
        folder.mkdir(parents=True)
        success = {'candidates':[{'full_name':'demo/success'}]}
        run = {'run_id':'a'*32, 'status':'partial', 'ranking_preview':True}
        candidate = {'full_name':'demo/preview','ranking_fallback':True}
        preview = {'preview_id':run['run_id'],'search_stats':{'ranking_fallback':True,'plan_skipped':2},
                   'candidates':[candidate]}
        (folder/'recommend.json').write_text(json.dumps(success),encoding='utf8')
        (folder.parent/'schedule-runs.json').write_text(json.dumps({'recommend':run}),encoding='utf8')
        path = folder/'ranking-preview.json'
        for invalid in ('bad data', json.dumps(dict(preview,preview_id='b'*32)),
                        json.dumps(dict(preview,candidates=[])),json.dumps(dict(preview,search_stats={}))):
            path.write_text(invalid,encoding='utf8')
            self.assertEqual(self.server.snapshot()['reports']['recommend'],success)
        path.write_text(json.dumps(preview),encoding='utf8')
        snapshot = self.server.snapshot()
        self.assertEqual(snapshot['reports']['recommend'],success)
        self.assertEqual(snapshot['ranking_preview']['candidates'][0]['full_name'],'demo/preview')
        preview['candidates'].append(dict(full_name='org/.config',description='CONFIG_ONE=y '*19000))
        preview['candidates'][0].update(project_description='useful '*1000,readme_excerpt='private')
        path.write_text(json.dumps(preview),encoding='utf8')
        snapshot = self.server.snapshot()
        self.assertEqual(snapshot['reports']['recommend'],success)
        self.assertEqual(len(snapshot['ranking_preview']['candidates']),1)
        self.assertLessEqual(len(snapshot['ranking_preview']['candidates'][0]['project_description']),220)
        self.assertNotIn('CONFIG_ONE',str(snapshot))
        self.assertNotIn('private',str(snapshot['ranking_preview']))
        self.assertEqual(json.loads((folder/'recommend.json').read_text()),success)

    def test_discovery_panel_keeps_decisions_without_bulk_inputs(self):
        record = {'repo':'org/project','channels':['recent','tools'],'stage':'selected','reason':'适合当前工作'}
        card = {'full_name':'org/project','discovery_channels':['recent','tools'],'project_name':'project'}
        report = {'candidates':[dict(card, readme_excerpt='private-excerpt')],
                  'discovery_log':[dict(record, readme='private-data')]*1030,
                  'search_stats':{'titles_analyzed':72,'pool_size':1030},
                  'errors':[{'code':'readme_unavailable','query':'private-query'}],
                  'work_titles':['private-title']}
        self.server.runner = lambda *a, **k: subprocess.CompletedProcess([], 0, json.dumps(report), '')
        job = self.wait_job(self.server.start('recommend')['job_id'])
        self.assertEqual(job['status'],'completed')
        panel = self.server.snapshot()['reports']['recommend']
        self.assertEqual(job['result'],panel)
        self.assertEqual(panel['candidates'],[dict(card,times_recommended=1)])
        self.assertEqual(panel['search_stats'],report['search_stats'])
        self.assertEqual(panel['errors'],[{'code':'readme_unavailable'}])
        self.assertEqual(panel['discovery_log'],[record]*1024)
        self.assertEqual(panel['discovery_log_total'],1030)
        self.assertNotIn('private-',json.dumps(panel))
        raw = json.loads((self.server.report_dir/'recommend.json').read_text(encoding='utf-8'))
        self.assertEqual(raw['discovery_log'],report['discovery_log'])

    def test_details_reach_job_and_snapshot_and_legacy_trial_never_changes_saved_data(self):
        detailed = dict(full_name='org/new',reason='手动整理耗时',use_case='从 PDF 提取表格',
                        quick_start='①用公开样页\n②提取表格\n③核对表头',requirements='Python',
                        limitations='扫描件识别效果待核实。',existing_tools_comparison='保留人工抽检。')
        legacy = dict(full_name='org/old',project_description='参数化机械 CAD',use_case='按样件尺寸生成工程图。')
        report = {'candidates':[dict(detailed,readme_excerpt='private-excerpt'),legacy,
                                dict(full_name='org/unknown',project_description='数据平台'),
                                dict(full_name='org/blank',use_case='提取表格',quick_start='')]}
        self.server.runner = lambda *a, **k: subprocess.CompletedProcess([],0,json.dumps(report),'')
        job = self.wait_job(self.server.start('recommend')['job_id'])
        panel = self.call('tools/call',{'name':'radar_snapshot','arguments':{}})['result']['structuredContent']
        cards = panel['reports']['recommend']['candidates']
        self.assertEqual(job['result']['candidates'],cards)
        expected = dict(detailed,times_recommended=1)
        expected.pop('quick_start')
        self.assertEqual(cards[0],expected)
        self.assertTrue(all('quick_start' not in card for card in cards))
        self.assertNotIn('private-excerpt',json.dumps(panel))
        raw = json.loads((self.server.report_dir/'recommend.json').read_text(encoding='utf-8'))
        self.assertEqual(raw['candidates'],report['candidates'])
        from radar.server import panel_report
        preview = panel_report('recommend',dict(report,search_stats={'ranking_fallback':True}))
        self.assertNotIn('quick_start',preview['candidates'][1])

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
        for query in ('github_pat_private','GHp_PRIVATE','SK-private','user github_pat_private'):
            self.assertIn('error',self.call('tools/call',{'name':'radar_run','arguments':{'action':'discover','query':query}}))
        self.assertIn('error',self.call('tools/call',{'name':'radar_run','arguments':{'action':'delete'}}))

    def test_persistent_results_and_fixed_command(self):
        from radar.inventory import scan
        folder = self.server.home/'skills'/'active'
        folder.mkdir(parents=True)
        (folder/'SKILL.md').write_text('test', encoding='utf-8')
        ident = scan(self.server.home)['items'][0]['id']
        commands = []
        def run(cmd, **kwargs):
            commands.append(cmd)
            data = {'results':[], 'deferred_ids':[ident, 'removed']}
            return subprocess.CompletedProcess(cmd,0,json.dumps(data),'')
        self.server.runner = run
        job = self.wait_job(self.server.start('updates')['job_id'])
        self.assertEqual('completed',job['status'])
        self.assertEqual(['--limit','4'],commands[0][-2:])
        for _ in range(200):
            if not self.server.installed.read()[0]['refreshing']:
                break
            time.sleep(.01)
        self.assertEqual([ident],self.server.snapshot()['reports']['updates']['deferred_ids'])
        self.assertEqual([ident,'removed'],job['result']['deferred_ids'])

    def test_failures_do_not_leak_secrets_or_replace_report(self):
        self.wait_job(self.server.start('inventory')['job_id'])
        def fail(*a,**k): raise RuntimeError('secret-token-value')
        self.server.runner = fail
        job = self.wait_job(self.server.start('inventory')['job_id'])
        self.assertEqual('failed',job['status'])
        self.assertNotIn('secret',json.dumps(job))
        self.assertEqual([],self.server.snapshot()['reports']['inventory']['items'])

    def test_recommend_and_settings_exposed(self):
        spec = next(t for t in self.call('tools/list')['result']['tools'] if t['name']=='radar_run')
        self.assertIn('recommend',spec['inputSchema']['properties']['action']['enum'])
        self.assertEqual({'recommend_hours':0,'updates_hours':0,'auto_update':False,'notify_recommendations':True,'use_codex_model':True,'recommendation_count':8,'min_stars':0,'work_days':7,'repeat_days':-2,**MODEL_DEFAULTS}, self.server.snapshot()['settings'])
        self.assertIn('error',self.call('tools/call',{'name':'radar_settings','arguments':{'recommend_hours':True,'updates_hours':24}}))
        self.assertIn('error',self.call('tools/call',{'name':'radar_settings','arguments':{'recommend_hours':0,'updates_hours':0,'use_codex_model':None}}))
        for count in (None, True, 0, 31, 1.5, '8'):
            self.assertIn('error',self.call('tools/call',{'name':'radar_settings','arguments':{'recommend_hours':0,'updates_hours':0,'recommendation_count':count}}))

    def test_notifications_no_response(self):
        self.assertIsNone(self.server.handle({'jsonrpc':'2.0','method':'notifications/initialized'}))


if __name__ == '__main__': unittest.main()
