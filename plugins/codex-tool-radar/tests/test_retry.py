"""End-to-end synthetic recommendation attempts. No model or repository network I/O."""
import base64
import contextlib
from datetime import datetime, timezone
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

from radar import cli, rec_history, retry
from radar.github import GitHubError
from radar.model_config import ModelError, MESSAGES
from radar.scheduler import load_settings, run_action
from radar.server import RadarServer
from radar.state import atomic_json, read_json


def plan(expand=False):
    need = dict(query='pdf analysis', pain_point='private-planning-detail')
    if expand:
        need['alternate_query'] = 'document reports'
    return {'needs':[need]}


def selected(name):
    return {'selected':[{'candidate_id':'org/'+name, 'reason':'why', 'use_case':'when',
                         'project_description':'what', 'existing_tools_comparison':'how'}], 'summary':'ok'}


class Attempts(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.state = self.home/'tool-radar'
        self.root = Path(__file__).resolve().parents[1]
        self.report = self.state/'reports'/'recommend.json'
        self.old = {'generated_at':'2026-01-01T00:00:00+00:00','candidates':[{'full_name':'old/item'}]}
        atomic_json(self.report, self.old)
        atomic_json(self.state/'settings.json', {'model_provider':'openai','api_model':'gpt-6.3-astra',
                    'reasoning_effort':'max','recommendation_count':1, 'repeat_days':7})
        self.stages = []
        self.github_calls = []
        self.fake_hosts = []
        self.answers = []
        self.searches = []
        self.commands = []
        def start(p):
            self.addCleanup(p.stop)
            return p.start()
        start(patch('radar.scheduler._queue_notice'))
        start(patch.dict(os.environ, {'TOOL_RADAR_OPENAI_API_KEY':'sk-test-only'}))
        start(patch('radar.model_recommend.scan', return_value={'items':[]}))
        start(patch('radar.model_recommend.recent_work', return_value={}))
        start(patch('radar.model_recommend.GitHub')).return_value.get.side_effect = self.get
        start(patch('radar.model_recommend._run_api', side_effect=self.model))
        start(patch('radar.model_recommend._run_model', side_effect=AssertionError('No account fallback')))
        if os.name != 'nt':
            # Windows tests exercise the real user-scoped encryption.
            start(patch('radar.retry._dpapi',side_effect=lambda buf, n, protect: buf.raw[:n][::-1]))
        self.server = RadarServer(home=self.home, runner=self.runner)
        self.addCleanup(self.server.close)

    def runner(self, command, **kw):
        self.commands.append(command)
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = cli.main(command[command.index('--home'):])
        return subprocess.CompletedProcess(command,code,stdout.getvalue(),stderr.getvalue())

    def get(self, path):
        self.github_calls.append(path)
        if path.startswith('/search/'):
            self.stages.append(self.current()['stage'])
            rows = self.searches.pop(0)
            if rows is None:
                raise GitHubError('unavailable')
            return {'items':[{'full_name':'org/'+name,'stargazers_count':42} for name in rows]}
        return {'content':base64.b64encode(b'private-readme-text '*10).decode()}

    def model(self, prompt, schema, model, effort, **kw):
        kw['usage'].start()
        kw['usage'].capture({'usage':{'input_tokens':100, 'cached_input_tokens':0, 'output_tokens':3}})
        self.assertEqual((model,effort),('gpt-6.3-astra','max'))
        run = self.current()
        self.stages.append(run['stage'])
        self.fake_hosts.append('plan' if 'needs' in schema['properties'] else 'rank')
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    def current(self):
        return self.server.snapshot()['recommendation_run']

    def execute(self, token=None):
        return run_action(self.home, self.root, 'recommend', runner=self.runner, resume_id=token)

    def failure(self, code, token=None):
        with self.assertRaises(ModelError) as caught:
            self.execute(token)
        self.assertEqual(code,caught.exception.code)
        return self.current()

    def preview(self, code, token=None):
        result = self.execute(token)
        self.assertEqual(code,result['partial_error'])
        self.assertTrue(result['search_stats']['ranking_fallback'])
        self.assertFalse(result['candidates'])
        self.assertTrue(result['preview_candidates'])
        self.assertNotIn('readme_excerpt', json.dumps(result))
        self.assertNotIn('private-planning-detail', json.dumps(result))
        snapshot = self.server.snapshot()
        self.assertEqual(snapshot['reports']['recommend']['candidates'][0]['full_name'],'old/item')
        self.assertEqual(snapshot['ranking_preview']['candidates'],result['preview_candidates'])
        self.assertEqual(self.old,read_json(self.report,{}))
        self.assertNotIn('org/test',rec_history.history(self.state))
        self.assertEqual(snapshot['recommendation_run']['status'],'partial')
        return snapshot['recommendation_run']

    def test_resume_after_search_then_rank_then_success_without_repaying_completed_steps(self):
        self.answers = [plan(),ModelError('api_timeout'),selected('test')]
        self.searches = [None,['test']]
        run = self.failure('github_search')
        self.assertEqual('search',run['resume_stage'])
        self.assertEqual(self.old,read_json(self.report,{}))
        first = run['resume_id']
        run = self.preview('api_timeout',first)
        self.assertEqual('ranking',run['resume_stage'])
        self.assertEqual(MESSAGES['api_timeout'],run['error'])
        self.assertEqual(self.old,read_json(self.report,{}))
        self.assertFalse((self.state/'recommendations.json').exists())
        self.assertNotEqual(run['resume_id'],first)
        for text in [json.dumps(self.server.snapshot()),(self.state/retry.CHECKPOINT).read_text()]:
            for secret in ('private-planning-detail','private-readme-text','sk-test-only'):
                self.assertNotIn(secret,text)
        self.failure('resume_invalid',first)
        self.assertEqual(2,len(self.commands))
        result = self.execute(run['resume_id'])
        self.assertEqual('org/test',result['candidates'][0]['full_name'])
        self.assertEqual('completed',self.current()['status'])
        self.assertFalse(self.current()['can_resume'])
        self.assertEqual({},read_json(self.state/retry.CHECKPOINT,None))
        self.assertEqual(['plan','rank','rank'],self.fake_hosts)
        usage_runs = self.server.snapshot()['usage_runs']
        self.assertEqual([[c['stage'] for c in r['calls']] for r in usage_runs],
                         [['ranking'], ['ranking'], ['planning']])
        self.assertEqual([r['status'] for r in usage_runs], ['completed','failed','failed'])
        self.assertEqual(3,len(self.github_calls))
        self.assertEqual(['planning','search','search','ranking','ranking'],self.stages)
        self.failure('resume_invalid',run['resume_id'])
        self.assertEqual(3,len(self.commands))

    def test_same_context_reuses_plan_only_and_change_invalidates_it(self):
        self.answers = [plan(), selected('first'), selected('second'), plan(), selected('third')]
        self.searches = [['first'], ['second'], ['third']]
        first = self.execute()
        self.assertNotIn('plan_reused', first['search_stats'])
        saved = (self.state/retry.PLAN_CACHE).read_text()
        self.assertNotIn('private-planning-detail', saved)
        self.assertNotIn('sk-test-only', saved)
        self.assertNotIn('pdf analysis', saved)
        other = self.execute()
        self.assertTrue(other['search_stats']['plan_reused'])
        self.assertEqual(other['candidates'][0]['full_name'], 'org/second')
        self.assertEqual(self.fake_hosts, ['plan', 'rank', 'rank'])
        self.assertEqual(len(self.github_calls), 4)
        with patch('radar.model_recommend.recent_work',return_value={'usage_evidence':[{'type':'skill_read','name':'unmapped','count':1}]}):
            changed = self.execute()
        self.assertNotIn('plan_reused', changed['search_stats'])
        self.assertEqual(self.fake_hosts, ['plan','rank','rank','plan','rank'])
        self.assertEqual(changed['candidates'][0]['full_name'],'org/third')

    def test_work_plan_miss_on_identity_change_corruption_or_expiry(self):
        stub = type('Identity', (), {'fingerprint':'profile'})()
        key = retry.plan_key(stub, 'prompt', {}, 'role', 'test', 'high')
        terms = plan()['needs']
        with patch.object(retry.time,'time',return_value=1234):
            retry.store_plan(self.state,key,terms)
            self.assertEqual(terms,retry.cached_plan(self.state,key))
            for change in [('different',{},'role','test','high'), ('prompt',{},'role','other','high'),
                           ('prompt',{},'role','test','max'), ('prompt',{'type':'object'},'role','test','high')]:
                self.assertIsNone(retry.cached_plan(self.state,retry.plan_key(stub,*change)))
        with patch.object(retry.time,'time',return_value=1234+retry.TTL):
            self.assertIsNone(retry.cached_plan(self.state,key))
        atomic_json(self.state/retry.PLAN_CACHE, {'data':'wrong!'}, backup=False)
        self.assertIsNone(retry.cached_plan(self.state,key))

    def test_no_reuse_of_failed_plan_or_unranked_shortlist(self):
        self.answers = [plan(), ModelError('api_timeout'), plan(), selected('ok')]
        self.searches = [['test'], ['ok']]
        self.preview('api_timeout')
        self.assertFalse((self.state/retry.PLAN_CACHE).is_file())
        self.execute()
        self.assertEqual(self.fake_hosts,['plan','rank','plan','rank'])

    def test_independent_planning_model_and_usage(self):
        cfg=load_settings(self.home)
        cfg.update(api_planning_model='gpt-6.2-sol', api_planning_effort='high')
        atomic_json(self.state/'settings.json',cfg)
        self.searches=[['ok']]
        seen=[]
        def answer(prompt,schema,model,effort,*,usage,**kw):
            seen.append((model,effort))
            usage.start()
            usage.capture({'usage':{'input_tokens':100,'cached_input_tokens':0,'output_tokens':30}})
            return plan() if 'needs' in schema['properties'] else selected('ok')
        with patch('radar.model_recommend._run_api', side_effect=answer):
            result = self.execute()
        self.assertEqual(seen,[('gpt-6.2-sol','high'),('gpt-6.3-astra','max')])
        self.assertEqual(result['planning_model'],'gpt-6.2-sol')
        self.assertEqual(result['planning_effort'],'high')
        calls=self.server.snapshot()['usage_runs'][0]['calls']
        self.assertEqual([c['model'] for c in calls],[x[0] for x in seen])
        self.assertNotEqual(calls[0]['estimated_usd'],calls[1]['estimated_usd'])

    def test_cached_repository_count_survives_ranking_resume(self):
        self.answers = [plan(), ModelError('api_network'), selected('test')]
        self.searches = [['test']]
        with patch('radar.model_recommend.GitHub') as client:
            github = client.return_value
            github.get.side_effect = self.get
            github.quota_status.return_value = {'cache_hits':1}
            token = self.preview('api_network')['resume_id']
            self.assertEqual(1, read_json(self.report.parent/'ranking-preview.json',{})['search_stats']['github_cache_hits'])
            self.assertEqual(self.old,read_json(self.report,{}))
            github.quota_status.return_value = {'cache_hits':0}
            report = self.execute(token)
            self.assertEqual(1, report['search_stats']['github_cache_hits'])
            self.assertEqual(['plan','rank','rank'], self.fake_hosts)
            self.assertEqual(2, len(self.github_calls))

    def test_partial_result_survives_extra_ranking_and_counts_once(self):
        settings = load_settings(self.home)
        settings.update(recommendation_count=2,repeat_days=-1)
        atomic_json(self.state/'settings.json',settings)
        error = ModelError('api_server')
        error.network = {'route':'system','phase':'http','attempts':1}
        self.answers = [plan(True),selected('first'),error,selected('third')]
        self.searches = [['first','second'],['third']]
        result = self.execute()
        self.assertEqual('org/first',result['candidates'][0]['full_name'])
        self.assertEqual(read_json(self.report,{}),self.old)
        self.assertNotIn('org/first',rec_history.history(self.state))
        run = self.current()
        self.assertEqual(('partial','extra_ranking','ranking'),(run['status'],run['stage'],run['resume_stage']))
        failure = self.server.snapshot()['recommendation_failures'][0]
        self.assertEqual({k:failure[k] for k in error.network}, error.network)
        self.assertNotIn('partial_network',read_json(self.report,{}))
        result = self.execute(run['resume_id'])
        self.assertEqual(['org/first','org/third'],[c['full_name'] for c in result['candidates']])
        self.assertNotIn('partial_error',result)
        self.assertEqual(['plan','rank','rank','rank'],self.fake_hosts)
        self.assertEqual(5,len(self.github_calls))
        for name in ('org/first','org/third'):
            self.assertEqual(1,rec_history.history(self.state)[name]['times_recommended'])

    def test_reading_is_one_signal_per_verified_batch_and_never_a_retry_stage(self):
        atomic_json(self.state/'settings.json',load_settings(self.home)|{'recommendation_count':2})
        self.answers = [plan(True),selected('first'),selected('third')]
        self.searches = [['first','second'],['third']]
        signals = []
        def get(path):
            current = self.server.recommendation_status()
            signals.append((current['stage'],current.get('activity')))
            return self.get(path)
        with patch('radar.model_recommend.GitHub') as client, patch.object(retry, 'atomic_json', wraps=atomic_json) as writes:
            client.return_value.get.side_effect = get
            self.execute()
        self.assertEqual(signals, [('search',None),('search','reading'),('search','reading'),
                                   ('extra_search',None),('extra_search','reading')])
        signals = [call.args[1]['stage'] for call in writes.call_args_list
                   if call.args[0].name == retry.PROGRESS and call.args[1].get('activity') == 'reading']
        self.assertEqual(signals,['search','extra_search'])
        self.assertNotIn('activity',read_json(self.state/retry.PROGRESS,{}))
        self.assertNotIn('activity',self.current())
        self.assertEqual(self.fake_hosts,['plan','rank','rank'])

    def test_reading_projection_is_scoped_and_rejects_stale_or_corrupt_activity(self):
        ident = 'a'*32
        live = dict(status='running',run_id=ident,started_at=datetime.now(timezone.utc).isoformat())
        atomic_json(self.state/'schedule-runs.json',{'recommend':live})
        self.server.jobs[ident] = dict(status='running',action='recommend')
        record = dict(id=ident,stage='search',activity='reading',other='private')
        path = self.state/retry.PROGRESS
        atomic_json(path,record,backup=False)
        self.assertEqual(retry.progress(self.state,ident),'search')
        self.assertEqual(self.server.snapshot()['recommendation_run']['activity'],'reading')
        self.assertEqual(self.server.job(ident)['activity'],'reading')
        self.assertNotIn('private',str(self.server.job(ident)))
        for changed in [dict(status='failed'),dict(status='completed'),dict(status='partial'),
                        dict(started_at='2001-01-01T00:00:00+00:00')]:
            self.assertNotIn('activity',retry.status(self.state,live|changed,None))
        for corrupt in [dict(id='b'*32),dict(activity='private'),dict(activity=['reading']),
                        dict(stage='ranking'),dict(stage='unknown')]:
            atomic_json(path,record|corrupt,backup=False)
            self.assertNotIn('activity',self.server.job(ident))
        path.write_bytes(b'not json')
        self.assertEqual(self.server.job(ident)['stage'],'prepare')
        self.assertNotIn('activity',self.server.job(ident))

    def test_no_reading_activity_for_empty_search(self):
        self.answers = [plan()]
        self.searches = [[]]
        with patch.object(retry,'atomic_json', wraps=atomic_json) as writes:
            self.execute()
        self.assertFalse(any('activity' in c.args[1] for c in writes.call_args_list))

    def test_large_shortlist_disconnect_preserves_progress_then_only_ranks_remaining(self):
        atomic_json(self.state/'settings.json',load_settings(self.home)|{'recommendation_count':10})
        self.searches = [[f'tool{i}' for i in range(40)]]
        problem = ModelError('api_network')
        problem.network = dict(route='system', phase='receive', attempts=1)
        self.answers = [plan(),selected('tool0'),problem,selected('tool20')]
        payloads, limits = [], []
        def capture(prompt, schema, *args, **kwargs):
            if 'selected' in schema['properties']:
                payloads.append(json.loads(prompt.split('DATA=',1)[1]))
                limits.append(schema['properties']['selected']['maxItems'])
            return self.model(prompt,schema,*args,**kwargs)
        with patch('radar.model_recommend._run_api', side_effect=capture):
            result = self.execute()
            self.assertEqual(result['partial_error'], 'api_network')
            snap = self.server.snapshot()
            self.assertEqual(len(snap['usage_runs'][0]['calls']),3)
            self.assertEqual(snap['ranking_preview']['evaluated'],20)
            self.assertEqual(snap['ranking_preview']['verified'],40)
            self.assertEqual(read_json(self.report,{}), self.old)
            self.assertNotIn('org/tool0',rec_history.history(self.state))
            before = self.github_calls.copy()
            completed = self.execute(snap['recommendation_run']['resume_id'])
        self.assertEqual(before,self.github_calls)
        self.assertEqual(limits,[5,9,9])
        self.assertEqual([len(d['candidates']) for d in payloads], [20,20,20])
        self.assertEqual(payloads[1]['candidates'],payloads[2]['candidates'])
        self.assertEqual(payloads[2]['already_selected'],['org/tool0'])
        self.assertEqual(completed['search_stats']['evaluated'],40)
        self.assertEqual([row['full_name'] for row in completed['candidates']],['org/tool0','org/tool20'])
        self.assertIsNone(self.server.snapshot()['ranking_preview'])
        self.assertEqual(rec_history.history(self.state)['org/tool0']['times_recommended'],1)
        self.assertEqual(self.fake_hosts,['plan','rank','rank','rank'])

    def test_legacy_checkpoint_cannot_resubmit_config_dump(self):
        self.searches = [['test','config']]
        self.answers = [plan(),ModelError('api_timeout'),selected('test')]
        token = self.preview('api_timeout')['resume_id']
        attempt = retry.Attempt(self.state,load_settings(self.home),token,token)
        record = attempt.previous
        record['pending']['org/config']['description'] = 'CONFIG_OPTION=y '*10000
        attempt.save('ranking',record['plan'],**{k:record[k] for k in
                     ('result','entries','samples','pending','summaries','remaining_time')})
        attempt.stage('ranking')
        with patch('radar.model_recommend._run_api',side_effect=self.model) as send:
            result = self.execute(token)
        self.assertEqual(send.call_count,1)
        self.assertNotIn('CONFIG_OPTION',send.call_args.args[0])
        self.assertNotIn('org/config',send.call_args.args[0])
        self.assertEqual(result['search_stats']['evaluated'],1)
        self.assertEqual(result['search_stats']['verified'],1)

    def test_failed_supplement_search_reuses_first_selection(self):
        atomic_json(self.state/'settings.json',load_settings(self.home)|{'recommendation_count':2})
        self.answers = [plan(True),selected('first'),selected('third')]
        self.searches = [['first','second'],None,['third']]
        self.execute()
        self.assertEqual(read_json(self.report,{}),self.old)
        run = self.current()
        self.assertEqual('extra_search',run['resume_stage'])
        self.assertEqual('partial',run['status'])
        result = self.execute(run['resume_id'])
        self.assertEqual(['org/first','org/third'],[c['full_name'] for c in result['candidates']])
        self.assertEqual(['plan','rank','rank'],self.fake_hosts)

    def test_old_checkpoint_without_any_usable_candidate_does_not_replace_last_success(self):
        self.searches = [['config']]
        self.answers = [plan(),ModelError('api_network')]
        token = self.preview('api_network')['resume_id']
        attempt = retry.Attempt(self.state,load_settings(self.home),token,token)
        record = attempt.previous
        record['pending']['org/config']['description'] = 'CONFIG_OPTION=y '*10000
        attempt.save('ranking',record['plan'],**{k:record[k] for k in
                     ('result','entries','samples','pending','summaries','remaining_time')})
        attempt.stage('ranking')
        self.assertFalse(self.failure('resume_filtered', token)['can_resume'])
        self.assertEqual(read_json(self.report,{}),self.old)
        self.assertEqual(self.fake_hosts,['plan','rank'])

    def test_interrupted_before_query_assembly_keeps_validated_plan(self):
        self.answers = [plan(), selected('test')]
        self.searches = [['test']]
        with patch('radar.model_recommend.channels',side_effect=subprocess.TimeoutExpired('worker', 900)):
            run = self.failure('run_timeout')
        self.assertEqual(('search','search'), (run['stage'],run['resume_stage']))
        self.assertEqual([], self.github_calls)
        self.assertEqual('org/test',self.execute(run['resume_id'])['candidates'][0]['full_name'])
        self.assertEqual(['plan','rank'], self.fake_hosts)

    def test_discard_only_unsafe_terms_before_search_and_checkpoint(self):
        for term in ('https://private.test', 'sk-test123', 'C:/Users/name', 'secret token', 'owner/repo', 'OCR'):
            with self.subTest(term=term):
                invalid = plan()
                invalid['needs'][0]['broad_query'] = term
                self.answers = [invalid,selected('test')]
                self.searches = [None,['test']]
                run = self.failure('github_search')
                self.assertEqual('search',run['resume_stage'])
                entry = retry._load(self.state,load_settings(self.home),run['resume_id'])
                self.assertNotIn(term,json.dumps(entry))
                result = self.execute(run['resume_id'])
                self.assertEqual(1,result['search_stats']['plan_skipped'])
                self.assertEqual(['plan','rank'],self.fake_hosts[-2:])
                self.assertTrue(all(term not in path for path in self.github_calls))
                atomic_json(self.state/'settings.json',load_settings(self.home)|{'repeat_days':0})

    def test_no_valid_term_uses_only_local_constants(self):
        self.answers = [{'needs':[{'query':'sk-test123','pain_point':'private input'}]}, selected('test')]
        self.searches = [['test'],[]]
        result = self.execute()
        self.assertTrue(result['search_stats']['plan_fallback'])
        self.assertEqual(['workflow automation','developer productivity'], result['generic_queries'])
        self.assertNotIn('sk-test123',str(self.github_calls))
        self.assertEqual(['plan','rank'],self.fake_hosts)

    def test_preflight_does_not_spend_or_clear_an_unrelated_success(self):
        for status,code in [('unauthorized','github_auth'), ('unavailable','github_preflight'),
                            ('limited','github_rate_limit')]:
            with self.subTest(status=status), patch('radar.model_recommend.GitHub') as client:
                client.return_value.preflight.return_value = {'status':status}
                client.return_value.wait_for_quota.side_effect = GitHubError('limited','github_rate_limit')
                self.assertFalse(self.failure(code)['can_resume'])
                self.assertEqual([],self.fake_hosts)
                self.assertEqual(self.old,read_json(self.report,{}))

    def test_interrupted_handoff_can_resume_same_step_but_never_reoffer_finished_rank(self):
        self.answers = [plan(),ModelError('api_timeout'),selected('test')]
        self.searches = [['test']]
        token = self.preview('api_timeout')['resume_id']
        with patch.object(retry.Attempt,'save',side_effect=subprocess.TimeoutExpired('worker', 900)):
            run = self.failure('run_timeout',token)
        self.assertEqual(('ranking',token),(run['resume_stage'],run['resume_id']))
        self.assertEqual(['plan','rank'],self.fake_hosts)
        ledger = read_json(self.state/'schedule-runs.json',{})['recommend']
        for stage in ('extra_search', 'extra_ranking', 'saving'):
            self.assertFalse(retry.status(self.state,dict(ledger,stage=stage),load_settings(self.home))['can_resume'])
        self.execute(run['resume_id'])
        self.assertEqual(['plan','rank','rank'],self.fake_hosts)
        self.assertEqual(2,len(self.github_calls))

    def test_only_valid_alternate_can_recover_search_without_replanning(self):
        self.answers = [{'needs':[dict(query='PDF', broad_query='OCR',
                                      alternate_query='document analysis', pain_point='reports')]},
                        selected('test')]
        self.searches = [None,['test']]
        run = self.failure('github_search')
        result = self.execute(run['resume_id'])
        self.assertEqual(['document analysis'],result['generic_queries'])
        self.assertEqual(['plan','rank'],self.fake_hosts)
        self.assertEqual(3,len(self.github_calls))
        self.assertEqual(self.github_calls[0],self.github_calls[1])

    def test_interrupt_during_optional_star_sampling_resumes_only_local_save(self):
        self.answers = [plan(),selected('test')]
        self.searches = [['test']]
        with patch('radar.discovery.atomic_json',side_effect=subprocess.TimeoutExpired('worker', 900)):
            run = self.failure('run_timeout')
        self.assertEqual(('saving','saving'),(run['stage'],run['resume_stage']))
        self.assertEqual(self.old,read_json(self.report,{}))
        saved = self.execute(run['resume_id'])
        self.assertEqual('org/test',saved['candidates'][0]['full_name'])
        self.assertEqual('selected',saved['discovery_log'][0]['stage'])
        self.assertEqual(1,saved['search_stats']['pool_size'])
        self.assertEqual(['plan','rank'],self.fake_hosts)
        self.assertEqual(2,len(self.github_calls))

    def test_failed_save_never_repeats_completed_ranking(self):
        self.answers = [plan(),selected('test')]
        self.searches = [['test']]
        def fail_report(path, data, **kwargs):
            if path == self.report:
                raise PermissionError('private')
            atomic_json(path,data,**kwargs)
        with patch('radar.scheduler.atomic_json',side_effect=fail_report), self.assertRaises(RuntimeError):
            self.execute()
        run = self.current()
        self.assertEqual('saving', run['resume_stage'])
        self.assertEqual(self.old,read_json(self.report,{}))
        with self.assertRaises(RuntimeError):
            run_action(self.home,self.root,'recommend',runner=lambda *a,**kw: (_ for _ in ()).throw(OSError()),
                       resume_id=run['resume_id'])
        self.assertEqual(run['resume_id'],self.current()['resume_id'])
        self.execute(run['resume_id'])
        self.assertEqual('completed',self.current()['status'])
        self.assertEqual(['plan','rank'],self.fake_hosts)
        run, = self.server.snapshot()['usage_runs']
        self.assertEqual([c['stage'] for c in run['calls']], ['planning','ranking'])
        self.assertEqual(2,len(self.github_calls))
        self.assertEqual(1,rec_history.history(self.state)['org/test']['times_recommended'])

    def test_invalidated_resume_never_restarts_or_charges(self):
        self.answers = [plan(), ModelError('api_quota')]
        self.searches = [['test']]
        token = self.preview('api_quota')['resume_id']
        settings = load_settings(self.home)
        for change in ({'model_provider':'codex'},{'reasoning_effort':'high'},{'min_stars':20},
                       {'work_days':15},{'repeat_days':0},{'recommendation_count':2},{'use_codex_model':False}):
            atomic_json(self.state/'settings.json',settings|change)
            self.assertFalse(self.current()['can_resume'])
            self.failure('resume_invalid',token)
        atomic_json(self.state/'settings.json',settings)
        with patch.dict(os.environ, {'TOOL_RADAR_OPENAI_API_KEY':'sk-another'}):
            self.failure('resume_invalid',token)
        with patch('radar.retry.time.time',return_value=time.time()+3601):
            self.failure('resume_invalid',token)
        atomic_json(self.state/'interests.json',{'cad':'off'})
        self.failure('resume_invalid',token)
        atomic_json(self.state/'interests.json',{})
        self.assertTrue(self.current()['can_resume'])
        atomic_json(self.state/retry.CHECKPOINT,{'id':token,'data':'bad'},backup=False)
        self.failure('resume_invalid',token)
        self.assertEqual(1,len(self.commands))

    def test_failed_first_call_and_no_encryption_do_not_offer_invalid_retry(self):
        self.answers = [ModelError('api_dns'),plan(),ModelError('api_network')]
        self.searches = [['test']]
        run = self.failure('api_dns')
        self.assertEqual('planning',run['stage'])
        self.assertFalse(run['can_resume'])
        with patch('radar.retry._dpapi',side_effect=OSError):
            run = self.preview('api_network')
            self.assertFalse(run['can_resume'])
        self.assertFalse((self.state/retry.CHECKPOINT).exists())
        self.assertEqual(self.old,read_json(self.report,{}))

    def test_explicit_resume_only_and_safe_stale_status(self):
        with self.assertRaises(ValueError):
            self.server.start('inventory',resume_id='a'*32)
        for bad in (None, '', 'a'*31, '../x', 5):
            with self.assertRaises(ValueError):
                self.server.dispatch('tools/call',{'name':'radar_run','arguments':{'action':'recommend','resume_id':bad}})
        run = {'status':'failed','started_at':'2026-01-01T01:00:00+00:00','error_code':'private-error'}
        atomic_json(self.state/'schedule-runs.json',{'recommend':run})
        self.assertNotIn('error',self.current())
        self.assertFalse(self.current()['can_resume'])
        atomic_json(self.state/'schedule-runs.json',{'recommend':dict(run,status='running')})
        self.assertEqual('failed',self.current()['status'])
        self.assertNotIn('private-error',self.current()['error'])

    def test_mcp_status_keeps_safe_failure_and_reopens(self):
        def fail(command, **kw):
            ident = command[command.index('--run-id')+1]
            atomic_json(self.state/retry.PROGRESS,{'id':ident,'stage':'planning'},backup=False)
            self.stages.append(self.server.job(ident)['stage'])
            return subprocess.CompletedProcess(command,1,'','radar-model:api_rate_limit')
        self.server.runner = fail
        job = self.server.start('recommend')
        for _ in range(150):
            job = self.server.job(job['job_id'])
            if job['status']=='failed':
                break
            time.sleep(.01)
        self.assertEqual(['planning'],self.stages)
        self.assertEqual(MESSAGES['api_rate_limit'],job['error'])
        reopened = RadarServer(home=self.home)
        self.addCleanup(reopened.close)
        self.assertEqual(job['error'],reopened.snapshot()['recommendation_run']['error'])
        self.assertEqual('planning',job['stage'])
