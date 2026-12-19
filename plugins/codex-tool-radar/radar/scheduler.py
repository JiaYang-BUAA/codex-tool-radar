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

from .model_config import RUN_TIMEOUT, key_path, validate_min_stars, MESSAGES, MODEL_DEFAULTS, ModelError, model_options, without_api_credentials
from .rec_history import windows
from . import retry, diagnostics
from .state import _replace, atomic_json, read_json

INTERVALS = (0, 6, 12, 24, 72, 168)
ACTIONS = ('context', 'inventory', 'discover', 'updates', 'recommend')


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


def load_settings(home, *, warnings=None, catalog=None):
    recovery = []
    data = read_json(Path(home)/'tool-radar'/'settings.json', {}, warnings=recovery)
    settings = {key: value if type(value := data.get(key, 0)) is int and value in INTERVALS else 0
                for key in ('recommend_hours', 'updates_hours')}
    # A legacy scheduled check with no explicit choice must not start using credits.
    settings['use_codex_model'] = data.get('use_codex_model', not settings['recommend_hours']) is True
    settings.update(model_options(data, home, strict=False, catalog=catalog))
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


def save_settings(home, root, recommend_hours, updates_hours, configure=None, use_codex_model=None, recommendation_count=None, min_stars=None, sealed_key=None, work_days=None, repeat_days=None, **model_fields):
    if set(model_fields) - set(MODEL_DEFAULTS):
        raise ValueError('Unknown model preference')
    values = {'recommend_hours': recommend_hours, 'updates_hours': updates_hours}
    if any(type(v) is not int or v not in INTERVALS for v in values.values()):
        raise ValueError('Unsupported interval')
    if use_codex_model is not None and type(use_codex_model) is not bool:
        raise ValueError('Model setting must be a boolean')
    if recommendation_count is not None and (type(recommendation_count) is not int or not 1 <= recommendation_count <= 30):
        raise ValueError('Recommendation count must be an integer from 1 to 30')
    state = Path(home)/'tool-radar'
    with process_lock(state/'settings.lock'):
        try:
            previous = load_settings(home)
        except ValueError:
            # Only a complete, explicit replacement can repair lost settings.
            if use_codex_model is None or recommendation_count is None:
                raise
            previous = {}
        values.update(model_options(previous | model_fields, home, strict='reasoning_effort' in model_fields))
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
        enabled = bool(recommend_hours or updates_hours)
        was_enabled = bool(previous.get('recommend_hours') or previous.get('updates_hours'))
        target = _task_target(home, root) if enabled or was_enabled else None
        update_task = (previous.get('recommend_hours') != recommend_hours
                       or previous.get('updates_hours') != updates_hours
                       or not isinstance(info, dict) or info.get('registered') is not enabled or bool(recovery)
                       or (enabled and info.get('target') != target))

        def register(active):
            result = (configure or configure_windows_task)(home, root, active)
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
                atomic_json(state/'settings.json', values)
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


def run_action(home, root, action, query=None, runner=subprocess.run, *, scheduled_at=None,
               run_id=None, resume_id=None):
    if action not in ACTIONS: raise ValueError('Unknown action')
    if resume_id is not None and (action != 'recommend' or scheduled_at is not None or not retry.valid_id(resume_id)):
        raise ModelError('resume_invalid')
    home, root = Path(home), Path(root)
    state = home/'tool-radar'
    with process_lock(state/'run.lock'):
        instant = scheduled_at or now()
        runs = _read_runs(state, instant)
        if scheduled_at is not None:
            # Evaluate due time while holding the same lock as manual checks.
            hours = load_settings(home)[action+'_hours']
            entry = runs.get(action, {})
            prior = entry.get('deferred_at') or entry.get('started_at')
            if not hours or (prior and (instant - datetime.fromisoformat(prior)).total_seconds() < hours * 3600):
                return None
        if resume_id is not None:
            prior = retry.status(state, runs.get(action), load_settings(home))
            if not prior or prior.get('resume_id') != resume_id:
                raise ModelError('resume_invalid')
        if action == 'recommend':
            previous_errors = diagnostics.collect(runs)
            if previous_errors:
                runs[diagnostics.KEY] = previous_errors
        runs[action] = {'started_at': instant.isoformat(), 'status': 'running'}
        if action == 'recommend':
            run_id = run_id or os.urandom(16).hex()
            if not retry.valid_id(run_id):
                raise ValueError('Invalid recommendation ID')
            runs[action]['run_id'] = run_id
            if resume_id:
                runs[action]['resume_source'] = resume_id
        atomic_json(state/'schedule-runs.json', runs)
        executable = Path(sys.executable)
        if executable.name.lower() == 'pythonw.exe': executable = executable.with_name('python.exe')
        command = [str(executable), '-X', 'utf8', str(root/'scripts'/'radar.py'), '--home', str(home), action]
        if action == 'recommend':
            command.extend(['--run-id', run_id])
            if resume_id is not None:
                command.extend(['--resume-id', resume_id])
        if action == 'discover': command.extend(['--query', query, '--limit', '12'])
        if action == 'updates': command.extend(['--limit', '4'])
        if action == 'context': command.extend(['--days', '14', '--limit', '30'])
        try:
            # At most three model passes plus bounded GitHub verification.
            # Keep the outer budget above the model adapter's own bounded timeout.
            options = {'capture_output': True, 'text': True, 'encoding': 'utf-8',
                       'timeout': RUN_TIMEOUT if action == 'recommend' else 360, 'cwd': str(root)}
            if action != 'recommend':
                options['env'] = without_api_credentials()
            if os.name == 'nt': options['creationflags'] = subprocess.CREATE_NO_WINDOW
            process = runner(command, **options)
            if process.returncode:
                err = diagnostics.decode_error(process.stderr) if action == 'recommend' else None
                if err:
                    raise err
                raise RuntimeError('Check process failed')
            report = json.loads(process.stdout)
            if not isinstance(report, dict): raise ValueError('Invalid report')
            partial_network = diagnostics.network(report.pop('partial_network', None))
            report.setdefault('generated_at', now().isoformat())
            if action == 'recommend' and report.get('partial_error') and report.get('search_stats',{}).get('ranking_fallback'):
                runs[action]['ranking_preview'] = True
                atomic_json(state/'reports'/'ranking-preview.json', dict(report, preview_id=run_id), backup=False)
            else:
                atomic_json(state/'reports'/(action+'.json'), report)
            runs[action].update(status='completed', completed_at=now().isoformat())
            if action == 'recommend':
                code = report.get('partial_error')
                if isinstance(code, str) and code in MESSAGES:
                    runs[action].update(status='partial', stage=retry.progress(state, run_id), error_code=code, **partial_network)
                else:
                    retry.clear(state)
            atomic_json(state/'schedule-runs.json', runs)
            return report
        except Exception as exc:
            runs[action].update(status='failed', completed_at=now().isoformat())
            if action == 'recommend':
                runs[action]['stage'] = retry.progress(state, run_id)
                if isinstance(exc, subprocess.TimeoutExpired):
                    exc = ModelError('run_timeout')
                if isinstance(exc, ModelError):
                    runs[action]['error_code'] = exc.code
                    runs[action].update(diagnostics.network(getattr(exc, 'network', None)))
            atomic_json(state/'schedule-runs.json', runs)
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
            return {'status': 'checked', 'actions': completed}
    except BusyError:
        return {'status': 'busy', 'actions': []}
