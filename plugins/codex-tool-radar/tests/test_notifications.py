"""Verify notification semantics without creating windows or reaching the network."""
import json
import os
import runpy
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from radar import retry, scheduler as s
from radar.server import RadarServer


class RecommendationNotices(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.root = Path(__file__).resolve().parents[1]
        self.state = self.home/'tool-radar'
        self.server = RadarServer(home=self.home, root=self.root)
        self.addCleanup(self.server.close)
        self.launch = self.enterContext(patch('radar.scheduler.subprocess.Popen'))
        self.ident = 'd'*32
        self.report = dict(candidates=[dict(full_name='private/name', reason='private text')])

    def call(self, name, **args):
        return self.server.dispatch('tools/call', dict(name=name, arguments=args))['structuredContent']

    def settings(self, **extra):
        return self.call('radar_settings', recommend_hours=0, updates_hours=0, **extra)['settings']

    def worker(self, *args, **kwargs):
        return subprocess.CompletedProcess([], 0, json.dumps(self.report), '')

    def test_settings_default_opt_out_legacy_and_resume_compatibility(self):
        old = s.load_settings(self.home)
        self.assertTrue(old['notify_recommendations'])
        self.assertIs(self.call('radar_snapshot')['notification_supported'], os.name == 'nt')
        old.pop('notify_recommendations')
        expected = retry._fingerprint(self.state, old)
        with patch.object(s, 'configure_windows_task', side_effect=AssertionError('task was touched')):
            self.assertFalse(self.settings(notify_recommendations=False)['notify_recommendations'])
            self.assertFalse(self.settings()['notify_recommendations'])  # Older page saves another field
            self.assertEqual(expected, retry._fingerprint(self.state, self.settings()))
            self.assertTrue(self.settings(notify_recommendations=True)['notify_recommendations'])
        for bad in (None, 1, 'true', []):
            with self.assertRaises(ValueError):
                self.settings(notify_recommendations=bad)
        self.launch.assert_not_called()

    def test_message_semantics_no_raw_content(self):
        def title(report, status='completed'):
            text, body = s._notice_message(dict(status=status), report)
            self.assertNotIn('private', text+body)
            return text
        self.assertEqual(title(self.report), '推荐已生成')
        self.assertEqual(title(dict(candidates=[])), '推荐已完成')
        self.assertEqual(title(dict(candidates=[], search_stats={'batch_empty': True})), '本批没有新项目')
        for report in (dict(candidates=[], errors=['private']), dict(self.report, partial_error='private'),
                       dict(self.report, search_stats={'ranking_fallback': True}), {}):
            self.assertEqual(title(report), '推荐未完整生成')
        self.assertEqual(title(self.report, 'partial'), '推荐未完整生成')
        self.assertEqual(title({}, 'failed'), '推荐生成失败')

    def test_only_latest_finished_run_can_be_confirmed(self):
        def receipt(ident):
            return self.call('radar_recommendation_seen', run_id=ident)['seen']
        with self.assertRaises(ValueError):
            receipt('../test')
        self.assertFalse(receipt(self.ident))
        record = {'run_id': self.ident, 'status': 'running'}
        s.atomic_json(self.state/'schedule-runs.json', {'recommend':record})
        self.assertFalse(receipt(self.ident))
        record['status'] = 'completed'
        s.atomic_json(self.state/'schedule-runs.json', {'recommend':record})
        self.assertFalse(receipt('f'*32))
        self.assertTrue(s.notice_pending(self.state, self.ident))
        self.assertTrue(receipt(self.ident))
        self.assertFalse(s.notice_pending(self.state, self.ident))
        self.assertEqual(s.read_json(self.state/'notification-seen.json', {}), {'run_id': self.ident})
        record.update(status='failed', run_id='a'*32)
        s.atomic_json(self.state/'schedule-runs.json', {'recommend':record})
        self.assertTrue(s.notice_pending(self.state, record['run_id']))
        self.settings(notify_recommendations=False)
        self.assertFalse(s.notice_pending(self.state, record['run_id']))

    @unittest.skipUnless(os.name == 'nt', 'Windows notifications')
    def test_branded_toast_and_late_cancellation(self):
        helper = runpy.run_path(str(self.root/'scripts/radar.py'))['_desktop_notice']
        run = {'run_id': self.ident, 'status': 'completed'}
        s.atomic_json(self.state/'schedule-runs.json', {'recommend':run})
        with patch('subprocess.run', return_value=subprocess.CompletedProcess([], 0)) as send:
            body = "literal <text> & 'quoted' $host"
            self.assertEqual(helper(self.home, self.ident, 0, '推荐已生成', body), 3)
            argv, options = send.call_args.args[0], send.call_args.kwargs
            self.assertTrue(Path(argv[0]).is_absolute())
            self.assertIn("JiaYang.CodexToolRadar", argv[-1])
            self.assertIn("notification-dark.png", argv[-1])
            self.assertIn('audio silent="true"', argv[-1])
            self.assertNotIn(body, argv[-1])
            self.assertEqual(options['env']['RADAR_NOTICE_BODY'],body)
            self.assertTrue(s.acknowledge_recommendation(self.state, self.ident))
            self.assertEqual(helper(self.home, self.ident, 0, '推荐已生成', body), 1)
            send.assert_called_once()

    def test_opt_out_and_non_recommendations(self):
        self.settings(notify_recommendations=False)
        s.run_action(self.home, self.root, 'recommend', runner=self.worker)
        self.settings(notify_recommendations=True)
        s.run_action(self.home, self.root, 'context', runner=self.worker)
        self.launch.assert_not_called()

    @unittest.skipUnless(os.name == 'nt', 'Windows notifications')
    def test_manual_once_after_commit_with_private_environment(self):
        def inspect(cmd, **kw):
            self.assertEqual('completed', s.read_json(self.state/'schedule-runs.json', {})['recommend']['status'])
            self.assertTrue((self.state/'reports/recommend.json').exists())
            self.assertNotIn('private', str(cmd)+str(kw.get('env')))
            self.assertEqual(cmd[-4], self.ident)
            self.assertEqual(kw['creationflags'], subprocess.CREATE_NO_WINDOW)
            self.assertIs(kw['stdin'], subprocess.DEVNULL)
            return self.launch.return_value
        self.launch.side_effect = inspect
        with patch.dict(os.environ, OPENAI_API_KEY='private-key', GH_TOKEN='private-token'):
            s.run_action(self.home, self.root, 'recommend', runner=self.worker, run_id=self.ident)
        self.launch.assert_called_once()
        args, kw = self.launch.call_args
        inspect(*args, **kw)
        self.assertIn('1 个推荐项目', args[0][-1])
        self.server.snapshot()
        self.server.snapshot()
        self.launch.assert_called_once()

    @unittest.skipUnless(os.name == 'nt', 'Windows notifications')
    def test_scheduled_and_failed_delivery_cannot_change_outcome(self):
        s.atomic_json(self.state/'settings.json', {'recommend_hours': 6})
        self.launch.side_effect = OSError('no desktop')
        result = s.tick(self.home,self.root,runner=self.worker)
        self.assertEqual(result['actions'], [dict(action='recommend',status='completed')])
        self.assertEqual(s.tick(self.home,self.root,runner=self.worker)['actions'], [])
        self.launch.assert_called_once()
        self.assertEqual(self.launch.call_args.args[0][-3],'32')
        with self.assertRaises(RuntimeError):
            s.run_action(self.home, self.root, 'recommend', runner=lambda *a,**k: subprocess.CompletedProcess([],1,'','private'))
        self.assertEqual(self.launch.call_count,2)
        self.assertEqual(self.launch.call_args.args[0][-2],'推荐生成失败')
        self.assertNotIn('private',str(self.launch.call_args.args[0]))
        self.assertEqual(s.read_json(self.state/'reports/recommend.json',{})['candidates'],self.report['candidates'])
