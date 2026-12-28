"""Bounded, per-user queues of public candidates. A failed run never replaces the last usable pool."""
import base64
import ctypes
import hashlib
import json
import time
from . import retry
from .github import brief, is_noise
from .key_store import _dpapi
from .model_config import ModelError, planning_options
from .state import read_json, atomic_json

POOL = 'candidate-pool.json'
STAGED = 'candidate-pool-next.json'
TTL = 6 * 3600
MAX_BYTES = 3_000_000
# Keep the search metadata needed by both rule and AI verification. Never store raw work titles.
FIELDS = ('full_name','description','stargazers_count','default_branch','topics','pushed_at','license',
          'private','visibility','archived','disabled','html_url')


def _scope(state, settings):
    enabled = settings.get('use_codex_model', True)
    fields = [settings.get('work_days', 7), enabled, read_json(state/'interests.json', {})]
    if enabled:
        fields += [settings.get('model_provider'), planning_options(settings, state.parent)]
    return hashlib.sha256(json.dumps(fields, sort_keys=True).encode()).hexdigest()


def _report_id(state):
    return read_json(state/'reports/recommend.json', {}, max_bytes=20_000_000).get('round_id')


def _legacy_pool(state, settings, ident):
    """A recent pre-0.13 report has repository names but no reusable README evidence."""
    from datetime import datetime
    from .inventory import github_repo
    from .discovery import valid_query, interleave
    report = read_json(state/'reports/recommend.json',{},max_bytes=20_000_000)
    stats = report.get('search_stats') or {}
    if (report.get('round_id') != ident or report.get('partial_error') or not report.get('candidates')
            or not isinstance(stats,dict) or stats.get('pool_version') or stats.get('ranking_fallback')
            or report.get('work_days') != settings.get('work_days')
            or report.get('recommendation_mode') != (settings['model_provider'] if settings.get('use_codex_model') else 'rules')):
        return None
    stamp = datetime.fromisoformat(report['generated_at'])
    if not stamp.tzinfo or not 0 <= time.time()-stamp.timestamp() < TTL:
        return None
    if settings.get('use_codex_model'):
        last = (report.get('planning_model',report.get('model')),report.get('planning_effort',report.get('reasoning_effort')))
        if planning_options(settings,state.parent) != last:
            return None
    interests = state/'interests.json'
    if interests.is_file() and interests.stat().st_mtime > stamp.timestamp():
        return None
    queue = []
    for row in report.get('discovery_log',[])[:1000]:
        if not isinstance(row,dict) or row.get('stage')!='queued':
            continue
        name = github_repo(row.get('repo'))
        if not name or name != row.get('repo') or not isinstance(row.get('queries'),list):
            continue
        terms = []
        for raw in row['queries'][:6]:
            if isinstance(raw,str):
                term = raw.partition(' created:')[0].partition(' pushed:')[0]
                if valid_query(term) or term=='MCP':
                    terms.append(term)
        channels = [c for c in ('recent','long_term','trending','tools') if c in (row.get('channels') or [])]
        if terms and channels:
            # This placeholder is never used as proof of visibility. refresh_public checks every name.
            queue.append(dict(repo=dict(full_name=name,private=False),queries=terms,channels=channels,
                              pain='上次检索方向：'+terms[0],trend={}))
    if not queue:
        return None
    return dict(id=ident,at=stamp.timestamp(),remaining=len(queue),queue=interleave(queue),plan=dict(needs=[],filter_stats={}))


def _get(state, settings, ident):
    if not retry.valid_id(ident):
        return None
    if not (state/POOL).exists():
        return _legacy_pool(state,settings,ident)
    entry = read_json(state/POOL, {}, max_bytes=MAX_BYTES)
    if (entry.get('id') != ident or not 0 <= time.time() - entry.get('at',0) < TTL
            or not isinstance(entry.get('remaining'),int) or not 0 < entry['remaining'] <= 450
            or entry.get('scope') != _scope(state, settings) or not entry.get('data')):
        return None
    return entry


def info(state, settings, ident=None):
    try:
        entry = _get(state,settings,ident or _report_id(state)) if settings else None
        if entry:
            return {'available':True, 'remaining':entry['remaining']}
    except (ValueError, OSError, TypeError, KeyError, OverflowError, AttributeError):
        pass
    return {'available':False,'remaining':0,'reason':'没有可复用的候选，或分析条件已改变。请先生成推荐。'}


def _unseal(entry):
    blob = base64.b64decode(entry['data'], validate=True)
    body = json.loads(_dpapi(ctypes.create_string_buffer(blob), len(blob), protect=False))
    if (body['id']==entry['id'] and body['at']==entry['at'] and body['scope']==entry['scope']
            and isinstance(body.get('queue'),list) and len(body['queue'])==entry['remaining']):
        return body
    raise ValueError('Inconsistent pool metadata')


def restore_reserves(discovery, ident, settings):
    """Resume supplemental discovery without losing unreviewed primary hits."""
    try:
        entry = read_json(discovery.state/STAGED, {}, max_bytes=MAX_BYTES)
        if (entry.get('id') == ident and entry.get('data') and entry.get('scope') == _scope(discovery.state,settings)
                and 0 <= time.time()-entry['at'] < TTL):
            discovery.reserves = [row for row in _unseal(entry)['queue']
                if discovery.entries.get(row['repo']['full_name'].lower(),{}).get('stage')=='queued']
    except (ValueError, OSError, TypeError, KeyError, OverflowError, AttributeError, RecursionError):
        pass


def load(state, settings):
    try:
        entry = _get(state,settings,_report_id(state))
        if entry:
            return entry if 'queue' in entry else _unseal(entry)
    except (OSError, ValueError, KeyError, TypeError, OverflowError, RecursionError, AttributeError):
        pass
    raise ModelError('batch_expired')


def stage(discovery, ident, settings, plan=None, *, at=None):
    """Keep remaining entries in their ranked order. Only publish after the report commits."""
    discovery.result['search_stats']['pool_version'] = 1
    if not retry.valid_id(ident):
        return
    try:
        rows, seen = [], set()
        # Supplemental searches can also contain a hit from the first search.
        for item in discovery.reserves:
            repo = item['repo']
            key = repo['full_name'].lower()
            if (key in seen or discovery.entries[key]['stage'] != 'queued' or repo.get('private') is not False
                    or repo.get('visibility','public') != 'public' or repo.get('archived') or repo.get('disabled')
                    or is_noise(repo.get('description'))):
                continue
            seen.add(key)
            public = {k:repo[k] for k in FIELDS if k in repo}
            public['description'] = brief(repo.get('description'))
            rows.append(dict(repo=public, queries=item['queries'],
                             channels=item['channels'], pain=item['pain'], trend=item['trend']))
        header = dict(id=ident, at=at if at is not None else time.time(), scope=_scope(discovery.state,settings))
        rows = rows[:450]
        while rows:
            raw = json.dumps(dict(**header, queue=rows, plan=plan), ensure_ascii=False).encode()
            if len(raw) <= 2_000_000:
                break
            rows = rows[:len(rows)//2]
        sealed = _dpapi(ctypes.create_string_buffer(raw), len(raw), protect=True) if rows else b''
        atomic_json(discovery.state/STAGED, dict(**header, remaining=len(rows),
                    data=base64.b64encode(sealed).decode('ascii')), backup=False)
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        pass


def commit(state, ident, *, preserve_report=False):
    """The report ID gates access. A stale or interrupted staging file is never used."""
    try:
        record = read_json(state/STAGED, {}, max_bytes=MAX_BYTES)
        if not retry.valid_id(ident) or record.get('id') != ident:
            return
        if preserve_report and record.get('data'):
            body = _unseal(record)
            record['id'] = body['id'] = _report_id(state)
            raw = json.dumps(body,ensure_ascii=False).encode()
            record['data'] = base64.b64encode(_dpapi(ctypes.create_string_buffer(raw),len(raw),protect=True)).decode()
        atomic_json(state/POOL,record,backup=False)
        atomic_json(state/STAGED,{},backup=False)
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        pass


def take(discovery, batch):
    """Reapply current filters and do not issue another repository search."""
    result = discovery.result
    stats = result['search_stats']
    stats.update(next_batch=True,rounds=stats['rounds']+1)
    queue = []
    for item in batch['queue']:
        repo = item['repo']
        name = repo['full_name']
        key = name.lower()
        stars = repo.get('stargazers_count')
        if (key in discovery.entries or key in discovery.blocked or key in discovery.installed
                or repo.get('private') is not False or repo.get('visibility','public')!='public'
                or repo.get('archived') or repo.get('disabled') or is_noise(repo.get('description'))
                or (type(stars) is int and stars < result['min_stars'])):
            continue
        discovery.entries[key] = dict(repo=name,channels=item['channels'],queries=item['queries'],
                                      stage='queued',reason='尚未进入本批核验范围。')
        queue.append(item)
    if not queue:
        raise ModelError('batch_filtered')
    return queue


def refresh_public(github, item, minimum):
    """Before fetching files from a cached candidate, check visibility, identity and current Stars."""
    from .github import valid_repo
    name = valid_repo(item['repo']['full_name'])
    repo = github.get('/repos/' + name)
    if (not isinstance(repo,dict) or str(repo.get('full_name','')).lower() != name.lower()
            or repo.get('private') is not False or repo.get('visibility','public') != 'public'
            or repo.get('archived') or repo.get('disabled') or type(repo.get('stargazers_count')) is not int
            or repo['stargazers_count'] < minimum or is_noise(repo.get('description'))):
        return None
    if hasattr(github,'mark_public'):
        github.mark_public(name,repo.get('pushed_at'))
    return dict(repo, description=brief(repo.get('description')))
