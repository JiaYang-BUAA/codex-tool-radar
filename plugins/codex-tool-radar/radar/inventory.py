"""Read-only local inventory. Credentials and MCP arguments never leave this module."""
from pathlib import Path
import hashlib
import json
import re
import subprocess
import tomllib

from .identity import repository_directory


def github_repo(value):
    if not isinstance(value, str):
        return None
    value = value.removeprefix('git+').removeprefix('github:')
    match = re.fullmatch(r'(?:https://github\.com/|git@github\.com:)?([\w.-]+/[\w.-]+?)(?:\.git)?/?', value)
    if not match or re.search(r'(?i)(?:^|/)(?:sk-|gh[pousr]_|github_pat_)',match[1]):
        return None
    owner, name = match[1].split('/')
    if not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9-]{0,38}', owner) or name in ('.','..'):
        return None
    return match[1] if re.fullmatch(r'[a-zA-Z0-9_.-]{1,100}',name) else None


def _git(path, repositories=None, *, identity_only=False):
    path = path.resolve()
    # Cache repository facts for this scan only, keyed by the closest worktree.
    # A nested checkout or a linked worktree has its own .git marker.
    marker = next((p for p in (path, *path.parents) if (p / '.git').exists()), None)
    if marker is None:
        return None
    def run(*args):
        p = subprocess.run(['git', '-C', str(path), *args], capture_output=True, text=True, timeout=4,
                           stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        return p.stdout.strip() if p.returncode == 0 else ''
    try:
        known = repositories.get(marker) if repositories is not None else None
        if known is None:
            root = run('rev-parse', '--show-toplevel')
            if not root:
                return None
            root = Path(root).resolve()
            repo = github_repo(run('remote', 'get-url', 'origin'))
            if not repo:
                return None
            commit = ref = None
            if not identity_only:
                commit = run('rev-parse', 'HEAD')
                tracking = run('rev-parse', '--abbrev-ref', '--symbolic-full-name', '@{upstream}')
                ref = tracking[len('origin/'):] if tracking.startswith('origin/') else 'HEAD'
            if repositories is not None and root == marker and (identity_only or commit):
                repositories[root] = (repo, commit, ref)
        else:
            root = marker
            repo, commit, ref = known
        # Local edits are scoped to a tool's own directory, never to its siblings.
        relative = path.relative_to(root).as_posix()
        source = {'repo':repo, 'subpath':'' if relative == '.' else relative}
        if not identity_only:
            source.update(ref=ref, installed_commit=commit,
                          local_dirty=bool(run('status', '--porcelain', '--', str(path))))
        return source
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def scan(home: Path, extra_skill_roots: list[Path] | None = None, *, identity_only=False) -> dict:
    """Recommendations need repository identity only. Update checks always use the full scan."""
    home = Path(home).expanduser().resolve()
    items, warnings, seen = [], [], set()
    repositories = {}

    def load(path):
        try:
            return json.loads(path.read_text(encoding='utf-8-sig'))
        except (OSError, ValueError):
            warnings.append(f'Cannot parse metadata: {path.name}')
            return {}

    def add(kind, name, path, version=None, source=None, **other):
        key = (kind, str(path.resolve()).casefold(), name if kind == 'mcp' else '')
        if key in seen:
            return
        seen.add(key)
        items.append(dict(id=hashlib.sha256('|'.join(key).encode()).hexdigest()[:16],
                          kind=kind, name=name, path=str(path.resolve()), version=version,
                          source=source, evidence=['local_inventory'], **other))

    def skill(path, owner=None):
        if not (path / 'SKILL.md').is_file():
            return
        # Directory identity is stable; do not echo arbitrary instruction text.
        source = _git(path, repositories, identity_only=identity_only)
        if source is None:
            for ancestor in [path.parent, path.parent.parent, path.parent.parent.parent]:
                lock = ancestor / 'skills-lock.json'
                if not lock.is_file():
                    continue
                data = load(lock)
                skills = data.get('skills') if isinstance(data,dict) else None
                entry = skills.get(path.name, {}) if isinstance(skills, dict) else {}
                if not isinstance(entry, dict):
                    continue
                repo = github_repo(entry.get('source', ''))
                sub = repository_directory(entry.get('skillPath'))
                if repo and sub is not None:
                    source = {'repo': repo, 'subpath': sub, 'ref': None,
                              'lock_hash': entry.get('computedHash'), 'provenance': 'skills-lock'}
                    break
        if source is None and path.parent == home.parent / '.agents' / 'skills':
            record = global_skills.get(path.name, {})
            if isinstance(record, dict) and record.get('sourceType') == 'github':
                repo = github_repo(record.get('source'))
                path_hint = record.get('skillPath')
                sub = repository_directory(path_hint)
                if repo and sub is not None and path_hint.split('/')[-1] == 'SKILL.md':
                    source = {'repo': repo, 'subpath': sub,
                              'ref': 'HEAD', 'provenance': 'global-skills-lock'}
        add('skill', path.name, path, source=source, **({'owner': owner} if owner else {}))

    roots = [home / 'skills', home.parent / '.agents' / 'skills', *(extra_skill_roots or [])]
    global_lock = home.parent / '.agents' / '.skill-lock.json'
    metadata = load(global_lock) if global_lock.is_file() else {}
    global_skills = metadata.get('skills') if isinstance(metadata, dict) else None
    if not isinstance(global_skills, dict):
        global_skills = {}
    # Scan plugins first so a shared physical skill keeps its plugin ownership.
    cache = home / 'plugins' / 'cache'
    if cache.exists():
        warnings.append('Plugin cache entries are not confirmed active installations')
        for base in sorted(cache.glob('*/*/*')):
            if not base.is_dir():
                continue
            manifest = base/'.codex-plugin/plugin.json'
            if not manifest.is_file():
                manifest = base/'plugin.json'
            if not manifest.is_file():
                continue
            data = load(manifest)
            if not isinstance(data, dict) or not data.get('name'):
                continue
            extensions = data.get('extensions', {})
            overlay = extensions.get('com.openai') if isinstance(extensions,dict) else None
            if isinstance(overlay,dict):
                data = {**data,**overlay}
            name = str(data.get('name') or base.name)
            origin = data.get('repository')
            repo = github_repo(origin.get('url') if isinstance(origin, dict) else origin)
            source = _git(base, repositories, identity_only=identity_only)
            if not source and repo and isinstance(origin, dict):
                sub = repository_directory(origin.get('directory'))
                if sub is not None:
                    source = dict(repo=repo, subpath=sub)
            add('plugin', name, base, data.get('version'), source, managed=True,
                installation_status='cached_not_confirmed_active', repository_hint=repo)
            skill_dir = data.get('skills', './skills')
            if isinstance(skill_dir, str):
                root = (base / skill_dir).resolve()
                if root.is_relative_to(base.resolve()) and root.is_dir():
                    for child in sorted(root.iterdir()):
                        if child.is_dir():
                            skill(child, name)
    for root in roots:
        root = Path(root)
        if root.is_dir():
            for child in sorted(root.iterdir()):
                if child.is_dir():
                    skill(child)
                    if child.name == '.system':
                        for nested in sorted(child.iterdir()):
                            if nested.is_dir():
                                skill(nested)

    config = home / 'config.toml'
    if config.is_file():
        try:
            data = tomllib.loads(config.read_text(encoding='utf-8-sig'))
            servers = data.get('mcp_servers', {})
            if not isinstance(servers, dict):
                raise ValueError()
            for name, settings in servers.items():
                if not isinstance(settings, dict):
                    continue
                remote = bool(settings.get('url'))
                command = str(settings.get('command', '')).replace('\\', '/').split('/')[-1].lower()
                runtime = next((r for r in ('npx', 'node', 'uvx', 'uv', 'python', 'docker')
                                if command in (r, r + '.exe', r + '.cmd')), 'other')
                source = None
                local_path = home / 'mcp' / name
                package = version = installed_version = None
                args = settings.get('args', [])
                if not isinstance(args, list):
                    args = []
                if not remote:
                    candidates = [Path(arg) for arg in args if isinstance(arg, str)
                                      and Path(arg).is_absolute() and Path(arg).suffix in ('.py', '.js', '.mjs', '.cjs')
                                      and Path(arg).is_file()]
                    for script in candidates:
                        detected = _git(script.parent, repositories, identity_only=identity_only)
                        if detected:
                            source, local_path = detected, script.parent
                            break
                        if runtime == 'node':
                            detected = _node_package(script)
                            if detected:
                                source, local_path, installed_version = detected
                                break
                    if runtime == 'npx':
                        for arg in args:
                            if not isinstance(arg, str):
                                continue
                            match = re.fullmatch(r'((?:@[a-z0-9._-]+/)?[a-z0-9._-]+)@(\d+\.\d+\.\d+(?:-[a-zA-Z0-9.-]+)?)', arg)
                            if match:
                                package, version = match.groups()
                                break
                # A synthetic path distinguishes configured servers without exposing endpoints.
                add('mcp', name, local_path, installed_version, source, runtime='remote' if remote else runtime,
                    managed_remote=remote, package=package, configured_version=version,
                    status='managed_remote' if remote else ('source_known' if source else 'source_unknown'),
                    enabled=settings.get('enabled', True))
        except (OSError, ValueError):
            warnings.append('Cannot parse config.toml; MCP inventory unavailable')
    return {'items': items, 'warnings': warnings}


def _read_metadata(path):
    try:
        if path.stat().st_size > 4 * 1024**2:
            return {}
        value = json.loads(path.read_bytes())
        if isinstance(value, dict):
            return value
    except (OSError, ValueError, RecursionError):
        pass
    return {}


def _node_package(script):
    """Use only the nearest package that actually contains the configured Node script."""
    if script.suffix not in ('.mjs', '.cjs', '.js'):
        return None
    for folder in script.parents[:3]:
        manifest = folder/'package.json'
        if not manifest.is_file():
            continue
        data = _read_metadata(manifest)
        origin = data.get('repository')
        repo = github_repo(origin.get('url') if isinstance(origin, dict) else origin)
        sub = repository_directory(origin.get('directory', '')) if isinstance(origin, dict) else ''
        if not repo or sub is None:
            break
        # Shared packages must declare their path. A package name alone is not a GitHub identity.
        if not sub and str(data.get('name', '')).split('/')[-1].lower() != repo.split('/')[-1].lower():
            break
        version = data.get('version')
        if not isinstance(version, str) or not re.fullmatch(r'v?\d[\w.+-]{0,63}', version):
            version = None
        source = dict(repo=repo, subpath=sub)
        if not sub:
            source['strategy'] = 'release'
        return source, folder, version
    return None


def _server_available(row, config):
    """A missing absolute launcher or script is stronger evidence than a leftover entry."""
    servers = config.get('mcp_servers', {})
    entry = servers.get(row.get('name')) if isinstance(servers, dict) else None
    if not isinstance(entry, dict):
        return 'runtime' not in row
    if entry.get('enabled') is False:
        return False
    if entry.get('url'):
        return True
    command = entry.get('command')
    if not isinstance(command, str) or not command.strip():
        return False
    if Path(command).is_absolute() and not Path(command).is_file():
        return False
    args = entry.get('args')
    if row.get('runtime') in ('python','node') and isinstance(args, list) and args and isinstance(args[0],str):
        script = Path(args[0])
        if script.is_absolute() and script.suffix in ('.py','.js','.mjs','.cjs'):
            return script.is_file()
    return True


def _catalog(home, market, config):
    """Use the registered catalog to identify a subdirectory in a Git marketplace."""
    configured = config.get('marketplaces', {})
    record = configured.get(market, {}) if isinstance(configured, dict) else {}
    if not isinstance(record, dict):
        return {}, None
    source = record.get('source')
    repo = None
    if record.get('source_type') == 'local' and isinstance(source, str):
        folder = Path(source.removeprefix('\\\\?\\'))
        if not folder.is_absolute() or str(folder).startswith(('\\\\', '//')):
            return {}, None
    elif record.get('source_type') == 'git':
        repo = github_repo(source)
        folder = home/'.tmp/marketplaces'/market
    elif market == 'openai-curated':
        folder = home/'.tmp/plugins'
    else:
        return {}, None
    data = _read_metadata(folder/'.agents/plugins/marketplace.json')
    if data.get('name') != market or not isinstance(data.get('plugins'), list):
        return {}, None
    entries = {}
    for row in data['plugins']:
        if not isinstance(row, dict) or not isinstance(row.get('name'), str):
            continue
        target = row.get('source')
        if not isinstance(target, dict) or target.get('source') != 'local':
            continue
        sub = repository_directory(target.get('path'))
        if sub is not None:
            entries[row['name']] = sub
    if entries and not repo and (folder/'.git').exists():
        repo = (_git(folder, identity_only=True) or {}).get('repo')
    return entries, repo


def _version_order(row):
    # Prefer a real version directory over "latest" and use numeric, not lexical, ordering.
    path = Path(row['path'])
    version = str(row.get('version') or path.name)
    match = re.fullmatch(r'v?(\d{1,9})\.(\d{1,9})\.(\d{1,9})(?:[-+](.+))?', version)
    numbers = tuple(map(int, match.groups()[:3])) if match else (-1,-1,-1)
    return (numbers, bool(match and not match[4]), path.name == version, path.name)


def _current_plugins(home, items, config, *, identity_only):
    configured = config.get('plugins', {})
    if not isinstance(configured, dict):
        configured = {}
    cache = home/'plugins/cache'
    choices, catalogs = {}, {}
    for row in items:
        if row.get('kind') != 'plugin' or row.get('installation_status') != 'cached_not_confirmed_active':
            continue
        if not row.get('path'):
            continue
        path = Path(row['path'])
        try:
            market, folder, version = path.relative_to(cache).parts
        except ValueError:
            continue
        name = row.get('name')
        if not isinstance(name, str) or name != folder:
            continue
        if not ((path/'.codex-plugin/plugin.json').is_file() or (path/'plugin.json').is_file()):
            continue
        entry = configured.get(f'{name}@{market}')
        if entry is not None and (not isinstance(entry, dict) or entry.get('enabled') is not True):
            continue
        remote = market == 'openai-curated-remote'
        if entry is None:
            if not remote:
                continue
            marker = _read_metadata(path.parent/'.codex-remote-plugin-install.json')
            remote_id = marker.get('remote_plugin_id')
            if not isinstance(remote_id, str) or not remote_id.strip():
                continue
            old = configured.get(f'{name}@openai-curated', {})
            if isinstance(old, dict) and old.get('enabled') is False:
                continue
        pinned = entry.get('version') if entry else None
        if pinned and pinned not in (row.get('version'),version):
            continue
        if market not in catalogs:
            catalogs[market] = _catalog(home, market, config)
        entries, origin = catalogs[market]
        src = row.get('source')
        if not src and origin and name in entries:
            src = dict(repo=origin, subpath=entries[name])
            if not identity_only:
                src['ref'] = 'HEAD'
        # The same official plugin may have a stale curated copy and a hosted package.
        family = 'openai' if market in ('openai-curated','openai-curated-remote','openai-bundled') else market
        key = (family, name)
        if family != 'openai' and src and github_repo(src.get('repo')):
            sub = repository_directory(src.get('subpath'))
            if sub is not None:
                # Pick one version before including its children, even across marketplace aliases.
                key = ('repo', src['repo'].casefold(), sub)
        rank = (remote, _version_order(row))
        if key not in choices or choices[key][0] < rank:
            choices[key] = (rank, path, dict(row, source=src, installation_status='installed'))
    return {path:row for _,path,row in choices.values()}


def filter_installed(home, items, *, identity_only=True):
    """Return active installation identities, never just every copy left in the cache."""
    home = Path(home).expanduser().resolve()
    try:
        config = tomllib.loads((home/'config.toml').read_text(encoding='utf-8-sig'))
    except (OSError, ValueError):
        config = {}
    settings = config.get('skills', {})
    exclusions = settings.get('config', []) if isinstance(settings, dict) else []
    disabled = set()
    if isinstance(exclusions,list):
        for rule in exclusions:
            if isinstance(rule,dict) and rule.get('enabled') is False and isinstance(rule.get('path'),str):
                try:
                    disabled.add(Path(rule['path']).expanduser().resolve())
                except (OSError,ValueError,RuntimeError):
                    pass
    items = list(items)
    plugins = _current_plugins(home, items, config, identity_only=identity_only)
    result, seen = [], set()
    for original in items:
        if original.get('enabled') is False:
            continue
        row = original
        if row.get('kind') == 'mcp' and row.get('path') and not _server_available(row, config):
            continue
        if row.get('installation_status') == 'cached_not_confirmed_active':
            row = plugins.get(Path(row.get('path','')))
            if not row:
                continue
        if row.get('kind') == 'skill' and row.get('path'):
            path = Path(row['path'])
            if path in disabled or path/'SKILL.md' in disabled or not (path/'SKILL.md').is_file():
                continue
            if row.get('owner'):
                root = next((parent for parent in path.parents if parent in plugins), None)
                if root is None or plugins[root]['name'] != row['owner']:
                    continue
                src = plugins[root].get('source')
                if not row.get('source') and src and github_repo(src.get('repo')):
                    sub = repository_directory(src.get('subpath'))
                    if sub is not None:
                        rel = '/'.join(filter(None,(sub,path.relative_to(root).as_posix())))
                        child = {k:src[k] for k in ('repo','ref','installed_commit') if k in src}
                        row = dict(row, source={**child,'subpath':rel})
                own = row.get('source') or {}
                # Retain identities for candidate deduplication, but check a bundled
                # component only once, as part of its parent installation.
                part = repository_directory(own.get('subpath'))
                parent = repository_directory((src or {}).get('subpath'))
                if (not own.get('repo') or
                        (src and own.get('repo','').casefold() == src.get('repo','').casefold()
                         and parent is not None and part is not None and
                         (not parent or part == parent or part.startswith(parent+'/')))):
                    row = dict(row, managed_by=plugins[root]['id'])
        src = row.get('source')
        if isinstance(src,dict) and github_repo(src.get('repo')) and 'subpath' in src:
            sub = repository_directory(src['subpath'])
            if sub is not None:
                if sub != src['subpath']:
                    row = dict(row,source={**src,'subpath':sub})
                identity = (row.get('kind'),src['repo'].casefold(),sub)
                if identity in seen:
                    continue
                seen.add(identity)
        result.append(row)
    return result
