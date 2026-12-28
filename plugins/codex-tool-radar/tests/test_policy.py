"""End-to-end local recommendation policy checks using temporary data only."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
import contextlib
import io
import json
import tempfile
import unittest

from radar import rec_history
from radar.cli import main
from radar.model_recommend import recommend_with_codex
from radar.recommend import recommend
from radar.server import RadarServer
from radar.scheduler import load_settings, save_settings, tick
from radar.state import atomic_json


class PolicyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.state = self.home/'tool-radar'
        self.server = RadarServer(home=self.home)
        self.addCleanup(self.server.close)
        self.now = datetime.now(timezone.utc)
        self.path = self.state/'recommendations.json'

    def call(self, name, **args):
        return self.server.dispatch('tools/call', {'name':name,'arguments':args})['structuredContent']

    def stamp(self, days):
        return (self.now-timedelta(days=days)).isoformat()

    def report(self, days, *names):
        return {'generated_at':self.stamp(days),'candidates':[
            {'full_name':name,'project_name':name.split('/')[-1], 'stargazers_count':10,
             'project_url':'https://example.net','readme_excerpt':'private text'} for name in names]}

    def test_defaults_and_persistence(self):
        atomic_json(self.state/'settings.json', {'min_stars':900, 'model_provider':'openai', 'use_codex_model':True})
        prefs = self.call('radar_snapshot')['settings']
        self.assertEqual((7,0),(prefs['work_days'],prefs['repeat_days']))
        with patch('radar.scheduler.configure_windows_task',return_value={}):
            for work, repeat in [(1,0),(3,7),(7,30),(14,90),(30,-1),(365,7),(21,90)]:
                self.call('radar_settings', **dict(prefs,work_days=work,repeat_days=repeat))
                actual = self.call('radar_settings', recommend_hours=0, updates_hours=0)['settings']
                self.assertEqual(actual,dict(prefs,work_days=work,repeat_days=repeat))
            for key, bad in [('work_days',0),('work_days',366),('work_days',False),('repeat_days',True),
                             ('repeat_days',1),('repeat_days',None),('work_days',7.2)]:
                with self.assertRaises(ValueError):
                    self.call('radar_settings', **dict(prefs,**{key:bad}))
        self.assertEqual(load_settings(self.home),actual)

    def test_cutoff_and_dismissal(self):
        records={'a/b':{'at':self.stamp(7)},'x/y':{'at':self.stamp(6.99)},
                 'j/k':{'at':self.stamp(100),'feedback':'rejected'}}
        for days,blocked in [(0,['j/k']),(7,['j/k','x/y']),(30,list(records)),(-1,list(records))]:
            self.assertEqual(rec_history.excluded(records,days,now=self.now),set(blocked))

    def test_legacy_merge_paging_and_restore(self):
        atomic_json(self.path,{'a/b':{'at':self.stamp(10),'feedback':'accepted'}})
        atomic_json(self.state/'reports/recommend.json', self.report(3,'A/B','b/c'))
        atomic_json(self.state/'reports/recommend.json', self.report(1,'C/D'))
        self.assertEqual(self.call('radar_history',limit=1)['items'][0]['full_name'],'C/D')
        page=self.call('radar_history',limit=2,offset=1)
        self.assertEqual(page['total'],3)
        self.assertNotIn('example.net',str(page))
        self.assertNotIn('private text',str(page))
        self.call('radar_feedback',repo='a/B',dismissed=True)
        self.assertEqual(self.call('radar_snapshot')['dismissed_repos'],['a/b'])
        self.assertEqual(self.call('radar_history',filter='dismissed')['total'],1)
        self.call('radar_feedback',repo='A/B',dismissed=False)
        self.assertEqual(self.call('radar_history',filter='dismissed')['total'],0)
        item=rec_history.stored(self.state)['a/b']
        self.assertEqual(item['feedback'],'accepted')
        self.assertEqual(item['at'],self.stamp(3))
        self.assertEqual(len(rec_history.stored(self.state)),3)
        with self.assertRaises(ValueError):
            self.call('radar_feedback',repo='absent/test',dismissed=True)
        for kwargs in ({'limit':0},{'limit':100},{'offset':-1},{'filter':'invalid'}):
            with self.assertRaises(ValueError):
                self.call('radar_history',**kwargs)

    def test_count_distinct_recommendation_rounds_and_feedback(self):
        def counts():
            return {item['full_name'].lower():item['times_recommended']
                    for item in self.call('radar_history')['items']}
        first = self.report(4, 'A/B', 'a/b', 'c/d')
        rec_history.record_report(self.state, first)
        rec_history.record_report(self.state, first)
        self.assertEqual(counts(), {'a/b':1, 'c/d':1})
        self.call('radar_feedback', repo='a/b', dismissed=True)
        rec_history.record_report(self.state, self.report(3, 'A/B', 'C/D'))
        self.assertEqual(self.call('radar_history',filter='dismissed')['items'][0]['times_recommended'],1)
        self.call('radar_feedback', repo='a/b', dismissed=False)
        rec_history.record_report(self.state, dict(self.report(2, 'a/b'),repeat_days=7))
        self.assertEqual(counts(), {'a/b':1, 'c/d':2})
        rec_history.record_report(self.state, self.report(1,'a/b'))
        rec_history.feedback(self.state,'a/b','accepted')
        self.assertEqual(counts(), {'a/b':2, 'c/d':2})
        rec_history.feedback(self.state,'a/b','shown')
        self.assertEqual(counts(), {'a/b':3, 'c/d':2})

    def test_legacy_counts_use_distinct_stamps_without_recounting(self):
        atomic_json(self.path,{'a/b':{'at':self.stamp(4)},'c/d':{'at':self.stamp(7)}})
        atomic_json(self.path,{'a/b':{'at':self.stamp(2)},'c/d':{'at':self.stamp(3)},
                               'e/f':{'feedback':'accepted'},'g/h':{'at':self.stamp(6),'times_recommended':'bad'}})
        atomic_json(self.state/'reports/recommend.json',self.report(4,'A/B','a/b','x/y'))
        atomic_json(self.state/'reports/recommend.json',self.report(2,'a/b','C/D','X/Y'))
        for _ in range(2):
            rows = self.call('radar_history')['items']
            self.assertEqual({r['full_name'].lower():r['times_recommended'] for r in rows},
                             {'a/b':2,'c/d':3,'e/f':None,'g/h':1,'x/y':2})
        self.assertNotIn('times_recommended',rec_history.stored(self.state)['a/b'])
        self.call('radar_feedback',repo='a/b',dismissed=True)
        self.call('radar_feedback',repo='a/b',dismissed=False)
        self.assertEqual(rec_history.history(self.state)['a/b']['times_recommended'],2)
        rec_history.record_report(self.state,self.report(1,'a/b'))
        self.assertEqual(rec_history.history(self.state)['a/b']['times_recommended'],3)

    def test_card_counts_do_not_read_reports_or_recount_a_saved_round(self):
        first = dict(self.report(3, 'A/B'), round_id='same')
        rec_history.record_report(self.state, first)
        rec_history.record_report(self.state, dict(self.report(2, 'a/b'), round_id='same'))
        report = dict(self.report(1, 'a/b', 'A/B', 'other/new'), round_id='next')
        rec_history.record_report(self.state, report)
        original = self.path.read_bytes()
        records = rec_history.stored(self.state)
        with patch.object(rec_history, 'read_json', side_effect=AssertionError('redundant read')):
            for _ in range(2):
                rec_history.card_counts(self.state, report, records)
                self.assertEqual([row['times_recommended'] for row in report['candidates']], [2,2,1])
        self.assertEqual(original, self.path.read_bytes())
        self.assertEqual(records, rec_history.stored(self.state))

    def test_card_counts_reuse_current_report_for_legacy_history(self):
        atomic_json(self.path, {'a/b':{'at':self.stamp(4)}})
        atomic_json(self.path, {'a/b':{'at':self.stamp(3)}, 'c/d':{'at':self.stamp(2),'times_recommended':'bad'}})
        path = self.state/'reports/recommend.json'
        atomic_json(path, self.report(3,'A/B','c/d','C/D','x/y'))
        report = self.report(2,'a/b','C/D','X/Y','p/q')
        atomic_json(path, report)
        records = rec_history.stored(self.state)
        with patch.object(rec_history, 'read_json', wraps=rec_history.read_json) as reads:
            rec_history.card_counts(self.state, report, records)
            self.assertNotIn(path, [call.args[0] for call in reads.call_args_list])
        counts = {row['full_name'].lower():row['times_recommended'] for row in report['candidates']}
        self.assertEqual(counts, {'a/b':3,'c/d':2,'x/y':2,'p/q':1})
        self.assertEqual(counts, {k:v['times_recommended'] for k,v in rec_history.history(self.state).items()})
        self.assertEqual(records, rec_history.stored(self.state))

    def test_card_counts_recovered_round_and_temporary_preview(self):
        # An interrupted save can leave only the previous count in the readable backup.
        rec_history.record_report(self.state, dict(self.report(3,'a/b'), round_id='continued'))
        rec_history.record_report(self.state, dict(self.report(2,'A/B'), round_id='continued'))
        self.path.write_bytes(b'{')
        report = self.report(2,'A/B','other/new')
        records = rec_history.stored(self.state)
        rec_history.card_counts(self.state, report, records, round_id='continued')
        self.assertEqual([row['times_recommended'] for row in report['candidates']], [1,1])
        preview = dict(self.report(1,'a/b','c/d'), search_stats={'ranking_fallback':True})
        with patch.object(rec_history,'read_json',side_effect=AssertionError('preview touched disk')):
            rec_history.card_counts(self.state, preview, records)
        self.assertTrue(all('times_recommended' not in row for row in preview['candidates']))
        self.assertEqual(self.path.read_bytes(),b'{')

    def test_card_counts_in_snapshot_survive_unreadable_history(self):
        report = dict(self.report(1,'a/b','C/D'), round_id='current')
        report['candidates'][0]['times_recommended'] = 700
        path = self.state/'reports/recommend.json'
        atomic_json(path, report)
        atomic_json(self.path, {'a/b':{'at':self.stamp(2), 'times_recommended':3, 'round_id':'current'}}, backup=False)
        original = path.read_bytes()
        for _ in range(2):
            cards = self.call('radar_snapshot')['reports']['recommend']
            self.assertEqual([row['times_recommended'] for row in cards['candidates']], [3,1])
            self.assertNotIn('round_id', cards)
        self.path.write_bytes(b'{')
        snap = self.call('radar_snapshot')
        self.assertTrue(snap['warnings'])
        self.assertTrue(all('times_recommended' not in row for row in snap['reports']['recommend']['candidates']))
        self.assertEqual(path.read_bytes(), original)

    def test_implicit_and_explicit_work_period(self):
        rows=[dict(id=str(n),thread_name=title,updated_at=self.stamp(n))
              for n,title in [(1,'PDF'),(5,'research'),(8,'video')]]
        (self.home/'session_index.jsonl').write_text('\n'.join(map(json.dumps,rows)))
        with patch('radar.recommend.scan',return_value={}),patch('radar.recommend.GitHub') as github:
            github.return_value.get.return_value={'items':[]}
            result=recommend(self.home)
            self.assertEqual(result['generic_queries'][0],'document conversion pdf')
            self.assertNotIn('video',str(result['generic_queries']))
            self.assertIn('video',str(recommend(self.home,work_days=9)['generic_queries']))
        with patch('radar.model_recommend.GitHub'), patch('radar.model_recommend.scan',return_value={}),patch('radar.model_recommend._run_model',return_value={'needs':[]}) as model:
            recommend_with_codex(self.home)
            data=json.loads(model.call_args.args[1].split('DATA=')[1])
            self.assertEqual(data['work_titles'],[{'title':'PDF','weight':2},{'title':'research','weight':1}])
            recommend_with_codex(self.home, settings={'work_days':1+1})
            self.assertEqual(json.loads(model.call_args.args[1].split('DATA=')[1])['work_titles'],[{'title':'PDF','weight':2}])

    def test_both_models_filter_before_verification_and_ranking(self):
        atomic_json(self.path,{'demo/old':{'at':self.stamp(2)}, 'demo/no':{'feedback':'rejected'}})
        for provider in ('openai','codex'):
            with patch('radar.model_recommend.scan',return_value={}),patch('radar.model_recommend.recent_work',return_value={}), \
                 patch('radar.model_recommend.GitHub') as github, \
                 patch('radar.model_recommend.api_key',return_value='synthetic'), \
                 patch('radar.model_recommend.'+('_run_api' if provider=='openai' else '_run_model')) as model:
                model.return_value={'needs':[{'pain_point':'test','query':'pdf table'}]}
                github.return_value.get.return_value={'items':[{'full_name':'Demo/OLD'},{'full_name':'demo/no'}]}
                report=recommend_with_codex(self.home,settings={'model_provider':provider,'repeat_days':7})
                self.assertEqual(report['candidates'],[])
                self.assertEqual(model.call_count,1)
                self.assertEqual(github.return_value.get.call_count,1)
                self.assertNotIn('demo/no',str(github.return_value.get.call_args))

    def test_history_tracks_final_output_not_raw_candidates(self):
        atomic_json(self.state/'settings.json',{'use_codex_model':False,'repeat_days':-1})
        args=['--home',str(self.home),'recommend']
        with patch('radar.recommend.recommend',side_effect=[self.report(0,'Test/Selected'),self.report(0,'test/selected','org/new')]):
            for expected in ['Test/Selected','org/new']:
                out=io.StringIO()
                with contextlib.redirect_stdout(out):
                    self.assertEqual(0,main(args))
                self.assertEqual([i['full_name'] for i in json.loads(out.getvalue())['candidates']],[expected])
        self.assertEqual(self.call('radar_history')['total'],2)

    def test_rules_skip_blocked_repos_and_unrestricted_can_repeat(self):
        atomic_json(self.path,{'demo/old':{'at':self.stamp(1)}, 'demo/no':{'feedback':'rejected'}})
        with patch('radar.recommend.scan',return_value={}),patch('radar.recommend.recent_work',return_value={'recent_threads':[{'title':'PDF'}]}),patch('radar.recommend.GitHub') as github:
            requests=[]
            def mock(path):
                requests.append(path)
                if path.startswith('/search/'):
                    return {'items':[{'full_name':'demo/old'},{'full_name':'demo/no'}]}
                return {'tree':[]}
            github.return_value.get.side_effect=mock
            recommend(self.home,repeat_days=7)
            self.assertFalse(any('/repos/' in p for p in requests))
            recommend(self.home)
            self.assertTrue(any('/repos/demo/old/' in p for p in requests))
            self.assertFalse(any('/repos/demo/no/' in p for p in requests))

    def test_real_scheduled_worker_offline(self):
        root=Path(__file__).resolve().parents[1]
        save_settings(self.home,root,7*24,0,configure=lambda *a:{},work_days=21,repeat_days=90,use_codex_model=False,notify_recommendations=False)
        self.assertEqual(tick(self.home,root)['actions'][0]['status'],'completed')
        d=json.loads((self.state/'reports/recommend.json').read_text(encoding='utf8'))
        self.assertEqual((21,90),(d['work_days'],d['repeat_days']))
