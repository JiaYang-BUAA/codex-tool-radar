"""Persistent per-user Windows schedule and serialized report execution."""
from __future__ import annotations
from contextlib import contextmanager
from datetime import datetime, timezone
import base64
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

from .model_config import (MESSAGES, MODEL_DEFAULTS, PLANNING_FIELDS, RUN_TIMEOUT, ModelError,
                           key_path, model_options, planning_overrides, validate_min_stars, without_api_credentials)
from .rec_history import windows
from . import retry, diagnostics
from .state import _replace, atomic_json, read_json

INTERVALS = (0, 6, 12, 24, 72, 168)
ACTIONS = ('context', 'inventory', 'discover', 'updates', 'recommend', 'diagnose')
# One extended model call plus local collection and worker startup.
DIAGNOSIS_TIMEOUT = 10 * 60


class BusyError(RuntimeError):
    pass


def now():
    return datetime.now(timezone.utc)


@contextmanager
def process_lock(path):
    """OS-released byte lock: process crashes do not leave an active stale lock."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = path.open('a+b')
    try:
        handle.seek(0, 2)
        if handle.tell() == 0:
            handle.write(b'0'); handle.flush()
        handle.seek(0)
        try:
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except (OSError, BlockingIOError):
            raise BusyError('Another tool radar operation is running') from None
        try:
            yield
        finally:
            handle.seek(0)
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    finally:
        handle.close()


def installed_market(home, root):
    from . import __version__
    from .self_update import MARKETS
    if root is None or os.name != 'nt':
        return None
    path = Path(root).resolve()
    market = path.parent.parent.name
    if market in MARKETS and path == Path(home).resolve()/'plugins/cache'/market/'codex-tool-radar'/__version__:
        return market
    return None


def load_settings(home, *, warnings=None, catalog=None, root=None):
    recovery = []
    data = read_json(Path(home)/'tool-radar'/'settings.json', None, warnings=recovery)
    # Before 0.12.4 an omitted switch meant OFF. Only a genuinely new installed
    # panel proposes the default. CLI ticks always use committed preferences.
    if data is None:
        data = {'auto_update': root is not None and bool(installed_market(home, root)), 'repeat_days':-2}
    settings = {key: value if type(value := data.get(key, 0)) is int and value in INTERVALS else 0
                for key in ('recommend_hours', 'updates_hours')}
    # A legacy scheduled check with no explicit choice must not start using credits.
    settings['use_codex_model'] = data.get('use_codex_model', not settings['recommend_hours']) is True
    settings.update(model_options(data, home, strict=False, catalog=catalog))
    settings.update(planning_overrides(data, home, strict=False, catalog=catalog))
    settings['auto_update'] = not recovery and data.get('auto_update') is True
    settings['notify_recommendations'] = not recovery and data.get('notify_recommendations', True) is True
    settings.update(windows(data))
    settings['min_stars'] = validate_min_stars(data.get('min_stars', 0))
    count = data.get('recommendation_count', 8)
    settings['recommendation_count'] = count if type(count) is int and 1 <= count <= 30 else 8
    if recovery:
        # Old preferences cannot authorize new model usage or background checks.
        settings.update(recommend_hours=0, updates_hours=0, use_codex_model=False)
        if warnings is not None:
            warnings.extend(recovery)
            warnings.append('定时检查与模型推荐已暂停，请核对设置后重新保存。')
    return settings


def task_name(home):
    digest = hashlib.sha256(str(Path(home).resolve()).casefold().encode()).hexdigest()[:12]
    return 'CodexToolRadar-' + digest


def _task_target(home, root):
    # Compare registration targets without exposing local paths in the dashboard.
    parts = [task_name(home), str(Path(root).resolve()),
             str(Path(sys.executable).with_name('pythonw.exe').resolve())]
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()


def configure_windows_task(home, root, enabled, runner=subprocess.run):
    if os.name != 'nt':
        if enabled: raise RuntimeError('Persistent scheduling is supported on Windows only')
        return {'registered': False, 'platform': os.name}
    executable = Path(sys.executable).with_name('pythonw.exe')
    if enabled and not executable.is_file():
        raise RuntimeError('pythonw.exe required for hidden scheduled execution')
    import shutil
    shell = shutil.which('pwsh')
    if not shell:
        builtin = Path(os.environ.get('SystemRoot', ''))/'System32/WindowsPowerShell/v1.0/powershell.exe'
        if not builtin.is_absolute() or not builtin.is_file():
            raise RuntimeError('Windows PowerShell or PowerShell 7 is required for scheduled execution')
        shell = str(builtin)
    name = task_name(home)
    env = without_api_credentials()
    env['RADAR_TASK_NAME'] = name
    if enabled:
        # Keep paths out of PowerShell source, including spaces, apostrophes and smart quotes.
        env['RADAR_TASK_EXE'] = str(executable)
        env['RADAR_TASK_CWD'] = str(root)
        env['RADAR_TASK_ARGS'] = subprocess.list2cmdline([str(Path(root)/'scripts'/'radar.py'), '--home', str(Path(home)), 'schedule-tick'])
        script = """$ErrorActionPreference = 'Stop'
$action = New-ScheduledTaskAction -Execute $env:RADAR_TASK_EXE -Argument $env:RADAR_TASK_ARGS -WorkingDirectory $env:RADAR_TASK_CWD
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 15)
$principal = New-ScheduledTaskPrincipal -UserId ([System.Security.Principal.WindowsIdentity]::GetCurrent().Name) -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Minutes 30) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -Hidden
Register-ScheduledTask -TaskName $env:RADAR_TASK_NAME -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Force | Out-Null
$task = Get-ScheduledTask -TaskName $env:RADAR_TASK_NAME
if ($task.State -eq 'Disabled') { throw 'Task disabled' }
"""
    else:
        script = """$ErrorActionPreference = 'Stop'
$task = Get-ScheduledTask -TaskName $env:RADAR_TASK_NAME -ErrorAction SilentlyContinue
if ($null -ne $task) { Unregister-ScheduledTask -TaskName $env:RADAR_TASK_NAME -Confirm:$false }
exit 0
"""
    encoded = base64.b64encode(script.encode('utf-16le')).decode()
    result = runner([shell, '-NoProfile', '-NonInteractive', '-EncodedCommand', encoded],
                    capture_output=True, env=env, timeout=30, creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode: raise RuntimeError('Could not configure Windows scheduled task')
    return {'registered': enabled, 'task_name': name, 'poll_minutes': 15,
            'condition': '当前 Windows 用户已登录、电脑未关机，联网操作需要网络；休眠恢复后补查，不唤醒电脑。',
            'registered_at': now().isoformat()}


def stale_service(home, root, info):
    """An old open window must never redirect the schedule to a retired runtime."""
    from . import __version__
    if not isinstance(info,dict):
        return False
    market, version = info.get('market'), info.get('active_version')
    if market not in ('jiayang-local','jiayang-tool-radar') or not isinstance(version,str):
        return False
    cached = Path(home).resolve()/'plugins/cache'/market/'codex-tool-radar'
    if Path(root).resolve() != cached/__version__:
        return False
    try:
        return (len(version.split('.')) == 3 and version != __version__ and
                (tuple(map(int,version.split('.'))) > tuple(map(int,__version__.split('.')))
                 or not (Path(root)/'scripts/radar.py').is_file()))
    except ValueError:
        return False


def needs_update_setup(home, root, settings, info):
    return bool(settings and settings.get('auto_update') and installed_market(home, root)
                and not stale_service(home, root, info)
                and (not info.get('registered') or info.get('target') != _task_target(home, root)))


def save_settings(home, root, recommend_hours, updates_hours, configure=None, use_codex_model=None, recommendation_count=None, min_stars=None, sealed_key=None, work_days=None, repeat_days=None, auto_update=None, _sync_updates=False, notify_recommendations=None, **model_fields):
    planning_keys = {key for pair in PLANNING_FIELDS.values() for key in pair}
    if set(model_fields) - set(MODEL_DEFAULTS) - planning_keys:
        raise ValueError('Unknown model preference')
    values = {'recommend_hours': recommend_hours, 'updates_hours': updates_hours}
    if any(type(v) is not int or v not in INTERVALS for v in values.values()):
        raise ValueError('Unsupported interval')
    if notify_recommendations is not None and type(notify_recommendations) is not bool:
        raise ValueError('Invalid notification preference')
    if auto_update is not None and type(auto_update) is not bool:
        raise ValueError('Invalid self-update setting')
    if use_codex_model is not None and type(use_codex_model) is not bool:
        raise ValueError('Model setting must be a boolean')
    if recommendation_count is not None and (type(recommendation_count) is not int or not 1 <= recommendation_count <= 30):
        raise ValueError('Recommendation count must be an integer from 1 to 30')
    state = Path(home)/'tool-radar'
    with process_lock(state/'settings.lock'):
        try:
            previous = load_settings(home, root=root if _sync_updates else None)
        except ValueError:
            # Only a complete, explicit replacement can repair lost settings.
            if use_codex_model is None or recommendation_count is None:
                raise
            previous = {}
        if _sync_updates:
            # Never apply the settings from a stale panel over a newer user's choice.
            info = read_json(state/'schedule-info.json', {})
            if not needs_update_setup(home, root, previous, info):
                return {'settings': previous, 'scheduler': info}
            recommend_hours, updates_hours = previous['recommend_hours'], previous['updates_hours']
            values.update(recommend_hours=recommend_hours, updates_hours=updates_hours)
        values.update(model_options(previous | model_fields, home, strict='reasoning_effort' in model_fields))
        # An old UI or a change to unrelated settings must preserve both providers.
        values.update({k:previous[k] for k in planning_keys if k in previous and k not in model_fields})
        values.update(planning_overrides(model_fields, home))
        values['auto_update'] = previous.get('auto_update', False) if auto_update is None else auto_update
        values['notify_recommendations'] = (previous.get('notify_recommendations', True)
                                            if notify_recommendations is None else notify_recommendations)
        periods = {'work_days':work_days, 'repeat_days':repeat_days}
        values.update(windows(previous | {k:v for k,v in periods.items() if v is not None}))
        values['min_stars'] = validate_min_stars(previous.get('min_stars', 0) if min_stars is None else min_stars)
        values['use_codex_model'] = previous['use_codex_model'] if use_codex_model is None else use_codex_model
        values['recommendation_count'] = previous['recommendation_count'] if recommendation_count is None else recommendation_count
        # None keeps the stored key, an empty byte string removes it.
        path = key_path(home)
        if sealed_key is not None:
            if not isinstance(sealed_key, bytes) or not values['use_codex_model'] or values['model_provider'] != 'openai':
                raise ValueError('Key changes require OpenAI API mode')
            try:
                old_key = path.read_bytes()
            except FileNotFoundError:
                old_key = None
        # An ordinary edit must not restart the 15-minute trigger on every autosave.
        info_path = state/'schedule-info.json'
        recovery = []
        try:
            # A fresh profile has no task. Ordinary edits need no shell or scheduler access.
            info = read_json(info_path, {'registered': False}, warnings=recovery)
        except (ValueError, OSError):
            info = {}
        if stale_service(home, root, info):
            raise BusyError('工具雷达已升级，请右键左侧「工具雷达」，选择「刷新」后再保存设置。')
        enabled = bool(recommend_hours or updates_hours or values.get('auto_update'))
        was_enabled = info.get('registered') is True
        target = _task_target(home, root) if enabled or was_enabled else None
        update_task = (previous.get('recommend_hours') != recommend_hours
                       or previous.get('updates_hours') != updates_hours
                       or not isinstance(info, dict) or info.get('registered') is not enabled or bool(recovery)
                       or (enabled and info.get('target') != target))

        def register(active):
            result = (configure or configure_windows_task)(home, root, active)
            market = installed_market(home, root)
            if market:
                from . import __version__
                result = {**result, 'active_version':__version__, 'market':market}
            elif 'active_version' in info:
                result = {**result, 'active_version':info['active_version'], 'market':info.get('market')}
            return {**result, 'target': target} if active else result

        if update_task:
            info = register(enabled)
        try:
            # Settings are the commit point. A tick can use only saved choices.
            if update_task:
                atomic_json(info_path, info)
            if sealed_key is not None:
                if sealed_key:
                    _replace(path, sealed_key)
                else:
                    path.unlink(missing_ok=True)
            try:
                if not _sync_updates:
                    atomic_json(state/'settings.json', values)
                elif not (state/'settings.json').exists():
                    # Keep other defaults dynamic, e.g. the Codex model catalog.
                    atomic_json(state/'settings.json', {'auto_update': True, 'repeat_days':previous['repeat_days']})
            except (OSError, ValueError):
                if sealed_key is not None:
                    if old_key is None:
                        path.unlink(missing_ok=True)
                    else:
                        _replace(path, old_key)
                raise
        except (OSError, ValueError):
            if update_task:
                restored = register(was_enabled)
                atomic_json(info_path, restored)
            raise
    return {'settings': values, 'scheduler': info}


def _read_runs(state, instant):
    """Repair the ledger under run.lock and defer uncertain automatic attempts."""
    path = state/'schedule-runs.json'
    recovery = []
    try:
        runs = read_json(path, {}, warnings=recovery)
    except ValueError:
        runs = {}
        recovery.append('Invalid execution history')

    changed = False
    for action in ('recommend', 'updates'):
        entry = runs.get(action)
        if not recovery and action not in runs:
            continue
        if not recovery and isinstance(entry, dict):
            try:
                prior = datetime.fromisoformat(entry.get('deferred_at') or entry.get('started_at'))
                if prior.tzinfo is not None:
                    continue
            except (TypeError, ValueError):
                pass
        # A missing or older backup may predate a paid attempt. Wait one full
        # interval from recovery, without inventing a successful check.
        runs[action] = dict(entry) if isinstance(entry, dict) else {}
        runs[action]['deferred_at'] = instant.isoformat()
        changed = True
    if changed:
        atomic_json(path, runs)
    return runs


# One receipt shared by all open workspaces and the independent scheduled task.
# It contains only the opaque run ID, never recommendations or user activity.
def acknowledge_recommendation(state, run_id):
    if not retry.valid_id(run_id):
        raise ValueError('Invalid run ID')
    run = read_json(state/'schedule-runs.json', {}).get('recommend', {})
    if run.get('run_id') != run_id or run.get('status') not in ('completed', 'partial', 'failed'):
        return False
    atomic_json(state/'notification-seen.json', {'run_id': run_id}, backup=False)
    return True


def _notice_enabled(state):
    warnings = []
    data = read_json(state/'settings.json', {}, warnings=warnings)
    return not warnings and data.get('notify_recommendations', True) is True


def _notice_message(run, report):
    if run['status'] == 'failed':
        return '推荐生成失败', '打开工具雷达查看原因或重试。'
    stats = report.get('search_stats') or {}
    candidates = report.get('candidates')
    if (run['status'] == 'partial' or report.get('partial_error') or stats.get('ranking_fallback')
            or not isinstance(candidates, list) or (not candidates and report.get('errors'))):
        return '推荐未完整生成', '打开工具雷达查看进度和可用结果。'
    if stats.get('batch_empty'):
        return '本批没有新项目', '已保留上一批推荐。'
    if not candidates:
        return '推荐已完成', '本次没有符合条件的项目。'
    return '推荐已生成', f'共 {len(candidates)} 个推荐项目，打开工作台查看。'


def _queue_notice(home, root, run, report, scheduled):
    # Delivery is best effort. Even a broken desktop must never fail a saved
    # recommendation, block the run lock, or cause a second paid request.
    try:
        script = root/'scripts'/'radar.py'
        if os.name != 'nt' or not script.is_file() or not _notice_enabled(home/'tool-radar'):
            return
        title, message = _notice_message(run, report)
        # A scheduled job can finish between two idle 30 s snapshots. Active
        # workspaces poll every 4 s. Give the UI one chance to show the result.
        delay = 32 if scheduled else 6
        env = {k:v for k,v in os.environ.items() if k.upper() in (
            'SYSTEMROOT', 'WINDIR', 'TEMP', 'TMP', 'USERPROFILE', 'APPDATA', 'LOCALAPPDATA')}
        proc = subprocess.Popen(
            [sys.executable, '-I', '-S', '-B', '-X', 'utf8', str(script), '--desktop-notice',
             str(home), run['run_id'], str(delay), title, message],
            env=env, cwd=str(root), creationflags=subprocess.CREATE_NO_WINDOW,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        # Reap handles in the long-lived MCP server. A schedule-tick process
        # stays alive until its notification finishes, outside all task locks.
        import threading
        threading.Thread(target=proc.wait, daemon=not scheduled, name='radar-notice').start()
    except Exception:
        pass


def notice_pending(state, run_id):
    # Re-read the preference at delivery. An opt-out, a newer job or an
    # already displayed result supersedes a pending banner.
    if not retry.valid_id(run_id) or not _notice_enabled(state):
        return False
    run = read_json(state/'schedule-runs.json', {}).get('recommend', {})
    return (run.get('run_id') == run_id and run.get('status') in ('completed', 'partial', 'failed')
            and read_json(state/'notification-seen.json', {}).get('run_id') != run_id)


def run_action(home, root, action, query=None, runner=subprocess.run, *, scheduled_at=None,
               run_id=None, resume_id=None, next_batch=False):
    if action not in ACTIONS: raise ValueError('Unknown action')
    if action == 'diagnose' and (query is not None or scheduled_at is not None or next_batch is not False):
        raise ValueError('Diagnosis requires an explicit manual request without a search query')
    if next_batch and (action != 'recommend' or resume_id or scheduled_at is not None):
        raise ValueError('Cannot switch batches for this action')
    if resume_id is not None and (action != 'recommend' or scheduled_at is not None or not retry.valid_id(resume_id)):
        raise ModelError('resume_invalid')
    home, root = Path(home), Path(root)
    state = home/'tool-radar'
    with process_lock(state/'run.lock'):
        # Queued work may have been overtaken by a completed update. Never
        # replace a prior result with a launch from a retired installation.
        if installed_market(home, root) and stale_service(home, root, read_json(state/'schedule-info.json', {})):
            raise BusyError('工具雷达已更新，请刷新后再试。')
        instant = scheduled_at or now()
        runs = _read_runs(state, instant)
        if scheduled_at is not None:
            # Evaluate due time while holding the same lock as manual checks.
            hours = load_settings(home)[action+'_hours']
            entry = runs.get(action, {})
            prior = entry.get('deferred_at') or entry.get('started_at')
            if not hours or (prior and (instant - datetime.fromisoformat(prior)).total_seconds() < hours * 3600):
                return None
        if next_batch:
            from . import batches
            if not batches.info(state,load_settings(home))['available']:
                raise ModelError('batch_expired')
        if resume_id is not None:
            prior = retry.status(state, runs.get(action), load_settings(home))
            if not prior or prior.get('resume_id') != resume_id:
                raise ModelError('resume_invalid')
        if action == 'recommend':
            previous_errors = diagnostics.collect(runs)
            if previous_errors:
                runs[diagnostics.KEY] = previous_errors
        runs[action] = {'started_at': instant.isoformat(), 'status': 'running'}
        if action in ('recommend', 'diagnose') or (action == 'updates' and scheduled_at is None):
            if run_id is None:
                run_id = os.urandom(16).hex()
            if not retry.valid_id(run_id):
                raise ValueError('Invalid run ID')
            runs[action]['run_id'] = run_id
            if resume_id:
                runs[action]['resume_source'] = resume_id
        atomic_json(state/'schedule-runs.json', runs)
        executable = Path(sys.executable)
        if executable.name.lower() == 'pythonw.exe': executable = executable.with_name('python.exe')
        command = [str(executable), '-X', 'utf8', str(root/'scripts'/'radar.py'), '--home', str(home), action]
        if action in ('recommend', 'diagnose'):
            command.extend(['--run-id', run_id])
            if resume_id is not None:
                command.extend(['--resume-id', resume_id])
            if next_batch:
                command.append('--next-batch')
        if action == 'discover': command.extend(['--query', query, '--limit', '12'])
        if action == 'updates':
            if scheduled_at is None:
                command.extend(['--full','--run-id',run_id])
            command.extend(['--limit', '4'])
        if action == 'context': command.extend(['--days', '14', '--limit', '30'])
        try:
            # Only recommendation and explicit diagnosis may need provider credentials.
            model_action = action in ('recommend', 'diagnose')
            timeout = {'recommend': RUN_TIMEOUT, 'diagnose': DIAGNOSIS_TIMEOUT}.get(action, 360)
            options = {'capture_output': True, 'text': True, 'encoding': 'utf-8',
                       'timeout': timeout, 'cwd': str(root)}
            if not model_action:
                options['env'] = without_api_credentials()
            if os.name == 'nt': options['creationflags'] = subprocess.CREATE_NO_WINDOW
            process = runner(command, **options)
            if process.returncode:
                err = diagnostics.decode_error(process.stderr) if model_action else None
                if err:
                    raise err
                raise RuntimeError('Check process failed')
            report = json.loads(process.stdout)
            if not isinstance(report, dict): raise ValueError('Invalid report')
            if action == 'diagnose':
                if report.get('partial_error'):
                    code = report['partial_error']
                    raise ModelError(code if isinstance(code, str) and code in MESSAGES else 'diagnosis_failed')
                if (report.get('mode') not in ('rules','codex','openai') or not isinstance(report.get('items'),list)
                        or len(report['items']) > 4 or not all(isinstance(item,dict) for item in report['items'])):
                    raise ModelError('invalid_diagnosis')
            partial_network = diagnostics.network(report.pop('partial_network', None))
            report.setdefault('generated_at', now().isoformat())
            if action == 'recommend' and report.get('partial_error') and report.get('search_stats',{}).get('ranking_fallback'):
                runs[action]['ranking_preview'] = True
                atomic_json(state/'reports'/'ranking-preview.json', dict(report, preview_id=run_id), backup=False)
            else:
                stats = report.get('search_stats',{})
                empty_batch = action == 'recommend' and (stats.get('batch_empty') is True or
                                                       (stats.get('next_batch') and not report.get('candidates')))
                if empty_batch:
                    stats['batch_empty'] = True
                if not empty_batch:
                    atomic_json(state/'reports'/(action+'.json'), report)
                if action == 'recommend':
                    from . import batches
                    batches.commit(state,report.get('round_id'),preserve_report=empty_batch)
            runs[action].update(status='completed', completed_at=now().isoformat())
            if action == 'recommend':
                code = report.get('partial_error')
                if isinstance(code, str) and code in MESSAGES:
                    runs[action].update(status='partial', stage=retry.progress(state, run_id), error_code=code, **partial_network)
                else:
                    retry.clear(state)
            atomic_json(state/'schedule-runs.json', runs)
            if action == 'recommend':
                _queue_notice(home, root, runs[action], report, scheduled_at is not None)
            return report
        except Exception as exc:
            runs[action].update(status='failed', completed_at=now().isoformat())
            if action in ('recommend', 'diagnose'):
                if action == 'recommend':
                    runs[action]['stage'] = retry.progress(state, run_id)
                if isinstance(exc, subprocess.TimeoutExpired):
                    exc = ModelError('diagnosis_timeout' if action == 'diagnose' else 'run_timeout')
                elif action == 'diagnose' and not isinstance(exc, ModelError):
                    exc = ModelError('diagnosis_failed')
                if isinstance(exc, ModelError):
                    runs[action]['error_code'] = exc.code
                    runs[action].update(diagnostics.network(getattr(exc, 'network', None)))
            atomic_json(state/'schedule-runs.json', runs)
            if action == 'recommend':
                _queue_notice(home, root, runs[action], {}, scheduled_at is not None)
            if isinstance(exc, ModelError):
                raise exc from None
            raise RuntimeError('Tool radar check did not complete') from None


def tick(home, root, runner=subprocess.run, clock=None):
    home = Path(home)
    state = home/'tool-radar'
    try:
        with process_lock(state/'tick.lock'):
            settings = load_settings(home)
            completed = []
            for action in ('recommend', 'updates'):
                if not settings[action+'_hours']:
                    continue
                try:
                    result = run_action(home, root, action, runner=runner, scheduled_at=clock or now())
                    if result is not None:
                        completed.append({'action': action, 'status': 'partial' if result.get('partial_error') else 'completed'})
                except BusyError:
                    return {'status': 'busy', 'actions': completed}
                except RuntimeError:
                    completed.append({'action': action, 'status': 'failed'})
            # Give the installer its own tick and the full Windows execution budget.
            if settings.get('auto_update') and not completed:
                from .self_update import check_due
                status = check_due(home, Path(root), clock or now())
                if status:
                    completed.append({'action':'self_update', 'status':status})
            return {'status': 'checked', 'actions': completed}
    except BusyError:
        return {'status': 'busy', 'actions': []}
