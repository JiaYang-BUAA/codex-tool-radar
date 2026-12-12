import json
import tempfile
import sqlite3
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from radar.history import recent_work


class HistoryTests(unittest.TestCase):
    def test_readonly_database_evidence_and_secrets(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            now = datetime.now(timezone.utc)
            (root/'session_index.jsonl').write_text(json.dumps(dict(id='abc', thread_name='task', updated_at=now.isoformat())))
            with sqlite3.connect(root/'thread_history_1.sqlite') as db:
                db.execute('CREATE TABLE thread_items(thread_id TEXT, turn_id TEXT, item_id TEXT, created_at_ms INTEGER, item_json TEXT, item_type TEXT, PRIMARY KEY(thread_id,turn_id,item_id))')
                items = [('commandExecution',dict(status='completed',command='Get-Content C:/skills/example/SKILL.md', aggregatedOutput='secret-token',pluginId='radar@test')),('mcpToolCall',dict(status='failed',server='sample',tool='read',arguments={'secret':'token'})),('commandExecution',dict(status='inProgress',command='Get-Content C:/skills/uncompleted/SKILL.md'))]
                for n,(kind,item) in enumerate(items):
                    db.execute('INSERT INTO thread_items VALUES(?,?,?,?,?,?)',('abc','turn',str(n),int(now.timestamp()*1000),json.dumps(item),kind))
            db.close()
            result = recent_work(root)
            self.assertEqual(result['coverage']['db_items_examined'],3)
            self.assertEqual({x['name'] for x in result['usage_evidence']},{'example','radar@test','mcp__sample__read'})
            self.assertNotIn('secret',json.dumps(result))
            self.assertTrue(any(x['type']=='mcp_tool_failed_attempt' for x in result['usage_evidence']))

    def test_index_dedup_window_and_malformed(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            now = datetime.now(timezone.utc)
            rows = [{'id':'a','thread_name':'old','updated_at':(now-timedelta(days=1)).isoformat()}, {'id':'a','thread_name':'new','updated_at':now.isoformat()}, {'id':'b','updated_at':(now-timedelta(days=50)).isoformat()}]
            (root/'session_index.jsonl').write_text('\n'.join(map(json.dumps,rows))+'\nbad', encoding='utf8')
            result = recent_work(root)
            self.assertEqual([r['title'] for r in result['recent_threads']], ['new'])
            self.assertTrue(any('Malformed' in w for w in result['warnings']))

    def test_only_actual_calls(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            now = datetime.now(timezone.utc)
            directory = root/'sessions'/now.strftime('%Y/%m/%d')
            directory.mkdir(parents=True)
            payloads = [dict(type='message',role='developer',content='mcp__secret C:/skills/fake/SKILL.md'), dict(type='function_call',name='mcp__example__read',arguments='secret-token'), dict(type='function_call',name='exec_command',arguments=json.dumps({'cmd':"Get-Content C:/skills/real/SKILL.md"}))]
            events = [dict(timestamp=now.isoformat(),type='response_item',payload=p) for p in payloads]
            (directory/'rollout.jsonl').write_text('\n'.join(map(json.dumps, events)), encoding='utf8')
            result = recent_work(root)
            self.assertEqual({r['name'] for r in result['usage_evidence']}, {'mcp__example__read','real'})
            self.assertNotIn('secret-token', json.dumps(result))
            self.assertTrue(result['coverage']['partial'])

    def test_missing_history(self):
        with tempfile.TemporaryDirectory() as folder:
            result = recent_work(Path(folder))
            self.assertEqual(result['recent_threads'], [])
            self.assertTrue(result['warnings'])
