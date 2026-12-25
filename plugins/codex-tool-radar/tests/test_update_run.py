"""Offline installation provenance and resumable update integration."""
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from radar.cli import main
from radar.gh_quota import GitHubError
from radar.installed import current_updates, _public, effective
from radar.inventory import scan
from radar.projects import _desktop, scan_projects
from radar.state import atomic_json
from radar.updates import installation_id, check_updates, _local_tree
from radar.update_run import full_check, pause_updates, update_progress


class Sources(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.user = Path(tmp.name)
        self.home = self.user/'.codex'
        self.home.mkdir()

    def python_tool(self, root, name, *, manager=True):
        info = root/('Lib/site-packages' if manager else 'site-packages')/(name+'-1.0.0.dist-info')
        info.mkdir(parents=True)
        (info/'METADATA').write_text(f'Name: {name}\nVersion: 1.0.0\nProject-URL: Source Code, https://github.com/demo/{name}\n')
        (info/'entry_points.txt').write_text(f'[console_scripts]\n{name} = package:main\n')
        launcher = root/'Scripts'/(name+'.exe')
        launcher.parent.mkdir(exist_ok=True)
        launcher.touch()
        return info,launcher

    def test_installed_python_entrypoints_only_not_dependencies(self):
        loc = self.user/'AppData/Roaming/Python/Python313'
        pkg,entry = self.python_tool(loc,'first',manager=False)
        self.python_tool(self.user/'.local/share/pipx/venvs/second','second')
        env = self.user/'AppData/Roaming/uv/tools/third'
        self.python_tool(env,'third')
        self.python_tool(env,'dependency')
        self.assertEqual({r['name'] for r in scan_projects(self.home)}, {'first','second','third'})
        entry.unlink()
        self.assertNotIn('first',[r['name'] for r in scan_projects(self.home)])
        entry.touch()
        atomic_json(pkg/'direct_url.json',{'url':'https://github.com/demo/first','subdirectory':'packages/one'})
        self.assertNotIn('first',[r['name'] for r in scan_projects(self.home)])
        (pkg/'direct_url.json').unlink()
        (pkg/'METADATA').write_text('Name: first\nVersion: 1.0.0\nProject-URL: Repository, https://github.com/other/pack\n')
        self.assertNotIn('first',[r['name'] for r in scan_projects(self.home)])

    def test_desktop_and_winget_require_executable_and_unambiguous_origin(self):
        folder = self.user/'App'
        folder.mkdir()
        entry = {'URLInfoAbout':'https://github.com/example/App/releases/latest',
                 'DisplayName':'Example App', 'DisplayVersion':'1.0.1',
                 'InstallLocation':str(folder),'WinGetPackageIdentifier':'Example.Run'}
        self.assertIsNone(_desktop(entry))
        (folder/'run.exe').touch()
        self.assertEqual(_desktop(entry)[-1]['repo'],'example/App')
        self.assertIsNone(_desktop(dict(entry,URLInfoAbout='https://github.com/example/App/tree/main/child')))
        self.assertIsNone(_desktop(dict(entry,URLInfoAbout='https://github.com/example/App?private=yes')))
        self.assertIsNone(_desktop(dict(entry,HelpLink='https://github.com/other/App')))
        (folder/'run.exe').unlink()
        icon=folder/'client.exe'
        icon.touch()
        self.assertEqual(_desktop(dict(entry,DisplayIcon=f'"{icon}",0'))[-1]['repo'],'example/App')
        self.assertIsNone(_desktop(dict(entry,DisplayIcon=f'"{icon}",0',InstallLocation=str(self.user/'Other'))))

    def test_parent_manages_bundled_skills_but_identity_remains_precise(self):
        parent=self.home/'plugins/cache/alpha/app/1.0'
        atomic_json(parent/'.codex-plugin/plugin.json',
                    {'name':'app','version':'1.0','repository':{'url':'https://github.com/demo/pack','directory':'plugins/app'}})
        skill=parent/'skills/child/SKILL.md'
        skill.parent.mkdir(parents=True)
        skill.touch()
        (self.home/'config.toml').write_text('[plugins."app@alpha"]\nenabled=true\n')
        items=effective(self.home,scan(self.home,identity_only=True)['items'])
        plugin, child=items
        self.assertEqual(child['source']['subpath'],'plugins/app/skills/child')
        self.assertEqual(child['managed_by'],plugin['id'])
        coverage=current_updates(None,[_public(x) for x in items])
        self.assertEqual(coverage,dict(total=1,recorded=0,remaining=1,managed=1))
        raw=scan(self.home,identity_only=True)['items']
        raw[1]['source']=dict(repo='other/project',subpath='sub')
        self.assertNotIn('managed_by',effective(self.home,raw)[1])

    def test_source_moves_version_loss_and_local_edits_clear_obsolete_prompt(self):
        folder=self.user/'test'
        folder.mkdir()
        path=folder/'SKILL.md'
        path.write_text('v1')
        initial=dict(id='a',kind='skill',name='test',path=str(folder),version='1.0',
                     source=dict(repo='demo/pack',subpath='A'))
        old=dict(id='a',repository='https://github.com/demo/pack',status='update_available',
                 installed_version='1.0',installation_id=installation_id(initial))
        def check(row,previous=old):
            report={'results':[previous]}
            result=current_updates(report,[_public(row)])
            self.assertEqual(len(report['results']),result['recorded'])
            self.assertEqual(result.get('stale_ids',[]),['a'] if result['remaining'] else [])
            return result['remaining']
        self.assertEqual(check(initial),0)
        self.assertEqual(check(dict(initial,version=None)),1)
        self.assertEqual(check(dict(initial,source=dict(repo='demo/pack',subpath='B'))),1)
        self.assertEqual(check(initial, dict(old,installation_id=None)),1)
        path.write_text('different data')
        self.assertEqual(check(initial),1)


class FullUpdates(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home=Path(temp.name)
        self.state=self.home/'state'
        self.state.mkdir()
        self.items=[]
        for n in range(5):
            path=self.home/f'skill{n}'
            path.mkdir()
            (path/'SKILL.md').write_text(str(n))
            self.items.append(dict(name=f'skill{n}',id=str(n),kind='skill',path=str(path),
                                   source=dict(repo='demo/repo',subpath=f'skills/{n}')))
        self.a='a'*32
        self.b='b'*32
        self.calls=[]

    def test_full_command_reuses_tree_across_batches_and_preserves_subtree_comparison(self):
        tree = [dict(type='blob',path=f'skills/{i}/SKILL.md',sha=_local_tree(Path(row['path']))['SKILL.md'])
                for i,row in enumerate(self.items)]
        tree[3]['sha']='changed'
        tree.append(dict(type='commit',path='other/link'))
        with patch('radar.cli.GitHub') as gh, patch('radar.cli.scan',return_value={'items':self.items}), contextlib.redirect_stdout(io.StringIO()):
            gh.return_value.get.return_value = dict(tree=tree)
            out=self.state/'report.json'
            self.assertEqual(main(['--home',str(self.home),'--state-dir',str(self.state),'--output',str(out),
                                   'updates','--full','--run-id',self.a,'--limit','2']),0)
            gh.return_value.get.assert_called_once_with('/repos/demo/repo/git/trees/HEAD?recursive=1')
            report=json.loads(out.read_bytes())
        self.assertEqual(report['deferred_ids'],[])
        self.assertEqual([r['status'] for r in report['results']],
                         ['up_to_date']*3+['different_unverified','up_to_date'])
        self.assertEqual(update_progress(self.state),dict(run_id=self.a,status='completed',done=5,total=5,remaining=0))

    def test_truncated_joint_tree_is_never_used_as_evidence(self):
        class GitHub:
            def get(self,path):
                return {'truncated':True,'tree':[]}
        report=check_updates(self.items,GitHub())
        self.assertEqual(report['baselines'],{})
        self.assertTrue(all(r['status']=='check_failed' for r in report['results']))

    def release_check(self, ident, stop=None, prior=None):
        for row in self.items:
            row['version']='1.0.0'
            row['source']=dict(repo='demo/tool'+row['id'],strategy='release',subpath='')
        class GitHub:
            def get(client,path):
                self.calls.append(path)
                if stop:
                    stop()
                return {'tag_name':'1.1.0'}
            def quota_status(client):
                return {'retry_at':2000000000}
        return full_check(self.state,self.items,GitHub(),{},{},prior or {},limit=2,run_id=ident)

    def test_pause_then_resume_and_recheck_only_reinstalled_tool(self):
        def stop():
            if len(self.calls)==2:
                self.assertFalse(pause_updates(self.state,self.b))
                self.assertTrue(pause_updates(self.state,self.a))
        partial=self.release_check(self.a,stop)
        self.assertEqual(update_progress(self.state)['done'],2)
        self.assertEqual(update_progress(self.state)['status'],'paused')
        self.assertFalse(pause_updates(self.state,self.a))
        self.assertEqual(partial['deferred_ids'],['2','3','4'])
        (Path(self.items[0]['path'])/'SKILL.md').write_text('new content')
        complete=self.release_check(self.b,prior=partial)
        self.assertEqual(len(self.calls),6)
        self.assertEqual(len(complete['results']),5)
        self.assertEqual(self.calls.count('/repos/demo/tool1/releases/latest'),1)
        self.assertEqual(update_progress(self.state)['status'],'completed')
        self.release_check('c'*32)
        self.assertEqual(len(self.calls),11)

    def test_limited_keeps_blocked_job_pending_and_resumes_across_job_id(self):
        def throttle():
            if len(self.calls)==3:
                raise GitHubError('secret','github_rate_limit')
        partial=self.release_check(self.a,throttle)
        self.assertEqual(update_progress(self.state),dict(run_id=self.a,status='limited',
                                                        done=2,total=5,remaining=3,retry_at=2000000000))
        self.assertNotIn('secret',json.dumps(partial))
        final=self.release_check(self.b)
        self.assertEqual(len(final['results']),5)
        self.assertEqual(len(self.calls),6)
        self.assertEqual(self.calls.count('/repos/demo/tool2/releases/latest'),2)
        self.assertEqual(self.calls.count('/repos/demo/tool1/releases/latest'),1)
        self.assertFalse(final['deferred_ids'])
