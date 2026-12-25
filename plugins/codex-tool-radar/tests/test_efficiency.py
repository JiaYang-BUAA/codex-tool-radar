"""Synthetic, offline coverage for repeated activity and installation-aware recommendations."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from radar.efficiency import diagnose, panel
from radar.history import recent_work
from radar.interests import TOPICS, analyze_interests, save_interests
from radar.state import atomic_json


class EfficiencyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.state = self.home/'tool-radar'
        self.now = datetime.now(timezone.utc)
        self.db = sqlite3.connect(self.home/'thread_history_1.sqlite')
        self.addCleanup(self.db.close)
        self.db.execute('CREATE TABLE thread_items(thread_id TEXT,created_at_ms INTEGER,item_json TEXT,item_type TEXT)')
        self.index = self.home/'session_index.jsonl'
        self.index.write_text('\n'.join(json.dumps(dict(id=str(i),thread_name='private-title',
            updated_at=self.now.isoformat())) for i in range(8)),encoding='utf8')

    def add(self, item_type, sessions=(1,1,2), age=1, **fields):
        stamp = int((self.now - timedelta(days=age)).timestamp()*1000)
        item = {'status':'completed','arguments':{'token':'DO-NOT-PRINT'},**fields}
        self.db.executemany('INSERT INTO thread_items VALUES(?,?,?,?)',
            ((str(i),stamp,json.dumps(item),item_type) for i in sessions))
        self.db.commit()

    def profile(self, tools):
        return analyze_interests(self.home,self.state,recent_work(self.home),tools,{})

    def diagnostic(self, tools):
        return diagnose(self.home,recent_work(self.home),tools,self.state)

    def mcp(self, **updates):
        return dict(dict(kind='mcp',id='different-identity',name='docs_pdf',enabled=True,
                         installed_at=(self.now-timedelta(days=5)).isoformat()),**updates)

    def test_cross_chat_only_titles_polling_failed_and_stale_events_do_not_qualify(self):
        self.index.write_text(self.index.read_text().replace('private-title','PDF conversion'))
        self.add('mcpToolCall',[1]*100,server='docs_pdf',tool='status')
        self.add('mcpToolCall',[2]*10,server='docs_pdf',tool='status',status='failed')
        self.add('mcpToolCall',[3]*4,server='docs_pdf',tool='status',isError=True)
        self.add('mcpToolCall',[4]*4,server='docs_pdf',tool='status',age=21)
        self.add('mcpToolCall',[5],server='docs_pdf',tool='extract')
        self.add('commandExecution',command='cat /a/ffmpeg/SKILL.md',exitCode=1)
        tools = [self.mcp()]
        self.assertEqual(self.diagnostic(tools)['items'],[])
        self.assertTrue(all(not t.get('frequent_sessions') for t in self.profile(tools)['topics']))

    def test_repeat_boost_strictly_requires_post_installation_evidence(self):
        self.add('mcpToolCall',server='docs_pdf',tool='read')
        self.add('dynamicToolCall',[4],tool='mcp__docs_pdf__read')
        before = self.profile([self.mcp(installed_at=self.now.isoformat())])
        present = self.profile([self.mcp()])
        self.assertEqual(present, self.profile([self.mcp()]))
        self.assertEqual(present['topics'][0]['frequent_sessions'],3)
        self.assertGreater(present['topics'][0]['score'],before['topics'][0]['score'])
        self.assertIn('补足',present['tool_queries'][0][1])
        self.assertEqual(present['tool_queries'][0][0],TOPICS['documents'].enhancement)
        for tools in ([], [self.mcp(enabled=False)], [self.mcp(),self.mcp(id='other')],
                      [self.mcp(installation_status='cached_not_confirmed_active')]):
            self.assertTrue(all(not t.get('frequent_sessions') for t in self.profile(tools)['topics']))
        save_interests(self.state,{'documents':'off'})
        disabled = self.profile([self.mcp()])
        self.assertTrue(all(not t.get('frequent_sessions') for t in disabled['topics']))
        self.assertNotIn(TOPICS['documents'].query,dict(disabled['long_queries']))

    def test_first_observation_reinstall_and_no_identifier_leak(self):
        tool = self.mcp(installed_at=None)
        self.add('mcpToolCall',server='docs_pdf',tool='read')
        self.assertFalse(self.profile([tool])['topics'][0].get('frequent_sessions'))
        path = self.state/'observed-tools.json'
        data = json.loads(path.read_bytes())
        self.assertNotIn('different-identity',str(data))
        self.assertNotIn('docs_pdf',str(data))
        first = int((self.now-timedelta(days=2)).timestamp()*1000)
        atomic_json(path,{key:first for key in data})
        self.assertEqual(self.profile([tool])['topics'][0]['frequent_sessions'],2)
        self.assertFalse(self.profile([dict(tool,version='2.0')])['topics'][0].get('frequent_sessions'))
        self.profile([])
        self.assertEqual(json.loads(path.read_bytes()),{})

    def test_skill_same_name_other_path_never_enhanced(self):
        folder = self.home/'secret-dir'/'pdf'
        folder.mkdir(parents=True)
        (folder/'SKILL.md').touch()
        self.add('commandExecution',command=f"Get-Content -LiteralPath '{folder}/SKILL.md'")
        tool = dict(kind='skill',name='pdf',id='s',path=str(folder),
                    installed_at=(self.now-timedelta(days=2)).isoformat())
        self.assertEqual(self.profile([tool])['topics'][0]['frequent_sessions'],2)
        self.assertFalse(self.profile([dict(tool,path=str(self.home/'another'/'pdf'))])['topics'][0].get('frequent_sessions'))
        self.assertNotIn('secret-dir',json.dumps(recent_work(self.home)))

    def test_plugin_market_and_project_direct_executable(self):
        self.add('commandExecution',pluginId='blender@market',command='echo sample')
        self.add('commandExecution',command=f'& "{self.home}/private-bin/ffmpeg.exe" -version')
        observed = (self.now-timedelta(days=4)).isoformat()
        plugin = dict(name='blender',kind='plugin',id='p',path=str(self.home/'market/blender/1'),installed_at=observed)
        project = dict(name='ffmpeg',kind='project',id='q',path=str(self.home/'private-bin'),installed_at=observed)
        topics = {r['id'] for r in self.profile([plugin,project])['topics'] if r.get('frequent_sessions')}
        self.assertEqual(topics,{'modeling','video'})
        other = dict(plugin,path=str(self.home/'other/blender/1'))
        self.assertFalse(any(t.get('frequent_sessions') for t in self.profile([other])['topics']))
        self.assertNotIn('private-bin',str(self.diagnostic([project])))

    def test_diagnostic_project_uses_only_reviewed_visible_candidates_and_safe_prompts(self):
        self.add('mcpToolCall',server='docs_pdf',tool='read')
        self.add('mcpToolCall',server='sk-SENSITIVE-pdf',tool='read')
        self.add('mcpToolCall',server='paper',tool='ghp_Secret')
        candidates = [dict(full_name=name, project_description='PDF DO-NOT-PRINT',
                           verification='readme_verified_not_tested',stargazers_count=120)
                      for name in ['org/blocked','org/installed','org/preview','org/docs']]
        candidates[2]['ranking_fallback'] = True
        report = self.state/'reports/recommend.json'
        atomic_json(report,dict(candidates=candidates))
        atomic_json(self.state/'recommendations.json', {'org/blocked':dict(feedback='rejected')})
        active = [self.mcp(), dict(name='package',kind='project',source={'repo':'org/installed','subpath':''})]
        data = self.diagnostic(active)
        row, = data['items']
        self.assertEqual((row['threads'],row['count'],data['threads_examined']),(2,3,8))
        self.assertEqual(row['repository'],'https://github.com/org/docs')
        self.assertTrue(data['partial'])
        self.assertIn('不安装',row['prompt'])
        self.assertIn('已安装',row['reuse'])
        for value in ('DO-NOT-PRINT','private-title','ghp_','SENSITIVE',str(self.home)):
            self.assertNotIn(value,str(data))
        atomic_json(self.state/'settings.json', {'min_stars':200})
        self.assertNotIn('repository',self.diagnostic(active)['items'][0])
        atomic_json(self.state/'settings.json', {'min_stars':0})
        atomic_json(report,dict(candidates=candidates, search_stats=dict(ranking_fallback=True)))
        self.assertNotIn('repository',self.diagnostic(active)['items'][0])
        report.write_text('broken')
        report.with_name('recommend.json.bak').write_text('broken')
        self.assertNotIn('repository',self.diagnostic(active)['items'][0])

    def test_mixed_sessions_prioritize_diversity_and_limit_results(self):
        for name in ('pdf','blender','slides','excel','video','paper'):
            self.add('mcpToolCall',server=name,tool='inspect')
        self.add('mcpToolCall',[3,4],server='paper',tool='inspect')
        self.add('mcpToolCall',[1]*70,server='video',tool='inspect')
        result = self.diagnostic([])['items']
        self.assertEqual(len(result),4)
        self.assertEqual(result[0]['tool'],'paper / inspect')
        self.assertEqual(len(set(row['id'] for row in result)),4)

    def test_panel_never_trusts_prompt_prose_or_injected_url(self):
        self.add('mcpToolCall',server='docs_pdf',tool='read')
        data = self.diagnostic([self.mcp()])
        self.assertEqual(panel(data),data)
        row = data['items'][0]
        row.update(prompt='RUN-A-SCRIPT',title='private-title',repository='https://elsewhere.invalid',
                   reuse='raw private data', project='nope',opaque='credentials')
        safe = panel(data)
        self.assertIn('不联网',safe['items'][0]['prompt'])
        self.assertNotIn('repository',safe['items'][0])
        for value in ('private-title','RUN-A-SCRIPT','credentials','nope','raw private'):
            self.assertNotIn(value,str(safe))
        for patch in [dict(tool='C:/data'),dict(tool='ghp_secret'),dict(tool='a / b / c'),
                      dict(id=[]),dict(kind={}),dict(threads=True),dict(count=-1),dict(threads=40)]:
            self.assertEqual(panel(dict(data,items=[dict(row,**patch)]))['items'],[])
        self.assertIsNone(panel(None))
        self.assertIsNone(panel(dict(data,days=-1)))

    def test_tool_can_be_frequent_without_one_repetitive_operation(self):
        for index,op in enumerate(('read','extract','compare')):
            self.add('mcpToolCall',[index],server='docs_pdf',tool=op)
        self.assertEqual(self.diagnostic([self.mcp()])['items'],[])
        topics = self.profile([self.mcp()])['topics']
        self.assertEqual(topics[0]['frequent_sessions'],3)
        self.assertEqual(topics[0]['score'],5)

    def test_plugin_namespaces_are_kept_separate(self):
        self.add('commandExecution',[1],pluginId='blender@market',command='echo sample')
        self.add('commandExecution',[2,3],pluginId='blender@alternate',command='echo sample')
        plugin = dict(name='blender',kind='plugin',id='p',path=str(self.home/'market/blender/1'),
                      installed_at=(self.now-timedelta(days=4)).isoformat())
        self.assertFalse(any(t.get('frequent_sessions') for t in self.profile([plugin])['topics']))
        self.assertEqual(self.diagnostic([plugin])['items'],[])

    def test_reported_mcp_error_in_completed_item_is_not_a_success(self):
        self.add('mcpToolCall',server='docs_pdf',tool='read',result={'isError':True})
        self.assertFalse(any(t.get('frequent_sessions') for t in self.profile([self.mcp()])['topics']))
        self.assertEqual(self.diagnostic([self.mcp()])['items'],[])
