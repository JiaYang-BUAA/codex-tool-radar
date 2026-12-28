"""Cross-process progress and one short-lived, user-protected recommendation checkpoint."""
import base64
import ctypes
from datetime import datetime, timezone
import hashlib
import json
import re
import time

from . import rec_history
from .key_store import _dpapi
from .model_config import RUN_TIMEOUT, MESSAGES, ModelError, api_key, key_status
from .state import atomic_json, read_json

STAGES = ('prepare', 'planning', 'search', 'ranking', 'extra_search', 'extra_ranking', 'saving')
PROGRESS = 'recommend-progress.json'
CHECKPOINT = 'recommend-resume.json'
MAX_BYTES = 2_000_000
TTL = 3600
STALE_AFTER = RUN_TIMEOUT + 60


def valid_id(value):
    return isinstance(value, str) and re.fullmatch('[a-f0-9]{32}', value) is not None


def _fingerprint(state, settings, *, planning=False):
    # Do not hash changing work titles. Re-read them on retry. A new "shown"
    # record (the partial result) is not a user change to the recommendation policy.
    prefs = {k:v for k,v in settings.items() if k not in ('updates_hours','recommend_hours','auto_update','notify_recommendations')}
    if planning:
        # The plan cache also binds the full redacted prompt, schema and actual analysis model.
        prefs = {k:prefs.get(k) for k in ('model_provider','work_days','use_codex_model')}
    if prefs['model_provider'] == 'openai':
        status = key_status(state.parent)
        prefs['credential'] = status['catalog_revision'] or api_key()
    prefs['interests'] = read_json(state/'interests.json', {})
    prefs['feedback'] = {k:v['feedback'] for k,v in rec_history.stored(state).items()
                         if v.get('feedback') in ('accepted', 'rejected')}
    return hashlib.sha256(json.dumps(prefs, sort_keys=True).encode()).hexdigest()


def _load(state, settings, ident):
    if not valid_id(ident) or not settings or not settings.get('use_codex_model'):
        return None
    try:
        record = read_json(state/CHECKPOINT, {}, max_bytes=MAX_BYTES)
        if record.get('id') != ident:
            return None
        data = base64.b64decode(record['data'], validate=True)
        if not data:
            return None
        raw = _dpapi(ctypes.create_string_buffer(data), len(data), protect=False)
        entry = json.loads(raw)
        if (entry['id'] == ident and entry['stage'] in ('search', 'ranking', 'extra_search', 'saving')
                and 0 <= time.time() - entry['at'] < TTL
                and entry['fingerprint'] == _fingerprint(state, settings)):
            return entry
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        pass
    return None


def _progress_view(state, ident):
    """Read both fields atomically. Display activity never changes the retry stage."""
    if valid_id(ident):
        try:
            data = read_json(state/PROGRESS, {}, max_bytes=2048)
            if data.get('id') == ident and data.get('stage') in STAGES:
                view = {'stage':data['stage']}
                if data['stage'] in ('search','extra_search') and data.get('activity') == 'reading':
                    view['activity'] = 'reading'
                return view
        except (ValueError, OSError):
            pass
    return {'stage':'prepare'}


def progress(state, ident):
    return _progress_view(state, ident)['stage']


def status(state, run, settings):
    """Return only safe, bounded fields to the dashboard, including for old runs."""
    if not isinstance(run, dict) or run.get('status') not in ('running','failed','partial','completed'):
        return None
    view = {'status':run['status'], 'can_resume':False}
    for key in ('started_at', 'completed_at'):
        try:
            stamp = datetime.fromisoformat(run.get(key))
            if stamp.tzinfo:
                view[key] = stamp.isoformat()
        except (ValueError, TypeError):
            pass
    ident = run.get('run_id')
    code = run.get('error_code')
    if view['status'] == 'running':
        view.update(_progress_view(state, ident))
        if view['stage'] in ('ranking','extra_ranking'):
            preview = read_preview(state, ident, view['stage'])
            if preview:
                view['preview'] = preview
        start = view.get('started_at')
        if not start or not -60 <= (datetime.now(timezone.utc)-datetime.fromisoformat(start)).total_seconds() <= STALE_AFTER:
            view.pop('preview',None)
            view.pop('activity',None)
            view.update(status='failed', error='上次推荐长时间没有完成记录，进程可能已中断。')
    elif run.get('stage') in STAGES:
        view['stage'] = run['stage']
    if view['status'] in ('failed', 'partial'):
        if isinstance(code, str) and code in MESSAGES:
            view['error'] = MESSAGES[code]
        elif view.get('stage') == 'saving':
            view.setdefault('error', '本地保存未完成，请检查磁盘空间和文件访问权限。')
        elif valid_id(ident):
            view.setdefault('error','推荐任务中断，请检查本机服务和文件访问权限。')
        checkpoint = _load(state, settings, ident)
        if not checkpoint and valid_id(run.get('resume_source')):
            # A resumed worker can stop between publishing its stage and
            # resealing the checkpoint with the new run ID. Only reoffer
            # the source for that same step, never a preceding paid step.
            source = _load(state, settings, run['resume_source'])
            stage = view.get('stage')
            if source and (stage == 'prepare' or stage == source['stage']
                           or (stage == 'extra_ranking' and source['stage'] == 'ranking'
                               and source.get('result', {}).get('search_stats', {}).get('rounds') == 2)):
                checkpoint = source
        # Never offer a paid stage that has already finished.
        if checkpoint and view.get('stage') == 'saving' and checkpoint['stage'] != 'saving':
            checkpoint = None
        if checkpoint and view.get('stage') == 'extra_search' and checkpoint['stage'] == 'ranking':
            checkpoint = None
        if checkpoint:
            view.update(can_resume=True, resume_id=checkpoint['id'], resume_stage=checkpoint['stage'])
    return view


def clear(state):
    # No .bak copies of private intermediate data. Clear only our own cache.
    try:
        if (state/CHECKPOINT).is_file():
            atomic_json(state/CHECKPOINT, {}, backup=False)
    except OSError:
        pass


# Recover a short-lived search plan only for byte-identical analysis input.
# A successful search or ranking is never reused by this cache.
PLAN_CACHE = 'work-plan.json'


def plan_key(attempt, prompt, schema, instructions, model, effort):
    if not attempt or not attempt.fingerprint:
        return None
    parts = [getattr(attempt, 'plan_identity', attempt.fingerprint), model, effort, instructions, schema, prompt]
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()


def cached_plan(state, key):
    if not key:
        return None
    try:
        record = read_json(state/PLAN_CACHE, {}, max_bytes=100_000)
        if not record.get('data'):
            return None
        blob = base64.b64decode(record['data'], validate=True)
        if not blob:
            return None
        contents = json.loads(_dpapi(ctypes.create_string_buffer(blob), len(blob), protect=False))
        if (isinstance(contents, dict) and contents.get('key') == key and
                0 <= time.time() - contents['at'] < TTL and isinstance(contents.get('needs'), list)):
            return contents['needs']
    except (OSError, KeyError, ValueError, TypeError, RecursionError, OverflowError):
        pass
    return None


def store_plan(state, key, needs):
    if not key or not needs:
        return
    try:
        raw = json.dumps(dict(key=key, at=time.time(), needs=needs), ensure_ascii=False).encode()
        if len(raw) > 48_000:
            return
        data = _dpapi(ctypes.create_string_buffer(raw), len(raw), protect=True)
        atomic_json(state/PLAN_CACHE, {'data':base64.b64encode(data).decode('ascii')}, backup=False)
    except (OSError, ValueError, TypeError):
        pass  # An optional cache must never invalidate a paid result.


class Attempt:
    def __init__(self, state, settings, ident, resume_id=None):
        if not valid_id(ident):
            raise ValueError('Invalid attempt')
        self.state, self.ident = state, ident
        self.previous = _load(state, settings, resume_id) if resume_id else None
        if resume_id and not self.previous:
            raise ModelError('resume_invalid')
        self.at = self.previous['at'] if self.previous else time.time()
        self.round_id = self.previous['round_id'] if self.previous else ident
        self.fingerprint = self.plan_identity = None
        self.batch = None
        self.next_batch = bool(self.previous and self.previous.get('next_batch'))
        if settings.get('use_codex_model'):
            try:
                self.fingerprint = self.previous['fingerprint'] if self.previous else _fingerprint(state, settings)
                self.plan_identity = _fingerprint(state,settings,planning=True)
            except (ValueError, OSError):
                pass
        if not self.previous:
            clear(state)
        self.stage('prepare')

    def stage(self, stage, *, activity=None):
        progress = {'id':self.ident, 'stage':stage}
        if activity == 'reading' and stage in ('search','extra_search'):
            progress['activity'] = activity
        try:
            atomic_json(self.state/PROGRESS, progress, backup=False)
        except OSError:
            pass  # A display-only failure must not interrupt an in-flight model call.

    def save(self, stage, plan, **fields):
        if not self.fingerprint:
            return
        try:
            # Never cache the local work summary, API key, raw responses or prompts.
            raw = json.dumps(dict(id=self.ident, at=self.at, round_id=self.round_id,
                fingerprint=self.fingerprint, stage=stage, plan=plan, next_batch=self.next_batch, **fields), ensure_ascii=False).encode()
            if len(raw) > 1_400_000:
                raise ValueError('Checkpoint too large')
            sealed = _dpapi(ctypes.create_string_buffer(raw), len(raw), protect=True)
            atomic_json(self.state/CHECKPOINT, {'id':self.ident,'data':base64.b64encode(sealed).decode('ascii')},
                        backup=False)
        except (OSError, TypeError, ValueError):
            # Do not silently fall back to plaintext or an older, costlier stage.
            clear(self.state)


def _protected_write(path, payload):
    try:
        raw = json.dumps(payload,ensure_ascii=False).encode()
        if len(raw) > 300_000:
            return
        blob = _dpapi(ctypes.create_string_buffer(raw), len(raw), protect=True)
        atomic_json(path, {'data':base64.b64encode(blob).decode('ascii')}, backup=False)
    except (OSError, ValueError, TypeError):
        pass


def _protected_read(path):
    try:
        raw = read_json(path,{},max_bytes=450_000).get('data')
        if raw:
            blob = base64.b64decode(raw,validate=True)
            entry = json.loads(_dpapi(ctypes.create_string_buffer(blob),len(blob),protect=False))
            if isinstance(entry,dict) and 0 <= time.time() - entry['at'] < TTL:
                return entry
    except (OSError,ValueError,KeyError,TypeError,RecursionError,OverflowError):
        pass
    return {}


def preview_rows(candidates, limit=8):
    """Use the same allowlist for live, failed and legacy previews. No work text or README."""
    from .identity import repository_key
    from .github import brief, is_noise
    rows = []
    for candidate in candidates:
        if len(rows) >= limit:
            break
        if not isinstance(candidate, dict):
            continue
        name = candidate.get('full_name')
        fields = ('description', 'skill_description', 'project_description')
        if not repository_key(name) or any(is_noise(candidate.get(k)) for k in fields):
            continue
        desc = brief(next((candidate[k] for k in fields if candidate.get(k)), ''), 220)
        if re.search(r'(?i)sk-|gh[pousr]_|github_pat_|[a-z]:[\\/]',desc):
            desc = ''
        stars = candidate.get('stargazers_count')
        rows.append(dict(full_name=name, project_name=brief(candidate.get('project_name'), 100) or name.split('/')[1],
                         project_description=desc, stargazers_count=stars if type(stars) is int and stars>=0 else None,
                         project_url='https://github.com/'+name))
    return rows


def publish_preview(attempt, stage, pending, *, evaluated=0, verified=None):
    rows = preview_rows(pending.values())
    _protected_write(attempt.state/'candidate-preview.json',dict(id=attempt.ident,stage=stage,
                     at=time.time(),candidates=rows,total=len(pending),evaluated=evaluated,
                     verified=verified if verified is not None else len(pending)))


def read_preview(state, ident, stage):
    view = _protected_read(state/'candidate-preview.json')
    if valid_id(ident) and view.get('id') == ident and view.get('stage') == stage and view.get('candidates'):
        return dict(candidates=preview_rows(view['candidates']),total=view['total'],
                    evaluated=view.get('evaluated',0),verified=view.get('verified',view['total']))


def rank_key(attempt, prompt, schema, instructions):
    if not attempt or not attempt.fingerprint or attempt.previous:
        return None
    # Whole-set equality is intentional. A single changed candidate may alter the ranking of all others.
    return hashlib.sha256(json.dumps([attempt.fingerprint, prompt, schema, instructions],
                                    ensure_ascii=False,sort_keys=True).encode()).hexdigest()


def cached_ranking(state, key):
    if key:
        entry = _protected_read(state/'last-ranking.json')
        if entry.get('key') == key and isinstance(entry.get('choice'),dict):
            return entry['choice']
        prior = entry.get('prior')
        if (isinstance(prior,dict) and prior.get('key') == key and isinstance(prior.get('choice'),dict)
                and type(prior.get('at')) in (int,float) and 0 <= time.time() - prior['at'] < TTL):
            return prior['choice']


def save_ranking(state, key, decision):
    if key:
        # Retain at most two exact decisions, each with its own expiry. A second
        # batch must not evict the first and cause two paid calls on an identical run.
        path = state/'last-ranking.json'
        old = _protected_read(path)
        entry = dict(key=key,at=time.time(),choice=decision)
        if old and old.get('key') != key:
            entry['prior'] = {k:old.get(k) for k in ('key','at','choice')}
        _protected_write(path,entry)
