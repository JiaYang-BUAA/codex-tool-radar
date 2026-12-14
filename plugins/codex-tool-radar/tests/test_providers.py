"""Model preferences and provider isolation. Synthetic fixtures only."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from radar.model_config import ModelError, MODEL_DEFAULTS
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

    def test_star_setting_preserved_and_validated(self):
        self.assertEqual(load_settings(self.home)['min_stars'], 0)
        self.save(min_stars=500)
        self.assertEqual(self.save(model_provider='openai')['min_stars'],500)
        for bad in (True, -1, 1.2, '20', 2**53):
            with self.assertRaises(ValueError):
                self.save(min_stars=bad)
        self.assertEqual(load_settings(self.home)['min_stars'],500)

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
            self.assertEqual(snap['codex_models'], ['gpt-6.2-sol','other'])
            self.assertTrue(snap['api_key_configured'])
            self.assertNotIn('sk-fake', json.dumps(snap))
            with patch('radar.scheduler.configure_windows_task', return_value={}):
                result = server.dispatch('tools/call', {'name':'radar_settings','arguments':{
                    **snap['settings'], 'model_provider':'openai','api_model':'test-api'}})
            self.assertEqual('test-api', result['structuredContent']['settings']['api_model'])
            self.assertNotIn('sk-fake', self.config.read_text())
            self.assertEqual('openai',server.snapshot()['settings']['model_provider'])

    def test_missing_key_preserves_previous_report(self):
        self.save(model_provider='openai', use_codex_model=True)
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
    @patch('http.client.HTTPSConnection')
    def test_openai_structured_answer(self, https):
        http = https.return_value
        response = http.getresponse.return_value
        response.status = 200
        response.read.return_value = json.dumps({'status':'completed','output':[
            {'type':'reasoning'}, {'type':'message','role':'assistant',
            'content':[{'type':'output_text','text':json.dumps({'needs':[]})}]}]})
        self.assertEqual(_run_api('测试',PLAN_SCHEMA,'test-model','high'), {'needs':[]})
        https.assert_called_once_with('api.openai.com', timeout=240)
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
