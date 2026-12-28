"""Public repository summaries must remain useful before and after pool reuse."""
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from radar import batches
from radar.discovery import Discovery
from radar.github import brief, is_noise, metadata, search
from radar.recommend import recommend, skill_description


DUMP = '# Automatically generated file; DO NOT EDIT. ' + '# CONFIG_TEST_IMAGE is not set ' * 7500
TEXT = 'OpenWrt configuration manager. Search and compare CONFIG_A=y and CONFIG_B=n across releases.'


def repo(name, desc):
    return dict(full_name='org/'+name, description=desc, stargazers_count=381, private=False)


class RepositoryQuality(unittest.TestCase):
    def test_structured_payloads_are_detected_before_display_truncation(self):
        for text in (DUMP, 'CONFIG_ONE=y CONFIG_TWO=n CONFIG_THREE=y # CONFIG_FOUR is not set',
                     'APP_ENV=prod HOST=host DB_MODE=rw '*8,
                     '2026-01-01 13:15:22 [ERROR] sync failed\n'*5,
                     'function render(x){const a=x+1;return a;}'*15,
                     'def parse(arg):\n    return method(arg)\n'*10, json.dumps([{'alpha':42}]*35)):
            with self.subTest(prefix=text[:30]):
                self.assertTrue(is_noise(text))
                self.assertEqual(brief(text),'')
        self.assertEqual(metadata(repo('unusable', DUMP))['description'],'')
        self.assertEqual(skill_description('---\nname: example\ndescription: '+DUMP+'\n---\n'), '')

    def test_tools_and_explanatory_examples_stay_eligible(self):
        for text in (None, '', TEXT, 'A CLI for automatically generated files and OpenWrt .config editing',
                     '日志分析与告警工具，支持 INFO DEBUG TRACE WARN WARNING ERROR FATAL 等级。',
                     TEXT+'\n```ini\n'+'CONFIG_KEY=y\n'*50+'```',
                     '<a href="https://example.org"><img src="example" alt="a" /></a>'*8 + TEXT):
            self.assertFalse(is_noise(text))
        self.assertEqual(brief(TEXT), TEXT)
        self.assertEqual(brief(' \nSSH\tmonitor\x00\u202e now  '), 'SSH monitor now')
        self.assertEqual(brief(None), '')
        self.assertEqual(len(brief('文档'*1200)), 500)
        self.assertLessEqual(len(brief(TEXT, 12)),12)

    def test_short_intro_only_for_scoring_and_no_noise_in_pool_or_manual_search(self):
        rows = [repo('.config',DUMP),repo('incidental','unrelated '*4000+' image search'),
                repo('tool','image search in a photo library')]
        github = Mock()
        github.get.return_value = {'items':rows}
        result = dict(min_stars=0,errors=[],generic_queries=[],search_stats=dict(
            rounds=0,queries_succeeded=0,queries_attempted=0))
        with tempfile.TemporaryDirectory() as tmp:
            scan = Discovery(Path(tmp),result,set(),set())
            queue = scan.search(github,[('image search','topic',['recent'])],time.monotonic()+10)
            self.assertEqual(scan.entries['org/.config']['stage'],'filtered')
            self.assertEqual([i['repo']['full_name'] for i in queue],['org/tool','org/incidental'])
            self.assertLessEqual(len(queue[-1]['repo']['description']),500)
            self.assertEqual(queue,scan.reserves)
        manual = search(github, ['image search'], [], set())
        self.assertEqual({r['full_name'] for r in manual['candidates']},{'org/tool','org/incidental'})
        self.assertTrue(all(len(r['description'])<=500 for r in manual['candidates']))
        self.assertGreater(len(rows[1]['description']),500)  # Don't mutate shared GitHub responses.

    def test_next_batch_rejects_legacy_dumps_and_changed_remote_description(self):
        result = dict(min_stars=0,search_stats=dict(rounds=0))
        with tempfile.TemporaryDirectory() as tmp:
            scan = Discovery(Path(tmp),result,set(),set())
            batch = {'queue':[dict(repo=r, queries=['document editor'],channels=['recent'])
                              for r in [repo('bad', DUMP),repo('good',TEXT)]]}
            queue = batches.take(scan,batch)
            self.assertEqual([r['repo']['full_name'] for r in queue],['org/good'])
            github = Mock()
            github.get.return_value = repo('good', DUMP)
            self.assertIsNone(batches.refresh_public(github, queue[0], 0))
            github.mark_public.assert_not_called()
            github.get.return_value = repo('good', TEXT+'OpenWrt configuration manager. '*40)
            self.assertLessEqual(len(batches.refresh_public(github, queue[0], 0)['description']),500)

    @patch('radar.recommend.scan', return_value={'items':[]})
    @patch('radar.recommend.recent_work', return_value={'recent_threads':[{'title':'PDF 文档'}]})
    @patch('radar.recommend.GitHub')
    def test_rule_mode_skips_bad_readme_and_preserves_real_project(self, mock, *_):
        github = mock.return_value
        def get(path):
            if path.startswith('/search/'):
                return {'items':[repo('bad',DUMP),repo('pdf',None),repo('docs','PDF exporter')]}
            self.assertNotIn('/bad/',path)
            return {'tree':[{'type':'blob','path':'README.md'}]}
        github.get.side_effect = get
        github.raw.side_effect = lambda name,*args: (DUMP if name=='org/pdf' else TEXT).encode()
        with tempfile.TemporaryDirectory() as tmp:
            result = recommend(Path(tmp))
        self.assertEqual([r['full_name'] for r in result['candidates']], ['org/docs'])
