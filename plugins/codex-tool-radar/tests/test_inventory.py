import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace
from radar.inventory import scan, _git, filter_installed


class InventoryTests(unittest.TestCase):
    def test_cwd_is_not_source_and_pin_is_not_installed_version(self):
        with tempfile.TemporaryDirectory() as d:
            h = Path(d)
            (h / 'config.toml').write_text('[mcp_servers.local]\ncommand="npx"\nargs=["package@1.2.3"]\ncwd=' + json.dumps(str(h)))
            with patch('radar.inventory._git') as git:
                result = scan(h)['items'][0]
                git.assert_not_called()
            self.assertIsNone(result['source'])
            self.assertIsNone(result['version'])
            self.assertEqual(result['configured_version'], '1.2.3')

    def test_tracking_branch_not_installed_commit(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / '.git').mkdir()
            outputs = [d, 'https://github.com/example/project.git', 'abc123', 'origin/main', '']
            with patch('radar.inventory.subprocess.run', side_effect=[SimpleNamespace(returncode=0, stdout=s) for s in outputs]):
                result = _git(Path(d))
            self.assertEqual(result['ref'], 'main')
            self.assertEqual(result['installed_commit'], 'abc123')

    def test_mcp_script_source(self):
        with tempfile.TemporaryDirectory() as d:
            h = Path(d); script = h / 'server.py'; script.write_text('pass')
            (h / 'config.toml').write_text('[mcp_servers.local]\ncommand="python"\nargs=[' + json.dumps(str(script)) + ']')
            with patch('radar.inventory._git', return_value={'repo': 'example/server', 'ref': 'main', 'subpath': ''}):
                result = scan(h)['items'][0]
            self.assertEqual(result['source']['repo'], 'example/server')
            self.assertEqual(result['path'], str(h.resolve()))

    def test_secrets_and_instances(self):
        with tempfile.TemporaryDirectory() as d:
            h = Path(d) / '.codex'; h.mkdir()
            (h / 'config.toml').write_text('[mcp_servers.remote]\nurl="https://secret.example/token"\n[mcp_servers.local]\ncommand="npx"\nargs=["SECRET"]\n[mcp_servers.local.env]\nTOKEN="SECRET"\n')
            output = scan(h)
            self.assertEqual(len(output['items']), 2)
            self.assertNotIn('SECRET', json.dumps(output))
            self.assertNotIn('secret.example', json.dumps(output))
            self.assertEqual(output['items'][0]['status'], 'managed_remote')

    def test_duplicate_unknown(self):
        with tempfile.TemporaryDirectory() as d:
            h = Path(d) / '.codex'; s = h / 'skills' / 'sample'; s.mkdir(parents=True)
            (s / 'SKILL.md').write_text('https://github.com/fake/source')
            result = scan(h, [h / 'skills'])
            self.assertEqual(len(result['items']), 1)
            self.assertIsNone(result['items'][0]['source'])

    def test_scan_shares_only_root_facts_and_respects_nested_worktrees(self):
        with tempfile.TemporaryDirectory() as d:
            h = Path(d).resolve()/'.codex'
            root = h/'skills'
            (root/'.git').mkdir(parents=True)
            for name in ('one','two','nested'):
                (root/name).mkdir()
                (root/name/'SKILL.md').write_text('skill')
            (root/'nested'/'.git').write_text('gitdir: worktree')
            calls = []
            def git(args, **kw):
                path, command = Path(args[2]), tuple(args[3:])
                nested = path.name == 'nested'
                calls.append(command[0])
                values = {
                    ('rev-parse','--show-toplevel'):str(path if nested else root),
                    ('remote','get-url','origin'):'https://github.com/org/'+('inner' if nested else 'outer'),
                    ('rev-parse','HEAD'):'aff123',
                    ('rev-parse','--abbrev-ref','--symbolic-full-name','@{upstream}'):'origin/dev',
                    ('status','--porcelain','--',str(path)):'M SKILL.md' if path.name=='two' else ''}
                return SimpleNamespace(returncode=0,stdout=values[command])
            with patch('radar.inventory.subprocess.run',side_effect=git):
                for count in (1,2):
                    found={i['name']:i['source'] for i in scan(h)['items'] if i['name'] in ('one','two','nested')}
                    self.assertEqual(calls.count('remote'),count*2)
                    self.assertEqual(calls.count('status'),count*3)
                    self.assertEqual(found['one']['subpath'],'one')
                    self.assertFalse(found['one']['local_dirty'])
                    self.assertTrue(found['two']['local_dirty'])
                    self.assertEqual(found['nested']['repo'],'org/inner')
                    self.assertEqual(found['nested']['subpath'],'')

                minimal = scan(h, identity_only=True)['items']
                self.assertEqual(calls.count('remote'),6)
                self.assertEqual(calls.count('status'),6)
                for row in minimal:
                    src = found[row['name']]
                    self.assertEqual(row['source'], {k:src[k] for k in ('repo','subpath')})

    def test_bad_config(self):
        with tempfile.TemporaryDirectory() as d:
            h = Path(d); (h / 'config.toml').write_text('broken [')
            self.assertTrue(scan(h)['warnings'])

    def test_plugin_ownership(self):
        with tempfile.TemporaryDirectory() as d:
            h = Path(d); p = h / 'plugins/cache/market/plugin/1'
            (p / '.codex-plugin').mkdir(parents=True)
            (p / '.codex-plugin/plugin.json').write_text('{"name":"demo","version":"1"}')
            (p / 'skills/sample').mkdir(parents=True)
            (p / 'skills/sample/SKILL.md').write_text('---')
            result = scan(h)
            self.assertEqual(len(result['items']), 2)
            self.assertEqual(result['items'][1]['owner'], 'demo')


class InstalledTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()/'.codex'
        self.home.mkdir()
        self.config = self.home/'config.toml'

    def plugin(self, market, version, skill, *, hosted=False):
        base = self.home/'plugins/cache'/market/'demo'/version
        manifest = base/'plugin.json' if hosted else base/'.codex-plugin/plugin.json'
        manifest.parent.mkdir(parents=True)
        manifest.write_text(json.dumps({'name':'demo', 'version':version, 'repository':'https://github.com/example/tools'}))
        target = base/'skills'/skill/'SKILL.md'
        target.parent.mkdir(parents=True)
        target.write_text('---')
        return base

    def installed(self):
        rows = scan(self.home, identity_only=True)['items']
        return filter_installed(self.home, rows)

    def test_only_enabled_version_and_its_skills_are_installed(self):
        self.plugin('market', '1.9.0', 'old')
        self.plugin('market', '1.10.0', 'current')
        raw = scan(self.home, identity_only=True)['items']
        self.assertEqual(len(raw), 4)
        for config, expected in (('', []), ('enabled=false', []), ('enabled=true', ['demo','current']),
                                 ('enabled=true\nversion="1.9.0"', ['demo','old'])):
            self.config.write_text('[plugins."demo@market"]\n'+config)
            self.assertEqual([r['name'] for r in filter_installed(self.home, raw)], expected)
        self.assertEqual(raw[0]['installation_status'], 'cached_not_confirmed_active')
        self.config.write_text('')
        self.assertEqual(self.installed(), [])

    def test_hosted_install_supersedes_old_market_copy(self):
        self.plugin('openai-curated','1.0.0','old')
        base = self.plugin('openai-curated-remote','2.0.0','active',hosted=True)
        self.config.write_text('[plugins."demo@openai-curated"]\nenabled=true')
        self.assertEqual([r['name'] for r in self.installed()], ['demo','old'])
        marker = base.parent/'.codex-remote-plugin-install.json'
        marker.write_text('{"schema_version":1,"remote_plugin_id":"abc"}')
        self.assertEqual([r['name'] for r in self.installed()], ['demo','active'])
        self.config.write_text('[plugins."demo@openai-curated"]\nenabled=false')
        self.assertEqual(self.installed(), [])

    def test_marketplace_source_is_scoped_to_plugin_and_child(self):
        self.plugin('market','1.0.0','tool')
        self.config.write_text('[plugins."demo@market"]\nenabled=true\n[marketplaces.market]\n'
                               'source_type="git"\nsource="https://github.com/example/tools.git"')
        manifest = self.home/'.tmp/marketplaces/market/.agents/plugins/marketplace.json'
        manifest.parent.mkdir(parents=True)
        for path in ('../unrelated', './plugins/demo'):
            manifest.write_text(json.dumps({'name':'market','plugins':[
                {'name':'demo','source':{'source':'local','path':path}}]}))
            plugin, child = self.installed()
            if '..' in path:
                self.assertIsNone(plugin['source'])
                self.assertIsNone(child['source'])
            else:
                self.assertEqual(plugin['source']['repo'], 'example/tools')
                self.assertEqual(plugin['source']['subpath'], 'plugins/demo')
                self.assertEqual(child['owner'], 'demo')
                self.assertEqual(child['source']['subpath'], 'plugins/demo/skills/tool')

    def test_skill_lock_preserves_siblings_and_deduplicates_alias(self):
        records = {}
        for name, sub in [('a','tools/a'), ('b','tools/b'), ('copy','tools/a')]:
            folder = self.home/'skills'/name
            folder.mkdir(parents=True)
            (folder/'SKILL.md').write_text('skill')
            records[name] = {'source':'example/tools','skillPath':sub+'/SKILL.md'}
        (self.home/'skills-lock.json').write_text(json.dumps({'skills':records}))
        self.assertEqual([r['source']['subpath'] for r in self.installed()], ['tools/a','tools/b'])
        self.config.write_text('[[skills.config]]\nenabled=false\npath='+json.dumps(str(self.home/'skills/b/SKILL.md')))
        self.assertEqual([r['name'] for r in self.installed()], ['a'])

    def test_disabled_mcp_is_omitted_and_raw_arguments_are_private(self):
        self.config.write_text('[mcp_servers.off]\nenabled=false\ncommand="npx"\n'
                               '[mcp_servers.active]\nurl="https://example.org/SECRET"')
        rows = self.installed()
        self.assertEqual([r['name'] for r in rows], ['active'])
        self.assertNotIn('SECRET', json.dumps(rows))

    def test_simplified_rows_without_path_are_kept(self):
        rows = [{'kind':'skill','name':'a'},{'kind':'plugin','name':'b'},{'kind':'mcp','name':'c'}]
        self.assertEqual(filter_installed(self.home, rows), rows)

    def test_node_package_needs_a_real_entry_point_and_preserves_monorepo_scope(self):
        script = self.home/'tools/server/dist/index.js'
        script.parent.mkdir(parents=True)
        script.write_text('// tool')
        (script.parent.parent/'package.json').write_text(json.dumps({
            'name':'@org/server', 'version':'1.2.3',
            'repository':{'url':'git+https://github.com/example/tools.git', 'directory':'packages/server'}
        }))
        self.config.write_text('[mcp_servers.local]\ncommand="node"\nargs=['+json.dumps(str(script))+']')
        raw = scan(self.home, identity_only=True)['items']
        server, = filter_installed(self.home, raw)
        self.assertEqual(server['source'], {'repo':'example/tools','subpath':'packages/server'})
        self.assertEqual(server['version'], '1.2.3')
        script.unlink()
        self.assertEqual(filter_installed(self.home, raw), [])
        self.assertEqual(self.installed(), [])

    def test_remote_id_alone_without_plugin_metadata_does_not_count(self):
        folder = self.home/'plugins/cache/openai-curated-remote/demo'
        folder.mkdir(parents=True)
        (folder/'.codex-remote-plugin-install.json').write_text('{"schema_version":1,"remote_plugin_id":"abc"}')
        self.assertEqual(self.installed(), [])

    def test_plugin_with_declared_directory_uses_only_that_folder(self):
        base = self.plugin('market','1.0.0','blue')
        self.config.write_text('[plugins."demo@market"]\nenabled=true')
        manifest = base/'.codex-plugin/plugin.json'
        contents = json.loads(manifest.read_bytes())
        contents['repository'] = {'url':'https://github.com/example/tools','directory':'apps/demo'}
        manifest.write_text(json.dumps(contents))
        plugin, skill = self.installed()
        self.assertEqual(plugin['source'], {'repo':'example/tools','subpath':'apps/demo'})
        self.assertEqual(skill['source']['subpath'], 'apps/demo/skills/blue')

    def test_market_alias_does_not_keep_skills_from_superseded_version(self):
        for market, version, skill in [('alpha','1.0.0','old'), ('beta','2.0.0','new')]:
            base = self.plugin(market, version, skill)
            manifest = base/'.codex-plugin/plugin.json'
            data = json.loads(manifest.read_bytes())
            data['repository'] = {'url':'https://github.com/example/tools','directory':'apps/demo'}
            manifest.write_text(json.dumps(data))
        self.config.write_text('[plugins."demo@alpha"]\nenabled=true\n[plugins."demo@beta"]\nenabled=true')
        raw = scan(self.home, identity_only=True)['items']
        self.assertEqual([r['name'] for r in filter_installed(self.home, raw)], ['demo','new'])
        manifest.unlink()
        self.assertEqual([r['name'] for r in filter_installed(self.home, raw)], ['demo','old'])
