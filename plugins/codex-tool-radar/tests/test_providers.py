"""Model preferences and provider isolation. Synthetic fixtures only."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from radar.model_config import ModelError, MODEL_DEFAULTS, model_options, planning_options
from radar.model_recommend import _run_api, recommend_with_codex, PLAN_SCHEMA
from radar.scheduler import load_settings, save_settings, run_action
from radar.server import RadarServer
from radar.state import atomic_json


class CatalogTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        self.server = RadarServer(home=self.home)
        self.addCleanup(self.server.close)
        connection = patch('http.client.HTTPSConnection')
        route = patch('radar.api_transport.proxy_route', return_value=('direct', None))
        route.start()
        self.addCleanup(route.stop)
        self.https = connection.start()
        self.addCleanup(connection.stop)
        self.response = self.https.return_value.getresponse.return_value
        self.response.status = 200
        self.response.read.return_value = json.dumps({'data': [
            {'id': 'api-only'}, {'id': 'api-only'}, {'id': '<invalid>'}, {'id': 'sk-test-key'}]}).encode()
        env = patch.dict(os.environ, {'TOOL_RADAR_OPENAI_API_KEY':'sk-test-key','OPENAI_API_KEY':''})
        env.start()
        self.addCleanup(env.stop)

    def catalog(self, provider='openai', refresh=False):
        return self.server.dispatch('tools/call', {'name':'radar_models',
            'arguments':{'provider':provider,'refresh':refresh}})['structuredContent']

    def test_models_private_and_cached(self):
        self.server.snapshot()
        self.assertIn('gpt-6.2-sol', self.catalog('codex')['models'])
        self.https.assert_not_called()
        self.assertEqual(['api-only'], self.catalog()['models'])
        self.assertTrue(self.catalog()['cached'])
        self.https.assert_called_once_with('api.openai.com', timeout=6)
        self.https.return_value.request.assert_called_once_with('GET','/v1/models',
            headers={'Authorization':'Bearer sk-test-key'})
        self.assertNotIn('sk-test-key',(self.home/'tool-radar/api-models.json').read_text())
        self.assertFalse(self.catalog(refresh=True)['cached'])
        self.assertEqual(2, self.https.call_count)

    def test_failure_keeps_last_good_catalog_only_for_same_key(self):
        self.catalog()
        self.response.read.return_value = b'{"data":[]}'
        self.assertEqual(['api-only'], self.catalog(refresh=True)['models'])
        self.response.status = 403
        self.response.read.return_value = b'private-error'
        result = self.catalog(refresh=True)
        self.assertEqual(['api-only'], result['models'])
        self.assertNotIn('private-error',str(result))
        with patch.dict(os.environ, {'TOOL_RADAR_OPENAI_API_KEY':'sk-replaced'}):
            self.assertEqual([],self.catalog()['models'])
        self.https.return_value.request.side_effect = TimeoutError()
        self.assertEqual(['api-only'], self.catalog(refresh=True)['models'])
        with patch.dict(os.environ, {'TOOL_RADAR_OPENAI_API_KEY':''}):
            self.assertEqual([], self.catalog()['models'])

    def test_only_fixed_providers_and_boolean_refresh(self):
        with self.assertRaises(ValueError):
            self.catalog('unknown')
        with self.assertRaises(ValueError):
            self.catalog(refresh=1)
        self.https.assert_not_called()

    def test_new_account_uses_visible_model_and_supported_effort(self):
        cache = self.home/'models_cache.json'
        default = MODEL_DEFAULTS['codex_model']
        rows = [{'visibility':'hide','slug':default},
                {'visibility':'list','slug':'gpt-5.4','supported_reasoning_levels':[
                    {'effort':'medium'}, {'effort':'xhigh'}]},
                {'visibility':'list','slug':'custom-model'}]
        atomic_json(cache, {'models':rows})
        snap = self.server.snapshot()
        self.assertEqual(snap['codex_models'], ['gpt-5.4','custom-model'])
        expected = {**MODEL_DEFAULTS, 'codex_model':'gpt-5.4', 'reasoning_effort':'medium'}
        self.assertEqual(model_options({}, self.home), expected)
        self.assertEqual({k:snap['settings'][k] for k in expected}, expected)
        self.assertFalse((self.home/'tool-radar/settings.json').exists())
        # Prefer the original default if present, regardless of catalog order.
        atomic_json(cache, {'models':rows[1:]+[{'visibility':'list','slug':default}]})
        self.assertEqual(model_options({}, self.home), MODEL_DEFAULTS)
        atomic_json(cache, {'models':[]})
        self.assertEqual(model_options({}, self.home), MODEL_DEFAULTS)
        self.https.assert_not_called()

    def test_catalog_does_not_replace_saved_or_api_selections(self):
        atomic_json(self.home/'models_cache.json', {'models':[{'visibility':'list','slug':'other'}]})
        settings = self.home/'tool-radar/settings.json'
        for model in (MODEL_DEFAULTS['codex_model'], 'my-custom'):
            atomic_json(settings, {'codex_model':model, 'reasoning_effort':'medium'})
            self.assertEqual(load_settings(self.home)['codex_model'], model)
            self.assertEqual(load_settings(self.home)['reasoning_effort'], 'medium')
        api = {'model_provider':'openai', 'api_model':'gpt-4.1', 'reasoning_effort':'default'}
        atomic_json(settings, api)
        self.assertEqual(model_options(api, self.home), {**MODEL_DEFAULTS, **api})
        self.https.assert_not_called()

    def test_capabilities_are_provider_specific_and_refreshable(self):
        cache = self.home/'models_cache.json'
        astra = 'gpt-6.3-astra'
        row = {'visibility':'list', 'slug':astra, 'supported_reasoning_levels':[
            {'effort':x} for x in ('max','medium','medium','ultra','persistent',[],None)]}
        atomic_json(cache, {'models':[row, {'visibility':'hide','slug':'secret'}]})
        snapshot = self.server.snapshot()
        levels = snapshot['effort_options']
        self.assertEqual(('low','medium','high','xhigh','max'),levels['openai'][astra])
        self.assertEqual(('medium','max'),levels['codex'][astra])
        self.assertNotIn('secret', levels['codex'])
        row['supported_reasoning_levels'] = [{'effort':'low'}, None]
        atomic_json(cache, {'models':[row]})
        self.assertEqual(('low',),self.catalog('codex',True)['efforts'][astra])
        self.https.assert_not_called()


class Preferences(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.config = self.home/'tool-radar/settings.json'

    def save(self, **kwargs):
        return save_settings(self.home, self.home, 0, 0, configure=lambda *a: {}, **kwargs)['settings']

    def test_preserve_billing_and_both_models(self):
        chosen = self.save(model_provider='openai', api_model='api-test', codex_model='desktop-test',
                           reasoning_effort='medium', use_codex_model=True)
        self.assertEqual(chosen, self.save())
        self.assertEqual('api-test', self.save(model_provider='codex')['api_model'])
        self.assertEqual('desktop-test', self.save(model_provider='openai')['codex_model'])
        self.assertFalse(self.save(use_codex_model=False)['use_codex_model'])
        self.assertFalse(self.save()['use_codex_model'])

    def test_planning_model_follows_primary_until_explicitly_overridden(self):
        self.assertEqual(planning_options({}, self.home), ('gpt-6.2-sol','high'))
        base = self.save(model_provider='openai', api_model='gpt-6.3-astra', reasoning_effort='max')
        self.assertEqual(planning_options(base, self.home), ('gpt-6.3-astra','max'))
        self.assertFalse(any('planning' in k for k in base))
        chosen = self.save(api_planning_model='gpt-4.1', api_planning_effort='default')
        self.assertEqual(planning_options(chosen, self.home), ('gpt-4.1','default'))
        self.assertEqual((chosen['api_model'], chosen['reasoning_effort']), ('gpt-6.3-astra','max'))
        self.assertEqual(planning_options(self.save(model_provider='codex'),self.home),
                         ('gpt-6.2-sol','xhigh'))
        custom = self.save(codex_planning_model='custom-model', codex_planning_effort='low')
        self.assertEqual(planning_options(custom,self.home), ('custom-model','low'))
        self.assertEqual(planning_options(self.save(model_provider='openai'),self.home), ('gpt-4.1','default'))
        cleared = self.save(api_planning_model='', api_planning_effort='')
        self.assertNotIn('api_planning_model',cleared)
        self.assertNotIn('api_planning_effort',cleared)
        self.assertEqual(cleared['codex_planning_model'],'custom-model')
        self.assertEqual(planning_options(cleared,self.home),('gpt-6.3-astra','xhigh'))

    def test_planning_catalog_change_preserves_custom_id_and_leaves_config_untouched(self):
        cache = self.home/'models_cache.json'
        atomic_json(cache, {'models':[{'visibility':'list','slug':'work-model',
                                        'supported_reasoning_levels':[{'effort':'max'}]}]})
        self.save(codex_model='primary',reasoning_effort='high',
                  codex_planning_model='work-model',codex_planning_effort='max')
        stored = self.config.read_bytes()
        atomic_json(cache, {'models':[]})
        settings = load_settings(self.home)
        self.assertEqual(planning_options(settings,self.home),('work-model','xhigh'))
        self.assertEqual(settings['reasoning_effort'],'high')
        self.assertEqual(self.config.read_bytes(),stored)

    def test_invalid_planning_pair_is_never_persisted(self):
        original = self.save(api_planning_model='gpt-5.1-2026-01-01',api_planning_effort='none')
        for patch in ({'api_planning_effort':'medium'}, {'api_planning_model':'new'},
                      {'api_planning_model':'gpt-4.1','api_planning_effort':'high'},
                      {'api_planning_model':'sk-private','api_planning_effort':'low'},
                      {'codex_planning_model':'custom','codex_planning_effort':'max'},
                      {'codex_planning_model':'','codex_planning_effort':'high'}):
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                self.save(**patch)
            self.assertEqual(load_settings(self.home),original)

    def test_star_setting_preserved_and_validated(self):
        self.assertEqual(load_settings(self.home)['min_stars'], 0)
        self.save(min_stars=500)
        self.assertEqual(self.save(model_provider='openai')['min_stars'],500)
        for bad in (True, -1, 1.2, '20', 2**53):
            with self.assertRaises(ValueError):
                self.save(min_stars=bad)
        self.assertEqual(load_settings(self.home)['min_stars'],500)

    def test_max_round_trip_and_rejection_for_incompatible_models(self):
        astra = 'gpt-6.3-astra'
        selected = self.save(model_provider='openai', api_model=astra, reasoning_effort='max')
        self.assertEqual('max', load_settings(self.home)['reasoning_effort'])
        for model, effort in ((astra,'none'), (astra,'ultra'), (astra,'persistent'),
                              ('gpt-5.4','max'), ('unknown','max'), ('gpt-5.1','xhigh')):
            with self.assertRaises(ValueError):
                self.save(api_model=model, reasoning_effort=effort)
        self.assertEqual(selected, load_settings(self.home))
        self.assertEqual('xhigh',self.save(api_model='gpt-5.4-2026-03-05')['reasoning_effort'])
        self.assertEqual('none',self.save(reasoning_effort='none')['reasoning_effort'])
        self.assertEqual('low',self.save(api_model=astra)['reasoning_effort'])
        self.assertEqual('default',self.save(api_model='gpt-4.1')['reasoning_effort'])

    def test_codex_max_requires_declared_support_and_handles_cache_changes(self):
        cache = self.home/'models_cache.json'
        model = 'custom-codex'
        atomic_json(cache, {'models':[{'visibility':'list', 'slug':model,
                    'supported_reasoning_levels':[{'effort':'low'}, {'effort':'max'}]}]})
        self.save(codex_model=model, reasoning_effort='max')
        self.assertEqual('max', load_settings(self.home)['reasoning_effort'])
        with self.assertRaises(ValueError):
            self.save(reasoning_effort='high')
        before = self.config.read_bytes()
        atomic_json(cache, {'models':[]})
        self.assertEqual('xhigh', load_settings(self.home)['reasoning_effort'])
        self.assertEqual(before,self.config.read_bytes())

    def test_invalid_or_missing_fields(self):
        atomic_json(self.config, {'recommend_hours': 6})
        self.assertFalse(load_settings(self.home)['use_codex_model'])
        for field, value in [('api_model','sk-test'), ('codex_model','--model'), ('api_model','x"'),
                             ('codex_model',None), ('reasoning_effort','unknown'), ('model_provider','other')]:
            with self.assertRaises(ValueError):
                self.save(**{field:value})
        self.assertEqual(6, load_settings(self.home)['recommend_hours'])

    def test_snapshot_exposes_no_secret_or_hidden_models(self):
        atomic_json(self.home/'models_cache.json', {'models':[
            {'visibility':'list','slug':'other'}, {'visibility':'hide','slug':'hidden'},
            {'visibility':'list','slug':'sk-example'}, {}, None]})
        with patch.dict(os.environ, {'TOOL_RADAR_OPENAI_API_KEY':'sk-fake'}):
            server = RadarServer(home=self.home)
            self.addCleanup(server.close)
            snap = server.snapshot()
            self.assertEqual(snap['codex_models'], ['other'])
            self.assertTrue(snap['api_key_configured'])
            self.assertNotIn('sk-fake', json.dumps(snap))
            with patch('radar.scheduler.configure_windows_task', return_value={}):
                result = server.dispatch('tools/call', {'name':'radar_settings','arguments':{
                    **snap['settings'], 'model_provider':'openai','api_model':'test-api'}})
            self.assertEqual('test-api', result['structuredContent']['settings']['api_model'])
            self.assertNotIn('sk-fake', self.config.read_text())
            self.assertEqual('openai',server.snapshot()['settings']['model_provider'])

    def test_missing_key_preserves_previous_report(self):
        self.save(model_provider='openai', use_codex_model=True, notify_recommendations=False)
        root = Path(__file__).resolve().parents[1]
        report = self.home/'tool-radar/reports/recommend.json'
        atomic_json(report, {'previous': True})
        with patch.dict(os.environ, {'OPENAI_API_KEY':'','TOOL_RADAR_OPENAI_API_KEY':''}):
            with self.assertRaises(ModelError) as raised:
                run_action(self.home, root, 'recommend')
        self.assertEqual('missing_key', raised.exception.code)
        self.assertEqual({'previous': True}, json.loads(report.read_text()))


@patch.dict(os.environ, {'TOOL_RADAR_OPENAI_API_KEY':'test-local', 'OPENAI_API_KEY':'test-general'})
class ApiTests(unittest.TestCase):
    def setUp(self):
        route = patch('radar.api_transport.proxy_route', return_value=('direct', None))
        route.start()
        self.addCleanup(route.stop)

    @patch('http.client.HTTPSConnection')
    def test_openai_structured_answer(self, https):
        http = https.return_value
        response = http.getresponse.return_value
        response.status = 200
        response.read.return_value = json.dumps({'status':'completed','output':[
            {'type':'reasoning'}, {'type':'message','role':'assistant',
            'content':[{'type':'output_text','text':json.dumps({'needs':[]})}]}]})
        self.assertEqual(_run_api('测试',PLAN_SCHEMA,'test-model','high'), {'needs':[]})
        https.assert_called_once_with('api.openai.com', timeout=6)
        http.sock.settimeout.assert_called_once_with(240)
        args, kwargs = http.request.call_args
        self.assertEqual(args,('POST','/v1/responses'))
        self.assertEqual('Bearer test-local',kwargs['headers']['Authorization'])
        data = json.loads(kwargs['body'])
        self.assertNotIn('test-local',str(data))
        self.assertFalse(data['store'])
        self.assertEqual([],data['tools'])
        self.assertEqual('high',data['reasoning']['effort'])
        self.assertEqual('test-model',data['model'])
        self.assertEqual(PLAN_SCHEMA,data['text']['format']['schema'])
        http.close.assert_called_once()
        _run_api('test', PLAN_SCHEMA, 'gpt-6.3-astra', 'max')
        self.assertEqual({'effort':'max'}, json.loads(http.request.call_args.kwargs['body'])['reasoning'])
        http.sock.settimeout.assert_called_with(480)
        _run_api('test', PLAN_SCHEMA, 'gpt-5.4', 'xhigh')
        http.sock.settimeout.assert_called_with(480)
        _run_api('test', PLAN_SCHEMA, 'gpt-4.1', 'default')
        http.sock.settimeout.assert_called_with(240)
        self.assertNotIn('reasoning', json.loads(http.request.call_args.kwargs['body']))

    @patch('http.client.HTTPSConnection')
    def test_no_redirect_retry_or_raw_error(self, https):
        http = https.return_value
        response = http.getresponse.return_value
        response.read.return_value = b'not-json-private'
        for status in (200, 302, 400, 401, 429, 500):
            response.status = status
            with self.assertRaises(ModelError) as exc:
                _run_api('sample',PLAN_SCHEMA,'test-model','medium')
            self.assertNotIn('private', str(exc.exception))
            self.assertNotIn('test-local', str(exc.exception))
        self.assertEqual(6, http.request.call_count)

    def assert_api_error(self, code):
        with self.assertRaises(ModelError) as exc:
            _run_api('private-input', PLAN_SCHEMA, 'test-model', 'medium')
        self.assertEqual(code, exc.exception.code)
        self.assertNotIn('private', str(exc.exception))
        self.assertNotIn('test-local', str(exc.exception))

    @patch('http.client.HTTPSConnection')
    def test_http_errors_distinguish_billing_rate_limit_and_permissions(self, https):
        response = https.return_value.getresponse.return_value
        cases = [
            (302, {}, 'api_redirect'), (400, {}, 'api_model'), (401, {}, 'invalid_key'),
            (403, {}, 'api_permission'), (404, {'code':'model_not_found'}, 'api_model'),
            (400, {'code':'context_length_exceeded'}, 'api_input_limit'),
            (429, {'code':'rate_limit_exceeded'}, 'api_rate_limit'),
            (429, {'type':'rate_limit_error'}, 'api_rate_limit'),
            (429, {'type':'insufficient_quota'}, 'api_quota'),
            (429, {'code':'credit_balance_exhausted'}, 'api_quota'),
            (429, {'code':'project_spend_limit_exceeded'}, 'api_quota'),
            (429, {'code':['private-unknown']}, 'api_limit'),
            (500, {}, 'api_server'), (503, {}, 'api_server'), (504, {}, 'api_timeout'),
        ]
        for status, error, expected in cases:
            with self.subTest(status=status, error=error):
                response.status = status
                response.read.return_value = json.dumps({'error':{**error,'message':'private-text'}}).encode()
                self.assert_api_error(expected)
        self.assertEqual(len(cases), https.return_value.request.call_count)
        self.assertEqual(len(cases), https.return_value.close.call_count)

    @patch('http.client.HTTPSConnection')
    def test_transport_errors_do_not_leak_exception_text(self, https):
        from socket import gaierror
        from ssl import SSLError
        from http.client import IncompleteRead
        http = https.return_value
        for exc, expected in [(TimeoutError, 'api_timeout'), (SSLError, 'api_tls'), (gaierror, 'api_dns'),
                              (ConnectionResetError, 'api_network'), (IncompleteRead, 'api_network')]:
            with self.subTest(exc=exc):
                http.getresponse.side_effect = exc('private-transport')
                self.assert_api_error(expected)
        http.getresponse.side_effect = None
        response = http.getresponse.return_value
        response.read.side_effect = TimeoutError('private-read')
        response.status = 429
        self.assert_api_error('api_limit')
        response.status = 200
        self.assert_api_error('api_timeout')
        https.side_effect = SSLError('private-handshake')
        self.assert_api_error('api_tls')

    @patch('http.client.HTTPSConnection')
    def test_failed_incomplete_refusal_and_invalid_output(self, https):
        response = https.return_value.getresponse.return_value
        response.status = 200
        def completed(part):
            return {'status':'completed','output':[{'type':'message','role':'assistant','content':[part]}]}
        for payload, code in [
            ({'status':'failed','error':{'code':'server_error','message':'private-detail'}}, 'api_server'),
            ({'status':'failed','error':{'code':'private-provider-error'}}, 'api_failed'),
            ({'status':'incomplete','incomplete_details':{'reason':'max_output_tokens'}}, 'api_output_limit'),
            ({'status':'incomplete','incomplete_details':{'reason':'content_filter'}}, 'api_refusal'),
            ({'status':'incomplete'}, 'api_incomplete'),
            (completed({'type':'refusal','refusal':'private-output'}), 'api_refusal'),
            (completed({'type':'output_text','text':'private-output'}), 'api_format'),
            (completed({'type':'output_text','text':'[]'}), 'api_format'),
            ({'status':'completed','output':[]}, 'api_format'),
            ({'status':'completed','output':[{'type':'tool_call'}]}, 'api_format'),
            ([], 'api_format'),
        ]:
            with self.subTest(code=code):
                response.read.return_value = json.dumps(payload).encode()
                self.assert_api_error(code)
        response.read.return_value = b' '*4_000_001
        self.assert_api_error('api_too_large')
        response.read.assert_called_with(4_000_001)

    @patch('radar.model_recommend.scan',return_value={'items':[]})
    @patch('radar.model_recommend.recent_work',return_value={})
    @patch('radar.model_recommend.GitHub')
    def test_api_both_passes_and_no_codex_fallback(self, github, *unused):
        import base64
        github.return_value.get.side_effect = [
            {'items':[{'full_name':'demo/low','stargazers_count':2},
                      {'full_name':'demo/unknown'}, {'full_name':'demo/test','stargazers_count':3}]},
            {'content':base64.b64encode(b'test '*22).decode()}]
        plan = {'needs':[{'query':'pdf tables','pain_point':'tables'}]}
        settings = dict(MODEL_DEFAULTS, model_provider='openai', api_model='api-test', reasoning_effort='xhigh', min_stars=3)
        with patch('radar.model_recommend._run_api',side_effect=[plan, {'selected':[], 'summary':'ok'},
                                                                  ModelError('invalid_key')]) as api, \
             patch('radar.model_recommend._run_model') as codex:
            result = recommend_with_codex(Path('unused'), settings=settings)
            self.assertEqual('openai', result['recommendation_mode'])
            self.assertIn('demo/test',api.call_args.args[0])
            self.assertNotIn('demo/low',api.call_args.args[0])
            self.assertNotIn('demo/unknown',api.call_args.args[0])
            self.assertIn('stars%3A%3E%3D3', github.return_value.get.call_args_list[0].args[0])
            self.assertEqual('api-test', result['model'])
            self.assertEqual([('api-test','xhigh')]*2, [call.args[-2:] for call in api.call_args_list])
            with self.assertRaises(ModelError):
                recommend_with_codex(Path('unused'), settings=settings)
            codex.assert_not_called()
