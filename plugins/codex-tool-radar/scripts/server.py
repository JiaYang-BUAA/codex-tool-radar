"""Keep one MCP transport alive while validated Tool Radar builds rotate."""
import importlib
import importlib.util
import json
import os
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
# The launcher runs with -B. Do not read bytecode left by scheduled CLI runs
# when importing the verified source of a different release.
if __name__ == '__main__':
    sys.dont_write_bytecode = True
    sys.pycache_prefix = str(ROOT / ('.unused-' + os.urandom(12).hex()))

from radar import releases, self_update
from radar.server import URI, VERSION, RadarServer, main


def _prepare(package, server):
    """Codex may retire the old cache before the first sidebar request."""
    for filename in sorted(self_update.RUNTIME):
        if filename.startswith('radar/') and filename != 'radar/__init__.py':
            importlib.import_module(package + '.' + Path(filename).stem)
    server.dispatch('resources/read', {'uri': URI})
    return server


def _forget(package):
    if package != 'radar':
        for name in tuple(sys.modules):
            if name == package or name.startswith(package + '.'):
                sys.modules.pop(name, None)


def _candidate(root, home, version, digest):
    self_update.verify_cache(root, digest)
    package = '_tool_radar_' + version.replace('.', '_')
    spec = importlib.util.spec_from_file_location(package, root/'radar'/'__init__.py')
    module = importlib.util.module_from_spec(spec)
    sys.modules[package] = module
    try:
        spec.loader.exec_module(module)
        backend = importlib.import_module(package + '.server')
        if backend.VERSION != version or backend.URI != URI:
            raise ValueError('Incompatible sidebar runtime')
        candidate = _prepare(package, backend.RadarServer(home=home, root=root))
        if f'<span id="version">工具雷达 {version}</span>' not in candidate._dashboard:
            raise ValueError('Unexpected sidebar version')
        return package, candidate
    except Exception:
        _forget(package)
        raise


class LiveRuntime:
    """Install a replacement only between RPCs, never while a job is in flight."""
    def __init__(self):
        self.current = _prepare('radar', RadarServer())
        self.package, self.version = 'radar', VERSION
        self.home = self.current.home.resolve()
        self.market = ROOT.parent.parent.name
        self.enabled = (self.market in self_update.MARKETS and
                        ROOT == self.home/'plugins/cache'/self.market/releases.NAME/VERSION)
        self.marker = self.home/'tool-radar'/self_update.LIVE
        self.seen = None

    def _refresh(self):
        if not self.enabled:
            return
        try:
            stat = self.marker.stat()
        except FileNotFoundError:
            return
        stamp = (stat.st_mtime_ns, stat.st_ino, stat.st_size)
        if stamp == self.seen or stat.st_size > 1024:
            return
        record = json.loads(self.marker.read_bytes())
        version = record.get('version')
        if (record.get('market') != self.market or not isinstance(version, str)
                or not re.fullmatch(releases.VERSION, version) or version == self.version):
            self.seen = stamp
            return
        old = self.current
        if tuple(map(int, version.split('.'))) < tuple(map(int, self.version.split('.'))):
            if record.get('rollback_from') != self.version or (old.root/'scripts/server.py').exists():
                return
        info = json.loads(self.marker.with_name('schedule-info.json').read_bytes())
        if info.get('market') != self.market or info.get('active_version') != version:
            return
        with old.lock:
            if any(j['status'] in ('queued','running') for j in old.jobs.values()):
                return
        # No path or command comes from the handoff record. Only load a sibling
        # installed version committed by the updater, even after skipped versions.
        root = ROOT.with_name(version)
        package, candidate = _candidate(root, self.home, version, record['sha256'])
        candidate.jobs = old.jobs
        candidate._exchanges, old._exchanges = old._exchanges, {}
        previous = self.package
        self.current, self.package, self.version, self.seen = candidate, package, version, stamp
        old.close()
        _forget(previous)

    def handle(self, request):
        failed = False
        try:
            self._refresh()
        except Exception:
            # Keep the previous runtime and retry on the next call. Never replay
            # an RPC with side effects or send local exceptions to the frontend.
            failed = True
        reply = self.current.handle(request)
        if (failed and reply and request.get('method') == 'tools/call'
                and isinstance(request.get('params'), dict)
                and request['params'].get('name') == 'radar_snapshot'):
            data = reply.get('result', {}).get('structuredContent')
            if isinstance(data, dict):
                data.setdefault('warnings', []).append('新版服务暂未就绪，仍显示原有数据。下次刷新会重试。')
        return reply

    def close(self):
        self.current.close()
        _forget(self.package)


if __name__ == '__main__':
    main(LiveRuntime)
