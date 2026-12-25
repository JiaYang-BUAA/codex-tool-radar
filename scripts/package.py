"""Build the portable Windows ZIP from an explicit runtime allowlist."""
from hashlib import sha256
import json
from pathlib import Path
import re
from shutil import copyfile
from tempfile import TemporaryDirectory
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

if __package__:
    from . import verify_runtime
else:
    import verify_runtime

ROOT = Path(__file__).resolve().parents[1]
NAME = verify_runtime.NAME
PLUGIN = f'plugins/{NAME}/'
ZIP = NAME + '-Windows.zip'
CHECKSUM = 'SHA256SUMS.txt'
FILES = [
    '.agents/plugins/marketplace.json', 'README.md', 'README.en.md', 'CHANGELOG.md', 'LICENSE',
    'DEVELOPMENT.md', 'docs/USAGE.md',
    *('docs/images/'+name+'.png' for name in (
        'radar', 'diagnosis', 'history', 'installed', 'calls', 'settings')),
    'install.ps1', 'update.ps1', 'uninstall.ps1', 'check.ps1',
    'install.cmd', 'update.cmd', 'uninstall.cmd', 'check.cmd',
    'scripts/manage.ps1', 'scripts/verify_runtime.py', 'scripts/launch.cmd',
]
FILES += [PLUGIN + item for item in verify_runtime.RUNTIME_FILES]


def validate_sources(root, files):
    modules = {p.relative_to(root).as_posix() for folder in ('radar', 'scripts')
               for p in (root / PLUGIN / folder).rglob('*.py')}
    if extra := modules.difference(files):
        raise ValueError(f'Review Python modules missing from the ZIP allowlist: {sorted(extra)}')
    verify_runtime.check_source(root)
    servers = json.loads(files[PLUGIN + '.mcp.json'])['mcpServers']
    server = servers.get('tool-radar', {})
    if (len(servers) != 1 or server.get('command') != 'python' or server.get('cwd') != '.'
            or server.get('args') != ['-I', '-S', '-B', '-X', 'utf8', './scripts/server.py']
            or 'env' in server):
        raise ValueError('Expected the portable python launcher without inline environment values')
    manifest = json.loads(files[PLUGIN + '.codex-plugin/plugin.json'])
    if manifest['name'] != NAME or manifest['mcpServers'] != './.mcp.json' or manifest['skills'] != './skills/':
        raise ValueError('Check plugin name and relative paths in plugin.json')
    version = manifest['version']
    ui = root / PLUGIN / 'ui'
    lock = json.loads((ui / 'package-lock.json').read_bytes())
    footer = f'<span id="version">工具雷达 {version}</span>'
    if (not re.fullmatch(r'\d+\.\d+\.\d+', version)
            or f'__version__ = "{version}"' not in files[PLUGIN + 'radar/__init__.py'].decode().splitlines()
            or version != json.loads((ui / 'package.json').read_bytes())['version']
            or version != lock['version'] or version != lock['packages']['']['version']
            or f"const version = '{version}';" not in (ui / 'app.js').read_text('utf8').splitlines()
            or footer not in (ui / 'index.html').read_text('utf8')
            or footer.encode() not in files[PLUGIN + 'ui/app.html']):
        raise ValueError(f'Expected version {version} in Python, UI sources and rebuilt ui/app.html')


def package(root):
    root = root.resolve()
    files = {}
    for item in FILES:
        path = root / item
        if not path.resolve().is_relative_to(root) or not path.is_file() or path.is_symlink():
            raise ValueError(f'Missing or unsafe source file: {item}')
        data = path.read_bytes()
        if path.suffix in ('.py', '.json', '.ps1', '.cmd', '.html') and re.search(
                rb'(?i)(?<!\w)[a-z]:(?![\\/]+windows\b)[\\/]|(?<![\w/])/(?:home|users)/[^/\s]+/', data):
            raise ValueError(f'Check for machine-specific paths in {item}')
        files[item] = data
    validate_sources(root, files)

    out = root / 'out'
    out.mkdir(exist_ok=True)
    archive, checksum = out / ZIP, out / CHECKSUM
    with TemporaryDirectory(dir=out) as temp:
        stage = Path(temp)
        with ZipFile(stage / ZIP, 'w') as bundle:
            for item, data in sorted(files.items()):
                # Fixed epoch and mode keep filesystem timestamps and permissions out of the digest.
                info = ZipInfo(NAME + '/' + item)
                info.create_system = 3
                info.external_attr = 0o100644 << 16
                bundle.writestr(info, data, compress_type=ZIP_DEFLATED, compresslevel=9)
        with ZipFile(stage / ZIP) as bundle:
            if len(bundle.namelist()) != len(FILES) or bundle.testzip() is not None:
                raise RuntimeError('Archive verification failed')
        digest = sha256((stage / ZIP).read_bytes()).hexdigest()
        (stage / CHECKSUM).write_bytes(f'{digest}  {ZIP}\n'.encode('ascii'))
        # Replace each complete file on the same volume. Restore the previous ZIP if the digest is locked.
        previous = stage / 'previous.zip'
        if archive.exists():
            copyfile(archive, previous)
        (stage / ZIP).replace(archive)
        try:
            (stage / CHECKSUM).replace(checksum)
        except OSError:
            if previous.exists():
                previous.replace(archive)
            else:
                archive.unlink()
            raise
    return digest


if __name__ == '__main__':
    print(f'{len(FILES)} files, {ZIP}, SHA-256 {package(ROOT)}')
