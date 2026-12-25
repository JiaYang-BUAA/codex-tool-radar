import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from radar.recommend import recommend, _relevance, _project_match


class FakeGitHub:
    calls = []
    def get(self, path):
        self.calls.append(path)
        if path.startswith('/search/'):
            return {'items': [{'full_name':'demo/collection','default_branch':'main','stargazers_count':42}]}
        return {'tree':[{'type':'blob','path':'skills/existing/SKILL.md'}, {'type':'blob','path':'skills/new/SKILL.md'}]}
    def raw(self, repo, ref, path):
        name = 'existing' if 'existing' in path else 'new'
        return f'---\nname: {name}\ndescription: Research literature analysis skill\n---\nBody'.encode()


class RecommendTests(unittest.TestCase):
    @patch('radar.recommend.scan', return_value={'items':[]})
    @patch('radar.recommend.recent_work', return_value={'recent_threads':[{'title':'论文参考文献管理'}]})
    def test_configurable_limit_reaches_thirty_distinct_projects(self, history, inventory):
        class Many(FakeGitHub):
            def get(self, path):
                if path.startswith('/search/'):
                    return {'items':[{'full_name':f'demo/research{i}','description':'Research literature manager'} for i in range(45)]}
                return {'tree':[{'type':'blob','path':'README.md'}]}
            def raw(self,*args):
                return b'Research literature manager with tools to organize references and citations across scientific paper collections.'
        with patch('radar.recommend.GitHub',Many), tempfile.TemporaryDirectory() as tmp:
            for limit in (1,8,30):
                result=recommend(Path(tmp),limit=limit)
                self.assertEqual(len(result['candidates']),limit)
                self.assertEqual(len({c['project_url'] for c in result['candidates']}),limit)
        for bad in (0,31,True,'8'):
            with self.assertRaises(ValueError): recommend(Path('unused'),limit=bad)

    @patch('radar.recommend.scan', return_value={'items':[]})
    @patch('radar.recommend.recent_work', return_value={'recent_threads':[{'title':'论文参考文献管理'}]})
    @patch('radar.recommend.GitHub', FakeGitHub)
    def test_minimum_stars_includes_equality_and_skips_low_repos(self, *unused):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertTrue(recommend(Path(tmp),min_stars=42)['candidates'])
            FakeGitHub.calls = []
            self.assertFalse(recommend(Path(tmp),min_stars=43)['candidates'])
            self.assertTrue(FakeGitHub.calls)
            self.assertTrue(all('stars%3A%3E%3D43' in path for path in FakeGitHub.calls))

    def test_generic_plugin_word_is_not_codex_match(self):
        self.assertEqual(_project_match({'description':'Plugin skills for a cooking application'}, 'readme '*40, 7)[0], 0)

    @patch('radar.recommend.scan', return_value={'items':[]})
    @patch('radar.recommend.recent_work', return_value={'recent_threads':[{'title':'论文参考文献管理'}]})
    def test_ordinary_project_without_skill_file(self, history, inventory):
        class Ordinary(FakeGitHub):
            def get(self, path):
                if path.startswith('/search/'):
                    return {'items':[{'full_name':'demo/references','description':None,'stargazers_count':20}]}
                return {'tree':[{'type':'blob','path':'README.md'}]}
            def raw(self, repo, ref, path):
                return b'This reference manager organizes research literature and exports citations. Import articles and organize your reading library.'
        with patch('radar.recommend.GitHub', Ordinary), tempfile.TemporaryDirectory() as tmp:
            result = recommend(Path(tmp))
        self.assertEqual(result['candidates'][0]['category'], 'project')
        self.assertEqual(result['candidates'][0]['project_name'], 'references')
        self.assertIn('reference manager', result['candidates'][0]['project_description'])
        self.assertNotIn('skill_name', result['candidates'][0])
        self.assertNotIn('quick_start', result['candidates'][0])

    def test_skill_level_relevance_rejects_unrelated_first_item(self):
        unrelated = '---\nname: accounting\ndescription: Prepare invoices\n---\nmentions research once in body'
        related = '---\nname: literature-review\ndescription: Research paper citations\n---\nBody'
        self.assertEqual(_relevance(unrelated, 'accounting/SKILL.md', 'research agent skills')[0], 0)
        self.assertGreater(_relevance(related, 'review/SKILL.md', 'research agent skills')[0], 1)

    @patch('radar.recommend.GitHub', FakeGitHub)
    @patch('radar.recommend.scan')
    @patch('radar.recommend.recent_work')
    def test_collection_not_entirely_excluded_and_private_titles_local(self, history, inventory):
        history.return_value = {'recent_threads':[{'title':'论文 secret-private-project-xyz'}]}
        inventory.return_value = {'items':[{'kind':'skill','name':'existing','source':{'repo':'demo/collection','subpath':'skills/existing'}}]}
        FakeGitHub.calls = []
        with tempfile.TemporaryDirectory() as tmp:
            result = recommend(Path(tmp))
        self.assertEqual(result['candidates'][0]['skill_name'], 'new')
        self.assertTrue(result['candidates'][0]['collection_repository'])
        self.assertNotIn('secret-private', str(FakeGitHub.calls))

    @patch('radar.recommend.GitHub')
    @patch('radar.recommend.scan', return_value={'items':[]})
    @patch('radar.recommend.recent_work', return_value={'recent_threads':[]})
    def test_no_history_no_speculative_network(self, history, inventory, github):
        result = recommend(Path('unused'))
        github.assert_not_called()
        self.assertFalse(result['candidates'])
        self.assertTrue(result['errors'])
