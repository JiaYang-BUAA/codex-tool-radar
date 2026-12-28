"""Synthetic API requests, local-only proxy selection, retry and log tests."""
import io
import json
import os
from pathlib import Path
import ssl
import subprocess
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from radar import api_transport as api, diagnostics
from radar.model_config import ModelError
from radar.model_recommend import _run_api, PLAN_SCHEMA
from radar.scheduler import run_action
from radar.server import RadarServer
from radar.state import atomic_json, read_json


class TransportTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.server = RadarServer(home=self.home)
        self.addCleanup(self.server.close)
        def stub(p):
            self.addCleanup(p.stop)
            return p.start()
        stub(patch.dict(os.environ, {'TOOL_RADAR_OPENAI_API_KEY': 'sk-private-test'}))
        self.env = stub(patch.object(api.proxies, 'getproxies_environment', return_value={'no':'localhost'}))
        self.win = stub(patch.object(api.proxies, 'getproxies_registry', create=True,
                                     return_value={'https':'http://127.0.0.1:7890'}))
        self.skip = stub(patch.object(api.proxies, 'proxy_bypass_registry', create=True, return_value=False))
        self.https = stub(patch('http.client.HTTPSConnection'))
        self.sleep = stub(patch.object(api.time, 'sleep'))
        self.conn = self.https.return_value
        self.reply = self.conn.getresponse.return_value
        self.reply.status = 200
        self.reply.read.return_value = b'{"data":[{"id":"model"}]}'

    def probe(self, **kwargs):
        return self.server.dispatch('tools/call', dict(name='radar_test_connection',
                                                       arguments=kwargs))['structuredContent']

    def post(self, usage):
        return _run_api('private-work', PLAN_SCHEMA, 'sample', 'high', usage=usage)

    @staticmethod
    def response(status='completed'):
        return {'status':status,'model':'sample',
                'output':[{'type':'message','role':'assistant',
                           'content':[{'type':'output_text','text':'{"needs":[]}'}]}],
                'usage':{'input_tokens':12,'output_tokens':7,'total_tokens':19}}

    def stream(self, *events):
        body = ': heartbeat\r\n\r\n' + ''.join(
            'event: ' + event['type'] + '\r\ndata: ' + json.dumps(event) + '\r\n\r\n'
            for event in events)
        self.reply.getheader.return_value = 'text/event-stream; charset=utf-8'
        self.reply.readline.side_effect = io.BytesIO(body.encode()).readline
        self.reply.read.side_effect = AssertionError('SSE must be read incrementally')
        self.conn.request.reset_mock()
        return MagicMock()

    def assert_one_post(self, usage):
        self.conn.request.assert_called_once()
        request = self.conn.request.call_args
        self.assertEqual(('POST','/v1/responses'),request.args)
        self.assertIs(json.loads(request.kwargs['body'])['stream'],True)
        usage.start.assert_called_once()
        self.sleep.assert_not_called()

    def test_stream_completed_consumes_terminal_output_and_usage_once(self):
        final = self.response()
        usage = self.stream({'type':'response.created','response':{'status':'in_progress'}},
                            {'type':'response.output_text.delta','delta':'{"needs":["partial"]}'},
                            {'type':'response.completed','response':final},
                            {'type':'response.completed','response':final})
        self.assertEqual({'needs':[]},self.post(usage))
        self.assert_one_post(usage)
        usage.capture.assert_called_once_with(final)

    def test_stream_failed_or_incomplete_keeps_usage_and_rejects_partial_json(self):
        for status, expected in [('failed','api_server'),('incomplete','api_output_limit')]:
            with self.subTest(status=status):
                final = self.response(status)
                if status == 'failed':
                    final['error'] = {'code':'server_error','message':'private detail'}
                else:
                    final['incomplete_details'] = {'reason':'max_output_tokens'}
                usage = self.stream({'type':'response.'+status,'response':final})
                with self.assertRaises(ModelError) as failure:
                    self.post(usage)
                self.assertEqual(expected,failure.exception.code)
                self.assertNotIn('private detail',str(failure.exception))
                self.assert_one_post(usage)
                usage.capture.assert_called_once_with(final)

    def test_stream_error_event_never_uses_delta_or_resends(self):
        usage = self.stream({'type':'response.output_text.delta','delta':'{"needs":[]}'},
                            {'type':'error','code':'server_error','message':'private detail'})
        with self.assertRaises(ModelError) as failure:
            self.post(usage)
        self.assertNotIn('private detail',str(failure.exception))
        self.assert_one_post(usage)

    def test_stream_eof_or_reset_after_valid_json_does_not_commit_or_retry(self):
        for disconnect in (False,True):
            with self.subTest(disconnect=disconnect):
                usage = self.stream({'type':'response.output_text.done','text':'{"needs":[]}'})
                if disconnect:
                    read_line = self.reply.readline.side_effect
                    def interrupted(size=-1):
                        line = read_line(size)
                        if not line:
                            raise ConnectionResetError('private detail')
                        return line
                    self.reply.readline.side_effect = interrupted
                with self.assertRaises(ModelError) as failure:
                    self.post(usage)
                self.assertIn(failure.exception.code,('api_network','api_incomplete'))
                self.assertEqual(failure.exception.network['response_part'],'stream')
                safe = diagnostics.decode_error(diagnostics.encode_error(failure.exception))
                self.assertEqual(safe.network['response_part'],'stream')
                self.assertIn('流式响应', diagnostics.message(dict(safe.network, error_code=safe.code)))
                self.assertNotIn('private detail',str(failure.exception))
                self.assert_one_post(usage)
                usage.capture.assert_not_called()

    def test_stream_request_accepts_nonstreaming_json_response(self):
        final = self.response()
        self.reply.getheader.return_value = 'application/json; charset=utf-8'
        self.reply.read.return_value = json.dumps(final).encode()
        usage = MagicMock()
        self.assertEqual({'needs':[]},self.post(usage))
        self.reply.readline.assert_not_called()
        self.assert_one_post(usage)
        usage.capture.assert_called_once_with(final)

    def test_system_route_no_proxy_only_and_explicit_overrides(self):
        self.assertEqual(api.proxy_route(), ('system','http://127.0.0.1:7890'))
        self.skip.return_value = True
        self.assertEqual(api.proxy_route(), ('direct',None))
        self.env.return_value = dict(https='env.invalid:7891')
        self.assertEqual(api.proxy_route(), ('environment','env.invalid:7891'))
        self.env.return_value['no'] = '.openai.com'
        self.assertEqual(api.proxy_route(), ('direct',None))

    def test_probe_is_a_live_authenticated_get_and_cannot_accept_arguments(self):
        with self.assertRaises(ValueError):
            self.probe(key='not-accepted')
        self.https.assert_not_called()
        for _ in range(2):
            result = self.probe()
            self.assertTrue(result['ok'])
            self.assertEqual(('system',1), (result['route'],result['attempts']))
            self.assertNotIn('sk-private',str(result))
            self.assertNotIn('127.0.0.1',str(result))
        self.assertEqual(2,self.https.call_count)
        self.https.assert_called_with('127.0.0.1',7890,timeout=3)
        self.conn.set_tunnel.assert_called_with('api.openai.com',443)
        self.conn.request.assert_called_with('GET','/v1/models',headers={'Authorization':'Bearer sk-private-test'})
        self.assertFalse((self.home/'tool-radar/model-usage.json').exists())
        self.assertFalse((self.home/'tool-radar/api-models.json').exists())
        self.reply.status = 401
        self.assertEqual('invalid_key',self.probe()['code'])
        self.assertEqual(3,self.conn.request.call_count)

    @patch("radar.github.shutil.which", return_value=None)
    @patch("radar.github.build_opener")
    def test_github_fallback_retries_reads_within_budget(self, opener, _):
        from urllib.error import HTTPError
        from radar.github import GitHub, GitHubError
        fetch = opener.return_value.open
        fetch.side_effect = [TimeoutError(), io.BytesIO(b'{"items":[]}')]
        github = GitHub()
        self.assertEqual(github.system_proxy, 'http://127.0.0.1:7890')
        self.assertEqual(github.get('/test'), {'items':[]})
        self.assertEqual(fetch.call_count, 2)
        fetch.reset_mock()
        fetch.side_effect = HTTPError('https://api.github.com',429,'limit',{},None)
        with self.assertRaises(GitHubError):
            github.get('/limited')
        self.assertEqual(fetch.call_count, 1)
        fetch.reset_mock()
        fetch.side_effect = TimeoutError()
        github.deadline = api.time.monotonic()+.2
        with self.assertRaises(GitHubError):
            github.get('/over-budget')
        self.assertEqual(fetch.call_count, 1)

    def test_bad_proxy_never_falls_back_or_discloses_address(self):
        for proxy in ['socks5://127.0.0.1:9999','http://private:private@localhost:8080',
                      'http://localhost:bad','http://localhost/path']:
            self.env.return_value = {'https':proxy}
            result = self.probe()
            self.assertEqual('api_proxy_config',result['code'])
            self.assertNotIn(proxy,str(result))
        self.https.assert_not_called()

    def test_pre_send_retry_only_counts_actual_request(self):
        self.conn.connect.side_effect = [ssl.SSLEOFError('private'), None]
        self.reply.read.return_value = json.dumps({'status':'completed','output':[{
            'type':'message','role':'assistant','content':[{'type':'output_text','text':'{"needs":[]}'}]}]})
        usage = MagicMock()
        self.assertEqual({'needs':[]},self.post(usage))
        self.assertEqual(2,self.conn.connect.call_count)
        self.assertEqual(2,self.conn.close.call_count)
        self.assertEqual(1,self.conn.request.call_count)
        usage.start.assert_called_once()
        self.sleep.assert_called_once()

    def test_certificate_failure_is_terminal_no_usage(self):
        self.conn.connect.side_effect = ssl.SSLCertVerificationError('private')
        usage = MagicMock()
        with self.assertRaises(ModelError) as failure:
            self.post(usage)
        self.assertEqual('api_certificate',failure.exception.code)
        self.assertEqual(1,self.https.call_count)
        self.conn.request.assert_not_called()
        usage.start.assert_not_called()

    def test_dropped_get_is_retried_but_failed_post_is_never_replayed(self):
        self.conn.getresponse.side_effect = [ConnectionResetError(), self.reply]
        self.assertEqual(2,self.probe()['attempts'])
        self.conn.getresponse.side_effect = None
        for phase, method in [('send',self.conn.request),('receive',self.conn.getresponse)]:
            self.conn.reset_mock()
            method.side_effect = TimeoutError('private')
            with self.assertRaises(ModelError) as failure:
                self.post(MagicMock())
            self.assertEqual(phase, failure.exception.network['phase'])
            if phase == 'receive':
                self.assertEqual(failure.exception.network['response_part'],'headers')
            self.assertEqual(1,self.conn.request.call_count)
            method.side_effect = None

    def test_real_error_projection_across_cli_scheduler_and_snapshot(self):
        self.conn.connect.side_effect = ConnectionRefusedError('private address')
        with self.assertRaises(ModelError) as failure:
            self.post(MagicMock())
        detail = diagnostics.encode_error(failure.exception)
        self.assertEqual('radar-model:api_proxy|system|2|connect',detail)
        home = self.home
        state=home/'tool-radar'
        def failed(command, **kw):
            ident=command[command.index('--run-id')+1]
            atomic_json(state/'recommend-progress.json', dict(id=ident,stage='planning'))
            return subprocess.CompletedProcess(command,1,'',detail)
        with self.assertRaises(ModelError):
            run_action(home,home,'recommend',runner=failed)
        snapshot=self.server.snapshot()
        self.assertEqual('connect',snapshot['recommendation_run']['phase'])
        first,=snapshot['recommendation_failures']
        self.assertEqual((first['stage'],first['route'],first['attempts']),('planning','system',2))
        def ok(command, **kw):
            return subprocess.CompletedProcess(command,0,'{"candidates":[]}','')
        run_action(home,home,'recommend',runner=ok)
        self.assertEqual([first],self.server.snapshot()['recommendation_failures'])
        self.assertNotIn('private', (state/'schedule-runs.json').read_text(encoding='utf8'))

    def test_corrupt_metadata_is_filtered_and_history_bounded(self):
        row=dict(status='failed',completed_at='2026-12-18T00:00:00+00:00',stage='private',
                 error_code='private',route='private',phase='send',attempts=1)
        runs = {diagnostics.KEY:[row]*80}
        public=diagnostics.public(runs)
        self.assertEqual(10,len(public))
        self.assertNotIn('private',str(public))
        self.assertNotIn('private',str(diagnostics.decode_error('radar-model:api_tls|private|1|send').network))
        self.assertEqual([],diagnostics.public({diagnostics.KEY:[{},None,'private']}))

    def test_partial_failure_metadata_does_not_enter_report(self):
        def partial(command, **kw):
            return subprocess.CompletedProcess(command,0,json.dumps(dict(candidates=[],
                partial_error='api_timeout',partial_network=dict(route='direct',phase='receive',
                                                              attempts=1,comment='private'))),'')
        result=run_action(self.home,self.home,'recommend',runner=partial)
        self.assertNotIn('partial_network',result)
        row,=self.server.snapshot()['recommendation_failures']
        self.assertEqual('receive',row['phase'])
        self.assertNotIn('private',str(read_json(self.home/'tool-radar/schedule-runs.json',{})))
