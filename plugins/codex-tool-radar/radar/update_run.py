"""Bounded full scans with per-installation checkpoints. The caller owns updates.lock."""
from datetime import datetime, timezone
import os
import re
import time

from .state import atomic_json, read_json
from .updates import SharedTrees, check_updates, installation_id

PROGRESS = 'update-progress.json'
PAUSE = 'update-pause.json'
CHECKPOINT = 'update-resume.json'
STATUS = ('running', 'completed', 'paused', 'limited')


def _load(path, size=4096):
    try:
        return read_json(path, {}, max_bytes=size)
    except (ValueError, OSError):
        return {}


def _valid_id(value):
    return isinstance(value, str) and bool(re.fullmatch('[0-9a-f]{32}',value))


def update_progress(state):
    raw = _load(state/PROGRESS)
    total, done = raw.get('total'),raw.get('done')
    if (not _valid_id(raw.get('run_id')) or raw.get('status') not in STATUS
            or type(total) is not int or type(done) is not int or not 0 <= done <= total):
        return {}
    view = dict(run_id=raw['run_id'],status=raw['status'],total=total,done=done,remaining=total-done)
    retry = raw.get('retry_at')
    if raw['status']=='limited' and type(retry) is int and 0 < retry < 10_000_000_000:
        view['retry_at'] = retry
    return view


def pause_updates(state, run_id):
    current = update_progress(state)
    if not _valid_id(run_id) or current.get('run_id')!=run_id or current['status']!='running':
        return False
    atomic_json(state/PAUSE,dict(run_id=run_id),backup=False)
    return True


def _rows(report, live):
    rows = report.get('results', [])
    if not isinstance(rows, list):
        return {}
    return {r['id']:r for r in rows if isinstance(r,dict) and isinstance(r.get('id'),str)
            and r['id'] in live and r.get('installation_id')==live[r['id']]}


def full_check(state, items, github, checks, baselines, prior, *, limit=4, run_id=None):
    """Never resume against a changed tool. Bound every invocation below the 360s outer timeout."""
    if run_id is None:
        run_id = os.urandom(16).hex()
    if not _valid_id(run_id):
        raise ValueError('Invalid update run')
    limit = min(4,max(1,limit))
    deadline = time.monotonic()+250
    github.deadline = deadline
    if hasattr(github, '_quota'):
        # Hand throttling back to the panel instead of tying up the process sleeping.
        github._quota.wait_left = 0

    known = {r['id']:r for r in items if r.get('source') and not r.get('managed_by')}
    unknown = [r for r in items if not r.get('source') and not r.get('managed_by')]
    live = {key:installation_id(row) for key,row in known.items()}
    retained = _rows(prior,live)
    checkpoint = _load(state/CHECKPOINT, 8_000_000)
    start = checkpoint.get('started')
    if type(start) is int and 0 <= time.time() - start < 86400:
        finished = _rows(checkpoint,live)
        # A periodic scan may have superseded a checkpoint while the panel was closed.
        for key in finished.keys() & retained.keys():
            if str(retained[key].get('checked_at','')) > str(finished[key].get('checked_at','')):
                finished[key] = retained[key]
    else:
        start,finished = int(time.time()),{}
    pending = sorted(known.keys()-finished.keys(), key=lambda k:(str(checks.get(k,'')),k))
    progress = dict(status='running',run_id=run_id,done=len(finished),total=len(known))

    def publish():
        progress.update(done=len(finished),remaining=len(known)-len(finished))
        atomic_json(state/PROGRESS,progress,backup=False)

    def commit():
        atomic_json(state/'baselines.json',baselines)
        atomic_json(state/'update-checks.json',checks)
        # Keep resumable metadata compact. Comparisons can contain thousands of filenames.
        saved = [{k:v for k,v in r.items() if k!='comparison'} for r in finished.values()]
        atomic_json(state/CHECKPOINT,dict(started=start,results=saved),backup=False)
        publish()

    publish()
    trees = SharedTrees([known[key] for key in pending])
    for index,key in enumerate(pending):
        if time.monotonic() >= deadline or _load(state/PAUSE).get('run_id')==run_id:
            progress['status'] = 'paused'
            break
        result = check_updates([known[key]],github,baselines,trees=trees)
        row = result['results'][0]
        if row.get('error_code') in ('github_rate_limit','github_auth') or (
                row.get('status')=='check_failed' and time.monotonic()>=deadline):
            progress['status'] = 'paused'
            if row.get('error_code')=='github_rate_limit':
                progress['status'] = 'limited'
                quota = github.quota_status() if hasattr(github,'quota_status') else {}
                if isinstance(quota,dict) and type(quota.get('retry_at')) is int:
                    progress['retry_at'] = quota['retry_at']
            break
        baselines.update(result['baselines'])
        checks[key] = datetime.now(timezone.utc).isoformat()
        row.update(checked_this_run=True,checked_at=checks[key])
        finished[key] = row
        if (index+1)%limit == 0 and index+1 < len(pending):
            commit()
    else:
        progress['status'] = 'completed'

    deferred = sorted(known.keys()-finished.keys())
    # Write the final batch before publishing a pause or completed state.
    commit()
    if not deferred:
        atomic_json(state/CHECKPOINT,{},backup=False)
    results = list(finished.values())
    results.extend(dict(retained[key],checked_this_run=False) for key in deferred if key in retained)
    if unknown:
        results.extend(check_updates(unknown,github)['results'])
    return dict(results=results,deferred_ids=deferred,update_progress=progress)
