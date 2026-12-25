"""Windows installer and offline MCP health check. Python standard library only."""
from __future__ import annotations

import json
from hashlib import sha256
import re
from contextlib import contextmanager
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
NAME = 'codex-tool-radar'
MARKET = 'jiayang-tool-radar'
PLUGIN = NAME + '@' + MARKET
REPOSITORY = 'https://github.com/JiaYang-BUAA/codex-tool-radar.git'
RUNTIME_FILES = (
    '.mcp.json', '.codex-plugin/plugin.json', 'README.md', 'THIRD_PARTY_NOTICES.txt',
    'assets/radar.svg', 'docs/SCHEDULING.md', 'skills/tool-radar/SKILL.md',
    'scripts/radar.py', 'scripts/server.py', 'ui/app.html',
    *('radar/' + module + '.py' for module in (
        '__init__ ai_diagnosis workflow_evidence api_transport batches cli diagnostics discovery efficiency gh_quota github history identity installed interests inventory projects '
        'key_store model_config model_recommend pricing rec_history recommend retry scheduler '
        'releases self_update server state update_run updates usage'
    ).split()),
)

class InstallError(Exception):
    pass


def read(path):
    if not path.is_file():
        raise InstallError(f'缺少 {path.name}。请完整解压 ZIP，保留 .agents 和 .codex-plugin 等目录。')
    return json.loads(path.read_text(encoding='utf-8-sig'))


def command(args, *, timeout=25, **options):
    return subprocess.run(args, capture_output=True, encoding='utf-8', errors='replace',
                          timeout=timeout, **options)


def find_cli():
    candidates = [os.environ.get('CODEX_APP_RUNTIME_CLI_PATH')]
    shell = Path(os.environ.get('SystemRoot', r'C:\Windows')) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
    if not candidates[0] or not Path(candidates[0]).is_file():
        try:
            answer = command([shell, '-NoProfile', '-NonInteractive', '-Command',
                              '[Console]::OutputEncoding=[Text.Encoding]::UTF8; '
                              '(Get-AppxPackage -Name OpenAI.Codex).InstallLocation'], timeout=8)
            app = Path(answer.stdout.lstrip('\ufeff').strip())
            if app.is_absolute():
                candidates.append(app/'app/resources/codex.exe')
        except (OSError, subprocess.TimeoutExpired):
            pass
    for folder in os.get_exec_path():
        if Path(folder).is_absolute():
            candidates.extend(Path(folder)/name for name in ('codex.exe', 'codex.cmd'))
    for candidate in candidates:
        if not candidate:
            continue
        path = Path(candidate)
        if not path.is_absolute() or not path.is_file():
            continue
        try:
            if command([path, 'plugin', 'list', '--help'], timeout=10).returncode == 0:
                return path
        except (OSError, subprocess.TimeoutExpired):
            continue
    raise InstallError('未找到支持 codex plugin 的 CLI。请更新 Codex 桌面端或安装新版 CLI，再打开新终端。')


def plugin(cli, *args):
    result = command([cli, 'plugin', *args, '--json'], timeout=150)
    if result.returncode:
        if args[0] == 'marketplace':
            raise InstallError('无法注册或刷新插件源。请核对原安装来源、目录权限或 GitHub 连接。'
                               '可用 codex plugin marketplace list --json 核对来源。')
        raise InstallError(f'codex plugin {args[0]} 失败，请检查 CLI 版本、目录权限和工作区策略。')
    try:
        return json.loads(result.stdout.lstrip('\ufeff'))
    except ValueError:
        raise InstallError('CLI 未返回可读的 JSON，请更新支持 codex plugin 的 Codex CLI。') from None


def installed(cli, market=MARKET):
    data = plugin(cli, 'list', '--marketplace', market)
    return next((p for p in data['installed'] if p['name'] == NAME), None)


def check_source(root):
    metadata = read(root/'.agents/plugins/marketplace.json')
    entries = metadata['plugins']
    if (metadata['name'] != MARKET or len(entries) != 1 or entries[0]['name'] != NAME
            or entries[0]['source'] != {'source': 'local', 'path': './plugins/' + NAME}):
        raise InstallError('插件源清单与工具雷达不匹配。请重新下载完整安装包。')
    folder = root/'plugins'/NAME
    for item in RUNTIME_FILES:
        path = folder/item
        if not path.is_file() or not path.resolve().is_relative_to(folder.resolve()):
            raise InstallError(f'安装包不完整，缺少或无法使用 {item}。请重新解压。')
    return read(folder/'.codex-plugin/plugin.json')['version']


def probe(folder, version, *, portable=False):
    """Start the exact stdio entry point in a disposable home. No jobs or model requests."""
    config = read(folder/'.mcp.json')['mcpServers']['tool-radar']
    executable = sys.executable if portable else config['command']
    if config.get('cwd') != '.' or config['args'] != ['-I','-S','-B','-X','utf8','./scripts/server.py']:
        raise InstallError('启动配置不匹配。请检查插件版本或重新解压完整安装包。')
    if executable == 'python':
        executable = shutil.which('python.exe')
        if not executable:
            raise InstallError('此来源需要 PATH 中的 python 3.11+。请检查 python --version，或选择 ZIP 安装。')
    if (not Path(executable).is_absolute() or not Path(executable).is_file()
            or not re.fullmatch(r'python(?:3(?:\.\d+)?)?t?\.exe', Path(executable).name, re.I)):
        raise InstallError('找不到插件配置的 Python。请重新运行 install.cmd 绑定当前 Python 3.11+。')
    # Pre-1.0.1 hosts advertise a versioned URL. New builds must also serve it
    # for desktop sessions and updaters that cached the previous protocol.
    uris = [f'ui://tool-radar/{version}/app.html']
    hot = numeric_version(version) >= (1, 0, 1)
    if hot:
        uris.insert(0, 'ui://tool-radar/app.html')
    calls = [
        ('initialize', {'protocolVersion':'2025-06-18', 'capabilities':{},
                        'clientInfo':{'name':'tool-radar-check','version':'1'}}),
        ('tools/list', {}),
        *(('resources/read', {'uri':uri}) for uri in uris),
        ('tools/call', {'name':'radar_snapshot', 'arguments':{}}),
    ]
    payload = ''.join(json.dumps(dict(jsonrpc='2.0', id=i, method=method, params=params)) + '\n'
                      for i, (method, params) in enumerate(calls))
    with tempfile.TemporaryDirectory(prefix='tool-radar-check-') as home:
        environment = {k:v for k,v in os.environ.items() if k.upper() in
                       ('SYSTEMROOT','WINDIR','TEMP','TMP','COMSPEC','PATH','PATHEXT','LOCALAPPDATA','APPDATA')}
        environment.update(CODEX_HOME=home, HOME=home, USERPROFILE=home)
        result = command([executable, *config['args']], cwd=folder, env=environment, input=payload)
    try:
        replies = [json.loads(line) for line in result.stdout.splitlines()]
        info, tools, *pages, snapshot = [row['result'] for row in replies]
        html = pages[0]['contents'][0]['text']
        valid = (result.returncode == 0 and info['serverInfo']['version'] == version
                 and any(t['name'] == 'radar_open' and t['_meta']['ui']['resourceUri'] == uris[0] for t in tools['tools'])
                 and len(pages) == len(uris)
                 and all(page['contents'][0]['uri'] == uri and page['contents'][0]['text'] == html
                         for uri, page in zip(uris, pages))
                 and 'data-tab="workspace"' in html and 'data-tab="settings"' in html
                 and (not hot or (f'<span id="version">工具雷达 {version}</span>' in html
                                  and snapshot['structuredContent']['version'] == version))
                 and isinstance(snapshot['structuredContent']['settings'], dict))
    except (KeyError, IndexError, TypeError, ValueError):
        valid = False
    if not valid:
        raise InstallError('MCP 启动或页面自检失败。请核对 Python 3.11+、安装版本和完整的 ui/app.html。')


def write_file(path, data):
    if path.is_file() and path.read_bytes() == data:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    f = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    tmp = Path(f.name)
    try:
        with f:
            f.write(data)
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def numeric_version(text):
    if not isinstance(text, str) or not re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+', text):
        raise InstallError('无法确认当前版本，停止升级。请核对插件来源。')
    return tuple(map(int, text.split('.')))


def require_path_python():
    exe = shutil.which('python.exe')
    if not exe or command([exe, '-I', '-B', '-S', '-c',
                           'import sys; sys.exit(sys.version_info < (3,11))']).returncode:
        raise InstallError('此来源需要 PATH 上的 Python 3.11+。请核对 python --version，或选择 ZIP 安装。')


@contextmanager
def stage(home, version):
    """Pin the tested interpreter in a managed copy, never in the repository or ZIP."""
    target = home/'tool-radar-source'
    marker = target/'.managed-by-tool-radar'
    if target.exists() and (not marker.is_file() or marker.read_bytes() != MARKET.encode()):
        raise InstallError('tool-radar-source 已存在且不属于安装器。请先核实目录来源。')
    files = ['.agents/plugins/marketplace.json'] + ['plugins/' + NAME + '/' + p for p in RUNTIME_FILES]
    for rel in [*files, marker.name]:
        if (target/rel).resolve() != home.resolve()/target.name/rel:
            raise InstallError('安装目录包含重定向路径，已停止。请选择普通本地目录。')
    files.insert(0, marker.name)
    content = {marker.name: MARKET.encode()}
    for rel in files[1:]:
        data = (ROOT/rel).read_bytes()
        if rel.endswith('/.mcp.json'):
            config = json.loads(data)
            config['mcpServers']['tool-radar']['command'] = sys.executable
            data = json.dumps(config, ensure_ascii=False, indent=2).encode('utf8')
        content[rel] = data

    receipt = '.codex-tool-radar-files.json'
    if (target/receipt).resolve() != home.resolve()/target.name/receipt:
        raise InstallError('安装标记路径已重定向，已停止。')
    prefix = 'plugins/' + NAME + '/'
    content[receipt] = json.dumps({rel[len(prefix):]:sha256(data).hexdigest()
                                    for rel,data in content.items() if rel.startswith(prefix)}).encode()
    # Build and start a complete copy before touching the registered source.
    with tempfile.TemporaryDirectory(dir=home, prefix='.radar-') as temp:
        for rel, data in content.items():
            write_file(Path(temp)/rel, data)
        probe(Path(temp)/'plugins'/NAME, version)

    # Preserve any unrelated files and roll back changes if registration fails.
    undo = []
    try:
        for rel, data in content.items():
            path = target/rel
            old = path.read_bytes() if path.is_file() else None
            if old != data:
                write_file(path, data)
                undo.append((path, old))
        yield target
    except BaseException:
        for path, old in reversed(undo):
            if old is not None:
                write_file(path, old)
            elif path != marker:
                path.unlink(missing_ok=True)
        raise


def verify_installed(home, record, expected=None):
    if not record or not record.get('enabled'):
        raise InstallError('找不到已启用的工具雷达。请检查插件来源、启用状态和工作区策略。')
    version = record['version']
    if expected and expected != version:
        raise InstallError(f'安装后读到 {version}，预期 {expected}。请核对来源并从新版目录重新安装。')
    numeric_version(version)
    folder = home/'plugins/cache'/record['marketplaceName']/NAME/version
    probe(folder, version)
    print(f'[OK] {NAME} {version} 已启用。MCP 握手、工作台、设置页和空白用户快照正常。')


def check_schedule(home):
    schedule = home/'tool-radar/schedule-info.json'
    if schedule.exists() and read(schedule).get('registered'):
        raise InstallError('请先在工具雷达设置中关闭推荐周期、更新检查周期和工具雷达自动更新，等自动保存完成后再升级或卸载。')


def manage(action, github=False):
    if os.name != 'nt' or sys.version_info < (3, 11):
        raise InstallError('请使用 Windows 和 Python 3.11+。')
    home = Path(os.environ.get('CODEX_HOME') or Path.home()/'.codex')
    if not home.is_absolute():
        raise InstallError('CODEX_HOME 需要使用绝对路径。')
    home = home.resolve()
    if github and action != 'Install':
        raise InstallError('--github 只适用于首次安装。')
    if not home.is_dir():
        if action == 'Install':
            home.mkdir(parents=True, exist_ok=True)
        elif action == 'Check':
            print('尚未初始化 Codex 用户目录。请先在桌面端打开本地会话。')
            probe(ROOT/'plugins'/NAME, check_source(ROOT), portable=True)
            print('[OK] 安装包启动自检通过。')
            return
        else:
            raise InstallError('找不到 Codex 用户目录，无法更新或卸载。')
    cli = find_cli()
    current = installed(cli)
    print(f'[OK] Python {sys.version.split()[0]} / {command([cli, "--version"]).stdout.strip()}')
    if action == 'Uninstall':
        if current:
            check_schedule(home)
            plugin(cli, 'remove', PLUGIN)
            if installed(cli):
                raise InstallError('未能卸载，请检查插件管理页。')
            print('已卸载独立版。保留插件来源、历史和设置。')
        else:
            print('未安装独立版，无需卸载。')
        return
    if action == 'Update' and not current:
        raise InstallError('未安装独立版。请先运行 install.cmd。')
    if current and not current.get('enabled'):
        raise InstallError('独立版已停用。请先在桌面端确认是否启用。')
    for market in ('jiayang-local','jiayang-plugins'):
        other = installed(cli, market)
        if other and other.get('enabled'):
            if action == 'Check' and not current:
                print(f'当前使用 {market} 来源。')
                verify_installed(home, other)
                return
            raise InstallError(f'已有 {NAME}@{market} 启用，请按 README 的迁移说明处理，避免重复启动。')

    flags = ['--no-daemon', '-a', 'never', 'exec', '--ignore-user-config', '--ignore-rules',
             '--ephemeral', '--skip-git-repo-check', '--sandbox', 'read-only', '--help']
    if command([cli, *flags]).returncode != 0:
        print('[提示] 此 CLI 缺少模型分析所需的隔离选项，请更新 Codex 或先关闭 AI 分析。')
    if not Path(sys.executable).with_name('pythonw.exe').is_file():
        print('[提示] 当前 Python 缺少 pythonw.exe，手动功能可用，定时检查需要完整的 Python 安装。')
    if action == 'Check':
        if current:
            verify_installed(home, current)
        else:
            version = check_source(ROOT)
            probe(ROOT/'plugins'/NAME, version, portable=True)
            print(f'[OK] 安装包 {version} 启动自检通过。尚未安装，请双击 install.cmd。')
        return
    if current:
        check_schedule(home)
        original = current['marketplaceSource']
        if original['sourceType'] == 'local':
            root = Path(original['source'].removeprefix('\\\\?\\')).resolve()
            if github or root not in ((home/'tool-radar-source').resolve(), ROOT):
                raise InstallError('已有本地来源。旧版 ZIP 请覆盖解压到原目录后运行 update.cmd。切换来源请先参考 README。')
        else:
            url = original['source'].removesuffix('.git').replace('git@github.com:', 'https://github.com/')
            if url not in (REPOSITORY.removesuffix('.git'), 'JiaYang-BUAA/codex-tool-radar'):
                raise InstallError('无法确认 GitHub 来源，已停止。请核对插件市场。')
            if action == 'Install' and not github:
                raise InstallError('已使用 GitHub 来源，请运行 update.cmd 更新，不要混装 ZIP 来源。')
            github = True

    def activate(expected=None):
        result = plugin(cli, 'add', PLUGIN)
        verify_installed(home, installed(cli), expected or result['version'])

    if github:
        require_path_python()
        if not shutil.which('git'):
            raise InstallError('Git 来源需要 Git，建议改用默认 ZIP 安装。')
        if current:
            plugin(cli, 'marketplace', 'upgrade', MARKET)
        else:
            added = plugin(cli, 'marketplace', 'add', REPOSITORY)
            if added.get('marketplaceName') != MARKET:
                raise InstallError('Git 插件源名称不匹配。')
        activate()
    else:
        expected = check_source(ROOT)
        if current and numeric_version(expected) < numeric_version(current['version']):
            raise InstallError('已安装的版本更高。请使用最新 ZIP，避免意外降级。')
        probe(ROOT/'plugins'/NAME, expected, portable=True)
        print(f'[OK] 安装包 {expected} 启动自检通过。')
        # Older ZIP releases registered the extraction directory directly.
        if current and root == ROOT:
            require_path_python()
            probe(ROOT/'plugins'/NAME, expected)
            print('[提示] 沿用旧版 ZIP 来源，请保留原解压目录。')
            activate(expected)
        else:
            with stage(home, expected) as source:
                if not current:
                    result = plugin(cli, 'marketplace', 'add', str(source))
                    if result.get('marketplaceName') != MARKET:
                        raise InstallError('插件市场名称不匹配。')
                activate(expected)
    print('请从左侧打开「工具雷达」，核对标题旁的版本号。若仍显示旧界面，请右键左侧「工具雷达」，选择「刷新」。')


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=['Install','Check','Update','Uninstall'])
    parser.add_argument('--github', action='store_true')
    args = parser.parse_args()
    try:
        manage(args.action, args.github)
    except InstallError as exc:
        print('[失败]', exc)
        sys.exit(1)
    except subprocess.TimeoutExpired:
        print('[失败] 等待 CLI 或本地服务超时。请检查 Codex 版本、Git 来源的网络连接或本地安全策略。')
        sys.exit(1)
    except (OSError, ValueError, KeyError, TypeError, IndexError) as exc:
        print('[失败]', type(exc).__name__, '请检查目录读写权限、安装包完整性及 Codex 版本。')
        sys.exit(1)
