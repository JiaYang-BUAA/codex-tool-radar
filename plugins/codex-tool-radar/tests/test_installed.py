"""Integration checks for live inventory, recommendation eligibility and update rotation."""
import contextlib
import io
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from radar.cli import main
from radar.identity import InstalledIndex
from radar.installed import current_updates, effective
from radar.model_recommend import _verify
from radar.projects import scan_projects
from radar.server import RadarServer
from radar.state import atomic_json


class InstalledTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.user = Path(tmp.name)
        self.home = self.user/'.codex'
        self.home.mkdir()
        self.state = self.home/'tool-radar'
        self.server = RadarServer(self.home)
        self.addCleanup(self.server.close)
        self.prefix = self.user/'AppData/Roaming/npm'

    def package(self):
        folder = self.prefix/'node_modules/@owner/chart'
        folder.mkdir(parents=True)
        atomic_json(folder/'package.json', {
            'name':'@owner/chart','version':'1.0.0','bin':{'chart':'chart.js'},
            'repository':{'url':'git+https://github.com/sample/chart.git'}})
        (folder/'chart.js').write_text('never run',encoding='utf-8')
        return folder

    def call(self, name, **args):
        result = self.server.handle(dict(jsonrpc='2.0',id=1,method='tools/call',
                                         params={'name':name,'arguments':args}))
        return result['result']['structuredContent']

    def settled(self):
        self.call('radar_installed',refresh=True)
        for _ in range(200):
            view = self.call('radar_installed',refresh=False)
            if not view['refreshing']:
                return view
            time.sleep(.01)
        self.fail('scan timeout')

    def test_installed_command_enters_update_rotation_and_disappears_on_removal(self):
        self.package()
        self.assertFalse(scan_projects(self.home))
        launcher = self.prefix/'chart.cmd'
        launcher.write_text('never run', encoding='utf-8')
        command, = scan_projects(self.home)
        self.assertEqual(command['source']['repo'],'sample/chart')
        self.assertTrue(InstalledIndex([command]).matches({'full_name':'Sample/Chart'}))
        report = self.state/'reports/updates.json'
        with patch('radar.cli.GitHub') as client, contextlib.redirect_stdout(io.StringIO()):
            client.return_value.get.return_value = {'tag_name':'v1.1.0'}
            args = ['--home',str(self.home),'--output',str(report),'updates']
            self.assertEqual(main(args),0)
            client.return_value.get.assert_called_once_with('/repos/sample/chart/releases/latest')
            self.assertEqual(json.loads(report.read_bytes())['results'][0]['status'], 'update_available')
            launcher.unlink()
            self.assertEqual(main(args),0)
            self.assertEqual(json.loads(report.read_bytes())['results'], [])
            self.assertEqual(client.return_value.get.call_count,1)

    def test_no_dependency_guessing_and_no_duplicate_root(self):
        folder = self.package()
        (self.prefix/'chart.cmd').touch()
        plugin = dict(name='plugin',kind='plugin',id='p',source=dict(repo='sample/chart',subpath=''))
        self.assertEqual(effective(self.home,[plugin]), [plugin])
        atomic_json(folder/'package.json', {'repository':{'url':'https://github.com/sample/collection',
                    'directory':'packages/chart'},'name':'@owner/chart','bin':'chart.js'})
        self.assertFalse(scan_projects(self.home))

    def test_snapshot_history_and_uninstall_without_mutating_reports(self):
        folder = self.home/'skills'/'chart'
        folder.mkdir(parents=True)
        (folder/'SKILL.md').write_text('local',encoding='utf-8')
        atomic_json(self.home/'skills-lock.json', {'skills':{'chart':{
            'source':'org/pack','skillPath':'skills/chart/SKILL.md'}}})
        (self.home/'config.toml').write_text('[mcp_servers.search]\nurl="https://secret.test/key"\n',encoding='utf-8')
        report = self.state/'reports/recommend.json'
        chart = dict(full_name='org/pack',skill_path='skills/chart/SKILL.md',skill_name='chart')
        atomic_json(report,dict(generated_at='2026-01-01T00:00:00Z',candidates=[chart]))
        original = report.read_bytes()
        view = self.settled()
        self.assertEqual({'mcp','skill'}, {row['kind'] for row in view['items']})
        self.assertNotIn('secret',str(view))
        self.assertNotIn(str(self.user),json.dumps(view))
        self.assertNotIn('path',str(view))
        self.assertTrue(self.call('radar_history')['items'][0]['installed'])
        visible = self.call('radar_snapshot')['reports']['recommend']
        self.assertFalse(visible['candidates'])
        self.assertTrue(visible['all_installed'])
        (folder/'SKILL.md').unlink()
        self.settled()
        self.assertFalse(self.call('radar_history')['items'][0]['installed'])
        self.assertEqual(self.call('radar_snapshot')['reports']['recommend']['candidates'][0]['skill_name'],'chart')
        self.assertEqual(report.read_bytes(),original)

    def test_partial_collection_ranks_only_a_verified_sibling(self):
        class GitHub:
            def get(self, path):
                return {'tree':[dict(type='blob',path=f'skills/{n}/SKILL.md') for n in ['a','b']]}
            def raw(self, name, ref, path):
                assert path == 'skills/b/SKILL.md'
                return b'---\nname: paper-helper\ndescription: research paper references\n---\nPRIVATE BODY'
        a,b = [dict(kind='skill',name=n,source=dict(repo='org/pack',subpath='skills/'+n)) for n in 'ab']
        def verify(installed):
            return _verify(GitHub(),dict(full_name='org/pack',default_branch='main'),
                           'research agent skills','papers',InstalledIndex(installed))
        row = verify([a])
        self.assertEqual(row['project_url'],'https://github.com/org/pack/blob/main/skills/b/SKILL.md')
        self.assertNotIn('PRIVATE BODY',str(row))
        self.assertIsNone(verify([a,b]))

    def test_concurrent_refresh_is_coalesced_and_failure_retains_view(self):
        started,release = threading.Event(),threading.Event()
        def scan(*args,**kwargs):
            started.set()
            release.wait(3)
            return dict(items=[dict(kind='mcp',name='server',id='s')])
        with patch('radar.installed.scan',side_effect=scan) as reader:
            try:
                self.assertTrue(self.server.snapshot()['installed']['refreshing'])
                self.assertTrue(started.wait(2))
                for _ in range(3):
                    self.assertTrue(self.call('radar_installed',refresh=True)['refreshing'])
                self.assertEqual(reader.call_count,1)
            finally:
                release.set()
            for _ in range(200):
                if not self.server.installed.read()[0]['refreshing']:
                    break
                time.sleep(.01)
        with patch('radar.installed.scan',side_effect=OSError('PRIVATE')):
            data = self.settled()
            self.assertTrue(data['error'])
            self.assertEqual(data['items'][0]['name'],'server')
            self.assertNotIn('PRIVATE',str(data))
        invalid = self.server.handle(dict(jsonrpc='2.0', id=2, method='tools/call',
            params={'name':'radar_installed','arguments':{'refresh':'true'}}))
        self.assertEqual(invalid['error']['code'], -32602)

    def test_stale_update_removed_if_identity_or_version_changes(self):
        rows = [dict(id='1', repository='https://github.com/org/old'),
                dict(id='2', installed_version='1.0.0'),dict(id='removed')]
        items = [dict(id='1', repository='https://github.com/org/new'),
                 dict(id='2', version='1.1.0')]
        report = dict(results=rows,deferred_ids=['1','removed'])
        current_updates(report,items)
        self.assertEqual(report,dict(results=[],deferred_ids=['1']))
