"""Synthetic isolated checks for the AI evidence boundary. No network or model calls."""
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import patch

from radar.history import Activity, WorkContext, recent_work
from radar.state import atomic_json
from radar.workflow_evidence import make_evidence


class WorkEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)/'.codex'
        self.home.mkdir()
        self.state = self.home/'tool-radar'
        self.ctx = WorkContext(14)
        self.ctx['recent_threads'] = [
            dict(title='复核新材料的工作流',id='not-public-a'),
            dict(title='合并原始表格',id='not-public-b'),
            dict(title='隐私标题',id='not-public-c')]
        self.now = int(time.time()*1000)-100
        self.active = []

    def add(self, name='unknown-tool', op='assemble', sessions=(0,0,1), **kwargs):
        for i in sessions:
            data = dict(kind='mcp', name=name, operation=op,session=i,at=self.now)
            self.ctx.activity.append(Activity(**{**data,**kwargs}))

    def evidence(self):
        return make_evidence(self.home,self.ctx,self.active,self.state)

    def test_any_domain_anonymous_sessions_and_verified_tools_only(self):
        self.add()
        self.add('helper-for-new-domain','inspect',[1])
        self.active = [{'name':'unknown-tool','kind':'mcp','id':'LOCAL-inventory-key'},
                       {'name':'disabled-tool','kind':'plugin','enabled':False},
                       {'name':'cache-copy','kind':'plugin','installation_status':'cached_not_confirmed_active'}]
        payload,trusted = self.evidence()
        row, = payload['evidence']
        self.assertEqual(('unknown-tool','assemble',3,2,True),
                         tuple(row[k] for k in ('tool','operation','count','threads','active')))
        self.assertEqual(row['sessions'],['s1','s2'])
        self.assertEqual(payload['sessions'][1]['title'],'合并原始表格')
        self.assertIn('helper-for-new-domain.inspect',payload['sessions'][1]['tools'])
        self.assertEqual(payload['installed'],['unknown-tool'])
        self.assertEqual(trusted['evidence'][row['id']],row)
        self.assertNotRegex(json.dumps(payload,ensure_ascii=False),r'not-public|LOCAL-inventory-key|隐私标题')
        self.assertFalse(self.state.exists())

    def test_privacy_excludes_commands_paths_and_marketing_metadata(self):
        risk = [r'convert C:\Users\Alice\Documents\presentation.pptx', 'cat /home/alice/private',
                'private_token=1234','sk-live-ZZtest-only','alice@example.org', 'Get-Content draft',
                'github_pat_LLLL','code:192.168.5.111','请用密钥abcdef','User:alice','alice 编写文档',
                '--key Bearer something','git status','alice-cli','private title | out-file']
        self.ctx['recent_threads'] = [{'title':t} for t in risk]
        self.add(sessions=list(range(len(risk))))
        self.add('sk-attacker','check')
        self.add('operator','passwd')
        self.add('risk','ssh-key')
        self.active = [{'name':'sk-key','kind':'skill'}, {'name':'alice-cli','kind':'project'}]
        with patch.dict('os.environ',{'USERNAME':'alice'}):
            payload,_ = self.evidence()
        self.assertTrue(all(not row['title'] for row in payload['sessions']))
        self.assertNotRegex(json.dumps(payload),r'sk-|alice|passwd|@|/home/|Documents|Bearer')
        self.assertEqual(payload['installed'],[])

    def test_sensitive_and_conversational_titles_reduced_to_hints(self):
        self.ctx['recent_threads'] = [dict(title='梳理私人家庭群聊中的分工'),
                                     dict(title='麻烦你帮我把不同厂家的这些表格从文档提取出来，然后比较三种结果，做成报告。')]
        self.add()
        tags = [r['title'] for r in self.evidence()[0]['sessions']]
        self.assertNotIn('私人家庭',tags[0])
        self.assertIn('分工',tags[0])
        self.assertNotIn('不同厂家',tags[1])
        self.assertIn('表格',tags[1])

    def test_one_session_stale_polling_and_hosts(self):
        self.add('single',sessions=[0]*500)
        self.add('short',sessions=[0,1])
        self.add('old',at=self.now-15*86400000)
        self.add('future',at=self.now+86400000)
        self.add('outside',sessions=[31,32,33])
        self.add('progress','wait_for_status',[1]*15+[0]*8)
        self.add('unified-computer-use','',kind='plugin')
        self.add('pwsh','',kind='project')
        self.add('cua_repl','js')
        self.add('codex_app','read_thread')
        self.assertEqual(self.evidence()[0],dict(evidence=[],sessions=[],projects=[],installed=[]))
        self.add('progress','wait_for_status',[2]*30)
        row, = self.evidence()[0]['evidence']
        self.assertEqual((3,3),(row['count'],row['threads']))

    def test_real_sqlite_links_by_session_without_submitting_args_or_titles_from_unverified_rows(self):
        at = datetime.now(timezone.utc).isoformat()
        (self.home/'session_index.jsonl').write_text('\n'.join(
          json.dumps(dict(id=f'hidden-id-{i}',thread_name=title,updated_at=at)) for i,title in
          enumerate(['检查两份图纸','修改造型','不应该出现'])),encoding='utf8')
        db = sqlite3.connect(self.home/'thread_history_1.sqlite')
        try:
            db.execute('CREATE TABLE thread_items(thread_id TEXT,created_at_ms INTEGER,item_json TEXT,item_type TEXT)')
            rows = []
            for i in [0,0,1,2]:
                item = dict(status='completed',result={'isError':i==2},tool='mcp__drafts__inspect',
                            arguments={'query':'DO-NOT-SEND','path':'/home/private/'})
                rows.append((f'hidden-id-{i}',self.now,json.dumps(item),'dynamicToolCall'))
            db.executemany('INSERT INTO thread_items VALUES(?,?,?,?)', rows)
            db.commit()
        finally:
            db.close()
        self.ctx = recent_work(self.home)
        data = self.evidence()[0]
        self.assertEqual([t['title'] for t in data['sessions']],['检查两份图纸','修改造型'])
        self.assertEqual(data['evidence'][0]['count'],3)
        self.assertNotRegex(json.dumps(data,ensure_ascii=False),r'不应该出现|hidden-id|private|DO-NOT-SEND')

    def test_repo_gate_bans_weak_windows_overlap_and_respects_inventory_settings(self):
        self.add('computer-use','',kind='skill')
        self.add('ffmpeg-skill','',kind='skill')
        def card(name,**kwargs):
            return {**dict(full_name='demo/'+name,verification='readme_verified_not_tested',
                        stargazers_count=50,project_description='视频转码'),**kwargs}
        rows = [card('FreeCAD',project_description='参数化 CAD 支持 Windows，适合几何建模'),
                card('filtered',stargazers_count=49),card('hidden'),card('installed'),card('preview',ranking_fallback=True),
                card('missing',verification=None),card('unknown',private=True),card('video',html_url='https://evil.invalid'),
                card('video'),card('../invalid'),card('web',project_description='浏览器自动化和界面操作')]
        self.active = [dict(kind='project',name='local-tool',source={'repo':'demo/installed','subpath':''})]
        atomic_json(self.state/'settings.json',{'min_stars':50})
        atomic_json(self.state/'recommendations.json',{'demo/hidden':{'feedback':'rejected'}})
        path=self.state/'reports/recommend.json'
        atomic_json(path,{'candidates':rows})
        before = path.read_bytes()
        payload,trusted = self.evidence()
        self.assertEqual(list(trusted['projects'].values()),['demo/video','demo/web'])
        candidates={row['tool']:[trusted['projects'][i] for i in row['project_ids']] for row in payload['evidence']}
        self.assertEqual(candidates,{'computer-use':['demo/web'],'ffmpeg-skill':['demo/video']})
        self.assertNotRegex(json.dumps(payload),r'evil|FreeCAD')
        self.assertEqual(before,path.read_bytes())
        for flags in (dict(partial_error='github_auth'),dict(search_stats={'ranking_fallback':True})):
            atomic_json(path,dict(candidates=rows,**flags))
            self.assertEqual(self.evidence()[0]['projects'],[])

    def test_bounded_evidence(self):
        for i in range(100):
            self.add('engine'+str(i))
        self.active=[dict(kind='mcp',name='engine'+str(i)) for i in range(200)]
        p,t = self.evidence()
        self.assertEqual(len(p['evidence']),24)
        self.assertEqual(len(t['installed']),96)
        self.assertTrue(set(r['tool'] for r in p['evidence']).issubset(set(t['installed'])))
        self.assertTrue(all(len(row['tools'])<=8 for row in p['sessions']))
