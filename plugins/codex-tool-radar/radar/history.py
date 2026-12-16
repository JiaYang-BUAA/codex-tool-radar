"""Bounded, local-only Codex history evidence. Never sends history to a service."""
from __future__ import annotations
import json
import re
import sqlite3
import time
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path


def _date(value):
    try:
        d = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        return d.replace(tzinfo=timezone.utc) if d.tzinfo is None else d
    except (ValueError, TypeError):
        return None


def weighted_titles(context):
    # The caller already limited the window. Pass weights instead of exact timestamps to the model.
    cutoff = datetime.now(timezone.utc) - timedelta(days=3)
    for thread in context.get('recent_threads', []):
        title = thread.get('title', '').strip()
        if title and title.casefold() not in ('guardian review', 'new conversation', 'new chat'):
            stamp = _date(thread.get('updated_at'))
            yield title, 2 if stamp and stamp >= cutoff else 1


def indexed_threads(home: Path, cutoff: datetime, warnings: list):
    """Latest title per thread since cutoff, without reading any conversation body."""
    threads = {}
    index = home / 'session_index.jsonl'
    try:
        with index.open(encoding='utf-8') as stream:
            for line in stream:
                if len(line) > 100_000:
                    continue
                try:
                    item = json.loads(line)
                    stamp = _date(item.get('updated_at'))
                    ident = item.get('id')
                    if not isinstance(ident, str) or not stamp or stamp < cutoff:
                        continue
                    if ident not in threads or stamp > threads[ident][0]:
                        threads[ident] = (stamp, {'id': ident, 'title': str(item.get('thread_name', ''))[:500], 'updated_at': stamp.isoformat()})
                except (ValueError, AttributeError):
                    warnings.append('Malformed session index entry skipped.')
    except OSError:
        warnings.append('Session index unavailable; use the host chat-history tools if available.')
    ordered = sorted(threads.values(), key=lambda t: t[0], reverse=True)
    return [thread for _, thread in ordered
            if thread['title'].strip().casefold() != 'guardian review']


def recent_work(home: Path, days=14, limit=30) -> dict:
    """Use limit=None for a whole window of titles. Usage sampling stays bounded."""
    home = Path(home)
    if days <= 0 or (limit is not None and limit <= 0):
        raise ValueError('days and limit must be positive')
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    warnings = []
    counts = Counter()
    selected = indexed_threads(home, cutoff, warnings)[:limit]
    db_examined = 0
    db_threads = set()
    db_path = home / 'thread_history_1.sqlite'
    if db_path.is_file():
        connection = None
        try:
            connection = sqlite3.connect(db_path.resolve().as_uri() + '?mode=ro', uri=True, timeout=1)
            connection.execute('PRAGMA query_only=ON')
            deadline = time.monotonic() + 8
            connection.set_progress_handler(lambda: int(time.monotonic() > deadline), 2000)
            for thread in selected[:30]:
                cursor = connection.execute("SELECT item_type, item_json FROM thread_items WHERE thread_id=? AND created_at_ms>=? AND item_type IN ('commandExecution','mcpToolCall','dynamicToolCall') AND length(item_json)<=500000 LIMIT 500", (thread['id'], int(cutoff.timestamp()*1000)))
                batch = Counter()
                for item_type, raw in cursor:
                    db_examined += 1
                    try:
                        item = json.loads(raw)
                        status = item.get('status')
                        if status not in ('completed', 'failed'):
                            continue
                        suffix = '' if status == 'completed' else '_failed_attempt'
                        plugin = item.get('pluginId')
                        if isinstance(plugin, str) and re.fullmatch(r'[\w@.\-/]+', plugin):
                            batch[('plugin_call' + suffix, plugin)] += 1
                        if item_type == 'commandExecution':
                            command = item.get('command', '')
                            if isinstance(command, str) and re.search(r'Get-Content|read_text|readFile|\bcat\s', command):
                                for skill in set(re.findall(r'[/\\]([a-zA-Z0-9_-]+)[/\\]+SKILL\.md', command)):
                                    batch[('skill_read' + suffix, skill)] += 1
                        elif item_type == 'mcpToolCall':
                            server, tool = item.get('server'), item.get('tool')
                            if all(isinstance(v, str) and re.fullmatch(r'[\w.\-]+', v) for v in (server, tool)):
                                batch[('mcp_tool' + suffix, f'mcp__{server}__{tool}')] += 1
                        elif item_type == 'dynamicToolCall':
                            tool = item.get('tool')
                            if isinstance(tool, str) and re.fullmatch(r'mcp__[\w.\-]+', tool):
                                batch[('mcp_tool' + suffix, tool)] += 1
                    except (ValueError, AttributeError, TypeError):
                        warnings.append('Malformed database history item skipped.')
                counts.update(batch)
                db_threads.add(thread['id'])
        except sqlite3.Error:
            warnings.append('Database history unavailable, unsupported, or time budget exceeded; legacy fallback may be incomplete.')
        finally:
            if connection is not None:
                connection.close()
    examined = 0
    # Restrict discovery to date directories; do not walk years of old rollouts.
    candidates = []
    for offset in range(min(days + 2, 367)):
        day = datetime.now(timezone.utc) - timedelta(days=offset)
        directory = home / 'sessions' / day.strftime('%Y/%m/%d')
        if directory.is_dir():
            candidates.extend(directory.glob('*.jsonl'))
    candidates.sort(key=lambda p: p.name, reverse=True)
    for path in candidates[:100]:
        if any(thread_id in path.name for thread_id in db_threads):
            continue
        try:
            if path.stat().st_size > 8_000_000:
                warnings.append('An oversized rollout was skipped.')
                continue
            examined += 1
            with path.open(encoding='utf-8') as stream:
                for line in stream:
                    if len(line) > 500_000:
                        continue
                    try:
                        event = json.loads(line)
                        stamp = _date(event.get('timestamp'))
                        if not stamp or stamp < cutoff:
                            continue
                        payload = event.get('payload', {})
                        if event.get('type') != 'response_item' or payload.get('type') != 'function_call':
                            continue
                        name = payload.get('name', '')
                        if name.startswith('mcp__'):
                            counts[('mcp_tool', name)] += 1
                        # Only explicit read commands qualify; an available-skills catalogue does not.
                        args = payload.get('arguments', '')
                        if isinstance(args, str) and name in ('exec_command', 'functions.exec', 'exec'):
                            if re.search(r'Get-Content|read_text|readFile|\bcat\s', args):
                                for skill in set(re.findall(r'[/\\]([a-zA-Z0-9_-]+)[/\\]+SKILL\.md', args)):
                                    counts[('skill_read', skill)] += 1
                    except (ValueError, AttributeError, TypeError):
                        warnings.append('Malformed rollout entry skipped.')
        except OSError:
            warnings.append('An unreadable rollout was skipped.')
    warnings.append('Usage is partial evidence from bounded database history and legacy rollouts, not a complete usage ranking; unsupported calls and tool calls without readable skill paths may be absent.')
    return {
        'recent_threads': selected,
        'usage_evidence': [{'type': kind, 'name': name, 'count': count} for (kind, name), count in counts.most_common()],
        'coverage': {'rollouts_examined': examined, 'max_rollouts': 100, 'db_items_examined': db_examined, 'db_threads_examined': len(db_threads), 'partial': True},
        'warnings': list(dict.fromkeys(warnings)),
    }
