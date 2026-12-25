"""Optional daily updates of the installed Tool Radar runtime, never of other tools."""
from datetime import datetime
from hashlib import sha256
from io import BytesIO
from zipfile import ZipFile, ZIP_DEFLATED
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from . import __version__, releases
from .model_config import without_api_credentials
from .state import _replace, atomic_json, read_json

MARKETS = ('jiayang-tool-radar', 'jiayang-local')
RECEIPT = '.codex-tool-radar-files.json'
RESULT = 'self-update.json'
LIVE = 'hot-runtime.json'
# A fixed inventory also keeps imports confined to the same installed package.
# Adding or removing runtime files requires a full installer, as before.
RUNTIME = releases.REQUIRED | {'radar/'+name+'.py' for name in (
    'ai_diagnosis batches efficiency identity installed projects releases self_update '
    'update_run workflow_evidence').split()}
STATES = {'checking','current','ahead','installed','manual','busy','changed','integrity',
          'network','failed','unavailable','rollback','repair'}


def summary(state):
    try:
        info = read_json(state/RESULT, {}, max_bytes=4096)
        if not info or info.get('status') not in STATES:
            return {}
        date = datetime.fromisoformat(info['checked_at'])
        if date.tzinfo is None:
            return {}
        out = dict(status=info['status'], checked_at=date.isoformat())
        if re.fullmatch(releases.VERSION, str(info.get('version', ''))):
            out['version'] = str(info['version'])
        return out
    except (OSError, TypeError, KeyError, ValueError):
        return {}


def _command(argv, home, **kwargs):
    env = {k:v for k,v in without_api_credentials().items()
           if k.upper() not in ('GH_TOKEN','GITHUB_TOKEN','GH_ENTERPRISE_TOKEN','GITHUB_ENTERPRISE_TOKEN')}
    env['CODEX_HOME'] = str(home)
    result = subprocess.run(argv, capture_output=True, env=env, text=True, encoding='utf-8',
                            timeout=90, creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0), **kwargs)
    if result.returncode:
        raise RuntimeError('Local verification failed')
    return result.stdout


def _cli(home, *args):
    from .model_recommend import _codex_cli
    cli = _codex_cli()
    if not cli:
        raise RuntimeError('CLI not found')
    return json.loads(_command([cli,'plugin',*args,'--json'], home).lstrip('\ufeff'))


def _record(home, market):
    data = _cli(home, 'list', '--marketplace', market)
    return next((row for row in data['installed'] if row['name']==releases.NAME
                 and row['marketplaceName']==market and row.get('enabled') is True), {})


def _source(home, root, market):
    record = _record(home,market)
    if record.get('version') != __version__:
        return None
    info = record['marketplaceSource']
    if info['sourceType'] != 'local':
        return None
    base = Path(info['source'].removeprefix('\\\\?\\')).resolve()
    if market == MARKETS[0] and (base != home.resolve()/'tool-radar-source' or
            (base/'.managed-by-tool-radar').read_bytes() != market.encode()):
        return None
    folder = base/'plugins'/releases.NAME
    if (folder.resolve() != folder or folder != Path(record['source']['path'].removeprefix('\\\\?\\')).resolve()
            or (base/'.git').exists() or (folder/'.git').exists()):
        return None
    # Local development trees have no receipt. Only explicitly managed copies qualify.
    receipt = base/RECEIPT
    if not receipt.is_file() or receipt.resolve()!=receipt:
        return None
    return folder


def _probe(folder, version):
    # Validate the staged MCP endpoint with a disposable profile and fixed interpreter.
    cli = Path(sys.executable).with_name('python.exe') if os.name=='nt' else Path(sys.executable)
    requests = [('initialize',{'protocolVersion':'2025-06-18','clientInfo':{'name':'check','version':'1'},'capabilities':{}}),
                ('tools/list',{}), ('resources/list',{}),
                ('resources/read',{'uri':'ui://tool-radar/app.html'}),
                ('resources/read',{'uri':f'ui://tool-radar/{version}/app.html'}),
                ('tools/call',{'name':'radar_snapshot','arguments':{}})]
    payload = ''.join(json.dumps(dict(jsonrpc='2.0',id=i,method=m,params=a))+'\n'
                      for i,(m,a) in enumerate(requests))
    with tempfile.TemporaryDirectory() as profile:
        lines = _command([str(cli),'-I','-S','-B','-X','utf8','./scripts/server.py'], profile,
                         cwd=folder, input=payload).splitlines()
    responses = [json.loads(line)['result'] for line in lines]
    if len(responses) != 6:
        raise RuntimeError('Incomplete MCP validation')
    a,tools,resources,b,alias,c = responses
    stable = 'ui://tool-radar/app.html'
    if (not any(t['name']=='radar_open' and t['_meta']['ui']['resourceUri']==stable for t in tools['tools'])
            or not any(r['uri']==stable for r in resources['resources'])
            or not b.get('contents') or a['serverInfo']['version']!=version or 'data-tab="workspace"' not in b['contents'][0]['text']
            or b['contents'][0]['uri'] != stable
            or alias['contents'][0]['uri'] != requests[4][1]['uri']
            or alias['contents'][0]['text'] != b['contents'][0]['text']
            or f'<span id="version">工具雷达 {version}</span>' not in b['contents'][0]['text']
            or c['structuredContent']['version']!=version):
        raise RuntimeError('MCP validation failed')


def _fingerprints(files):
    return {k:sha256(v).hexdigest() for k,v in files.items()}


def _bundle_hash(hashes):
    return sha256(json.dumps(hashes, sort_keys=True).encode('ascii')).hexdigest()


def verify_cache(root, digest):
    """Check the complete committed cache before importing from a newer version."""
    if root.resolve() != root:
        raise ValueError('Unexpected cache path')
    hashes = {}
    # A package directory, .pyd or unlisted module could take precedence over
    # a checked .py file. __pycache__ is ignored by the isolated launcher.
    modules = root/'radar'
    if modules.resolve()!=modules or any(
            path.name != '__pycache__' and ('radar/'+path.name not in RUNTIME or not path.is_file())
            for path in modules.iterdir()):
        raise ValueError('Unexpected module in plugin cache')
    for name in RUNTIME:
        path = root/name
        if path.resolve() != path or not path.is_file() or path.stat().st_size > 8_000_000:
            raise ValueError('Unexpected runtime file')
        hashes[name] = sha256(path.read_bytes()).hexdigest()
    if _bundle_hash(hashes) != digest:
        raise ValueError('Runtime changed')


def _activate(home, root, market, version, *, digest):
    from .scheduler import configure_windows_task, _task_target
    _cli(home, 'add', releases.NAME+'@'+market)
    if _record(home, market).get('version') != version:
        raise RuntimeError('Version mismatch')
    new_root = root.with_name(version)
    verify_cache(new_root, digest)
    _probe(new_root, version)
    info = configure_windows_task(home, new_root, True)
    atomic_json(home/'tool-radar'/'schedule-info.json', {**info,'target':_task_target(home,new_root),
                                                    'active_version':version, 'market':market})


def _upgrade(home, root, release):
    market = root.parent.parent.name
    if (market not in MARKETS or root != home.resolve()/'plugins/cache'/market/releases.NAME/__version__
            or root.resolve()!=root or not release.get('digest')):
        return 'manual'
    folder = _source(home,root,market)
    if folder is None:
        return 'manual'
    receipt = folder.parent.parent/RECEIPT
    trusted = read_json(receipt, {}, max_bytes=256_000)
    incoming = releases.download(release)
    if set(incoming)!=set(trusted) or set(incoming)!=RUNTIME:
        return 'manual'  # New launcher / changed runtime layout needs full installation.
    original = {}
    for name in incoming:
        for base in (folder, root):
            f = base/name
            if f.resolve()!=f or not f.is_file() or sha256(f.read_bytes()).hexdigest()!=trusted[name]:
                return 'changed'
        original[name]=(folder/name).read_bytes()
    # A release may change the portable command, but never silently replace local launch policy.
    old = json.loads(original['.mcp.json'])
    new = json.loads(incoming['.mcp.json'])
    new['mcpServers']['tool-radar']['command']=old['mcpServers']['tool-radar']['command']
    if new != old:
        return 'manual'
    incoming['.mcp.json']=original['.mcp.json']
    version = release['version']
    with tempfile.TemporaryDirectory(dir=home) as tmp:
        for name,data in incoming.items():
            f = Path(tmp)/name
            f.parent.mkdir(parents=True,exist_ok=True)
            f.write_bytes(data)
        _probe(Path(tmp),version)
    # Persist one known-good runtime before the first replace, even if Windows exits mid-upgrade.
    backup = BytesIO()
    with ZipFile(backup,'w',compression=ZIP_DEFLATED) as archive:
        for name, raw in original.items():
            archive.writestr('plugins/'+releases.NAME+'/'+name,raw)
        archive.writestr(RECEIPT,receipt.read_bytes())
    _replace(home/'tool-radar'/'self-update-previous.zip',backup.getvalue())
    changed = []
    activation_started = False
    receipt_written = False
    fingerprints = _fingerprints(incoming)
    digest = _bundle_hash(fingerprints)
    try:
        for name,data in incoming.items():
            if data != original[name]:
                f = folder/name
                if f.resolve()!=f or f.read_bytes()!=original[name]:
                    raise RuntimeError('Source changed')
                _replace(f,data)
                changed.append(name)
        # Re-check also the files not replaced before asking the host to reload.
        if any((folder/n).resolve()!=folder/n or (folder/n).read_bytes()!=b for n,b in incoming.items()):
            raise RuntimeError('Source changed')
        activation_started = True
        _activate(home,root,market,version,digest=digest)
        atomic_json(receipt,fingerprints,backup=False)
        receipt_written = True
        # Publish only after CLI activation, cache verification, task and receipt.
        # Old connections serve their in-memory copy until this atomic commit.
        atomic_json(home/'tool-radar'/LIVE, dict(market=market,version=version,sha256=digest),backup=False)
        return 'installed'
    except (OSError, ValueError, RuntimeError, KeyError, TypeError, IndexError, AttributeError, subprocess.SubprocessError):
        try:
            for name in reversed(changed):
                f = folder/name
                if f.resolve()!=f or f.read_bytes()!=incoming[name]:
                    return 'repair'
                _replace(f,original[name])
            if not activation_started:
                return 'changed'
            if any((folder/n).resolve()!=folder/n or (folder/n).read_bytes()!=b for n,b in original.items()):
                return 'repair'
            if receipt_written:
                atomic_json(receipt,trusted,backup=False)
            _activate(home,root,market,__version__,digest=_bundle_hash(trusted))
            # A connection may have been opened briefly on the rejected build.
            atomic_json(home/'tool-radar'/LIVE, dict(market=market,version=__version__,
                        sha256=_bundle_hash(trusted),rollback_from=version),backup=False)
            return 'rollback'
        except (OSError, ValueError, RuntimeError, KeyError, TypeError, IndexError, AttributeError, subprocess.SubprocessError):
            return 'repair'


def check_due(home, root, now):
    """Invoked under the scheduler's tick lock. No work is started by rendering a page."""
    from .github import GitHub
    from .scheduler import process_lock, load_settings, BusyError, _task_target
    home, root = Path(home), Path(root)
    state = home/'tool-radar'
    info = summary(state)
    if info:
        # A busy user task defers installation to the next scheduled check,
        # without making every concurrent panel refresh a network trigger.
        interval = 900 if info['status'] == 'busy' else 86400
        if 0 <= (now - datetime.fromisoformat(info['checked_at'])).total_seconds() < interval:
            return None
    if not load_settings(home).get('auto_update'):
        return None
    record = dict(status='checking',checked_at=now.isoformat())
    atomic_json(state/RESULT,record,backup=False)
    try:
        release = releases.latest(GitHub().configure(home))
        version = record['version'] = release['version']
        current = tuple(map(int,__version__.split('.')))
        remote = tuple(map(int,version.split('.')))
        if remote <= current:
            status = 'current' if remote==current else 'ahead'
        else:
            # Never race a user action, an earlier installer or a queued settings change.
            with process_lock(state/'run.lock'), process_lock(state/'recommend.lock'), process_lock(state/'settings.lock'):
                plan = read_json(state/'schedule-info.json',{})
                if not load_settings(home).get('auto_update') or not plan.get('registered'):
                    status = 'manual'
                elif plan.get('target') != _task_target(home,root):
                    status = 'manual'
                else:
                    status = _upgrade(home,root,release)
    except BusyError:
        status = 'busy'
    except releases.ReleaseError as exc:
        status = str(exc) if str(exc) in ('network','unavailable','integrity') else 'failed'
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, IndexError, AttributeError, subprocess.SubprocessError):
        status = 'failed'
    atomic_json(state/RESULT, {**record, 'status':status}, backup=False)
    return status
