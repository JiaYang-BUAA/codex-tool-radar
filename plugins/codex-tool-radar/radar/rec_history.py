"""Local repository history shared by all three recommendation modes."""
from datetime import datetime, timedelta, timezone

from .identity import candidate_target, repository_key as _repo
from .github import brief
from .state import atomic_json, read_json

SMART = -2
REPEAT_DAYS = (SMART, 0, 7, 30, 90, -1)


def windows(values):
    work = values.get('work_days', 7)
    repeat = values.get('repeat_days', 0)
    if type(work) is not int or not 1 <= work <= 365:
        raise ValueError('Invalid work period')
    if type(repeat) is not int or repeat not in REPEAT_DAYS:
        raise ValueError('Invalid repeat period')
    return {'work_days': work, 'repeat_days': repeat}


def _time(value):
    try:
        stamp = datetime.fromisoformat(str(value))
        return stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def stored(state, warnings=None):
    records = read_json(state/'recommendations.json', {}, warnings=warnings)
    return {name.lower(): item for name, item in records.items() if _repo(name) and isinstance(item, dict)}


def dismissed(records):
    return sorted(repo for repo, item in records.items() if item.get('feedback') == 'rejected')


def _backfill_counts(state, records, reports):
    """Old releases saved only the most recent time. Count distinct retained rounds."""
    legacy = {}
    for repo, item in records.items():
        count = item.get('times_recommended')
        if type(count) is not int or count < 1:
            stamp = _time(item.get('at'))
            legacy[repo] = {stamp} if stamp else set()
    if not legacy:
        return
    try:
        previous = read_json(state/'recommendations.json.bak', {})
    except (OSError, ValueError):
        previous = {}
    for name, item in previous.items():
        repo = _repo(name)
        if repo in legacy and isinstance(item, dict) and (stamp := _time(item.get('at'))):
            legacy[repo].add(stamp)
    for report in reports:
        stamp = _time(report.get('generated_at'))
        if stamp and isinstance(report.get('candidates'), list):
            for row in report['candidates']:
                if isinstance(row, dict) and (repo := _repo(row.get('full_name'))) in legacy:
                    legacy[repo].add(stamp)
    for repo, stamps in legacy.items():
        # Newer reports are counted by _merge, together with their metadata.
        last = _time(records[repo].get('at'))
        records[repo]['times_recommended'] = sum(t <= last for t in stamps) if last else 0


def match_terms(queries):
    # Retain only public search vocabulary, never work titles, prompts or generated reasons.
    if not isinstance(queries, list):
        return []
    generic = {'agent','agents','tools','tool','skill','skills','automation','github','python','mcp'}
    return sorted({term for query in queries[:10] if isinstance(query,str)
                   for term in query.lower().split() if term.isascii() and term.isalpha()
                   and 3 <= len(term) <= 24 and term not in generic})[:24]


def repeat_signal(record, repo, queries, recent=False, *, now=None):
    if not record or not record.get('times_recommended'):
        return 0, 'new'
    last = _time(record.get('at'))
    pushed = _time(repo.get('pushed_at'))
    old = _time(record.get('pushed_at'))
    terms = match_terms(queries)
    prior = record.get('match_terms')
    if last and pushed and pushed > last and (not old or pushed > old):
        return 0, 'updated'
    if recent and terms and isinstance(prior,list) and prior and not set(terms).intersection(prior):
        return 0, 'different_need'
    if record.get('feedback') == 'accepted':
        return 0, 'useful'
    count = record.get('times_recommended')
    penalty = 1 if type(count) is not int or count < 2 else 2 if count <= 3 else 4
    if last and (now or datetime.now(timezone.utc)) - last >= timedelta(days=30):
        penalty = max(0, penalty-2)
    return penalty, 'seen'


def _merge(records, report):
    """Only final selections count. Do not store prompts, work titles or README excerpts."""
    stamp = _time(report.get('generated_at'))
    rows = report.get('candidates')
    if not stamp or not isinstance(rows, list):
        return
    # Several tools from a single repository still count as one recommendation.
    # Keep their exact targets together so a partial install cannot badge them all.
    grouped = {}
    for row in rows:
        if isinstance(row, dict) and (repo := _repo(row.get('full_name'))):
            grouped.setdefault(repo, []).append(row)
    for repo, candidates in grouped.items():
        old = records.get(repo, {})
        last = _time(old.get('at'))
        if last and last > stamp:
            continue
        targets = [candidate_target(candidate) for candidate in candidates]
        if last == stamp:
            # Backfill older history from the retained report without recounting.
            old.setdefault('targets', targets)
            continue
        row = candidates[0]
        name = row['full_name']
        stars = row.get('stargazers_count')
        same_round = bool(report.get('round_id')) and old.get('round_id') == report['round_id']
        records[repo] = {**old, 'feedback':old.get('feedback', 'shown'), 'at':stamp.isoformat(),
                         'round_id':report.get('round_id'), 'targets':targets,
                         'pushed_at':str(row.get('pushed_at') or '')[:40],
                         'match_terms':match_terms(row.get('matched_queries')),
                         'times_recommended':old.get('times_recommended', 0) + (0 if same_round else 1),
                         'full_name':name, 'project_name':str(row.get('project_name') or name.split('/')[1])[:150],
                         'project_description':brief(row.get('project_description') or row.get('description')),
                         'stargazers_count':stars if type(stars) is int and stars >= 0 else None}


def _read_report(state, name):
    try:
        return read_json(state/'reports'/name, {}, max_bytes=20_000_000)
    except (OSError, ValueError):
        return {}


def _preview(report):
    stats = report.get('search_stats')
    return isinstance(stats, dict) and stats.get('ranking_fallback') is True


def _include_reports(state, records, reports):
    # Older releases kept only the current report and its backup. Import on read,
    # then persist both on the next successful recommendation or feedback change.
    reports = [report for report in reports if not _preview(report)]
    _backfill_counts(state, records, reports)
    for report in reports:
        _merge(records, report)
    return records


def history(state):
    records = stored(state)
    reports = [_read_report(state, name) for name in ('recommend.json.bak', 'recommend.json')]
    return _include_reports(state, records, reports)


def card_counts(state, report, records, *, round_id=None):
    """Annotate visible final cards from the same per-repository counts as history."""
    if not isinstance(report, dict) or _preview(report):
        return
    rows = [row for row in report.get('candidates', []) if isinstance(row, dict) and not row.get('ranking_fallback')]
    keys = {_repo(row.get('full_name')) for row in rows} - {None}
    stamp = _time(report.get('generated_at'))
    counts = {key: dict(records.get(key, {})) for key in keys}
    def up_to_date(item):
        count = item.get('times_recommended')
        last = _time(item.get('at'))
        return type(count) is int and count > 0 and (not stamp or (last and last >= stamp))

    if not all(map(up_to_date, counts.values())):
        # Current installations have already committed the count before publishing
        # the report. Only legacy or recovered history needs the backup report.
        previous = _read_report(state, 'recommend.json.bak')
        current = dict(report, candidates=rows, round_id=round_id or report.get('round_id'))
        _include_reports(state, counts, [previous, current])
    for row in rows:
        count = counts.get(_repo(row.get('full_name')), {}).get('times_recommended')
        if type(count) is int and count > 0:
            row['times_recommended'] = count


def excluded(records, days, *, now=None):
    windows({'repeat_days':days})
    blocked = set(dismissed(records))
    if days == -1:
        return set(records)
    if days > 0:
        cutoff = (now or datetime.now(timezone.utc)) - timedelta(days=days)
        blocked.update(name for name, item in records.items() if (t := _time(item.get('at'))) and t > cutoff)
    return blocked


def record_report(state, report):
    if _preview(report):
        return
    # Caller holds record.lock; re-read feedback that changed during a long search.
    records = history(state)
    blocked = excluded(records, report.get('repeat_days', 0))
    if report.get('round_id'):
        # Continuing a partial round must not hide or double-count its first picks.
        blocked.difference_update(k for k,v in records.items() if v.get('round_id') == report['round_id']
                                  and v.get('feedback') != 'rejected')
    if 'candidates' in report:
        report['candidates'] = [c for c in report['candidates'] if _repo(c.get('full_name')) not in blocked]
    for entry in report.get('discovery_log',[]):
        if entry.get('stage') == 'selected' and _repo(entry.get('repo')) in blocked:
            entry.update(stage='filtered',reason='生成期间已隐藏或进入重复推荐间隔。')
    _merge(records, report)
    if records:
        atomic_json(state/'recommendations.json', records)


def feedback(state, name, value, *, existing_only=False):
    # Caller holds record.lock. Dismissing/restoring never restarts the repeat timer.
    repo = _repo(name)
    records = history(state)
    if not repo or (existing_only and repo not in records):
        raise ValueError('Unknown repository')
    record = records.setdefault(repo, {'full_name':name})
    if not existing_only and (value == 'shown' or not record.get('at')):
        record['at'] = datetime.now(timezone.utc).isoformat()
        record['times_recommended'] = record.get('times_recommended', 0) + 1
    if value == 'rejected' and record.get('feedback') == 'accepted':
        record['was_accepted'] = True
    if existing_only and value in ('accepted','clear_accepted') and record.get('feedback') == 'rejected':
        raise ValueError('Restore a dismissed repository before rating it')
    if existing_only and value == 'clear_accepted':
        record['feedback'] = 'shown'
    elif existing_only and value == 'shown':
        if record.get('feedback') == 'rejected':
            record['feedback'] = 'accepted' if record.pop('was_accepted', False) else 'shown'
    elif value != 'shown' or not record.get('feedback'):
        record['feedback'] = value
    atomic_json(state/'recommendations.json', records)
    return {'dismissed_repos':dismissed(records), 'feedback':record.get('feedback')}


def page(state, offset=0, limit=30, filter='all', sort='time', direction='desc', installed=None):
    if (type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 50
            or filter not in ('all','dismissed') or sort not in ('time','count','stars')
            or direction not in ('desc','asc')):
        raise ValueError('Invalid history page')
    entries = [(name, item) for name, item in history(state).items()
               if filter == 'all' or item.get('feedback') == 'rejected']
    earliest = datetime.min.replace(tzinfo=timezone.utc)
    # Sort the entire filtered collection before paging. Newest first breaks numeric ties.
    entries.sort(key=lambda pair: pair[0])
    entries.sort(key=lambda pair: _time(pair[1].get('at')) or earliest, reverse=True)
    def order(pair):
        row = pair[1]
        if sort == 'time':
            stamp = _time(row.get('at'))
            value = (stamp - earliest).total_seconds() if stamp else None
        else:
            value = row.get('times_recommended' if sort == 'count' else 'stargazers_count')
            if type(value) is not int or value < (1 if sort == 'count' else 0):
                value = None
        return (value is None, 0 if value is None else (-value if direction == 'desc' else value))
    entries.sort(key=order)
    items = []
    for repo, item in entries[offset:offset+limit]:
        name = item.get('full_name')
        if _repo(name) != repo:
            name = repo
        stamp = _time(item.get('at'))
        items.append({'full_name':name, 'project_name':item.get('project_name') or name.split('/')[1],
                      'project_description':brief(item.get('project_description')),
                      'project_url':'https://github.com/'+name, 'stargazers_count':item.get('stargazers_count'),
                      'times_recommended':item.get('times_recommended') or None,
                      'at':stamp.isoformat() if stamp else None, 'feedback':item.get('feedback','shown')})
        if installed is not None:
            targets = item.get('targets', [item])
            items[-1]['installed'] = bool(isinstance(targets, list) and targets and all(
                isinstance(target, dict) and installed.matches({**target, 'full_name':name})
                for target in targets))
    return {'items':items,'total':len(entries)}
