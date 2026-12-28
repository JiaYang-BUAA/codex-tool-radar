"""Small, allowlisted failure history kept under the scheduler's existing run lock."""
from datetime import datetime

from .model_config import MESSAGES, ModelError
from .retry import STAGES

LIMIT = 10
KEY = 'recommend_failures'


def network(data):
    if not isinstance(data, dict):
        return {}
    route, attempts, phase = (data.get(k) for k in ('route', 'attempts', 'phase'))
    if (route in ('direct', 'environment', 'system', 'unknown') and phase in ('connect', 'send', 'receive', 'http')
            and type(attempts) is int and 0 <= attempts <= 2):
        safe = dict(route=route, attempts=attempts, phase=phase)
        if phase == 'receive' and data.get('response_part') in ('headers', 'stream', 'body'):
            safe['response_part'] = data['response_part']
        return safe
    return {}


def encode_error(exc):
    # Only fixed codes, no paths, exception strings, server bodies or prompts.
    meta = network(getattr(exc, 'network', None))
    code = exc.code if exc.code in MESSAGES else 'run_failed'
    text = 'radar-model:' + code
    if meta:
        text += '|{route}|{attempts}|{phase}'.format(**meta)
        if 'response_part' in meta:
            text += '|' + meta['response_part']
    return text


def decode_error(stderr):
    parts = (stderr or '').strip().removeprefix('radar-model:').split('|')
    if parts[0] not in MESSAGES:
        return None
    exc = ModelError(parts[0])
    if len(parts) in (4,5) and parts[2] in ('0', '1', '2'):
        exc.network = network(dict(route=parts[1], attempts=int(parts[2]), phase=parts[3],
                                   response_part=parts[4] if len(parts)==5 else None))
    return exc


def _entry(row):
    if not isinstance(row, dict) or row.get('status') not in ('failed', 'partial'):
        return None
    try:
        stamp = datetime.fromisoformat(row.get('completed_at'))
        if not stamp.tzinfo:
            return None
    except (TypeError, ValueError):
        return None
    stage, code = row.get('stage'), row.get('error_code')
    if stage not in STAGES:
        stage = 'prepare'
    if not isinstance(code, str) or code not in MESSAGES:
        code = 'save_failed' if stage == 'saving' else 'run_failed'
    return dict(completed_at=stamp.isoformat(), status=row['status'], stage=stage,
                error_code=code, **network(row))


def collect(runs):
    """Include the latest failure, including when upgrading an existing installation."""
    old = runs.get(KEY)
    rows = [runs.get('recommend'), *(old[:LIMIT] if isinstance(old, list) else [])]
    return [item for row in rows if (item := _entry(row))][:LIMIT]


def message(row):
    code = row['error_code']
    if code in ('api_network','api_timeout') and row.get('phase') == 'receive':
        where = {'headers':'等待 OpenAI API 返回响应头时', 'stream':'读取 OpenAI API 流式响应时',
                 'body':'读取 OpenAI API 响应正文时'}.get(row.get('response_part'),'接收 OpenAI API 响应时')
        return where + ('连接中断' if code == 'api_network' else '超时') + '。未自动重发，费用以账单为准。'
    return MESSAGES[code]


def public(runs):
    return [dict(code=row['error_code'], error=message(row), stage=row['stage'],
                 completed_at=row['completed_at'], **network(row)) for row in collect(runs)]
