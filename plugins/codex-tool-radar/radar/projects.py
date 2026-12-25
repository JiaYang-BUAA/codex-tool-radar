"""Read local command installations with an explicit GitHub origin, never workspace trees."""
import hashlib
from itertools import islice
import json
import os
from pathlib import Path
import re
import sys

from .inventory import github_repo, _git


def _prefixes(home):
    user = home.parent
    yield user/'AppData/Roaming/npm'
    yield user/'.local'
    yield user/'.npm-global'
    if os.name == 'nt' and home == (Path.home()/'.codex').resolve():
        npm = os.environ.get('APPDATA')
        if npm and Path(npm).is_absolute() and not npm.startswith(('//', '\\\\')):
            yield Path(npm)/'npm'
    if home != (Path.home()/'.codex').resolve():
        return
    custom = os.environ.get('NPM_CONFIG_PREFIX') or os.environ.get('npm_config_prefix')
    if custom and _local(Path(custom)):
        yield Path(custom)
    paths = os.environ.get('PATH', '')
    if os.name == 'nt':
        # The desktop process may predate an installer updating the user's PATH.
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, 'Environment') as env:
                paths = os.path.expandvars(winreg.QueryValueEx(env, 'Path')[0]) + os.pathsep + paths
        except OSError:
            pass
    for value in paths.split(os.pathsep)[:100]:
        folder = Path(value.strip('" '))
        if (folder.is_absolute() and not str(folder).startswith(('//', '\\\\'))
                and '..' not in folder.parts and folder != Path(folder.anchor)):
            yield folder


def _packages(root):
    if not root.is_dir() or root.is_symlink():
        return
    for folder in islice(root.iterdir(), 160):
        if folder.name.startswith('.') or not folder.is_dir() or folder.is_symlink():
            continue
        if folder.name.startswith('@'):
            yield from islice(folder.iterdir(), 80)
        else:
            yield folder


def _command(folder, bindir):
    manifest = folder/'package.json'
    if folder.is_symlink() or not manifest.is_file() or manifest.stat().st_size > 256000:
        return
    data = json.loads(manifest.read_text(encoding='utf-8-sig'))
    if not isinstance(data, dict):
        return
    origin = data.get('repository')
    if isinstance(origin, dict):
        if origin.get('directory'):
            return  # A monorepo package isn't evidence for the entire repository.
        origin = origin.get('url')
    if not isinstance(origin, str):
        return
    repo = github_repo(origin)
    name = data.get('name')
    if (not repo or not isinstance(name, str) or name.split('/')[-1] != folder.name
            or name.startswith('@') and name != folder.parent.name + '/' + folder.name):
        return
    commands = data.get('bin')
    if isinstance(commands, str):
        commands = {folder.name: commands}
    if not isinstance(commands, dict):
        return
    for cmd, target in commands.items():
        if not re.fullmatch(r'[A-Za-z0-9_][\w.-]{0,99}', cmd) or not isinstance(target, str):
            continue
        if (Path(target).anchor or '..' in Path(target).parts or not (folder/target).is_file()
                or not any((bindir/(cmd+ext)).is_file() for ext in ('', '.cmd', '.ps1', '.exe'))):
            continue
        version = data.get('version')
        if not isinstance(version, str) or not re.fullmatch(r'v?\d[\w.+-]{0,63}', version):
            version = None
        return cmd, version, {'repo':repo,'subpath':'','strategy':'release'}



def _local(path):
    return bool(path.is_absolute() and path != Path(path.anchor)
                and not str(path).startswith(('//', '\\\\')) and '..' not in path.parts)


def _python_sites(home, prefixes):
    """Only known installation layouts. Do not look for environments in workspaces."""
    user = home.parent
    bases = {user/'.local'}
    managers = {user/'.local/share/pipx/venvs', user/'.local/pipx/venvs',
                user/'.pipx/venvs', user/'pipx/venvs',
                user/'.local/share/uv/tools', user/'AppData/Roaming/uv/tools'}
    roaming = user/'AppData/Roaming/Python'
    if home == (Path.home()/'.codex').resolve():
        bases.add(Path(sys.prefix))
        for key, suffix in [('PIPX_HOME','venvs'), ('UV_TOOL_DIR','')]:
            value = os.environ.get(key)
            if value and _local(Path(value)):
                managers.add(Path(value)/suffix)
        # Includes py -m pip installs whose Scripts directory is on PATH.
        for path in prefixes:
            if path.name.lower() in ('scripts','bin') and _local(path.parent):
                if (path.parent/'python.exe').is_file() or (path.parent/'pyvenv.cfg').is_file():
                    bases.add(path.parent)
    try:
        bases.update(islice((user/'AppData/Local/Programs/Python').glob('Python*'), 16))
        for root in islice(roaming.glob('Python*'), 16):
            yield root/'site-packages', root/'Scripts', None
    except OSError:
        pass
    for managed in managers:
        try:
            for env in islice(managed.iterdir(), 100):
                if env.is_dir() and not env.is_symlink():
                    bases.add(env)
        except OSError:
            continue
    for base in sorted(bases):
        name = base.name if base.parent in managers else None
        yield base/'Lib/site-packages', base/'Scripts', name
        try:
            for packages in islice((base/'lib').glob('python*/site-packages'), 16):
                yield packages, base/'bin', name
        except OSError:
            pass


def _normalized(name):
    return re.sub('[-_.]+', '-', name.casefold())


def _python_cli(info, bindir, expected):
    # Parsing the metadata directly avoids importing third-party packages or .pth files.
    entries = info/'entry_points.txt'
    if info.is_symlink() or not entries.is_file() or entries.stat().st_size > 64_000:
        return
    section = None
    for line in entries.read_text(encoding='utf-8-sig').splitlines():
        if line.strip().startswith('['):
            section = line.strip()
        elif section in ('[console_scripts]', '[gui_scripts]') and '=' in line:
            cmd = line.partition('=')[0].strip()
            if re.fullmatch(r'[A-Za-z0-9_][\w.-]{0,99}', cmd) and any(
                    (bindir/(cmd+ext)).is_file() for ext in ('.exe','.cmd','')):
                break
    else:
        return
    with (info/'METADATA').open(encoding='utf-8-sig') as stream:
        header = stream.read(64_000).split('\n\n',1)[0]
    name = re.search(r'^Name:[ \t]*([A-Za-z0-9][\w.-]{0,99})[ \t]*$', header, re.M)
    if not name or (expected and _normalized(expected) != _normalized(name[1])):
        return
    name = name[1]
    version = re.search(r'^Version:[ \t]*(v?\d[\w.+-]{0,63})[ \t]*$', header, re.M)
    if not version or _normalized(info.name.split('-',1)[0]) != _normalized(name):
        return
    urls = re.findall(r'^Project-URL:[ \t]*(?:Source(?: Code)?|Repository|Code|GitHub|Homepage),[ \t]*(https://github\.com/\S+)', header, re.I|re.M)
    urls += re.findall(r'^Home-page:[ \t]*(https://github\.com/\S+)', header, re.I|re.M)
    direct = info/'direct_url.json'
    if direct.is_file():
        if direct.stat().st_size > 32_000:
            return
        meta = json.loads(direct.read_bytes())
        if not isinstance(meta, dict) or meta.get('subdirectory') or meta.get('dir_info'):
            return
        if meta.get('vcs_info'):
            urls.append(meta.get('url'))
    repos = {repo.casefold():repo for url in urls if (repo := github_repo(url))}
    if len(repos) != 1:
        return
    repo = next(iter(repos.values()))
    # Do not infer a repository root from a Python subpackage in a monorepo.
    if _normalized(repo.split('/')[1]) != _normalized(name):
        return
    return name,version[1],dict(repo=repo, subpath='', strategy='release')


def _windows_entries():
    """Read documented uninstall records, including winget portable packages."""
    import winreg
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for branch in (r'SOFTWARE\Microsoft', r'SOFTWARE\WOW6432Node\Microsoft'):
            try:
                with winreg.OpenKey(hive, branch+r'\Windows\CurrentVersion\Uninstall') as directory:
                    for i in range(min(1500,winreg.QueryInfoKey(directory)[0])):
                        try:
                            with winreg.OpenKey(directory,winreg.EnumKey(directory,i)) as entry:
                                row = {}
                                for key in ('URLInfoAbout', 'URLUpdateInfo', 'HelpLink', 'DisplayName',
                                            'DisplayVersion', 'InstallLocation', 'DisplayIcon','WinGetPackageIdentifier'):
                                    try:
                                        value = winreg.QueryValueEx(entry,key)[0]
                                        if isinstance(value,str) and len(value)<=1024:
                                            row[key] = value.strip()
                                    except OSError:
                                        pass
                                if row:
                                    yield row
                        except OSError:
                            continue
            except OSError:
                continue


def _desktop(row):
    repos = {}
    for field in ('URLInfoAbout','URLUpdateInfo','HelpLink'):
        url = row.get(field,'')
        match = re.fullmatch(r'https://github\.com/([\w.-]+/[\w.-]+)(?:/(?:issues|releases(?:/latest)?|wiki))?/?',url,re.I)
        if match and (repo := github_repo(match[1])):
            repos[repo.casefold()] = repo
    if len(repos)!=1:
        return
    repo = next(iter(repos.values()))
    name,version = row.get('DisplayName',''),row.get('DisplayVersion','')
    if (not re.fullmatch(r'[\w][\w .()+-]{0,100}',name) or
            not re.fullmatch(r'v?\d[\w.+-]{0,63}',version)):
        return
    location = Path(os.path.expandvars(row.get('InstallLocation','')).strip('"'))
    icon = Path(os.path.expandvars(re.sub(r',\s*-?\d+$','',row.get('DisplayIcon',''))).strip('"'))
    if _local(icon) and icon.suffix.lower()=='.exe' and icon.is_file():
        if _local(location) and not icon.is_relative_to(location):
            return
        launch = icon
    elif _local(location) and location.is_dir() and not location.is_symlink():
        # WinGet portable entries have InstallLocation but often no DisplayIcon.
        candidates = { _normalized(repo.split('/')[1]), _normalized(name) }
        winget = row.get('WinGetPackageIdentifier')
        if winget:
            candidates.add(_normalized(winget.split('.')[-1]))
        launch = next((f for f in islice(location.iterdir(), 120)
                       if f.suffix.lower()=='.exe' and f.is_file() and _normalized(f.stem) in candidates),None)
        if not launch:
            return
    else:
        return
    return launch.parent, name, version, dict(repo=repo, subpath='', strategy='release')


def scan_projects(home, *, identity_only=True):
    """Inspect top-level CLI packages with installed launchers and explicit PATH checkouts."""
    seen, items = set(), []

    def add(path, name, version, source):
        key = source['repo'].lower()
        if key not in seen:
            ident = hashlib.sha256(('project|' + key).encode()).hexdigest()[:16]
            items.append(dict(id=ident, name=name, kind='project', path=str(path),
                              version=version, source=source))
            seen.add(key)

    home = Path(home).resolve()
    prefixes = list(dict.fromkeys(_prefixes(home)))
    for prefix in prefixes:
        try:
            if not prefix.is_dir():
                continue
            # A checkout placed directly on PATH is different from an arbitrary local clone.
            if ((prefix/'.git').exists() and
                    any(f.is_file() and f.suffix.lower() in ('.cmd','.bat','.exe','.ps1','.sh')
                        for f in islice(prefix.iterdir(), 160))):
                source = _git(prefix, identity_only=identity_only)
                if source and not source['subpath']:
                    add(prefix, prefix.name, None, source)
            for base, bindir in ((prefix/'node_modules', prefix), (prefix/'lib/node_modules',prefix/'bin')):
                for folder in islice(_packages(base), 200):
                    try:
                        command = _command(folder, bindir)
                        if command:
                            add(folder, *command)
                    except (OSError, ValueError, RecursionError):
                        continue
        except (OSError, ValueError):
            continue
    for packages, bindir, expected in _python_sites(home, prefixes):
        try:
            if not packages.is_dir() or packages.is_symlink() or not bindir.is_dir():
                continue
            for info in islice(packages.glob('*.dist-info'), 600):
                try:
                    if command := _python_cli(info, bindir, expected):
                        add(info,*command)
                except (OSError, ValueError, RecursionError):
                    continue
        except OSError:
            continue
    if os.name=='nt' and home==(Path.home()/'.codex').resolve():
        for row in _windows_entries():
            try:
                if command := _desktop(row):
                    add(*command)
            except (OSError, ValueError):
                continue
    return items
