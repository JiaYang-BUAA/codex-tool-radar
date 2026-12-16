"""Interest discovery uses synthetic local evidence, never the user's data or network."""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import unittest

from radar.history import recent_work
from radar.interests import TOPICS, analyze_interests, interest_options, save_interests


class InterestTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name)
        self.state = self.home/'tool-radar'

    def index(self, rows):
        now = datetime.now(timezone.utc)
        entries = [json.dumps({'thread_name': title, 'updated_at': (now-timedelta(days=day)).isoformat(), 'id': str(i)})
                   for i, day, title in rows]
        (self.home/'session_index.jsonl').write_text('\n'.join(entries), encoding='utf8')

    def analyze(self, days=30, tools=(), usage=(), records=None):
        context = recent_work(self.home, days, limit=None)
        context['usage_evidence'] = usage
        return analyze_interests(self.home, self.state, context, tools, records or {})

    def test_complete_window_and_distinct_weeks(self):
        self.index([(i, 1, 'PDF report') for i in range(320)] + [
            ('same', 16, 'Blender automation'), ('same', 10, '制作 Blender 动画'),
            ('older', 40, '三维建模'), ('expired', 200, 'CAD'),
            ('ignored', 0, 'Guardian review')])
        self.assertEqual(len(recent_work(self.home, 30)['recent_threads']), 30)
        self.assertEqual(len(recent_work(self.home, 30, limit=None)['recent_threads']), 321)
        profile = self.analyze()
        topics = {row['id']: row for row in profile['topics']}
        self.assertEqual(topics['documents']['weight'], 640)
        self.assertEqual(topics['modeling']['count'], 1)
        self.assertEqual(topics['modeling']['weeks'], 2)
        self.assertEqual(topics['modeling']['weight'], 1)
        self.assertIn('3D modeling MCP', dict(profile['long_queries']))
        self.assertNotIn('document conversion OCR', dict(profile['long_queries']))
        self.assertEqual(profile, self.analyze())
        self.assertEqual(next(t for t in interest_options(self.state) if t['id']=='modeling')['weeks'], 2)
        narrow = self.analyze(7)
        self.assertNotIn('3D modeling MCP', dict(narrow['recent_queries']))
        self.assertIn('3D modeling MCP', dict(narrow['long_queries']))

    def test_modes_are_partial_and_checked(self):
        self.assertTrue(all(item['mode']=='auto' for item in interest_options(self.state)))
        self.index([(1, 1, 'CAD 图纸'), (2, 10, '三维参数化建模')])
        save_interests(self.state, {'modeling':'off'})
        options = save_interests(self.state, {'simulation':'pin'})
        modes = {item['id']: item['mode'] for item in options}
        self.assertEqual((modes['modeling'], modes['simulation']), ('off','pin'))
        profile = self.analyze()
        self.assertIn('3D modeling MCP', dict(profile['recent_queries']))
        self.assertNotIn('3D modeling MCP', dict(profile['long_queries']))
        self.assertEqual(profile['long_queries'][0][0], TOPICS['simulation'].query)
        for bad in [None, [], {}, {'other':'pin'}, {'modeling':'secret'}, {'modeling':False}, {'modeling':[]}]:
            with self.assertRaises(ValueError):
                save_interests(self.state, bad)
        self.assertEqual(next(t for t in interest_options(self.state) if t['id']=='modeling')['mode'], 'off')
        save_interests(self.state, {'modeling':'auto'})
        self.assertIn('3D modeling MCP', dict(self.analyze()['long_queries']))

    def test_usage_and_feedback_use_only_fixed_topics(self):
        self.index([(1, 1, 'CAD private_project'), (2, 40, 'Blender private_project')])
        tools = [{'kind':'mcp','name':'Blender_private_project','path':'C:/private_project'}]
        records = {'private_project/example':{'feedback':'accepted','project_description':'CAD private_project'}}
        accepted = self.analyze(tools=tools, records=records)
        self.assertIn('headless Blender', dict(accepted['tool_queries']))
        records['private_project/example']['feedback'] = 'rejected'
        rejected = self.analyze(tools=tools, records=records)
        self.assertGreater(accepted['topics'][0]['score'], rejected['topics'][0]['score'])
        profile = self.analyze(usage=[
            {'type':'mcp_tool', 'name':'mcp__private_project__Blender', 'count':3},
            {'type':'skill_read_failed_attempt', 'name':'simulation-private_project', 'count':50},
            {'type':'plugin_call', 'name':'codex-app-tools@bundled', 'count':500},
            {'type':'skill_read', 'name':'FFmpeg-skill', 'count':6}])
        self.assertEqual({t['id']: t['uses'] for t in profile['topics']}, {'modeling':3, 'video':6})
        self.assertNotIn('private_project',json.dumps([accepted, rejected, profile]))
        self.assertNotIn('private_project',(self.state/'interest-stats.json').read_text(encoding='utf8'))
        self.assertIn('video editing plugins',dict(profile['tool_queries']))

    def test_empty_profile_does_not_create_state_or_promote_cached_plugins(self):
        profile = self.analyze(tools=[{'name':'Blender', 'kind':'plugin','installation_status':'cached_not_confirmed_active'}])
        self.assertEqual(profile, dict(topics=[], long_queries=[], tool_queries=[], recent_queries=[]))
        self.assertFalse(self.state.exists())

    def test_untrusted_stats_cannot_insert_queries_or_titles(self):
        self.state.mkdir()
        (self.state/'interest-stats.json').write_text('{"modeling":{"weeks":"private_project"}}', encoding='utf8')
        self.assertNotIn('private_project',json.dumps(interest_options(self.state)))
        self.assertEqual(self.analyze()['long_queries'],[])
