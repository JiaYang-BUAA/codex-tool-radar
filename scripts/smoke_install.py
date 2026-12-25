"""Exercise the actual ZIP and Codex CLI in a fresh Windows CODEX_HOME, without AI calls."""
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
from zipfile import ZipFile

from verify_runtime import NAME, ROOT, MARKET, command, find_cli, probe


def smoke():
    if os.name != 'nt':
        raise SystemExit('Windows required')
    executable = find_cli()
    windows = Path(os.environ['SystemRoot'])
    system = windows/'System32'
    ps = shutil.which('pwsh.exe')
    with tempfile.TemporaryDirectory(prefix='radar-test-') as temp:
        root = Path(temp)
        home = root/'新用户 [A] & B'
        original = root/'下载 & 解压 [1]'
        env = {k:v for k,v in os.environ.items() if k.upper() in
               ('OS','SYSTEMROOT','WINDIR','TEMP','TMP','COMSPEC','PATHEXT','APPDATA','LOCALAPPDATA','USERPROFILE')}
        # An all-users Python launcher may live in the Windows directory on
        # hosted runners. Test the missing-interpreter path without that fallback.
        env.update(CODEX_HOME=str(home), CODEX_APP_RUNTIME_CLI_PATH=str(executable),
                   TOOL_RADAR_NO_PAUSE='1', PATH=str(root))
        with ZipFile(ROOT/'out'/(NAME+'-Windows.zip')) as archive:
            archive.extractall(original)
        package = original/NAME
        version = json.loads((package/'plugins'/NAME/'.codex-plugin/plugin.json').read_bytes())['version']

        def run(action, *, good=True, powershell=False):
            args = [ps,'-NoProfile','-File',package/(action+'.ps1')] if powershell and ps else [
                system/'cmd.exe','/d','/c',action+'.cmd']
            result = command(args, cwd=package, env=env, timeout=55)
            if (result.returncode == 0) != good:
                raise RuntimeError(f'{action}: {result.returncode} {result.stdout} {result.stderr}')
            print(f'  {action}:', 'OK' if good else 'expected refusal')
            return result

        def listing():
            report = command([executable, 'plugin', 'list', '--marketplace', MARKET, '--json'],
                             env=env, cwd=root)
            assert report.returncode == 0
            return json.loads(report.stdout)['installed']

        missing = run('install', good=False)
        assert 'Python 3.11+ is required' in missing.stdout, (missing.stdout, missing.stderr)
        assert not home.exists()
        # Hide Git, npm, pwsh and other interpreters. Only the chosen Python is on PATH.
        env['PATH'] = str(Path(sys.executable).parent)
        run('install')
        active, = listing()
        assert active['enabled'] and active['version'] == version
        folder = home/'plugins/cache'/MARKET/NAME/version
        config = json.loads((folder/'.mcp.json').read_bytes())['mcpServers']['tool-radar']
        assert Path(config['command']).resolve() == Path(sys.executable).resolve()
        assert not (folder/'ui/node_modules').exists()
        # The download directory can disappear without breaking the managed source or cache.
        assert original.resolve().parent == root.resolve()
        moved = root/'重新下载'
        original.rename(moved)
        package = moved/NAME
        probe(folder, version)
        probe(home/'tool-radar-source/plugins'/NAME, version)
        run('check')
        state = home/'tool-radar'
        state.mkdir(exist_ok=True)
        settings = state/'settings.json'
        settings.write_bytes(b'{"use_codex_model":false,"recommendation_count":11}')
        original_data = settings.read_bytes()
        schedule = state/'schedule-info.json'
        schedule.write_bytes(b'{"registered":true}')
        run('update', good=False)
        run('uninstall', good=False)
        assert listing()[0]['enabled']
        schedule.write_bytes(b'{"registered":false}')
        run('update')
        if ps:
            run('check', powershell=True)
        run('uninstall')
        assert not listing() and settings.read_bytes() == original_data
        py = shutil.which('py.exe')
        if py:
            env['PATH'] = os.pathsep.join(map(str, [system,windows,Path(py).parent]))
            run('install')
            run('check', powershell=True)
            run('uninstall')
            assert not listing() and settings.read_bytes() == original_data
        print(f'PASS: ZIP {version} Windows lifecycle, isolated settings and schedule guard.')


if __name__ == '__main__':
    smoke()
