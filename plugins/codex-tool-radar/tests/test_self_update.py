"""No real schedule, release download, CLI or API is invoked."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import json
import tempfile
import unittest
from unittest.mock import patch

from radar import rec_history, scheduler, self_update as upd, releases, retry
from radar.server import RadarServer, panel_report
from radar.state import atomic_json


class Features(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.state = self.home/'tool-radar'
        self.root = self.home/'plugins/cache/jiayang-tool-radar'/releases.NAME/upd.__version__
        self.root.mkdir(parents=True)
        self.clock = datetime(2026,1,1,tzinfo=timezone.utc)
        self.server = RadarServer(home=self.home,root=self.root)
        self.addCleanup(self.server.close)

    def save(self, **changes):
        return scheduler.save_settings(self.home,self.root,0,0,
            configure=lambda home,root,active:{'registered':active}, **changes)

    def sync(self):
        return self.server.dispatch('tools/call', {'name':'radar_sync_updates',
                                                   'arguments':{}})['structuredContent']

    @patch('radar.scheduler.installed_market', return_value='jiayang-tool-radar')
    def test_first_real_open_sets_up_only_version_check_once(self, market):
        with patch('radar.scheduler.configure_windows_task',return_value={'registered':True}) as register, \
             patch.object(releases, 'latest', return_value={'version':upd.__version__}) as latest:
            view = self.server.snapshot()
            self.assertTrue(view['settings']['auto_update'])
            self.assertTrue(view['scheduler']['setup_updates'])
            self.assertEqual((0,0), (view['settings']['recommend_hours'],view['settings']['updates_hours']))
            register.assert_not_called()
            self.assertFalse((self.state/'settings.json').exists())
            self.assertEqual(scheduler.tick(self.home,self.root,clock=self.clock)['actions'], [])
            for _ in range(2):
                self.assertEqual(self.sync(), {'registered':True,'auto_update':True})
            register.assert_called_once_with(self.home,self.root,True)
            self.assertEqual({'auto_update':True,'repeat_days':-2},json.loads((self.state/'settings.json').read_bytes()))
            self.assertNotIn('setup_updates', self.server.snapshot()['scheduler'])
            latest.assert_not_called()
            for seconds, count in [(0,1),(86399,1),(86400,2)]:
                scheduler.tick(self.home,self.root,clock=self.clock+timedelta(seconds=seconds))
                self.assertEqual(latest.call_count,count)
        self.save(auto_update=False)
        self.save(min_stars=25)
        with patch('radar.scheduler.configure_windows_task') as register:
            self.assertFalse(self.sync()['auto_update'])
            register.assert_not_called()
        self.assertIs(json.loads((self.state/'settings.json').read_bytes())['auto_update'],False)

    @patch('radar.scheduler.installed_market', return_value='jiayang-tool-radar')
    def test_late_setup_does_not_override_legacy_or_explicit_opt_out(self, market):
        self.assertTrue(self.server.snapshot()['scheduler']['setup_updates'])
        with patch('radar.scheduler.configure_windows_task') as register:
            for profile in ({'min_stars':7}, {'auto_update':False}, {'auto_update':'true'}):
                atomic_json(self.state/'settings.json', profile)
                self.assertFalse(self.sync()['auto_update'])
                self.assertEqual(profile,json.loads((self.state/'settings.json').read_bytes()))
                self.assertNotIn('setup_updates',self.server.snapshot()['scheduler'])
            register.assert_not_called()

    @patch('radar.scheduler.installed_market', return_value='jiayang-tool-radar')
    def test_setup_rebinds_installed_version_without_changing_preferences(self, market):
        atomic_json(self.state/'settings.json', {'auto_update':True,'work_days':30,'unknown':'keep'})
        atomic_json(self.state/'schedule-info.json',{'registered':True,'target':'old'})
        before = (self.state/'settings.json').read_bytes()
        with patch('radar.scheduler.configure_windows_task',return_value={'registered':True}) as register:
            self.assertTrue(self.sync()['registered'])
            self.assertNotIn('setup_updates', self.server.snapshot()['scheduler'])
            register.assert_called_once()
        self.assertEqual(before, (self.state/'settings.json').read_bytes())
        info = json.loads((self.state/'schedule-info.json').read_bytes())
        self.assertEqual(info['market'],'jiayang-tool-radar')
        self.assertEqual(info['active_version'],upd.__version__)
        self.assertEqual(info['target'],scheduler._task_target(self.home,self.root))

    @patch('radar.scheduler.installed_market', return_value='jiayang-tool-radar')
    def test_new_registration_failure_never_persists_enabled(self, market):
        calls = []
        def configure(home, root, active):
            calls.append(active)
            return {'registered':active}
        def save(path, data):
            if path.name=='settings.json':
                raise OSError('disk full')
            atomic_json(path, data)
        with patch('radar.scheduler.configure_windows_task',side_effect=configure), \
             patch('radar.scheduler.atomic_json',side_effect=save), self.assertRaises(OSError):
            self.sync()
        self.assertEqual(calls, [True,False])
        self.assertFalse((self.state/'settings.json').exists())
        self.assertFalse(json.loads((self.state/'schedule-info.json').read_bytes())['registered'])

    def test_daily_opt_in_and_persistence(self):
        with patch.object(releases,'latest',return_value=dict(version=upd.__version__)) as check:
            self.assertEqual(scheduler.tick(self.home,self.root,clock=self.clock)['actions'],[])
            check.assert_not_called()
            old = self.save()
            self.assertFalse(old['scheduler']['registered'])
            live = self.save(auto_update=True)
            self.assertTrue(live['scheduler']['registered'])
            self.assertTrue(self.save(min_stars=180)['settings']['auto_update'])
            for sec, expected in [(0,1),(1,1),(86399,1),(86400,2)]:
                scheduler.tick(self.home,self.root,clock=self.clock+timedelta(seconds=sec))
                self.assertEqual(check.call_count,expected)
            self.assertEqual(self.server.snapshot()['scheduler']['self_update']['status'],'current')
            self.assertFalse(self.save(auto_update=False)['scheduler']['registered'])
            scheduler.tick(self.home,self.root,clock=self.clock+timedelta(days=3))
            self.assertEqual(check.call_count,2)
            self.assertFalse((self.state/'model-usage.json').exists())
        for bad in (1,'no',0.5):
            with self.assertRaises(ValueError):
                self.save(auto_update=bad)

    def test_retired_service_cannot_rebind_task(self):
        info=self.save(auto_update=True)['scheduler']
        info.update(active_version='90.1.0',market='jiayang-tool-radar',target='new')
        atomic_json(self.state/'schedule-info.json',info)
        with patch('radar.scheduler.configure_windows_task') as configure, self.assertRaises(scheduler.BusyError):
            scheduler.save_settings(self.home,self.root,0,0,min_stars=50)
        configure.assert_not_called()
        self.assertEqual(self.server.snapshot()['scheduler']['target'],'new')
        self.assertIn('已升级',self.server.snapshot()['scheduler']['error'])
        self.assertNotEqual(scheduler.load_settings(self.home)['min_stars'],50)

    @patch('radar.scheduler.installed_market',return_value='jiayang-tool-radar')
    def test_retired_service_cannot_start_or_overwrite_last_report(self, market):
        atomic_json(self.state/'schedule-info.json', dict(market='jiayang-tool-radar',active_version='70.1.0'))
        with self.assertRaises(scheduler.BusyError):
            scheduler.run_action(self.home,self.root,'recommend',runner=lambda *_: self.fail('retired launch'))
        self.assertFalse((self.state/'schedule-runs.json').exists())

    def test_check_deferred_while_busy_retries_next_tick(self):
        self.save(auto_update=True)
        with patch.object(releases,'latest',return_value=dict(version='60.1.0')), \
             patch.object(upd,'_upgrade',return_value='manual') as download:
            with scheduler.process_lock(self.state/'run.lock'):
                self.assertEqual(upd.check_due(self.home,self.root,self.clock),'busy')
                download.assert_not_called()
            self.assertIsNone(upd.check_due(self.home,self.root,self.clock+timedelta(minutes=1)))
            self.assertEqual(upd.check_due(self.home,self.root,self.clock+timedelta(minutes=15)),'manual')
            download.assert_called_once()

    def test_empty_page_is_a_failed_probe(self):
        stable='ui://tool-radar/app.html'
        tools=[{'name':'radar_open','_meta':{'ui':{'resourceUri':stable}}}]
        replies = [{'serverInfo':{'version':'11.0.1'}},{'tools':tools},{'resources':[{'uri':stable}]},
                   {'contents':[]},{'contents':[]},{'structuredContent':{'version':'11.0.1'}}]
        payload = '\n'.join(json.dumps(dict(result=row)) for row in replies)
        with patch.object(upd,'_command',return_value=payload), self.assertRaises(RuntimeError):
            upd._probe(self.root,'11.0.1')

    def test_older_release_no_downgrade_or_install(self):
        self.save(auto_update=True)
        with patch.object(releases,'latest',return_value=dict(version='0.0.1')),patch.object(upd,'_upgrade') as activate:
            self.assertEqual(upd.check_due(self.home,self.root,self.clock),'ahead')
            activate.assert_not_called()

    def test_update_deferred_when_a_scheduled_job_has_run(self):
        scheduler.save_settings(self.home,self.root,6,0,auto_update=True,
                                configure=lambda *args:{'registered':True})
        with patch.object(scheduler,'run_action',side_effect=[{},None]), \
             patch.object(upd,'check_due',return_value='current') as check:
            scheduler.tick(self.home,self.root,clock=self.clock)
            check.assert_not_called()
            scheduler.tick(self.home,self.root,clock=self.clock+timedelta(minutes=15))
            check.assert_called_once()

    def test_network_errors_throttled_and_corrupt_status_safe(self):
        self.save(auto_update=True)
        atomic_json(self.state/upd.RESULT,{'status':'failed','checked_at':'garbage','tag':'private'})
        self.assertEqual(upd.summary(self.state),{})
        with patch.object(releases,'latest',side_effect=releases.ReleaseError('network')) as fetch:
            self.assertEqual(upd.check_due(self.home,self.root,self.clock),'network')
            self.assertIsNone(upd.check_due(self.home,self.root,self.clock+timedelta(minutes=15)))
            fetch.assert_called_once()

    def test_checkpoint_not_invalidated_when_toggling_version_update(self):
        settings = self.save()['settings']
        before = retry._fingerprint(self.state,settings)
        self.assertEqual(before,retry._fingerprint(self.state,self.save(auto_update=True)['settings']))

    def test_no_unmanaged_update(self):
        self.save(auto_update=True)
        with patch.object(releases,'latest',return_value=dict(version='20.0.0',digest='x')), \
             patch.object(upd,'_record',return_value=dict(version=upd.__version__,marketplaceSource={'sourceType':'git'})), \
             patch.object(releases,'download') as download:
            self.assertEqual(upd.check_due(self.home,self.root,self.clock),'manual')
            download.assert_not_called()

    def test_install_and_rollback(self):
        self.save(auto_update=True)
        source = self.home/'tool-radar-source'
        folder = source/'plugins'/releases.NAME
        folder.mkdir(parents=True)
        (source/'.managed-by-tool-radar').write_bytes(upd.MARKETS[0].encode())
        original = {k:b'initial' for k in upd.RUNTIME}
        original['.mcp.json'] = json.dumps({'mcpServers':{'tool-radar':{'command':'pinned'}}}).encode()
        for base in (self.root,folder):
            for name,data in original.items():
                (base/name).parent.mkdir(parents=True,exist_ok=True)
                (base/name).write_bytes(data)
        atomic_json(source/upd.RECEIPT,upd._fingerprints(original))
        rec = dict(version=upd.__version__,marketplaceSource={'sourceType':'local','source':str(source)},
                   source={'path':str(folder)})
        release = dict(version='20.0.0',digest='checksum')
        files = dict(original)
        files['radar/server.py']=b'new release'
        with patch.object(upd,'_record',return_value=rec),patch.object(upd,'_probe') as probe, \
             patch.object(releases,'download',side_effect=lambda r:dict(files)), \
             patch.object(upd,'_activate') as activate:
            (folder/'radar/server.py').write_bytes(b'user edit')
            self.assertEqual(upd._upgrade(self.home,self.root,release),'changed')
            activate.assert_not_called()
            self.assertEqual((folder/'radar/server.py').read_bytes(),b'user edit')
            (folder/'radar/server.py').write_bytes(b'initial')
            probe.side_effect=lambda *args:(folder/'radar/server.py').write_bytes(b'editing during update')
            self.assertEqual(upd._upgrade(self.home,self.root,release),'changed')
            activate.assert_not_called()
            self.assertEqual((folder/'radar/server.py').read_bytes(),b'editing during update')
            probe.side_effect=None
            (folder/'radar/server.py').write_bytes(b'initial')
            activate.side_effect=[IndexError('empty page'),None]
            self.assertEqual(upd._upgrade(self.home,self.root,release),'rollback')
            self.assertEqual((folder/'radar/server.py').read_bytes(),b'initial')
            rollback=json.loads((self.state/upd.LIVE).read_bytes())
            self.assertEqual(rollback['rollback_from'],release['version'])
            self.assertEqual(rollback['version'],upd.__version__)
            self.assertEqual(activate.call_args.args[-1],upd.__version__)
            with upd.ZipFile(self.state/'self-update-previous.zip') as backup:
                self.assertIsNone(backup.testzip())
                self.assertEqual(backup.read('plugins/codex-tool-radar/radar/server.py'),b'initial')
            activate.side_effect=None
            def fail_commit(path,value,**kwargs):
                if path.name == upd.LIVE and not value.get('rollback_from'):
                    raise OSError('handoff unavailable')
                return atomic_json(path,value,**kwargs)
            with patch.object(upd,'atomic_json',side_effect=fail_commit):
                self.assertEqual(upd._upgrade(self.home,self.root,release),'rollback')
                self.assertEqual(json.loads((source/upd.RECEIPT).read_bytes()),upd._fingerprints(original))
                self.assertEqual((folder/'radar/server.py').read_bytes(),b'initial')
                self.assertEqual(json.loads((self.state/upd.LIVE).read_bytes()),rollback)
            self.assertEqual(upd._upgrade(self.home,self.root,release),'installed')
            self.assertEqual((folder/'radar/server.py').read_bytes(),b'new release')
            live=json.loads((self.state/upd.LIVE).read_bytes())
            self.assertEqual(live['version'],release['version'])
            self.assertEqual(live['sha256'],upd._bundle_hash(upd._fingerprints(files)))
            self.assertEqual(json.loads((source/upd.RECEIPT).read_bytes()),upd._fingerprints(files))

    def test_history_global_sort_with_paging_filter_and_unknowns(self):
        entries={}
        for n in range(63):
            repo='owner/tool'+str(n)
            entries[repo]=dict(full_name=repo,times_recommended=63-n,stargazers_count=(n*17)%64,
                               feedback='rejected' if n%2 else 'shown',at=(self.clock+timedelta(days=n)).isoformat())
        entries['owner/not-known']={'feedback':'shown'}
        atomic_json(self.state/'recommendations.json',entries)
        for field,key in (('time','at'),('stars','stargazers_count'),('count','times_recommended')):
            for direction in ('asc','desc'):
                for view in ('all','dismissed'):
                    rows=[]
                    for pos in (0,30,60):
                        res=self.server.dispatch('tools/call',dict(name='radar_history',arguments=dict(
                            offset=pos,limit=30,sort=field,direction=direction,filter=view)))['structuredContent']
                        rows+=res['items']
                    self.assertEqual(len(rows),64 if view=='all' else 31)
                    known=[row[key] for row in rows if row[key] is not None]
                    self.assertEqual(known,sorted(known,reverse=direction=='desc'))
                    if view=='all':
                        self.assertIsNone(rows[-1][key])
        for arg in ({'sort':'private'},{'direction':'sideways'}):
            with self.assertRaises(ValueError):
                rec_history.page(self.state,**arg)

    def test_update_urls_are_filtered(self):
        good='https://github.com/demo/project'
        urls=[good,good+'?token=private','file:///tmp/secret','https://github.com/demo/..',
              'https://github.com/demo/ghp_test','https://github.com/demo/project/private']
        data=panel_report('updates',{'results':[dict(repository=url,path='sensitive') for url in urls]})
        self.assertEqual(data['results'],[{'repository':good}]+[{}]*5)
