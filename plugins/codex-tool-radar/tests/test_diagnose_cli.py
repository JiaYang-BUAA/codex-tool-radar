"""Offline coverage for the manual-only workflow diagnosis worker and its scheduler."""
import contextlib
from datetime import datetime, timezone
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import types
import unittest
from unittest.mock import Mock, patch

from radar import cli, retry
from radar.model_config import ModelError, RUN_TIMEOUT
from radar.scheduler import BusyError, DIAGNOSIS_TIMEOUT, process_lock, run_action, tick
from radar.state import atomic_json, read_json


class DiagnosisCommands(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.state = self.home/'tool-radar'
        self.root = Path(__file__).resolve().parents[1]
        self.report = self.state/'reports/diagnose.json'
        self.log = self.state/'schedule-runs.json'
        self.previous = {'mode':'rules','items':[{'title':'previous'}]}
        self.preferences = {'use_codex_model':True,'model_provider':'openai',
                            'api_model':'gpt-6.3-astra','reasoning_effort':'max'}
        atomic_json(self.state/'settings.json',self.preferences)
        atomic_json(self.report,self.previous)
        self.calls = []
        self.analyze = Mock(return_value={'mode':'openai','items':[{'title':'current'}]})
        fake = types.SimpleNamespace(run_diagnosis=self.analyze)
        override = patch.dict(sys.modules,{'radar.ai_diagnosis':fake})
        override.start()
        self.addCleanup(override.stop)

    def runner(self, command, **kwargs):
        self.calls.append((command,kwargs))
        stdout,stderr = io.StringIO(),io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = cli.main(command[command.index('--home'):])
        return subprocess.CompletedProcess(command,code,stdout.getvalue(),stderr.getvalue())

    def execute(self, **kwargs):
        return run_action(self.home,self.root,'diagnose',runner=self.runner,**kwargs)

    def test_saved_settings_and_job_id_reach_worker_without_touching_recommendation(self):
        recommendation = {'status':'completed','started_at':datetime.now(timezone.utc).isoformat()}
        atomic_json(self.log,{'recommend':recommendation})
        atomic_json(self.state/retry.CHECKPOINT,{'sentinel':True})
        token = 'a'*32
        def analyze(home,state,settings,run_id):
            self.assertEqual((home,state,run_id),(self.home,self.state,token))
            self.assertTrue(self.preferences.items() <= settings.items())
            pending = read_json(self.log,{})['diagnose']
            self.assertEqual((pending['status'],pending['run_id']),('running',token))
            with self.assertRaises(BusyError), process_lock(self.state/'recommend.lock'):
                self.fail('diagnosis missed shared usage lock')
            return {'mode':'openai','items':[{'title':'current'}]}
        self.analyze.side_effect = analyze
        with patch.dict(os.environ,{'OPENAI_API_KEY':'test-placeholder'}):
            result = self.execute(run_id=token)
        self.analyze.assert_called_once()
        command,options = self.calls[0]
        self.assertNotIn('test-placeholder',' '.join(command))
        self.assertNotIn('env',options)
        self.assertEqual(options['timeout'],DIAGNOSIS_TIMEOUT)
        self.assertGreater(DIAGNOSIS_TIMEOUT,480)
        self.assertLessEqual(DIAGNOSIS_TIMEOUT,RUN_TIMEOUT)
        self.assertEqual(result,read_json(self.report,{}))
        self.assertEqual(self.previous,read_json(self.report.with_suffix('.json.bak'),{}))
        runs = read_json(self.log,{})
        self.assertEqual(runs['recommend'],recommendation)
        self.assertEqual((runs['diagnose']['status'],runs['diagnose']['run_id']),('completed',token))
        self.assertIn('completed_at',runs['diagnose'])
        self.assertEqual(read_json(self.state/retry.CHECKPOINT,{}),{'sentinel':True})
        self.assertFalse((self.state/'recommendations.json').exists())

    def test_context_is_free_and_does_not_replace_manual_diagnosis(self):
        with patch.dict(os.environ,{'TOOL_RADAR_OPENAI_API_KEY':'placeholder','OPENAI_API_KEY':'fallback'}), \
                patch('radar.cli.recent_work',return_value={'usage_evidence':[]}), \
                patch('radar.cli.scan',return_value={'items':[]}), \
                patch('radar.cli.effective',return_value=[]):
            report = run_action(self.home,self.root,'context',runner=self.runner)
        self.analyze.assert_not_called()
        self.assertIn('efficiency',report)
        command,opts = self.calls[0]
        self.assertEqual(command[-4:],['--days','14','--limit','30'])
        for name in ('OPENAI_API_KEY','TOOL_RADAR_OPENAI_API_KEY'):
            self.assertNotIn(name,opts['env'])
        self.assertEqual(self.previous,read_json(self.report,{}))
        self.assertNotIn('diagnose',read_json(self.log,{}))

    def test_rule_mode_and_direct_cli_output(self):
        self.preferences['use_codex_model'] = False
        atomic_json(self.state/'settings.json',self.preferences)
        self.analyze.return_value = {'mode':'rules','items':[]}
        saved = self.home/'local.json'
        alternate = self.home/'local-state'
        args = ['--home',str(self.home),'--state-dir',str(alternate),'--output',str(saved),'diagnose']
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main(args),0)
        _,state,settings,run_id = self.analyze.call_args.args
        self.assertTrue(retry.valid_id(run_id))
        self.assertEqual(state,alternate)
        self.assertFalse(settings['use_codex_model'])
        self.assertEqual('rules',read_json(saved,{})['mode'])
        self.assertEqual(self.previous,read_json(self.report,{}))

    def test_model_failure_sends_only_known_codes_and_keeps_last_report(self):
        problem = ModelError('api_network')
        problem.network = dict(attempts=1,phase='receive',route='direct',secret='must-not-pass')
        self.analyze.side_effect = problem
        with self.assertRaises(ModelError) as caught:
            self.execute()
        self.assertEqual(caught.exception.code,'api_network')
        log = read_json(self.log,{})
        self.assertNotIn('must-not-pass',json.dumps(log))
        self.assertEqual(log['diagnose']['error_code'],'api_network')
        self.assertEqual(log['diagnose']['phase'],'receive')
        self.assertEqual(log['diagnose']['status'],'failed')
        self.assertNotIn('recommend',log)
        self.assertEqual(self.previous,read_json(self.report,{}))

    def test_timeout_and_invalid_results_never_replace_success(self):
        for answer,code in [(subprocess.TimeoutExpired('diagnose',600),'diagnosis_timeout'),
                            (RuntimeError('sensitive local text'),'diagnosis_failed'),
                            ({'mode':'openai','items':'malformed'},'invalid_diagnosis'),
                            ({'mode':'openai','items':[],'partial_error':'api_timeout'},'api_timeout')]:
            with self.subTest(code=code):
                if isinstance(answer,Exception):
                    self.analyze.side_effect = answer
                else:
                    self.analyze.side_effect = None
                    self.analyze.return_value = answer
                with self.assertRaises(ModelError) as caught:
                    self.execute()
                self.assertEqual(caught.exception.code,code)
                log = read_json(self.log,{})['diagnose']
                self.assertEqual(log['error_code'],code)
                self.assertNotIn('sensitive local text',json.dumps(log))
                self.assertEqual(self.previous,read_json(self.report,{}))

    def test_only_explicit_manual_runs_and_no_overlapping_calls(self):
        for args in ({'query':'abc'},{'next_batch':True},{'resume_id':'b'*32},
                     {'scheduled_at':datetime.now(timezone.utc)},{'run_id':'bad-id'}):
            with self.assertRaises((ValueError,ModelError)):
                self.execute(**args)
        self.assertEqual(tick(self.home,self.root,runner=self.runner)['actions'],[])
        self.assertFalse(self.calls)
        with process_lock(self.state/'run.lock'),self.assertRaises(BusyError):
            self.execute()
        with process_lock(self.state/'recommend.lock'),contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(cli.main(['--home',str(self.home),'diagnose']),1)
        self.analyze.assert_not_called()
        self.assertEqual(self.previous,read_json(self.report,{}))
