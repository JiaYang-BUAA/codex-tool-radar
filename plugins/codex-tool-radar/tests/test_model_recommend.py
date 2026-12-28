import base64
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from radar.model_recommend import recommend_with_codex, _run_model, _valid_query


class PromptPackingTests(unittest.TestCase):
    def test_roundtrip_preserves_evidence_and_candidate_order(self):
        from radar.model_recommend import _ranking_data, _prompt_json
        local = {'work_days':30,'work_titles':[{'title':'CAD','weight':2}],
                 'topics':[{'id':'cad'}],
                 'usage_evidence':[{'type':'skill_read','name':'表格','count':2}],
                 'installed_tools':[{'kind':kind,'name':name} for kind,name in
                                    [('skill','a'),('skill','a'),('mcp','b'),('skill','C')]]}
        rows = [dict(candidate_id='org/'+str(i),pain_point='文档' if i%2 else 'CAD',
                     matched_queries=['data tools'], readme_excerpt='X'*1400,
                     stargazers_count=50+i,discovery_channels=['recent','tools']) for i in range(40)]
        packed = json.loads(_prompt_json(_ranking_data(local, rows, ['example/one'])))
        self.assertEqual(packed['already_selected'],['example/one'])
        unpacked=packed['local_work']
        unpacked['installed_tools']=[dict(kind=g['kind'],name=n) for g in unpacked['installed_tools'] for n in g['names']]
        fields=unpacked.pop('usage_columns')
        unpacked['usage_evidence']=[dict(zip(fields,r)) for r in unpacked['usage_evidence']]
        self.assertEqual(unpacked,local)
        for item in packed['candidates']:
            item['pain_point']=packed['needs'][item.pop('need_id')]
        self.assertEqual(packed['candidates'],rows)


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
            def model(home,prompt,schema,model_id,effort,*,usage):
                if 'needs' in schema['properties']:
                    return {'needs':[{'query':'pdf table extraction','pain_point':'提取报告'}]}
                slots = schema['properties']['selected']['maxItems']
                self.assertEqual(slots,limit if limit==1 else limit//2)
                data=json.loads(prompt.split('DATA=',1)[1])
                self.assertGreaterEqual(len(data['candidates']),slots)
                return {'selected':[{'candidate_id':row['candidate_id'],'reason':'减少步骤','use_case':'报告','project_description':'提取','existing_tools_comparison':'补充'} for row in data['candidates'][:slots]],'summary':'推荐'}
            with patch('radar.model_recommend.GitHub',Many),patch('radar.model_recommend._run_model',side_effect=model):
                result=recommend_with_codex(Path('unused'),limit=limit)
            self.assertEqual(len(result['candidates']),limit)
        for bad in (0,31,True,'8'):
            with self.assertRaises(ValueError): recommend_with_codex(Path('unused'),limit=bad)

    @patch('radar.model_recommend.GitHub',GitHubFixture)
    @patch('radar.model_recommend.scan',return_value={'items':[]})
    @patch('radar.model_recommend.recent_work',return_value={})
    def test_same_ranking_pass_produces_bounded_grounded_detail_fields(self,*_):
        selected = dict(candidate_id='demo/pdf',project_description='提取 PDF 表格。',use_case='将表格转成结构化数据。',
                        reason='省去逐列复制操作。',existing_tools_comparison='保留人工抽检。',
                        requirements='',limitations='扫描件仍需验证。')
        def model(home,prompt,schema,model_id,effort,*,usage):
            if 'needs' in schema['properties']:
                return {'needs':[dict(query='pdf table extraction',pain_point='重复提取表格')]}
            item = schema['properties']['selected']['items']
            self.assertEqual(set(item['required']),set(selected))
            self.assertFalse(item['additionalProperties'])
            self.assertNotIn('quick_start', prompt)
            self.assertNotIn('quick_start', item['properties'])
            for key in ('requirements','limitations'):
                self.assertEqual(item['properties'][key],{'type':'string'})
                self.assertIn(key,prompt)
            return {'selected':[dict(selected,quick_start='旧版试用文字')],'omitted':[],'summary':'已核实项目说明。'}
        with tempfile.TemporaryDirectory() as tmp, patch('radar.model_recommend._run_model',side_effect=model) as run:
            row = recommend_with_codex(Path(tmp),limit=1)['candidates'][0]
            self.assertEqual(run.call_count,2)
            self.assertNotIn('quick_start',row)
            self.assertEqual(row['limitations'],selected['limitations'])
            self.assertNotIn('requirements',row)
            self.assertNotIn('readme_excerpt',row)
            selected.update(requirements='https://unsafe.test/private',limitations='x'*400,
                            reason='private@example.test')
            row = recommend_with_codex(Path(tmp),limit=1)['candidates'][0]
            self.assertNotIn('quick_start',row)
            self.assertNotIn('unsafe.test',row['requirements'])
            self.assertNotIn('private@example.test',row['reason'])
            self.assertLessEqual(len(row['limitations']),300)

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
            preview = recommend_with_codex(Path('unused'))
            self.assertEqual('invalid_selection',preview['partial_error'])
            self.assertTrue(preview['search_stats']['ranking_fallback'])
            self.assertEqual([],preview['candidates'])
            self.assertEqual(['demo/pdf'],[row['full_name'] for row in preview['preview_candidates']])
            self.assertNotIn('invented/repo',str(preview))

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


@patch('radar.model_recommend.scan',return_value={'items':[]})
@patch('radar.model_recommend.recent_work',return_value={'recent_threads':[]})
class ExpansionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.plan = {'needs':[dict(query='pdf table extraction', broad_query='pdf tools',
                                  alternate_query='document parsing', pain_point='处理表格')]}
        self.prompts = []
        self.requests = []
        self.hits = [['first'], ['first','second'], ['SECOND','third']]
        fixture = GitHubFixture()

        def get(path):
            from radar.github import GitHubError
            self.requests.append(path)
            if path.startswith('/search/'):
                names = self.hits.pop(0)
                if names is None:
                    raise GitHubError('unavailable')
                return {'items':[dict(full_name='demo/'+name, stargazers_count=50,
                        pushed_at='2018-01-01',private=name=='private') for name in names]}
            if 'broken' in path:
                raise GitHubError('deleted')
            return GitHubFixture.get(fixture,path)
        fixture.get = get
        self.github = fixture

    def recommend(self, selections, limit=2):
        def model(home,prompt,schema,model_id,effort,*,usage):
            if 'needs' in schema['properties']:
                return self.plan
            self.assertNotIn('pushed_at',prompt)
            self.assertIn('权重仅用于工作需求排序',prompt)
            self.prompts.append(json.loads(prompt.split('DATA=',1)[1]))
            names = selections.pop(0)
            if names is None:
                raise RuntimeError('bad ranking')
            return {'selected':[dict(candidate_id='demo/'+name,reason='原因',use_case='场景',
                    project_description='用途',existing_tools_comparison='优势') for name in names],
                    'summary':'本轮筛选结束'}
        with patch('radar.model_recommend.GitHub',return_value=self.github), \
             patch('radar.model_recommend._run_model',side_effect=model):
            return recommend_with_codex(self.home,limit,settings={'min_stars':50})

    def test_expand_only_for_shortfall_and_never_rank_twice(self,*_):
        result=self.recommend([['first'],['third']])
        self.assertEqual([c['full_name'] for c in result['candidates']],['demo/first','demo/third'])
        self.assertEqual(result['search_stats'],dict(queries_attempted=3,queries_succeeded=3,
            verified=3,evaluated=3,rounds=2,pool_size=3,titles_analyzed=0,titles_sampled=0))
        self.assertEqual(self.prompts[1]['already_selected'],['demo/first'])
        self.assertEqual([c['candidate_id'] for c in self.prompts[1]['candidates']],['demo/third'])
        self.assertNotIn('readme_excerpt',json.dumps(result))
        self.assertEqual(len([s for s in self.requests if s.endswith('/readme')]),3)
        self.assertTrue(all('stars%3A%3E%3D50' in s and 'is%3Apublic' in s
                            for s in self.requests if s.startswith('/search/')))

    def test_no_extra_calls_when_full(self,*_):
        result=self.recommend([['first','second']])
        self.assertEqual(result['search_stats']['rounds'],1)
        self.assertEqual(len(result['generic_queries']),2)

    def test_small_pool_ranked_once_skips_private_and_broken(self,*_):
        self.hits=[['private','broken'],['first'],['third']]
        result=self.recommend([['third']])
        self.assertEqual(len(self.prompts),1)
        self.assertEqual(result['search_stats']['evaluated'],2)
        self.assertEqual(result['errors'][0]['code'],'readme_unavailable')
        self.assertNotIn('/repos/demo/private/readme',self.requests)

    def test_failed_supplement_keeps_first_pass(self,*_):
        result=self.recommend([['first'],None])
        self.assertEqual(result['search_stats']['evaluated'],2)
        self.assertEqual(result['errors'][0]['code'],'ranking_failed')
        self.assertEqual(result['candidates'][0]['full_name'],'demo/first')

    def test_partial_search_distinct_from_full_failure(self,*_):
        from radar.model_config import ModelError
        self.hits=[None,['first'],[]]
        result=self.recommend([[]])
        self.assertEqual(result['errors'][0]['code'],'search_failed')
        self.assertEqual(result['search_stats']['queries_succeeded'],2)
        for hits, error in [([None]*3,'github_search'),([['broken'],[],[]],'github_readme')]:
            self.hits=hits
            with self.assertRaises(ModelError) as raised:
                self.recommend([])
            self.assertEqual(raised.exception.code,error)

    def test_reject_unsafe_expansion_while_retaining_other_queries(self,*_):
        self.plan['needs'][0]['alternate_query']='https://private.test'
        result=self.recommend([['first']])
        self.assertEqual(2,result['search_stats']['queries_attempted'])
        self.assertEqual({'blocked':1},result['search_stats']['plan_rejections'])
        self.assertNotIn('private.test',str(self.requests)+str(result))
        self.assertTrue(result['candidates'])

    def test_bounded_pool_across_rounds(self,*_):
        self.hits=[[f'file{n}' for n in range(60)], ['other'], [f'new{n}' for n in range(30)]]
        result=self.recommend([[],[]],limit=8)
        self.assertEqual([len(p['candidates']) for p in self.prompts],[20,20])
        self.assertEqual(result['search_stats']['verified'],40)
        self.assertEqual(result['search_stats']['evaluated'],40)
        self.assertEqual(self.hits,[[f'new{n}' for n in range(30)]])
        self.assertEqual(self.prompts[0]['candidates'][1]['candidate_id'],'demo/other')
