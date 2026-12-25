"""Exercise the real stdio launcher across cache replacements in one isolated session."""
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from threading import Timer
import unittest

from radar import __version__, self_update
from radar.state import atomic_json


SOURCE = Path(__file__).resolve().parents[1]
URI = 'ui://tool-radar/app.html'


class LiveRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.state = self.home/'tool-radar'
        self.state.mkdir()
        self.market = self_update.MARKETS[0]
        self.cache = self.home/'plugins/cache'/self.market/'codex-tool-radar'
        self.marker = self.state/self_update.LIVE
        self.schedule = self.state/'schedule-info.json'
        major, minor, patch = map(int, __version__.split('.'))
        self.next, self.last = [f'{major}.{minor}.{patch+i}' for i in (1, 2)]
        self.stage(__version__)
        env = {k:v for k,v in os.environ.items() if k.upper() in
               ('SYSTEMROOT', 'WINDIR', 'TEMP', 'TMP', 'COMSPEC', 'PATHEXT')}
        env.update(CODEX_HOME=str(self.home), HOME=str(self.home), USERPROFILE=str(self.home))
        process = subprocess.Popen(
            [sys.executable, '-I', '-S', '-B', '-X', 'utf8', './scripts/server.py'],
            cwd=self.cache/__version__, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            text=True, encoding='utf-8', creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        # Bound a failed handshake or stuck read even on Windows anonymous pipes.
        deadline = Timer(30, process.kill)
        self.addCleanup(deadline.cancel)
        self.process = self.enterContext(process)
        deadline.start()
        self.seq = 0
        info = self.rpc('initialize', protocolVersion='2025-06-18',
                        clientInfo={'name':'live-test', 'version':'1'}, capabilities={})
        self.assertEqual(info['serverInfo']['version'], __version__)

    def stage(self, version):
        """Change only the metadata and displayed version of this fixture copy."""
        hashes = {}
        for name in self_update.RUNTIME:
            data = (SOURCE/name).read_bytes()
            if name in ('radar/__init__.py', '.codex-plugin/plugin.json'):
                data = data.replace(f'"{__version__}"'.encode(), f'"{version}"'.encode())
            elif name == 'ui/app.html':
                data = data.replace(f'工具雷达 {__version__}</span>'.encode(),
                                    f'工具雷达 {version}</span>'.encode())
            path = self.cache/version/name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            hashes[name] = sha256(data).hexdigest()
        return dict(market=self.market, version=version, sha256=self_update._bundle_hash(hashes))

    def retire(self, version):
        # Windows keeps the old process's working directory but removes its files.
        for name in self_update.RUNTIME:
            (self.cache/version/name).unlink()

    def publish(self, record):
        atomic_json(self.schedule, dict(market=self.market, active_version=record['version']), backup=False)
        atomic_json(self.marker, record, backup=False)

    def rpc(self, method, *, error=None, **params):
        self.seq += 1
        request = dict(jsonrpc='2.0', id=self.seq, method=method, params=params)
        self.process.stdin.write(json.dumps(request)+'\n')
        self.process.stdin.flush()
        line = self.process.stdout.readline()
        self.assertTrue(line, f'Launcher closed on {method}')
        reply = json.loads(line)
        self.assertEqual(reply['id'], self.seq)
        if error is not None:
            self.assertEqual(reply['error']['code'], error)
            return
        self.assertNotIn('error', reply)
        return reply['result']

    def assert_version(self, version):
        opened = self.rpc('tools/call', name='radar_open', arguments={})
        self.assertEqual(opened['structuredContent']['version'], version)

    def assert_panel(self, version):
        page = self.rpc('resources/read', uri=URI)['contents'][0]
        self.assertIn(f'<span id="version">工具雷达 {version}</span>', page['text'])
        for alias in ('0.1.99', __version__, version):
            uri = f'ui://tool-radar/{alias}/app.html'
            result = self.rpc('resources/read', uri=uri)['contents'][0]
            self.assertEqual(result['uri'], uri)
            self.assertTrue(result['text'] == page['text'], f'Stale page via {uri}')
        self.assert_version(version)
        snapshot = self.rpc('tools/call', name='radar_snapshot', arguments={})['structuredContent']
        self.assertEqual(snapshot['version'], version)
        self.assertIsInstance(snapshot['settings'], dict)

    def test_retired_before_first_read_then_two_live_upgrades(self):
        self.retire(__version__)
        self.assert_panel(__version__)
        self.publish(self.stage(self.next))
        self.assert_panel(self.next)
        self.retire(self.next)
        self.assert_panel(self.next)
        self.publish(self.stage(self.last))
        self.assert_panel(self.last)
        for uri in ('ui://tool-radar/1.2.3/other.html', 'ui://tool-radar/../app.html',
                    'ui://other/app.html', URI+'?version=1', None):
            self.rpc('resources/read', uri=uri, error=-32602)
        self.assert_version(self.last)

    def test_invalid_handoff_keeps_last_good_runtime_and_retries(self):
        target = self.stage(self.last)
        self.marker.write_bytes(b'{"partial"')
        self.assert_version(__version__)
        for invalid in ({'market':'other'}, {'sha256':'0'*64}, {'version':'../other'}):
            self.publish(target | invalid)
            self.assert_version(__version__)
        self.publish(target)
        atomic_json(self.schedule, dict(market=self.market, active_version=self.next), backup=False)
        self.assert_version(__version__)
        asset = self.cache/self.last/'assets/radar.svg'
        original = asset.read_bytes()
        asset.write_bytes(original + b'changed')
        self.publish(target)
        self.assert_panel(__version__)
        snap = self.rpc('tools/call', name='radar_snapshot', arguments={})['structuredContent']
        self.assertTrue(any('新版服务暂未就绪' in w for w in snap['warnings']))
        # The same committed marker must work once the matching cache is complete.
        asset.write_bytes(original)
        unexpected = self.cache/self.last/'radar'/'server'
        unexpected.mkdir()
        self.assert_panel(__version__)
        unexpected.rmdir()
        self.assert_panel(self.last)

    def test_downgrade_requires_explicit_rollback_of_retired_build(self):
        self.publish(self.stage(self.next))
        self.assert_version(self.next)
        previous = self.stage(__version__)
        self.publish(previous | dict(rollback_from=self.next))
        self.assert_version(self.next)
        self.retire(self.next)
        self.publish(previous)
        self.assert_version(self.next)
        self.publish(previous | dict(rollback_from=self.last))
        self.assert_version(self.next)
        self.publish(previous | dict(rollback_from=self.next))
        self.assert_panel(__version__)
