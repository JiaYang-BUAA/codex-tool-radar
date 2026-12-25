from datetime import datetime, timezone, timedelta
import base64
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from radar.scheduler import save_settings, load_settings, run_action, tick, process_lock, BusyError, atomic_json, read_json, configure_windows_task


class SchedulerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.home = Path(self.temp.name)/'home'
        self.root = Path(self.temp.name)/'root'
        self.root.mkdir()
        self.calls=[]
        def run(command, **kwargs):
            self.calls.append(command)
            return subprocess.CompletedProcess(command,0,'{"results":[]}', '')
        self.run=run

    def tearDown(self): self.temp.cleanup()

    def enable(self):
        return save_settings(self.home,self.root,6,24,configure=lambda *a:{'registered':True})

    def test_fresh_profile_saves_without_a_scheduler_or_shell(self):
        with patch('radar.scheduler.configure_windows_task', side_effect=AssertionError('unexpected task access')):
            result = save_settings(self.home, self.root, 0, 0, use_codex_model=False)
            self.assertIs(result['scheduler']['registered'], False)
            save_settings(self.home, self.root, 0, 0, work_days=30)
        self.assertFalse((self.home/'tool-radar/schedule-info.json').exists())
        settings = load_settings(self.home)
        self.assertFalse(settings['use_codex_model'])
        self.assertEqual(30, settings['work_days'])

    def test_existing_task_is_reconciled_even_with_intervals_off(self):
        atomic_json(self.home/'tool-radar/schedule-info.json', {'registered': True})
        with patch('radar.scheduler.configure_windows_task', return_value={'registered': False}) as configure:
            save_settings(self.home, self.root, 0, 0)
            configure.assert_called_once_with(self.home, self.root, False)

    @unittest.skipUnless(os.name == 'nt', 'Windows Task Scheduler')
    def test_builtin_shell_fallback_preserves_paths_without_running_tasks(self):
        builtin = self.root/'System32/WindowsPowerShell/v1.0/powershell.exe'
        builtin.parent.mkdir(parents=True)
        builtin.touch()
        root = self.root/"雷达 O'Brien’s $插件"
        home = self.home/'用户 甲'
        (self.root/'pythonw.exe').touch()
        def capture(command, *, env, **kwargs):
            self.assertEqual(str(builtin), command[0])
            self.assertNotIn('OPENAI_API_KEY', env)
            self.assertEqual('-EncodedCommand', command[-2])
            script = base64.b64decode(command[-1]).decode('utf-16le')
            self.assertNotIn(str(root), script)
            self.calls.append((script, env))
            return subprocess.CompletedProcess(command, 0)
        with patch('shutil.which', return_value=None), \
             patch('radar.scheduler.sys.executable', str(self.root/'python.exe')), \
             patch.dict(os.environ, {'SystemRoot': str(self.root), 'OPENAI_API_KEY': 'test-only'}):
            configure_windows_task(home, root, True, runner=capture)
            configure_windows_task(home, root, False, runner=capture)
        (start, args), (stop, disabled) = self.calls
        self.assertIn('Register-ScheduledTask', start)
        self.assertIn('Unregister-ScheduledTask', stop)
        self.assertEqual(args['RADAR_TASK_NAME'], disabled['RADAR_TASK_NAME'])
        self.assertEqual(str(root), args['RADAR_TASK_CWD'])
        self.assertEqual(f'"{root / "scripts/radar.py"}" --home "{home}" schedule-tick', args['RADAR_TASK_ARGS'])

    def test_configuration_validation_and_failure_preserves_state(self):
        self.enable()
        self.assertEqual(6,load_settings(self.home)['recommend_hours'])
        with self.assertRaises(ValueError): save_settings(self.home,self.root,True,24,configure=lambda *a:{})
        def fail(*args): raise RuntimeError('failed')
        with self.assertRaises(RuntimeError): save_settings(self.home,self.root,12,24,configure=fail)
        self.assertEqual(6,load_settings(self.home)['recommend_hours'])

    def test_autosave_skips_unchanged_task_but_tracks_schedule_and_plugin_path(self):
        calls = []
        def configure(home, root, active):
            calls.append((root, active))
            return {'registered': active}
        def save(root, hours, **edits):
            return save_settings(self.home, root, hours, 0, configure=configure, **edits)

        # Existing disabled registrations predate the target digest.
        info = self.home/'tool-radar/schedule-info.json'
        atomic_json(info, {'registered': False})
        save(self.root, 0, work_days=30)
        save(self.root, 0, min_stars=250)
        self.assertEqual([], calls)
        self.assertEqual(250, load_settings(self.home)['min_stars'])
        registered = save(self.root, 6)['scheduler']
        self.assertEqual(registered, save(self.root, 6, recommendation_count=12)['scheduler'])
        save(self.root, 12)
        new_root = self.root/'next'
        save(new_root, 12)
        save(new_root, 12, use_codex_model=False)
        save(new_root, 0)
        save(new_root, 0, work_days=14)
        self.assertEqual([(self.root, True), (self.root, True),
                          (new_root, True), (new_root, False)], calls)

    def test_ordinary_autosave_failure_leaves_task_and_settings_untouched(self):
        self.enable()
        old = load_settings(self.home)
        info = self.home/'tool-radar/schedule-info.json'
        before = info.read_bytes()
        with patch('radar.scheduler.configure_windows_task') as configure, \
             patch('radar.scheduler.atomic_json', side_effect=OSError('disk full')) as write, \
             self.assertRaises(OSError):
            save_settings(self.home, self.root, 6, 24, min_stars=250)
        configure.assert_not_called()
        write.assert_called_once()
        self.assertEqual('settings.json', write.call_args.args[0].name)
        self.assertEqual(old, load_settings(self.home))
        self.assertEqual(before, info.read_bytes())

    def test_registration_reverted_when_settings_cannot_commit(self):
        self.enable()
        registrations = []
        def register(home, root, enabled):
            registrations.append(enabled)
            return {'registered': enabled}
        def save(path, data):
            if path.name == 'settings.json':
                raise OSError('disk full')
            atomic_json(path, data)
        with patch('radar.scheduler.atomic_json', side_effect=save), self.assertRaises(OSError):
            save_settings(self.home, self.root, 0, 0, configure=register)
        self.assertEqual([False, True], registrations)
        self.assertTrue(read_json(self.home/'tool-radar/schedule-info.json', {})['registered'])
        self.assertEqual(6, load_settings(self.home)['recommend_hours'])

    def test_due_runs_and_manual_report_share_interval(self):
        self.enable()
        run_action(self.home,self.root,'recommend',runner=self.run)
        result=tick(self.home,self.root,runner=self.run)
        self.assertEqual(['updates'],[x['action'] for x in result['actions']])
        self.assertTrue((self.home/'tool-radar/reports/recommend.json').exists())
        self.assertEqual([],tick(self.home,self.root,runner=self.run)['actions'])
        future=datetime.now(timezone.utc)+timedelta(hours=7)
        self.assertEqual(['recommend'],[x['action'] for x in tick(self.home,self.root,runner=self.run,clock=future)['actions']])

    def test_cross_process_file_lock_prevents_overlap(self):
        self.enable()
        with process_lock(self.home/'tool-radar/run.lock'):
            self.assertEqual('busy',tick(self.home,self.root,runner=self.run)['status'])
            with self.assertRaises(BusyError): run_action(self.home,self.root,'inventory',runner=self.run)
        self.assertEqual([],self.calls)

    def test_failed_run_keeps_report_and_throttles_retry(self):
        self.enable()
        old={'generated_at':'2020-01-01T00:00:00+00:00','old':True}
        atomic_json(self.home/'tool-radar/reports/recommend.json',old)
        def fail(*args,**kwargs): return subprocess.CompletedProcess([],1,'','PRIVATE')
        result=tick(self.home,self.root,runner=fail)
        self.assertEqual(['failed','failed'],[x['status'] for x in result['actions']])
        self.assertEqual(old,json.loads((self.home/'tool-radar/reports/recommend.json').read_text(encoding='utf-8')))
        self.assertEqual([],tick(self.home,self.root,runner=self.run)['actions'])

    def test_disabled_schedule_never_runs(self):
        self.assertEqual([],tick(self.home,self.root,runner=self.run)['actions'])

    def test_manual_refresh_repairs_zeroed_ledger_without_changing_settings(self):
        self.enable()
        path = self.home/'tool-radar/schedule-runs.json'
        original = bytes(488)
        path.write_bytes(original)
        run_action(self.home, self.root, 'context', runner=self.run)
        self.assertEqual('completed', read_json(path, {})['context']['status'])
        self.assertEqual(original, next(path.parent.glob('schedule-runs.json.corrupt-*')).read_bytes())
        self.assertEqual(6, load_settings(self.home)['recommend_hours'])
        self.assertEqual([], tick(self.home, self.root, runner=self.run)['actions'])
        self.assertEqual(1, len(self.calls))

    def test_automatic_recovery_waits_a_full_interval_even_with_stale_backup(self):
        self.enable()
        instant = datetime.now(timezone.utc)
        path = self.home/'tool-radar/schedule-runs.json'
        atomic_json(path, {'recommend': {'started_at': (instant-timedelta(days=4)).isoformat()}})
        path.write_bytes(bytes(488))
        for hours in (0, 5):
            response = tick(self.home, self.root, runner=self.run, clock=instant+timedelta(hours=hours))
            self.assertEqual([], response['actions'])
        self.assertEqual([], self.calls)
        later = tick(self.home, self.root, runner=self.run, clock=instant+timedelta(hours=6))
        self.assertEqual(['recommend'], [item['action'] for item in later['actions']])
        self.assertEqual(1, len(self.calls))

    def test_invalid_run_timestamp_is_not_an_immediate_authorization(self):
        self.enable()
        path = self.home/'tool-radar/schedule-runs.json'
        atomic_json(path, {'recommend': {'started_at': 'broken'}, 'updates': None})
        self.assertEqual([], tick(self.home, self.root, runner=self.run)['actions'])
        self.assertEqual([], self.calls)

    def test_saved_report_recovers_a_valid_generation_and_respects_size_limit(self):
        path = self.home/'tool-radar/reports/recommend.json'
        old = {'candidates': [{'name': '例子'}]}
        atomic_json(path, old)
        atomic_json(path, {'candidates': []})
        path.write_bytes(bytes(4620))
        warnings = []
        self.assertEqual(old, read_json(path, None, warnings=warnings, max_bytes=256))
        self.assertIn('recommend.json', warnings[0])
        self.assertEqual(bytes(4620), path.read_bytes())
        with self.assertRaises(ValueError):
            read_json(path, None, max_bytes=5)
        atomic_json(path, {'repaired': True})
        self.assertEqual(old, read_json(path.with_name('recommend.json.bak'), None))

    def test_damaged_settings_cannot_restore_old_permissions(self):
        path = self.home/'tool-radar/settings.json'
        atomic_json(path, {'use_codex_model': True, 'recommend_hours': 6, 'recommendation_count': 12})
        path.write_bytes(bytes(120))
        warnings = []
        recovered = load_settings(self.home, warnings=warnings)
        self.assertTrue(warnings)
        self.assertEqual(12, recovered['recommendation_count'])
        self.assertFalse(recovered['use_codex_model'])
        self.assertEqual([], tick(self.home, self.root, runner=self.run)['actions'])
        self.assertEqual([], self.calls)
        path.with_name('settings.json.bak').unlink()
        with self.assertRaises(ValueError):
            load_settings(self.home)
        save_settings(self.home, self.root, 0, 0, configure=lambda *a: {'registered': False},
                      use_codex_model=False, recommendation_count=15)
        self.assertEqual(15, load_settings(self.home)['recommendation_count'])

    def test_interrupted_flush_keeps_valid_primary_and_removes_temp(self):
        path = self.home/'tool-radar/reports/context.json'
        atomic_json(path, {'valid': True})
        with patch('radar.state.os.fsync', side_effect=OSError('disk failure')):
            with self.assertRaises(OSError):
                atomic_json(path, {'valid': False})
        self.assertTrue(read_json(path, {})['valid'])
        self.assertEqual([], list(path.parent.glob('*.tmp')))

    def test_model_flag_defaults_on_and_legacy_saves_preserve(self):
        self.assertTrue(load_settings(self.home)['use_codex_model'])
        enabled=[]
        def configure(home,root,active):
            enabled.append(active)
            return {'registered':active}
        save_settings(self.home,self.root,0,0,configure=configure,use_codex_model=True)
        self.assertTrue(load_settings(self.home)['use_codex_model'])
        self.assertEqual([],enabled)  # Model enabled does not touch the task scheduler.
        save_settings(self.home,self.root,0,0,configure=configure)
        self.assertTrue(load_settings(self.home)['use_codex_model'])
        with self.assertRaises(ValueError):
            save_settings(self.home,self.root,0,0,configure=configure,use_codex_model='true')
        save_settings(self.home,self.root,0,0,configure=configure,use_codex_model=False)
        self.assertFalse(load_settings(self.home)['use_codex_model'])

    def test_planning_preserved_across_legacy_edits_without_reregistering(self):
        def configure(home,root,enabled):
            return {'registered':enabled}
        settings = save_settings(self.home,self.root,6,24,configure=configure,
                                 codex_planning_model='custom-planner',codex_planning_effort='low')['settings']
        self.assertEqual(settings,load_settings(self.home))
        save_settings(self.home,self.root,6,24,configure=lambda *a:self.fail('unnecessary task change'),work_days=30)
        current = load_settings(self.home)
        self.assertEqual(current,settings | {'work_days':30})

    def test_model_budget_and_failure_preserves_report(self):
        budgets=[]
        old={'recommendation_mode':'codex','recommendations':[{'name':'old'}]}
        atomic_json(self.home/'tool-radar/reports/recommend.json',old)
        def timeout(command,**kwargs):
            budgets.append(kwargs['timeout'])
            raise subprocess.TimeoutExpired(command,kwargs['timeout'])
        with self.assertRaises(RuntimeError):
            run_action(self.home,self.root,'recommend',runner=timeout)
        self.assertGreaterEqual(budgets[0], 3 * 480 + 120 + 65 + 30)
        self.assertLess(budgets[0], 30 * 60)
        self.assertEqual(old,json.loads((self.home/'tool-radar/reports/recommend.json').read_text(encoding='utf-8')))

    def test_recommendation_count_default_preservation_and_validation(self):
        self.assertEqual(8,load_settings(self.home)['recommendation_count'])
        configure=lambda *args:{'registered':False}
        save_settings(self.home,self.root,0,0,configure=configure,recommendation_count=30)
        self.assertEqual(30,load_settings(self.home)['recommendation_count'])
        save_settings(self.home,self.root,0,0,configure=configure,use_codex_model=True)
        self.assertEqual(30,load_settings(self.home)['recommendation_count'])
        for count in (True,0,31,1.5,'8'):
            with self.assertRaises(ValueError):
                save_settings(self.home,self.root,0,0,configure=configure,recommendation_count=count)
        self.assertEqual(30,load_settings(self.home)['recommendation_count'])
        save_settings(self.home,self.root,0,0,configure=configure,recommendation_count=1)
        self.assertEqual(1,load_settings(self.home)['recommendation_count'])


if __name__ == '__main__': unittest.main()
