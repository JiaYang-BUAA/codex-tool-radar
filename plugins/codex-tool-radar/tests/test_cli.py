import contextlib
import io
import json
import tempfile
import unittest
import types
from pathlib import Path
from unittest.mock import patch
from radar.cli import main
from radar.scheduler import atomic_json, process_lock


class CLITests(unittest.TestCase):
    def test_unrelated_source_error_does_not_block_local_context(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)/'tool-radar'
            state.mkdir()
            (state/'sources.json').write_bytes(bytes(300))
            with patch('radar.cli.recent_work', return_value={'usage_evidence': []}), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(0, main(['--home', directory, 'context']))
            self.assertEqual(bytes(300), (state/'sources.json').read_bytes())

    def test_record_recovers_feedback_and_honors_concurrent_writer(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)/'tool-radar'
            path = state/'recommendations.json'
            prior = {'owner/old': {'feedback': 'accepted'}}
            atomic_json(path, prior)
            path.write_bytes(bytes(12))
            args = ['--home', directory, 'record', '--repo', 'owner/new']
            with contextlib.redirect_stderr(io.StringIO()), process_lock(state/'record.lock'):
                self.assertEqual(1, main(args))
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(0, main(args))
            result = json.loads(path.read_text(encoding='utf-8'))
            self.assertEqual('accepted', result['owner/old']['feedback'])
            self.assertEqual('shown', result['owner/new']['feedback'])

    def test_recommend_routes_by_saved_model_setting(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); output=root/'result.json'
            limits=[]
            def model(home,limit=8,*,settings=None,state_dir=None):
                limits.append(limit)
                return {'recommendation_mode':'codex','recommendations':[]}
            fake=types.SimpleNamespace(recommend_with_codex=model)
            args=['--home',d,'--output',str(output),'recommend']
            with patch.dict('sys.modules',{'radar.model_recommend':fake}), patch('radar.recommend.recommend',return_value={'recommendation_mode':'rules'}) as rules, contextlib.redirect_stdout(io.StringIO()):
                atomic_json(root/'tool-radar/settings.json',{'use_codex_model':False})
                self.assertEqual(0,main(args))
                self.assertEqual('rules',json.loads(output.read_text(encoding='utf-8'))['recommendation_mode'])
                rules.assert_called_once_with(root,limit=8,min_stars=0,work_days=7,repeat_days=0,state_dir=root/'tool-radar')
                atomic_json(root/'tool-radar/settings.json',{'use_codex_model':True,'recommendation_count':17})
                self.assertEqual(0,main(args))
                self.assertEqual('codex',json.loads(output.read_text(encoding='utf-8'))['recommendation_mode'])
                self.assertEqual(1,rules.call_count)
                self.assertEqual([17],limits)

    def test_model_failure_never_falls_back_or_overwrites_output(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); output=root/'result.json'
            output.write_text('{"previous":true}',encoding='utf-8')
            atomic_json(root/'tool-radar/settings.json',{'use_codex_model':True})
            def fail(home,limit=8,*,settings=None,state_dir=None): raise RuntimeError('private-token-in-exception')
            fake=types.SimpleNamespace(recommend_with_codex=fail)
            stderr=io.StringIO()
            with patch.dict('sys.modules',{'radar.model_recommend':fake}), patch('radar.recommend.recommend') as rules, contextlib.redirect_stderr(stderr):
                self.assertEqual(1,main(['--home',d,'--output',str(output),'recommend']))
                self.assertFalse(rules.called)
            self.assertEqual({'previous':True},json.loads(output.read_text(encoding='utf-8')))
            self.assertNotIn('private-token',stderr.getvalue())

    def test_direct_recommendation_concurrency_and_invalid_model_result(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            atomic_json(root/'tool-radar/settings.json',{'use_codex_model':True})
            fake=types.SimpleNamespace(recommend_with_codex=lambda home,limit=8,*,settings=None,state_dir=None:{'recommendation_mode':'rules'})
            with patch.dict('sys.modules',{'radar.model_recommend':fake}), contextlib.redirect_stderr(io.StringIO()):
                with process_lock(root/'tool-radar/recommend.lock'):
                    self.assertEqual(1,main(['--home',d,'recommend']))
                self.assertEqual(1,main(['--home',d,'recommend']))

    def test_update_rotation_retains_previous_dates(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            state=root/'state'
            output=state/'reports'/'updates.json'
            items=[]
            for i in range(4):
                folder=root/'skills'/str(i)
                folder.mkdir(parents=True)
                (folder/'SKILL.md').write_text('test', encoding='utf-8')
                items.append({'id':str(i),'kind':'skill','name':str(i),'path':str(folder),
                              'source':{'repo':'owner/tool','subpath':str(i)}})
            selected=[]
            def checks(rows, github, baselines):
                selected.append([r['id'] for r in rows])
                return {'results':[{'id':r['id'],'status':'up_to_date'} for r in rows],'baselines':{}}
            args=['--home',d,'--state-dir',str(state),'--output',str(output),'updates','--limit','2']
            with patch('radar.cli.scan',return_value={'items':items,'warnings':[]}), patch('radar.cli.check_updates',side_effect=checks), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(0,main(args))
                first=json.loads(output.read_text(encoding='utf-8'))
                self.assertEqual(0,main(args))
                second=json.loads(output.read_text(encoding='utf-8'))
            self.assertEqual([['0','1'],['2','3']],selected)
            retained={r['id']:r for r in second['results'] if not r['checked_this_run']}
            self.assertEqual({'0','1'},set(retained))
            self.assertEqual(first['results'][0]['checked_at'],retained['0']['checked_at'])

    def test_manual_version_invalidated_after_local_change(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            skill = root/'skills'/'sample'
            skill.mkdir(parents=True)
            (skill/'SKILL.md').write_text('original', encoding='utf-8')
            output = root/'out.json'
            args = ['--home', str(root), '--output', str(output)]
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(0, main(args+['inventory']))
                ident = json.loads(output.read_text(encoding='utf-8'))['items'][0]['id']
                self.assertEqual(0, main(args+['track','--id',ident,'--repo','owner/tool','--strategy','release','--version','1.0.0']))
                self.assertEqual(0, main(args+['inventory']))
                self.assertEqual('1.0.0', json.loads(output.read_text(encoding='utf-8'))['items'][0]['version'])
                (skill/'SKILL.md').write_text('updated',encoding='utf-8')
                self.assertEqual(0, main(args+['inventory']))
                item = json.loads(output.read_text(encoding='utf-8'))['items'][0]
                self.assertIsNone(item['version'])
                self.assertEqual('installation_changed_reverification_required', item['version_evidence'])

    def test_failed_network_preserves_prior_baseline(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            state = root/'state'
            state.mkdir()
            (root/'SKILL.md').write_text('sample',encoding='utf-8')
            baseline = {'item': {'upstream':'prior', 'local':'old'}}
            (state/'baselines.json').write_text(json.dumps(baseline),encoding='utf-8')
            items = [{'id':'item','kind':'skill','name':'x','path':str(root),'source':{'repo':'owner/tool'}}]
            with patch('radar.cli.scan', return_value={'items':items,'warnings':[]}), patch('radar.cli.GitHub') as gh, contextlib.redirect_stdout(io.StringIO()):
                gh.return_value.get.side_effect = RuntimeError('token=PRIVATE')
                self.assertEqual(0, main(['--home',str(root),'--state-dir',str(state),'--output',str(root/'report.json'),'updates']))
            self.assertEqual(baseline,json.loads((state/'baselines.json').read_text(encoding='utf-8')))
            result = (root/'report.json').read_text(encoding='utf-8')
            self.assertIn('check_failed',result)
            self.assertNotIn('PRIVATE',result)


if __name__ == '__main__': unittest.main()
