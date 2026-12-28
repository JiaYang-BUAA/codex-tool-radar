"""Isolated recommendation round trips with actual CLI, history and encrypted state."""
import base64
import contextlib
from datetime import datetime, timedelta, timezone
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from radar import batches, cli, rec_history, retry
from radar.discovery import prefer_new
from radar.model_config import ModelError
from radar.scheduler import load_settings, run_action
from radar.state import atomic_json, read_json


class Pool(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.state = self.home / 'tool-radar'
        self.root = Path(__file__).resolve().parents[1]
        self.report = self.state / 'reports/recommend.json'
        self.settings = dict(repeat_days=-2, recommendation_count=3, model_provider='openai',
                             api_model='gpt-6.3-astra',reasoning_effort='max')
        self.configure()
        self.github = []
        self.calls = []
        self.private, self.lost = set(), set()
        self.candidates = []
        self.pick = True
        self.fail = False
        self.rows = [dict(full_name=f'org/doc{n:03}',private=False,stargazers_count=100,
                          description='PDF OCR document analysis') for n in range(97)]
        def start(patcher):
            self.addCleanup(patcher.stop)
            return patcher.start()
        start(patch('radar.scheduler._queue_notice'))
        start(patch.dict(os.environ,{'TOOL_RADAR_OPENAI_API_KEY':'sk-test-only'}))
        self.inventory = start(patch('radar.model_recommend.scan',return_value={'items':[]}))
        start(patch('radar.model_recommend.recent_work',return_value={}))
        self.client = start(patch('radar.model_recommend.GitHub')).return_value
        self.client.get.side_effect = self.get
        start(patch('radar.model_recommend._run_model',side_effect=AssertionError('unexpected Codex call')))
        start(patch('radar.model_recommend._run_api',side_effect=self.model))
        if os.name!='nt':
            for module in ('batches','retry'):
                start(patch('radar.'+module+'._dpapi',side_effect=lambda buf,n,protect:buf.raw[:n][::-1]))

    def configure(self,**changes):
        self.settings.update(changes)
        atomic_json(self.state/'settings.json',self.settings)

    def get(self,path):
        self.github.append(path)
        if path.startswith('/search/'):
            return {'items':self.rows}
        if path.endswith('/readme'):
            return {'content':base64.b64encode(b'document-reader private README evidence '*5).decode()}
        name = path.removeprefix('/repos/')
        row = next(row for row in self.rows if row['full_name']==name)
        return dict(row,private=name in self.private,stargazers_count=1 if name in self.lost else 100)

    def model(self,prompt,schema,model,effort,**kw):
        kw['usage'].start()
        kw['usage'].capture({'usage':{'input_tokens':100,'cached_input_tokens':0,'output_tokens':3}})
        if 'needs' in schema['properties']:
            self.calls.append('plan')
            return {'needs':[dict(query='pdf analysis',pain_point='private planning evidence')]}
        self.calls.append('rank')
        rows = json.loads(prompt.partition('\nDATA=')[2])['candidates']
        self.candidates.append([row['candidate_id'] for row in rows])
        run = read_json(self.state/'schedule-runs.json',{})['recommend']
        current = retry.progress(self.state, run['run_id'])
        self.assertIn(current, ('ranking','extra_ranking'))
        view = retry.read_preview(self.state,run['run_id'],current)
        self.assertGreaterEqual(view['total'],len(rows))
        self.assertEqual(view['evaluated'] + view['total'], view['verified'])
        self.assertNotIn('private',json.dumps(view))
        if self.fail:
            raise ModelError('api_timeout')
        limit = schema['properties']['selected']['maxItems']
        selected = [dict(candidate_id=r['candidate_id'],reason='why',use_case='when',project_description='what',
                         existing_tools_comparison='how',requirements='Requires Python') for r in rows[:limit]]
        return {'selected':selected if self.pick else [],'summary':'ok','omitted':[]}

    def runner(self,command,**kw):
        stdout,stderr = io.StringIO(),io.StringIO()
        with contextlib.redirect_stdout(stdout),contextlib.redirect_stderr(stderr):
            code = cli.main(command[command.index('--home'):])
        return subprocess.CompletedProcess(command,code,stdout.getvalue(),stderr.getvalue())

    def execute(self,swap=False,token=None):
        return run_action(self.home,self.root,'recommend',runner=self.runner,next_batch=swap,resume_id=token)

    def pool(self):
        return batches.load(self.state,load_settings(self.home))['queue']

    def test_two_new_batches_recheck_visibility_filters_and_never_search(self):
        first = self.execute()
        self.assertEqual(len(first['candidates']),3)
        self.assertEqual(first['candidates'][0]['requirements'],'Requires Python')
        for filename in (batches.POOL,'last-ranking.json'):
            raw = (self.state/filename).read_text()
            self.assertNotIn('private',raw)
            self.assertNotIn('org/doc',raw)
        queue = self.pool()
        self.assertEqual(len(queue),37)
        names = [row['repo']['full_name'] for row in queue]
        self.private.add(names[0])
        self.lost.add(names[1])
        rec_history.feedback(self.state,names[2],'rejected')
        self.inventory.return_value = {'items':[dict(kind='project',name='doc',source=dict(repo=names[3],subpath=''),id='project:doc')]}
        self.configure(min_stars=50)
        second = self.execute(True)
        self.assertTrue(second['search_stats']['next_batch'])
        self.assertEqual(second['search_stats']['queries_attempted'],0)
        self.assertFalse(set(names[:4]) & set(self.candidates[-1]))
        self.assertFalse(any(p.endswith(name+'/readme') for name in names[:4] for p in self.github))
        self.assertFalse(set(self.candidates[0]) & set(self.candidates[1]))
        self.assertLess(len(self.pool()),len(queue))
        self.execute(True)
        self.assertEqual(self.calls,['plan','rank','rank','rank'])
        self.assertEqual(sum(p.startswith('/search/') for p in self.github),1)
        self.assertFalse(set(self.candidates[1]) & set(self.candidates[2]))

    def test_failed_swap_keeps_pool_resume_does_not_replan(self):
        first = self.execute()
        before = self.pool()
        self.fail = True
        failed = self.execute(True)
        self.assertEqual(failed['partial_error'],'api_timeout')
        self.assertEqual(read_json(self.report,{}),first)
        self.assertEqual(self.pool(),before)
        self.fail = False
        run = read_json(self.state/'schedule-runs.json',{})['recommend']
        calls = list(self.github)
        final = self.execute(token=run['run_id'])
        self.assertTrue(final['candidates'])
        self.assertLess(len(self.pool()),len(before))
        self.assertEqual(calls,self.github)
        self.assertEqual(self.calls,['plan','rank','rank','rank'])

    def test_empty_keeps_last_report_and_advances_only_verified_pool(self):
        first = self.execute()
        before = self.pool()
        self.pick = False
        result = self.execute(True)
        self.assertTrue(result['search_stats']['batch_empty'])
        self.assertEqual(read_json(self.report,{}),first)
        self.assertLess(len(self.pool()),len(before))
        self.assertEqual(len(rec_history.history(self.state)),3)

    def test_expired_changed_and_corrupt_pool_cannot_trigger_a_fresh_search_or_call(self):
        first = self.execute()
        before = list(self.github)
        self.configure(work_days=90)
        with self.assertRaises(ModelError):
            self.execute(True)
        self.configure(work_days=7)
        record = read_json(self.state/batches.POOL,{})
        for patch_data in (dict(at=record['at']-batches.TTL),dict(data='!')):
            atomic_json(self.state/batches.POOL,dict(record,**patch_data))
            with self.assertRaises(ModelError):
                self.execute(True)
        self.assertEqual(self.github,before)
        self.assertEqual(self.calls,['plan','rank'])
        self.assertEqual(first,read_json(self.report,{}))

    def test_final_feedback_filter_cannot_erase_previous_batch(self):
        first = self.execute()
        original = rec_history.record_report
        def late_feedback(state,report):
            for row in report['candidates']:
                rec_history.feedback(state,row['full_name'],'rejected')
            original(state,report)
        with patch('radar.rec_history.record_report',side_effect=late_feedback):
            empty = self.execute(True)
        self.assertTrue(empty['search_stats']['batch_empty'])
        self.assertEqual(read_json(self.report,{}),first)
        self.assertLess(len(self.pool()),37)

    def test_resuming_primary_rank_retains_unexamined_hits_after_supplement(self):
        self.configure(recommendation_count=3)
        def choices(prompt,schema,model,effort,**kw):
            result = self.model(prompt,schema,model,effort,**kw)
            if 'needs' in result:
                result['needs'][0]['alternate_query']='document analysis'
            else:
                result['selected']=result['selected'][:1]
            return result
        self.fail = True
        with patch('radar.model_recommend._run_api',side_effect=choices):
            failed = self.execute()
            self.assertEqual(failed['partial_error'],'api_timeout')
            self.fail = False
            token = read_json(self.state/'schedule-runs.json',{})['recommend']['run_id']
            self.rows = [dict(r,full_name='other/'+r['full_name'].split('/')[1]) for r in self.rows]
            result = self.execute(token=token)
        self.assertEqual(result['search_stats']['rounds'],2)
        self.assertEqual(sum(i['repo']['full_name'].startswith('org/') for i in self.pool()),57)
        self.assertEqual(len(self.pool()),57+77)

    def test_rule_swap_network_failure_preserves_prior_and_unvisited_rows(self):
        from radar.github import GitHubError
        self.configure(use_codex_model=False)
        context = {'recent_threads':[{'title':'论文参考文献管理'}]}
        for row in self.rows:
            row.update(description='Research literature manager')
        def get(path):
            if '/git/trees/' in path:
                tick = read_json(self.state/retry.PROGRESS,{})
                self.assertEqual((tick['stage'], tick['activity']), ('search','reading'))
                if self.fail:
                    raise GitHubError('offline')
                return {'tree':[{'type':'blob','path':'README.md'}]}
            return self.get(path)
        with patch('radar.recommend.GitHub') as gh, patch('radar.recommend.scan',return_value={'items':[]}), \
                patch('radar.recommend.recent_work',return_value=context):
            gh.return_value.get.side_effect = get
            gh.return_value.raw.return_value = b'Research literature manager with tools to organize references and citations across scientific paper collections.'
            first = self.execute()
            self.assertTrue(first['candidates'])
            before = self.pool()
            searches = sum(path.startswith('/search/') for path in self.github)
            self.fail = True
            with self.assertRaises(ModelError) as error:
                self.execute(True)
            self.assertEqual(error.exception.code,'github_readme')
            self.assertEqual(before,self.pool())
            self.assertEqual(first,read_json(self.report,{}))
            self.fail = False
            second = self.execute(True)
            self.assertTrue(second['candidates'])
            self.assertFalse(set(i['full_name'] for i in first['candidates']) &
                             set(i['full_name'] for i in second['candidates']))
            self.assertEqual(sum(path.startswith('/search/') for path in self.github),searches)
            self.assertEqual(self.calls,[])

    def test_exact_ranking_only_and_plan_survives_count_or_star_change(self):
        self.configure(repeat_days=0)
        first = self.execute()
        same = self.execute()
        self.assertTrue(same['search_stats'].get('rank_reused'))
        self.assertEqual(self.calls,['plan','rank'])
        self.assertEqual([i['full_name'] for i in same['candidates']],[i['full_name'] for i in first['candidates']])
        self.configure(min_stars=50,recommendation_count=5)
        changed = self.execute()
        self.assertTrue(changed['search_stats'].get('plan_reused'))
        self.assertFalse(changed['search_stats'].get('rank_reused'))
        self.assertEqual(len(changed['candidates']),5)
        self.assertEqual(self.calls,['plan','rank','rank'])
        self.rows[0]['description'] += ' new information'
        self.execute()
        self.assertEqual(self.calls,['plan','rank','rank','rank'])

    def test_two_identical_large_rounds_reuse_both_rankings(self):
        self.configure(repeat_days=0, recommendation_count=10)
        first = self.execute()
        self.assertTrue(first['search_stats']['split_ranking'])
        self.assertEqual(self.calls, ['plan','rank','rank'])
        self.assertEqual([len(group) for group in self.candidates], [30,30])
        same = self.execute()
        self.assertTrue(same['search_stats']['rank_reused'])
        self.assertEqual([i['full_name'] for i in same['candidates']],[i['full_name'] for i in first['candidates']])
        self.assertEqual(self.calls, ['plan','rank','rank'])
        self.assertEqual(len(same['candidates']), 10)

    def test_migrate_recent_old_report_only_queued_public_names(self):
        first = self.execute()
        first['search_stats'].pop('pool_version')
        first['discovery_log'].append(dict(repo='../secret',stage='queued',queries=['pdf tools'],channels=['recent']))
        atomic_json(self.report,first)
        (self.state/batches.POOL).unlink()
        self.assertEqual(len(self.pool()),37)
        self.execute(True)
        self.assertEqual(self.calls,['plan','rank','rank'])
        self.assertFalse(set(self.candidates[0]) & set(self.candidates[-1]))
        self.assertFalse(any('secret' in path for path in self.github))


class Novelty(unittest.TestCase):
    def test_repeats_can_return_for_new_reasons_without_changing_rejections(self):
        now = datetime.now(timezone.utc)
        prior = dict(at=(now-timedelta(days=2)).isoformat(),times_recommended=5,match_terms=['tables'])
        def signal(**row):
            return rec_history.repeat_signal(prior,row,['tables'])
        self.assertEqual(signal(),(4,'seen'))
        self.assertEqual(signal(pushed_at=now.isoformat()),(0,'updated'))
        self.assertEqual(rec_history.repeat_signal(prior,{},['document OCR'],True),(0,'different_need'))
        prior['feedback']='accepted'
        self.assertEqual(signal(),(0,'useful'))
        self.assertEqual(rec_history.excluded({'x/a':prior,'x/b':{'feedback':'rejected'}},-2),{'x/b'})
        ordered = prefer_new(range(21),lambda i:(4,'seen') if i==0 else (1,'seen') if i<11 else (0,'new'))
        self.assertEqual(sum(i>10 for i in ordered[:10]),7)
        self.assertEqual(ordered[-1],0)
        self.assertEqual(set(ordered),set(range(21)))
