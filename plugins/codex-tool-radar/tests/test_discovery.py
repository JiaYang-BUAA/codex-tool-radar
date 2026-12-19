"""Offline end-to-end regression for discovery without a named target."""
import base64
from datetime import datetime, timezone, timedelta
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from radar import rec_history
from radar.discovery import Discovery, valid_query
from radar.model_recommend import recommend_with_codex, _query_batches
from radar.recommend import recommend
from radar.server import RadarServer
from radar.state import atomic_json


class Archive:
    def __init__(self):
        self.queries = []

    def get(self,path):
        if path.startswith('/search/'):
            query = parse_qs(urlsplit(path).query)['q'][0]
            self.queries.append(query)
            hits = []
            if query.startswith('3D modeling MCP'):
                hits = [dict(full_name=f'org/low{i}',stargazers_count=50) for i in range(20)]
                hits += [dict(full_name='org/geometry', description='3D CAD modeling MCP',stargazers_count=27000),
                         dict(full_name='org/private',private=True,stargazers_count=500),
                         dict(full_name='org/dismissed',stargazers_count=600),
                         dict(full_name='org/below',stargazers_count=49)]
            elif query.startswith('MCP created:'):
                hits = [dict(full_name='org/geometry',description='3D CAD modeling MCP',stargazers_count=27000)]
            else:
                hits = [dict(full_name='org/other',description='document processing',stargazers_count=50)]
            return {'items':hits}
        if '/git/trees/' in path:
            return {'tree':[{'path':'README.md','type':'blob'}]}
        return {'content':base64.b64encode(self.raw()).decode()}

    def raw(self,*args):
        return b'3D CAD modeling software with a CLI. Automate parametric mechanical geometry and STEP export for engineering.'


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.state = self.home/'tool-radar'
        self.github = Archive()
        now = datetime.now(timezone.utc)
        rows = [{'id':str(i),'thread_name':title,'updated_at':(now-timedelta(hours=4*i)).isoformat()}
                for i,title in enumerate(['PDF report']*60 + ['Blender 建模 private_project'] + ['PDF']*48 + ['机械 CAD'])]
        (self.home/'session_index.jsonl').write_text('\n'.join(map(json.dumps,rows)),encoding='utf8')
        atomic_json(self.state/'recommendations.json',{'org/dismissed':{'feedback':'rejected'}})

    def test_single_rejection_never_destroys_23_siblings(self):
        from radar.model_recommend import _safe_plan
        words = ('pdf','cad','mesh','office','image','document','video','csv')
        items=[dict(pain_point='test',query=w+' analysis',broad_query=w+' extraction',
                    alternate_query=w+' tools') for w in words]
        for term in ['task-based scheduling','disk-usage monitor','HTTP client','GitHub automation',
                     'token counting','Node.js tools','H.264 encoder']:
            items[-1]['alternate_query']=term
            with self.subTest(term=term):
                self.assertEqual([16,8],list(map(len,_query_batches(items))))
        for term in ['ghp_xxxxxxxxxxxx','github_pat_safe_example','sk-abcdef key','private key',
                     'api-key abcdef','access token','token abcdef','user234 pdf',
                     'private.example text','https://site.invalid','owner/repo tool','user@test.invalid']:
            items[-1]['alternate_query']=term
            with self.subTest(term=term):
                plan=_safe_plan(items,{})
                self.assertEqual([16,7],list(map(len,_query_batches(plan['needs']))))
                self.assertNotIn(term,str(plan))
                self.assertEqual(1,plan['filter_stats']['plan_skipped'])

    def test_technical_terms_keep_privacy_filters(self):
        for term in ['3D modeling MCP','2D CAD','WebGL 3D','H264 encoding','OpenFOAM 3D','3D printing']:
            self.assertTrue(valid_query(term),term)
        for term in ['user234 pdf','12345678 OCR','C:/Users/name','secret 3D','sk-key 3D','owner/repo tool',
                     '3D private@example.com','3D private.example','repo:private 2D','3D '+('x'*40)]:
            self.assertFalse(valid_query(term),term)
        self.assertEqual(_query_batches([dict(query='pdf tools',broad_query='case123 CAD',pain_point='PDF')]),
                         [[('pdf tools','PDF')],[]])

    def test_model_receives_deep_hit_without_target_or_model_query_for_cad(self):
        def analyze(home,prompt,schema,*args,usage):
            data=json.loads(prompt.split('DATA=')[1])
            if 'needs' in schema['properties']:
                self.assertEqual(len(data['work_titles']),110)
                self.assertNotIn('org/geometry',prompt)
                return {'needs':[dict(query='document tools',pain_point='PDF')]}
            top=data['candidates'][:8]
            target=next(row for row in top if row['candidate_id']=='org/geometry')
            self.assertEqual(target['stargazers_count'],27000)
            self.assertEqual(set(target['discovery_channels']),{'long_term','trending'})
            return dict(selected=[dict(candidate_id='org/geometry',reason='减少步骤',use_case='CAD',
                 project_description='参数化建模',existing_tools_comparison='增强建模')],summary='已选',
                 omitted=[dict(candidate_id='org/other',reason='overlap')])
        with patch('radar.model_recommend.GitHub',return_value=self.github), \
             patch('radar.model_recommend.scan',return_value={'items':[{'name':'Blender','kind':'mcp'}]}), \
             patch('radar.model_recommend._run_model',side_effect=analyze):
            result=recommend_with_codex(self.home,limit=1,settings={'min_stars':50,'work_days':30})
        queries=str(self.github.queries)
        self.assertIn('headless Blender',queries)
        self.assertNotIn('private_project',queries)
        self.assertNotIn('org/geometry',queries)
        log = {r['repo']:r for r in result['discovery_log']}
        self.assertEqual(log['org/geometry']['stage'],'selected')
        self.assertEqual(log['org/dismissed']['stage'],'filtered')
        self.assertIn('重叠',log['org/other']['reason'])
        self.assertNotIn('org/private',log)
        self.assertNotIn('org/below',log)
        self.assertEqual(result['search_stats']['titles_analyzed'],110)
        self.assertNotIn('readme_excerpt',str(result))

    def test_rules_and_interests(self):
        with patch('radar.recommend.GitHub',return_value=self.github),patch('radar.recommend.scan',return_value={}):
            result=recommend(self.home,min_stars=50,work_days=30)
        target=next(c for c in result['candidates'] if c['full_name']=='org/geometry')
        self.assertIn('long_term',target['discovery_channels'])
        self.assertNotIn('private_project',str(self.github.queries))

    def test_growth_needs_separate_days_and_expires(self):
        sample=Discovery(self.state,{'candidates':[],'search_stats':{}},set(),set())
        self.assertEqual(sample.growth('org/tool',20),{})
        sample.finish()
        later=Discovery(self.state,{},set(),set())
        self.assertEqual(later.growth('org/tool',21),{})
        later.at+=timedelta(days=3)
        self.assertEqual(later.growth('org/tool',31),{'star_delta':11,'sample_days':3})
        later.at+=timedelta(days=5)
        self.assertEqual(later.growth('org/tool',38),{})

    def test_useful_feedback_never_restarts_repeat_window(self):
        rec_history.feedback(self.state,'org/tool','shown')
        before=rec_history.stored(self.state)['org/tool']
        server=RadarServer(home=self.home)
        self.addCleanup(server.close)
        for useful,expected in [(True,'accepted'),(False,'shown')]:
            response=server.dispatch('tools/call',dict(name='radar_feedback',arguments=dict(repo='org/tool',dismissed=False,useful=useful)))
            self.assertEqual(response['structuredContent']['feedback'],expected)
            self.assertEqual(rec_history.stored(self.state)['org/tool'],dict(before,feedback=expected))
