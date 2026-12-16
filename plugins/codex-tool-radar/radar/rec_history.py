"""Local repository history shared by all three recommendation modes."""
from datetime import datetime, timedelta, timezone
import re

from .state import atomic_json, read_json

REPEAT_DAYS = (0, 7, 30, 90, -1)


def windows(values):
    work = values.get('work_days', 7)
    repeat = values.get('repeat_days', 0)
    if type(work) is not int or not 1 <= work <= 365:
        raise ValueError('Invalid work period')
    if type(repeat) is not int or repeat not in REPEAT_DAYS:
        raise ValueError('Invalid repeat period')
    return {'work_days': work, 'repeat_days': repeat}


def _repo(value):
    if (isinstance(value, str) and re.fullmatch(r'[a-zA-Z0-9_.-]{1,100}/[a-zA-Z0-9_.-]{1,100}', value)
            and not any(part in ('.', '..') for part in value.split('/'))):
        return value.lower()
    return None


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


def _merge(records, report):
    """Only final selections count. Do not store prompts, work titles or README excerpts."""
    stamp = _time(report.get('generated_at'))
    rows = report.get('candidates')
    if not stamp or not isinstance(rows, list):
        return
    for row in rows:
        if not isinstance(row, dict):
            continue
        name = row.get('full_name')
        repo = _repo(name)
        if not repo:
            continue
        old = records.get(repo, {})
        last = _time(old.get('at'))
        if last and last >= stamp:
            continue
        stars = row.get('stargazers_count')
        same_round = bool(report.get('round_id')) and old.get('round_id') == report['round_id']
        records[repo] = {**old, 'feedback':old.get('feedback', 'shown'), 'at':stamp.isoformat(),
                         'round_id':report.get('round_id'),
                         'times_recommended':old.get('times_recommended', 0) + (0 if same_round else 1),
                         'full_name':name, 'project_name':str(row.get('project_name') or name.split('/')[1])[:150],
                         'project_description':str(row.get('project_description') or row.get('description') or '')[:500],
                         'stargazers_count':stars if type(stars) is int and stars >= 0 else None}


def history(state):
    records = stored(state)
    # Older releases kept only the current report and its backup. Import on read,
    # then persist both on the next successful recommendation or feedback change.
    reports = []
    for name in ('recommend.json.bak', 'recommend.json'):
        try:
            report = read_json(state/'reports'/name, {}, max_bytes=20_000_000)
        except (OSError, ValueError):
            continue
        reports.append(report)
    _backfill_counts(state, records, reports)
    for report in reports:
        _merge(records, report)
    return records


def excluded(records, days, *, now=None):
    windows({'repeat_days':days})
    blocked = set(dismissed(records))
    if days == -1:
        return set(records)
    if days:
        cutoff = (now or datetime.now(timezone.utc)) - timedelta(days=days)
        blocked.update(name for name, item in records.items() if (t := _time(item.get('at'))) and t > cutoff)
    return blocked


def record_report(state, report):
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


def page(state, offset=0, limit=30, filter='all'):
    if (type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 50
            or filter not in ('all','dismissed')):
        raise ValueError('Invalid history page')
    entries = [(name, item) for name, item in history(state).items()
               if filter == 'all' or item.get('feedback') == 'rejected']
    earliest = datetime.min.replace(tzinfo=timezone.utc)
    entries.sort(key=lambda pair: _time(pair[1].get('at')) or earliest, reverse=True)
    items = []
    for repo, item in entries[offset:offset+limit]:
        name = item.get('full_name')
        if _repo(name) != repo:
            name = repo
        stamp = _time(item.get('at'))
        items.append({'full_name':name, 'project_name':item.get('project_name') or name.split('/')[1],
                      'project_description':item.get('project_description') or '',
                      'project_url':'https://github.com/'+name, 'stargazers_count':item.get('stargazers_count'),
                      'times_recommended':item.get('times_recommended') or None,
                      'at':stamp.isoformat() if stamp else None, 'feedback':item.get('feedback','shown')})
    return {'items':items,'total':len(entries)}
