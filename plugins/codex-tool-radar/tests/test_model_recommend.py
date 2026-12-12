import base64
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from radar.model_recommend import recommend_with_codex, _run_model, _valid_query


class GitHubFixture:
    def get(self,path):
        if path.startswith('/search/'):
            return {'items':[{'full_name':'demo/pdf','description':'PDF extraction','stargazers_count':12}]}
        return {'content':base64.b64encode(b'Extract tables and text from PDF documents. Supports batch processing and produces structured outputs for downstream workflows.').decode()}


class ModelTests(unittest.TestCase):
    @patch('radar.model_recommend.scan',return_value={'items':[]})
    @patch('radar.model_recommend.recent_work',return_value={'recent_threads':[]})
    def test_readme_failure_skips_only_one_candidate(self,*unused):
        from radar.github import GitHubError
        class MissingReadme(GitHubFixture):
            def get(self,path):
                if path.startswith('/search/'):
                    return {'items':[{'full_name':'demo/broken'},{'full_name':'demo/pdf'}]}
                if 'broken' in path:
                    raise GitHubError('missing')
                return super().get(path)
        plan={'needs':[{'query':'pdf table extraction','pain_point':'提取报告'}]}
        choice={'selected':[{'candidate_id':'demo/pdf','reason':'减少步骤','use_case':'报告',
            'project_description':'提取','existing_tools_comparison':'补充'}],'summary':'推荐'}
        with patch('radar.model_recommend.GitHub', MissingReadme),patch('radar.model_recommend._run_model',side_effect=[plan, choice]):
            result=recommend_with_codex(Path('unused'))
        self.assertEqual(result['candidates'][0]['full_name'], 'demo/pdf')
        self.assertEqual(result['errors'][0]['repo'], 'demo/broken')

    @patch('radar.model_recommend.scan',return_value={'items':[]})
    @patch('radar.model_recommend.recent_work',return_value={'recent_threads':[{'title':'PDF报告'}]})
    def test_dynamic_limit_schema_and_candidate_pool(self,*unused):
        class Many(GitHubFixture):
            def get(self,path):
                if path.startswith('/search/'):
                    return {'items':[{'full_name':f'demo/pdf{i}','description':'PDF extraction'} for i in range(60)]}
                return super().get(path)
        for limit in (1,8,30):
            def model(home,prompt,schema,model_id,effort):
                if 'needs' in schema['properties']:
                    return {'needs':[{'query':'pdf table extraction','pain_point':'提取报告'}]}
                self.assertEqual(schema['properties']['selected']['maxItems'],limit)
                data=json.loads(prompt.split('DATA=',1)[1])
                self.assertGreaterEqual(len(data['candidates']),limit)
                return {'selected':[{'candidate_id':f'demo/pdf{i}','reason':'减少步骤','use_case':'报告','project_description':'提取','existing_tools_comparison':'补充'} for i in range(limit)],'summary':'推荐'}
            with patch('radar.model_recommend.GitHub',Many),patch('radar.model_recommend._run_model',side_effect=model):
                result=recommend_with_codex(Path('unused'),limit=limit)
            self.assertEqual(len(result['candidates']),limit)
        for bad in (0,31,True,'8'):
            with self.assertRaises(ValueError): recommend_with_codex(Path('unused'),limit=bad)

    def test_queries_reject_paths_and_secrets(self):
        self.assertTrue(_valid_query('pdf table extraction'))
        for value in ('C:/private', 'https://private.test', 'secret token', 'project123 extract'):
            self.assertFalse(_valid_query(value))

    @patch('radar.model_recommend.GitHub',GitHubFixture)
    @patch('radar.model_recommend.scan',return_value={'items':[]})
    @patch('radar.model_recommend.recent_work',return_value={'recent_threads':[{'title':'PDF报告'}]})
    def test_selection_cannot_override_trusted_links_or_stars(self,*unused):
        plan={'needs':[{'query':'pdf table extraction','pain_point':'重复提取表格'}]}
        choice={'selected':[{'candidate_id':'demo/pdf','reason':'减少重复提取','use_case':'处理报告','project_description':'提取PDF表格','existing_tools_comparison':'补充批处理','stargazers_count':999,'project_url':'https://evil.test'}],'summary':'一个可评估项目'}
        with patch('radar.model_recommend._run_model',side_effect=[plan,choice]):
            result=recommend_with_codex(Path('unused'))
        self.assertEqual(result['candidates'][0]['stargazers_count'],12)
        self.assertEqual(result['candidates'][0]['project_url'],'https://github.com/demo/pdf')
        self.assertEqual(result['recommendation_mode'],'codex')
        choice['selected'][0]['candidate_id']='invented/repo'
        with patch('radar.model_recommend._run_model',side_effect=[plan,choice]):
            with self.assertRaises(RuntimeError): recommend_with_codex(Path('unused'))

    @patch('radar.model_recommend.scan', return_value={'items':[]})
    @patch('radar.model_recommend.recent_work', return_value={})
    @patch('radar.model_recommend.GitHub',GitHubFixture)
    def test_codex_does_not_rank_below_threshold(self,*unused):
        with patch('radar.model_recommend._run_model',return_value={'needs':[{'pain_point':'PDF','query':'pdf tables'}]}) as model:
            result = recommend_with_codex(Path('unused'),settings={'min_stars':13})
            self.assertEqual([],result['candidates'])
            self.assertEqual(model.call_count,1)

    @patch('radar.model_recommend._codex_cli',return_value='codex')
    def test_cli_environment_and_tool_event_rejection(self,which):
        def run(args,**kwargs):
            self.assertNotIn('TOOL_RADAR_OPENAI_API_KEY',kwargs['env'])
            self.assertNotIn('OPENAI_API_KEY',kwargs['env'])
            self.assertNotIn('GH_TOKEN',kwargs['env'])
            self.assertEqual(args[args.index('--model')+1], 'gpt-6.2-sol')
            self.assertIn('model_reasoning_effort="high"',args)
            self.assertIn('forced_login_method="chatgpt"',args)
            self.assertIn('--ignore-user-config',args)
            self.assertIn('read-only',args)
            Path(args[args.index('--output-last-message')+1]).write_text('{}')
            return type('Result',(),{'returncode':0,'stdout':json.dumps({'item':{'type':'command_execution'}})})()
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ,{'TOOL_RADAR_OPENAI_API_KEY':'secret','OPENAI_API_KEY':'secret','GH_TOKEN':'secret'}),patch('radar.model_recommend.subprocess.run',side_effect=run):
            with self.assertRaises(RuntimeError): _run_model(Path(tmp),'test',{})
