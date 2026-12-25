"""Bounded official release reads. Assets are always anonymous. Never run an installer."""
from hashlib import sha256
from http.client import HTTPException
from io import BytesIO
import json
import re
import stat
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from zipfile import BadZipFile, ZIP_DEFLATED, ZIP_STORED, ZipFile
from zlib import error as ZlibError

from .api_transport import proxy_route
from .gh_quota import GitHubError


NAME = 'codex-tool-radar'
REPO = 'JiaYang-BUAA/' + NAME
API_PATH = f'/repos/{REPO}/releases/latest'
LATEST = 'https://api.github.com'+API_PATH
ASSETS = f'https://github.com/{REPO}/releases/download/v'
ARCHIVE = NAME + '-Windows.zip'
MAX_ZIP = 16 * 1024 * 1024
VERSION = r'(?:0|[1-9][0-9]{0,8})(?:\.(?:0|[1-9][0-9]{0,8})){2}'
REQUIRED = {
    '.mcp.json', '.codex-plugin/plugin.json', 'README.md', 'THIRD_PARTY_NOTICES.txt',
    'assets/radar.svg', 'docs/SCHEDULING.md', 'skills/tool-radar/SKILL.md',
    'scripts/radar.py', 'scripts/server.py', 'ui/app.html',
    *('radar/'+module+'.py' for module in (
        '__init__ api_transport cli diagnostics discovery gh_quota github history interests inventory '
        'key_store model_config model_recommend pricing rec_history recommend retry scheduler '
        'server state updates usage'
    ).split()),
}


class ReleaseError(Exception):
    pass


class _AssetRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urlsplit(newurl)
        if (not req.full_url.startswith(ASSETS) or target.scheme != 'https'
                or target.netloc not in ('release-assets.githubusercontent.com', 'objects.githubusercontent.com')):
            raise ReleaseError('integrity')
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _read(url, limit):
    # The only initial URLs come from constants below. No account tokens, git,
    # CLI credential helpers, user cookies or credential-bearing proxies.
    try:
        _, proxy = proxy_route(urlsplit(url).hostname)
        if proxy and '@' in proxy:
            raise ReleaseError('network')
        opener = build_opener(ProxyHandler({'https':proxy} if proxy else {}), _AssetRedirects())
        with opener.open(Request(url, headers={'User-Agent': NAME}), timeout=15) as reply:
            if reply.status != 200:
                raise ReleaseError('network')
            data = reply.read(limit + 1)
            if len(data) > limit:
                raise ReleaseError('integrity')
            return data
    except HTTPError as exc:
        exc.close()
        raise ReleaseError('unavailable' if exc.code == 404 else 'network') from None
    except (OSError, ValueError, HTTPException):
        raise ReleaseError('network') from None


def latest(github=None):
    """Only metadata can use the existing GitHub client. Never switch identities on failure."""
    try:
        info = github.get(API_PATH) if github is not None else json.loads(_read(LATEST, 1_000_000))
        tag = info['tag_name']
        if info['draft'] is not False or info['prerelease'] is not False or not re.fullmatch('v'+VERSION, tag):
            raise ReleaseError('unavailable')
        assets = [a for a in info.get('assets', []) if a['name'] == ARCHIVE]
        if not assets:
            return {'version':tag[1:], 'digest':None, 'size':0}
        asset, = assets
        digest, size = asset.get('digest'), asset['size']
        if (type(size) is not int or not 0 < size <= MAX_ZIP or asset.get('state','uploaded') != 'uploaded'
                or (digest is not None and not re.fullmatch(r'sha256:[a-f0-9]{64}', digest))):
            raise ReleaseError('integrity')
        return {'version':tag[1:], 'digest':digest, 'size':size}
    except (GitHubError, OSError, HTTPException):
        raise ReleaseError('network') from None
    except (KeyError, TypeError, ValueError, AttributeError, RecursionError):
        raise ReleaseError('unavailable') from None


def _check(condition):
    if not condition:
        raise ReleaseError('integrity')


def _runtime(raw, version):
    # Read files by exact package path in memory. Never extract the outer
    # installer or interpret paths and commands supplied by archive metadata.
    prefix = f'{NAME}/plugins/{NAME}/'
    files, seen, total = {}, set(), 0
    with ZipFile(BytesIO(raw)) as bundle:
        _check(len(bundle.filelist) <= 256)
        for entry in bundle.infolist():
            path = entry.filename
            total += entry.file_size
            _check(entry.orig_filename == path and len(path) <= 240 and path.startswith(NAME+'/')
                   and path.lower() not in seen and not (entry.flag_bits & 1)
                   and entry.compress_type in (ZIP_STORED, ZIP_DEFLATED)
                   and stat.S_IFMT(entry.external_attr >> 16) in (0, stat.S_IFREG)
                   and not (entry.external_attr & 0x410)
                   and entry.file_size <= 8_000_000 and total <= 32_000_000)
            seen.add(path.lower())
            for part in path.split('/'):
                _check(re.fullmatch(r'[A-Za-z0-9_.-]+',part) and not part.endswith('.')
                       and not re.fullmatch(r'(?i:con|prn|aux|nul|com[1-9]|lpt[1-9])',part.split('.')[0]))
            if path.startswith(prefix):
                key = path[len(prefix):]
                _check(key in REQUIRED or re.fullmatch(r'(?:radar|scripts)/[a-z_][a-z_0-9]*\.py',key))
                files[key] = bundle.read(entry)
        _check(REQUIRED <= files.keys())
        market = json.loads(bundle.read(f'{NAME}/.agents/plugins/marketplace.json'))
    plugin, = market['plugins']
    _check(market['name'] == 'jiayang-tool-radar' and plugin['name'] == NAME
           and plugin['source'] == {'source':'local','path':'./plugins/'+NAME})
    manifest = json.loads(files['.codex-plugin/plugin.json'])
    _check(manifest['name'] == NAME and manifest['version'] == version
           and manifest['skills'] == './skills/' and manifest['mcpServers'] == './.mcp.json')
    servers = json.loads(files['.mcp.json'])['mcpServers']
    server = servers['tool-radar']
    _check(len(servers) == 1 and server['command'] == 'python' and server['cwd'] == '.'
           and server['args'] == ['-I','-S','-B','-X','utf8','./scripts/server.py']
           and set(server.get('env_vars', ())) <= {'CODEX_HOME','CODEX_APP_RUNTIME_CLI_PATH',
               'GH_TOKEN','GITHUB_TOKEN','TOOL_RADAR_OPENAI_API_KEY','OPENAI_API_KEY'}
           and set(server) <= {'command','cwd','args','env_vars','startup_timeout_sec','tool_timeout_sec'})
    _check(f'__version__ = "{version}"'.encode() in files['radar/__init__.py'].splitlines()
           and f'<span id="version">工具雷达 {version}</span>'.encode() in files['ui/app.html'])
    return files


def download(release):
    try:
        version, digest, size = (release[k] for k in ('version','digest','size'))
        _check(re.fullmatch(VERSION, version) and type(size) is int and 0 < size <= MAX_ZIP
               and re.fullmatch(r'sha256:[a-f0-9]{64}',digest))
        url = ASSETS + version + '/'
        sums = _read(url+'SHA256SUMS.txt', 8192).decode('ascii').splitlines()
        entries = [fields for line in sums if (fields := line.split()) and fields[-1] == ARCHIVE]
        _check(entries == [[digest[7:],ARCHIVE]])
        raw = _read(url+ARCHIVE, size)
        _check(len(raw) == size and sha256(raw).hexdigest() == digest[7:])
        return _runtime(raw,version)
    except (KeyError, TypeError, ValueError, AttributeError, RecursionError, OSError,
            BadZipFile, RuntimeError, EOFError, ZlibError):
        raise ReleaseError('integrity') from None
