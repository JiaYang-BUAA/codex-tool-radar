"""Package the Windows marketplace using an explicit runtime allowlist."""
from hashlib import sha256
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED
import json

root = Path(__file__).resolve().parents[1]
out = root / 'out'
out.mkdir(exist_ok=True)
archive = out / 'codex-tool-radar-Windows.zip'
files = [
    '.agents/plugins/marketplace.json', 'README.md', 'README.en.md', 'CHANGELOG.md',
    'DEVELOPMENT.md', 'docs/USAGE.md', 'docs/images/radar.png',
    'install.ps1', 'update.ps1', 'uninstall.ps1', 'scripts/manage.ps1',
]
common = ['.mcp.json', '.codex-plugin/plugin.json', 'README.md', 'THIRD_PARTY_NOTICES.txt']
specific = ['assets/radar.svg', 'docs/SCHEDULING.md', 'skills/tool-radar/SKILL.md',
         'scripts/radar.py', 'scripts/server.py', 'ui/app.html']
specific += ['radar/' + module + '.py' for module in
          '__init__ cli discovery github history interests inventory key_store model_config model_recommend rec_history recommend retry scheduler server state updates'.split()]
folder = 'plugins/codex-tool-radar/'
config = json.loads((root / folder / '.mcp.json').read_text(encoding='utf-8'))
if [s['command'] for s in config['mcpServers'].values()] != ['python']:
    raise ValueError('Expected a portable python command')
files += [folder + item for item in common + specific]

with ZipFile(archive, 'w', ZIP_DEFLATED, compresslevel=9) as bundle:
    for item in sorted(files):
        path = root / item
        if not path.resolve().is_relative_to(root) or not path.is_file() or path.is_symlink():
            raise ValueError(item)
        bundle.write(path, 'codex-tool-radar/' + item)
with ZipFile(archive) as bundle:
    if len(bundle.namelist()) != len(files) or bundle.testzip() is not None:
        raise RuntimeError('Archive verification failed')
digest = sha256(archive.read_bytes()).hexdigest()
(out / 'SHA256SUMS.txt').write_text(f'{digest}  {archive.name}\n', encoding='ascii', newline='\n')
print(f'{len(files)} files, {archive.name}, SHA-256 {digest}')
