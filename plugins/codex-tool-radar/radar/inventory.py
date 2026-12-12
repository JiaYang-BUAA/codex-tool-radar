"""Read-only local inventory. Credentials and MCP arguments never leave this module."""
from pathlib import Path
import hashlib
import json
import re
import subprocess
import tomllib


def github_repo(value):
    if not isinstance(value, str):
        return None
    match = re.fullmatch(r'(?:https://github\.com/|git@github\.com:)?([\w.-]+/[\w.-]+?)(?:\.git)?/?', value)
    return match[1] if match else None


def _git(path):
    path = path.resolve()
    if not any((parent / '.git').exists() for parent in (path, *path.parents)):
        return None
    def run(*args):
        p = subprocess.run(['git', '-C', str(path), *args], capture_output=True, text=True, timeout=4,
                           stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        return p.stdout.strip() if p.returncode == 0 else ''
    try:
        root = run('rev-parse', '--show-toplevel')
        if not root:
            return None
        repo = github_repo(run('remote', 'get-url', 'origin'))
        if not repo:
            return None
        relative = path.resolve().relative_to(Path(root).resolve()).as_posix()
        commit = run('rev-parse', 'HEAD')
        tracking = run('rev-parse', '--abbrev-ref', '--symbolic-full-name', '@{upstream}')
        ref = tracking[len('origin/'):] if tracking.startswith('origin/') else 'HEAD'
        return {'repo': repo, 'ref': ref, 'installed_commit': commit, 'subpath': '' if relative == '.' else relative,
                'local_dirty': bool(run('status', '--porcelain', '--', str(path)))}
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def scan(home: Path, extra_skill_roots: list[Path] | None = None) -> dict:
    """home is the Codex home directory (normally ~/.codex)."""
    home = Path(home).expanduser().resolve()
    items, warnings, seen = [], [], set()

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
        source = _git(path)
        if source is None:
            for ancestor in [path.parent, path.parent.parent, path.parent.parent.parent]:
                lock = ancestor / 'skills-lock.json'
                if not lock.is_file():
                    continue
                data = load(lock)
                entry = data.get('skills', {}).get(path.name, {}) if isinstance(data, dict) else {}
                if not isinstance(entry, dict):
                    continue
                repo = github_repo(entry.get('source', ''))
                sub = entry.get('skillPath')
                if repo and isinstance(sub, str) and '..' not in Path(sub).parts:
                    source = {'repo': repo, 'subpath': sub, 'ref': None,
                              'lock_hash': entry.get('computedHash'), 'provenance': 'skills-lock'}
                    break
        if source is None and path.parent == home.parent / '.agents' / 'skills':
            record = global_skills.get(path.name, {})
            if isinstance(record, dict) and record.get('sourceType') == 'github':
                repo = github_repo(record.get('source'))
                parts = str(record.get('skillPath', '')).split('/')
                if repo and parts[-1] == 'SKILL.md' and all(
                    part not in ('', '.', '..') and ':' not in part and '\\' not in part for part in parts
                ):
                    source = {'repo': repo, 'subpath': '/'.join(parts[:-1]),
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
        for manifest in sorted(cache.glob('*/*/*/.codex-plugin/plugin.json')):
            data = load(manifest)
            if not isinstance(data, dict):
                continue
            base = manifest.parent.parent
            name = str(data.get('name') or base.name)
            repo = github_repo(data.get('repository', ''))
            source = _git(base)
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
                package = None
                version = None
                args = settings.get('args', [])
                if not isinstance(args, list):
                    args = []
                if not remote:
                    candidates = [str(Path(arg).parent) for arg in args if isinstance(arg, str)
                                      and Path(arg).is_absolute() and Path(arg).suffix in ('.py', '.js', '.mjs', '.cjs')
                                      and Path(arg).is_file()]
                    for candidate in candidates:
                        p = Path(candidate)
                        if p.is_absolute() and p.is_dir():
                            detected = _git(p)
                            if detected:
                                source, local_path = detected, p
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
                add('mcp', name, local_path, None, source, runtime='remote' if remote else runtime,
                    managed_remote=remote, package=package, configured_version=version,
                    status='managed_remote' if remote else ('source_known' if source else 'source_unknown'),
                    enabled=settings.get('enabled', True))
        except (OSError, ValueError):
            warnings.append('Cannot parse config.toml; MCP inventory unavailable')
    return {'items': items, 'warnings': warnings}
