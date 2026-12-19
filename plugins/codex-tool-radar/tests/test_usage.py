"""Exercise the real provider adapters and MCP view with synthetic local responses."""
import base64
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from radar import usage
from radar.model_config import ModelError
from radar.model_recommend import recommend_with_codex
from radar.server import RadarServer
from radar.state import read_json, atomic_json


def response(answer, **fields):
    info = dict(input_tokens=10_000, output_tokens=800, total_tokens=10_800,
                input_tokens_details=dict(cached_tokens=2_500, cache_write_tokens=1_500),
                output_tokens_details=dict(reasoning_tokens=600))
    message = dict(role='assistant', type='message', content=[dict(type='output_text', text=json.dumps(answer))])
    return json.dumps(dict(status='completed', model='gpt-6.3-astra', service_tier='default',
                           usage=info, output=[message]) | fields).encode()


class UsageTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.state = self.home/'tool-radar'
        self.server = RadarServer(home=self.home)
        self.addCleanup(self.server.close)
        def mock(name, **kw):
            stub = patch(name, **kw)
            self.addCleanup(stub.stop)
            return stub.start()
        mock('radar.model_recommend.scan', return_value={'items':[]})
        mock('radar.model_recommend.recent_work', return_value={})
        mock('radar.model_recommend._codex_cli', return_value='codex')
        mock('radar.model_recommend.api_key', return_value='sk-test-only')
        self.github = mock('radar.model_recommend.GitHub').return_value
        self.http = mock('http.client.HTTPSConnection').return_value
        self.reply = self.http.getresponse.return_value
        self.reply.status = 200

    def api(self):
        return recommend_with_codex(self.home, limit=2, settings={'model_provider':'openai'})

    def history(self):
        return self.server.snapshot()['usage_runs']

    def test_three_calls_reach_progress_and_snapshot_with_response_model_and_no_content(self):
        plan = {'needs':[dict(query='pdf tables', alternate_query='document reports', pain_point='private-plan')]}
        readme = {'content':base64.b64encode(b'private-readme '*12).decode()}
        def hits(*names):
            return {'items':[dict(full_name='org/'+name, stargazers_count=53) for name in names]}
        self.github.get.side_effect = [hits('first','second'), readme, readme, hits('third'), readme]
        answers = iter([plan, {'selected':[], 'summary':'private-result'}, {'selected':[], 'summary':'done'}])
        def read(_):
            run = self.history()[0]
            self.assertEqual(run['status'], 'running')
            self.server.jobs[run['run_id']] = dict(job_id=run['run_id'], action='recommend', status='running')
            job = self.server.job(run['run_id'])
            self.assertEqual(job['usage_runs'][0]['calls'][-1]['status'], 'running')
            return response(next(answers))
        self.reply.read.side_effect = read
        self.api()
        self.assertEqual(self.http.request.call_count, 3)
        run, = self.history()
        self.assertEqual((run['status'], run['provider']), ('completed','openai'))
        self.assertEqual([c['stage'] for c in run['calls']], list(usage.STAGES))
        for call in run['calls']:
            self.assertEqual(call['model'],'gpt-6.3-astra')
            self.assertEqual((call['total_tokens'], call['reasoning_tokens']), (10_800, 600))
            self.assertEqual((call['cached_input_tokens'], call['cache_write_tokens']), (2_500, 1_500))
            self.assertEqual(call['estimated_usd'], 0.096)
        raw = (self.state/usage.FILE).read_text(encoding='utf-8')
        for secret in ('private-', 'sk-test-only', 'org/first', 'output_text', 'document reports'):
            self.assertNotIn(secret,raw)

    def test_failed_incomplete_answer_retains_cost_unreported_timeout_stays_unknown(self):
        self.reply.read.return_value = response({}, status='incomplete')
        with self.assertRaises(ModelError):
            self.api()
        self.http.getresponse.side_effect = TimeoutError()
        with self.assertRaises(ModelError):
            self.api()
        new, old = self.history()
        self.assertEqual((new['status'], old['status']), ('failed', 'failed'))
        self.assertEqual(old['calls'][0]['status'], 'failed')
        self.assertEqual(old['calls'][0]['estimated_usd'], 0.096)
        self.assertIsNone(new['calls'][0]['estimated_usd'])
        self.assertIsNone(new['calls'][0]['total_tokens'])

    def test_preflight_and_refresh_make_no_calls_and_io_error_does_not_retry(self):
        with patch('radar.model_recommend.api_key', return_value=None), self.assertRaises(ModelError):
            self.api()
        self.assertEqual([], self.history())
        self.http.request.assert_not_called()
        self.reply.read.return_value = response({'needs':[]})
        with patch('radar.usage.atomic_json', side_effect=PermissionError()):
            self.api()
        self.assertEqual(self.http.request.call_count,1)

    def test_codex_terminal_usage_and_rejected_tool_and_timeout(self):
        event = json.dumps(dict(type='turn.completed', usage=dict(input_tokens=1000, cached_input_tokens=200,
                           output_tokens=100, reasoning_output_tokens=90)))
        def run(args, **kw):
            self.assertIn('--json', args)
            Path(args[args.index('--output-last-message')+1]).write_text('{"needs":[]}')
            return subprocess.CompletedProcess(args, 0, 'not json\n'+event)
        with patch('radar.model_recommend.subprocess.run', side_effect=run):
            recommend_with_codex(self.home)
        rejected = '{"item":{"type":"command_execution"}}\n'+event
        with patch('radar.model_recommend.subprocess.run', return_value=subprocess.CompletedProcess([],0,rejected)), \
                self.assertRaises(RuntimeError):
            recommend_with_codex(self.home)
        with patch('radar.model_recommend.subprocess.run',
                   side_effect=subprocess.TimeoutExpired([], 240, output=event.encode())), self.assertRaises(ModelError):
            recommend_with_codex(self.home)
        runs = self.history()
        self.assertEqual([r['status'] for r in runs], ['failed','failed','completed'])
        for row in runs:
            self.assertEqual(row['provider'], 'codex')
            call, = row['calls']
            self.assertEqual((call['total_tokens'], call['reasoning_tokens']), (1100,90))
            self.assertEqual(call['estimated_usd'],0.00262)

    def test_stale_run_projection_and_limit(self):
        with patch('radar.usage.LIMIT', 2):
            for _ in range(3):
                with usage.UsageRun(self.state, 'openai','unknown') as meter, meter.call('planning'):
                    meter.start()
                    meter.capture({'usage':{'total_tokens':71,'extra':'private-example'}})
        raw = read_json(self.state/usage.FILE,{})
        self.assertEqual(len(raw['runs']),2)
        run = raw['runs'][0]
        run.update(status='running', started_at=(datetime.now(timezone.utc)-timedelta(hours=2)).isoformat())
        run['calls'][0].update(status='running', prompt='private-injected')
        atomic_json(self.state/usage.FILE,raw,backup=False)
        history = self.history()
        self.assertNotIn('private-', json.dumps(history))
        self.assertEqual(history[0]['status'],'interrupted')
        self.assertEqual(history[0]['calls'][0]['status'],'interrupted')
        self.assertEqual(history[0]['calls'][0]['total_tokens'],71)
        self.assertIsNone(history[0]['calls'][0]['estimated_usd'])
        (self.state/usage.FILE).write_text('{')
        self.assertEqual(self.history(),[])
