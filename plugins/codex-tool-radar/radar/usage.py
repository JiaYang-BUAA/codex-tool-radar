"""Bounded local ledger for model calls. The CLI holds recommend.lock while writing."""
from contextlib import contextmanager
from datetime import datetime, timezone
import os
import time

from . import retry
from .model_config import PROVIDERS, valid_id
from .pricing import estimate_usd
from .state import atomic_json, read_json

FILE = 'model-usage.json'
# Older services reject unknown stages and can erase the entire ledger on their
# next write. Keep their file readable while both versions may still be open.
DIAGNOSIS_FILE = 'diagnosis-usage.json'
LIMIT = 20
STAGES = ('planning', 'ranking', 'extra_ranking')
VALID_STAGES = (*STAGES, 'diagnosis')
STATES = ('running', 'completed', 'failed', 'interrupted')
COUNTS = ('input_tokens', 'cached_input_tokens', 'cache_write_tokens',
          'output_tokens', 'reasoning_tokens', 'total_tokens')


def _now():
    return datetime.now(timezone.utc)


def _count(value):
    return value if type(value) is int and 0 <= value <= 2**53 - 1 else None


def _details(data, key):
    child = data.get(key)
    return child if isinstance(child, dict) else {}


def tokens(data, model, tier=None):
    """Both providers include cache reads/writes in input and reasoning in output."""
    data = data if isinstance(data, dict) else {}
    inputs = _count(data.get('input_tokens'))
    outputs = _count(data.get('output_tokens'))
    details = _details(data, 'input_tokens_details')
    cached = _count(details.get('cached_tokens', data.get('cached_input_tokens')))
    writes = _count(details.get('cache_write_tokens', data.get('cache_write_tokens', 0)))
    reasoning = _count(_details(data, 'output_tokens_details').get(
        'reasoning_tokens', data.get('reasoning_output_tokens')))
    total = _count(data.get('total_tokens'))
    if total is None and inputs is not None and outputs is not None:
        total = _count(inputs + outputs)
    price = None
    if (inputs is not None and outputs is not None and total == inputs + outputs
            and writes is not None and (tier is None or isinstance(tier, str))):
        price = estimate_usd(model, inputs, cached, outputs, service_tier=tier, cache_write_tokens=writes)
    return dict(input_tokens=inputs, cached_input_tokens=cached, output_tokens=outputs,
                cache_write_tokens=writes if 'cache_write_tokens' in details or 'cache_write_tokens' in data else None,
                reasoning_tokens=reasoning, total_tokens=total, estimated_usd=price)


def _stamp(value):
    stamp = datetime.fromisoformat(value)
    if stamp.tzinfo is None:
        raise ValueError('Missing timezone')
    return stamp


def _public(run, active):
    # Project only scalar metadata, even if a local file has been altered.
    if (not isinstance(run, dict) or not retry.valid_id(run.get('run_id'))
            or run.get('provider') not in PROVIDERS or not valid_id(run.get('model'))
            or run.get('status') not in STATES or not isinstance(run.get('calls'), list)
            or not 1 <= len(run['calls']) <= len(STAGES)):
        raise ValueError('Invalid usage run')
    started = _stamp(run.get('started_at'))
    status = run['status']
    if status == 'running':
        ended = (isinstance(active, dict) and active.get('run_id') == run['run_id']
                 and active.get('status') in ('completed', 'failed', 'partial'))
        if ended or not -60 <= (_now() - started).total_seconds() <= retry.STALE_AFTER:
            status = 'interrupted'
    calls = []
    for row in run['calls']:
        if (not isinstance(row, dict) or row.get('stage') not in VALID_STAGES
                or row.get('status') not in STATES or not valid_id(row.get('model'))):
            raise ValueError('Invalid usage entry')
        price = row.get('estimated_usd')
        if type(price) not in (int, float) or not 0 <= price < 1e12:
            price = None
        state = row['status']
        if state == 'running' and status != 'running':
            state = 'interrupted'
        calls.append(dict(at=_stamp(row.get('at')).isoformat(), model=row['model'], stage=row['stage'],
                          status=state, estimated_usd=price, **{k:_count(row.get(k)) for k in COUNTS}))
        elapsed = row.get('elapsed_seconds')
        if type(elapsed) in (int,float) and 0 <= elapsed <= retry.STALE_AFTER:
            calls[-1]['elapsed_seconds'] = elapsed
    return dict(run_id=run['run_id'], provider=run['provider'], model=run['model'],
                started_at=started.isoformat(), status=status, calls=calls)


def _entries(directory, filename, warnings=None, active=None):
    try:
        runs = read_json(directory/filename, {}, warnings=warnings, max_bytes=128_000).get('runs', [])
        if not isinstance(runs, list):
            raise ValueError('Invalid usage history')
        records = [_public(run, active) for run in runs[:LIMIT]]
        for run in records:
            if len(run['calls']) > (1 if filename == DIAGNOSIS_FILE else 3) or any(
                    (r['stage'] == 'diagnosis') != (filename == DIAGNOSIS_FILE) for r in run['calls']):
                raise ValueError('Unexpected metering stage')
        return records
    except (ValueError, OSError, TypeError, OverflowError):
        if warnings is not None:
            warnings.append('模型用量记录暂时无法读取。')
        return []


def history(directory, warnings=None, *, active=None, diagnosis=None):
    previous = _entries(directory, FILE, warnings, active)
    other = _entries(directory, DIAGNOSIS_FILE, warnings, diagnosis)
    if not other:
        return previous
    return sorted(previous + other, key=lambda r:_stamp(r['started_at']), reverse=True)[:LIMIT]


class UsageRun:
    """One entry per attempt with actual requests. A resume never replays prior usage."""
    def __init__(self, directory, provider, model, ident=None):
        self.directory = directory
        self.run = dict(run_id=ident or os.urandom(16).hex(), started_at=_now().isoformat(),
                        provider=provider, model=model, status='running', calls=[])
        self.previous = None

    def _save(self):
        if self.previous is None:
            self.previous = _entries(self.directory, self.filename)[:LIMIT-1]
            # A new writer has the exclusive lock. An older writer cannot still be active.
            for run in self.previous:
                if run['status'] == 'running':
                    run['status'] = 'interrupted'
                    for row in run['calls']:
                        if row['status'] == 'running':
                            row['status'] = 'interrupted'
        try:
            atomic_json(self.directory/self.filename, {'runs':[self.run, *self.previous]}, backup=False)
        except OSError:
            pass  # Metering must never cause an already paid request to be repeated.

    def __enter__(self):
        return self

    def __exit__(self, exc_type, *_):
        if self.run['calls']:
            failed = exc_type is not None or any(c['status'] == 'failed' for c in self.run['calls'])
            self.run['status'] = 'failed' if failed else 'completed'
            self._save()

    @contextmanager
    def call(self, stage, model=None):
        self.stage = stage
        self.filename = DIAGNOSIS_FILE if stage == 'diagnosis' else FILE
        self.call_model = model or self.run["model"]
        self.current = None
        success = False
        try:
            yield self
            success = True
        finally:
            if self.current is not None:
                self.current['status'] = 'completed' if success else 'failed'
                self.current['elapsed_seconds'] = round(time.monotonic()-self.started, 3)
                self._save()

    def start(self):
        # Only after provider preflight. No call for a missing key, CLI or a cached plan.
        self.started = time.monotonic()
        self.current = dict(at=_now().isoformat(), model=self.call_model, stage=self.stage, status='running')
        self.run['calls'].append(self.current)
        self._save()

    def capture(self, payload):
        if not isinstance(payload, dict):
            return
        if valid_id(payload.get('model')):
            self.current['model'] = payload['model']
        self.current.update(tokens(payload.get('usage'), self.current['model'], payload.get('service_tier')))
