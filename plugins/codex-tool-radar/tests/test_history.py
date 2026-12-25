import json
import tempfile
import sqlite3
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from radar.history import recent_work


class HistoryTests(unittest.TestCase):
    def test_multi_skill_order_is_repeatable_for_plan_reuse(self):
        from radar.history import _skill_reads
        cmd = 'cat /zeta/SKILL.md /alpha/SKILL.md /zeta/SKILL.md /beta/SKILL.md'
        self.assertEqual(list(_skill_reads(cmd)), ['zeta','alpha','beta'])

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

    def test_rollout_newlines_unicode_and_character_limit(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            now = datetime.now(timezone.utc)
            directory = root/'sessions'/now.strftime('%Y/%m/%d')
            directory.mkdir(parents=True)

            def event(name, size=0):
                payload = dict(type='function_call', name=name, arguments='中文\u2028完整')
                line = json.dumps(dict(timestamp=now.isoformat(), type='response_item', payload=payload),
                                  ensure_ascii=False)
                return line.ljust(size)

            # Universal newlines count as one character. A multibyte record can
            # exceed 500,000 bytes while still fitting the character limit.
            rows = (event('mcp__first', 499_999) + '\r\n' + event('mcp__too_big', 500_000) + '\n'
                    + event('mcp__oversized', 2_100_000) + '\r\n'
                    + event('mcp__oversized', 2_100_000) + '\r' + event('mcp__second') + '\rbroken\r'
                    + event('mcp__third', 500_000))
            (directory/'a.jsonl').write_bytes(rows.encode('utf-8'))
            result = recent_work(root)
            self.assertEqual([r['name'] for r in result['usage_evidence']],
                             ['mcp__first', 'mcp__second', 'mcp__third'])
            self.assertEqual(1, result['coverage']['rollouts_examined'])
            self.assertEqual(1, result['warnings'].count('Malformed rollout entry skipped.'))
            self.assertNotIn('中文', json.dumps(result, ensure_ascii=False))

    def test_skill_reads_preserve_failed_counts_and_deduplicate_each_command(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            now = datetime.now(timezone.utc)
            (root/'session_index.jsonl').write_text(json.dumps(dict(id='a',updated_at=now.isoformat())))
            db = sqlite3.connect(root/'thread_history_1.sqlite')
            with db:
                db.execute('CREATE TABLE thread_items(thread_id TEXT, created_at_ms INTEGER, item_json TEXT, item_type TEXT)')
                for status, command in [('failed',r'Get-Content C:\x\report\SKILL.md C:\x\report\SKILL.md'),
                                        ('completed','cat /x/report/SKILL.md'),
                                        ('completed','echo /x/excluded/SKILL.md'),
                                        ('completed',None), ('completed','GET /x/ignored.txt')]:
                    db.execute('INSERT INTO thread_items VALUES(?,?,?,?)',
                               ('a',int(now.timestamp()*1000),json.dumps(dict(status=status,command=command)),'commandExecution'))
            db.close()
            result = recent_work(root)
            self.assertEqual(result['coverage']['db_items_examined'], 5)
            self.assertEqual(result['usage_evidence'], [
                dict(type='skill_read_failed_attempt',name='report',count=1),
                dict(type='skill_read',name='report',count=1)])
