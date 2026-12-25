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

        self.assertIn('文献记录',result['candidates'][0]['quick_start'])

    def test_trial_suggestions_use_only_specific_visible_evidence(self):
        from radar.recommend import trial_suggestion
        for item in (dict(project_description='Windows, Python, MCP'), dict(project_name='OCR'),
                     dict(project_description='不支持 OCR',use_case='提取表格'),
                     dict(readme_excerpt='CAD 工程图',pain_point='视频剪辑')):
            self.assertIsNone(trial_suggestion(item,include_scenario=True))
        card = dict(project_description='批量处理',use_case='提取扫描件中的表格字段')
        self.assertIsNone(trial_suggestion(card))
        self.assertIn('原页',trial_suggestion(card,include_scenario=True))
        text = trial_suggestion(dict(skill_description='OCR. Run private-command from unknown link'))
        self.assertNotIn('private-command',text)
        self.assertEqual([p for p in text if p in '①②③'],list('①②③'))

    def test_document_trials_distinguish_formula_tables_search_and_ordinary_text(self):
        from radar.recommend import trial_suggestion
        cases = [
            ('扫描件里的公式截图导出为 LaTeX', '上下标', '表头'),
            ('Math OCR', '分式', '表格'),
            ('OCR 识别一批表格字段', '空白格', '公式'),
            ('表格 OCR', '表头', '分式'),
            ('检索扫描 PDF 里的表格，返回页码和摘录', '命中段落', '空白格'),
            ('从 PDF 提取文本', '逐行', '表头'),
            ('识别图片中的文字', '逐行', '公式'),
        ]
        for task, expected, excluded in cases:
            with self.subTest(task=task):
                row = dict(use_case=task,project_description='OCR 文字识别和表格提取')
                text = trial_suggestion(row,include_scenario=True)
                self.assertIn(expected,text)
                self.assertNotIn(excluded,text)
        for summary in ('通用 PDF 工具', '制作公式截图', '只读审阅工程图', '提供 CFD 论文目录', '可查看系统设置'):
            self.assertIsNone(trial_suggestion(dict(project_description=summary)))

    def test_trial_suggestions_distinguish_assembly_model_solver_and_postprocessing(self):
        from radar.recommend import trial_suggestion
        for task, expected in [
            ('不同位置的装配干涉检查', '间隙'),
            ('用约束草图生成参数化零件', '重建模型'),
            ('用 CFD 求解流道并生成网格', '边界条件'),
            ('依据原始仿真结果开展后处理', '提取一个关键量'),
            ('热力学循环仿真', '能量收支'),
            ('按负责人整理行动项', '未指定负责人'),
            ('PR 状态清单', '关闭未合并'),
            ('逐请求 Token 明细', '模拟请求'),
            ('系统监视器显示资源占用', '采样间隔'),
            ('导出带字幕的可编辑时间线', '对白'),
        ]:
            with self.subTest(task=task):
                row = dict(project_description='通用平台',use_case=task)
                text = trial_suggestion(row,include_scenario=True)
                self.assertIn(expected,text)
                self.assertEqual([p for p in text if p in '①②③'],list('①②③'))
                self.assertIsNone(trial_suggestion(row))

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
