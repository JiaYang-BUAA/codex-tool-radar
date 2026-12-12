import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace
from radar.inventory import scan, _git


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
