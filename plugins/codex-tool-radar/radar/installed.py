"""One read-only view shared by the dashboard, update checks and recommendation paths."""
from datetime import datetime, timezone
from pathlib import Path
import re
import threading
import time

from .identity import InstalledIndex
from .inventory import filter_installed, github_repo, scan
from .projects import scan_projects
from .state import read_json
from .updates import installation_id


def apply_sources(items, config, *, identity_only=False):
    """Honor existing CLI registrations without exposing them as a second installation type."""
    for item in items:
        entry = config.get(item.get('id'))
        if not isinstance(entry, dict) or not github_repo(entry.get('repo')):
            continue
        item['source'] = {k:v for k,v in entry.items() if k not in ('version','installation_signature')}
        # An explicitly registered version is valid only while its original
        # fingerprint matches, even in the lightweight sidebar scan.
        if entry.get('version') and entry.get('installation_signature'):
            from .updates import _signature, _local_tree
            try:
                unchanged = _signature(_local_tree(Path(item['path']))) == entry['installation_signature']
            except (ValueError, OSError):
                unchanged = False
            item['version'] = entry['version'] if unchanged else None
            item['version_evidence'] = ('explicit_version_with_unchanged_installation_fingerprint'
                                        if unchanged else 'installation_changed_reverification_required')


def effective(home, items, state=None, *, identity_only=True):
    state = state or Path(home)/'tool-radar'
    apply_sources(items, read_json(state/'sources.json', {}), identity_only=identity_only)
    active = filter_installed(home, items, identity_only=identity_only)
    # A packaged plugin can itself ship a command. Do not repeat that tool as a project.
    roots = {str(src.get('repo','')).lower() for row in active
             if row.get('kind') in ('plugin','mcp','project')
             and (src := row.get('source')) and src.get('subpath') == ''}
    active.extend(row for row in scan_projects(home, identity_only=identity_only)
                  if row['source']['repo'].lower() not in roots)
    return active


def _label(value):
    if (isinstance(value, str) and 0 < len(value) <= 150
            and not re.search(r'(?i)[\x00-\x1f\\:/?#]|gh[pousr]_|github_pat_|(?:^|\s)sk-', value)):
        return value
    return None


def _public(row):
    result = {'id':row['id'], 'name':_label(row['name']) or '未命名工具',
              'kind':row['kind'], 'version':_label(row.get('version'))}
    if row.get('managed_by'):
        result['managed_by'] = row['managed_by']
    if _label(row.get('owner')):
        result['owner'] = row['owner']
    repo = github_repo((row.get('source') or {}).get('repo'))
    if repo:
        result['repository'] = 'https://github.com/' + repo
    result['installation_id'] = installation_id(row)
    return result


def current_updates(report, items):
    live = {row['id']:row for row in items if not row.get('managed_by')}
    known = {key for key,item in live.items() if item.get('repository')}
    if report is None:
        report = {}
    pending = report.get('deferred_ids')
    report['deferred_ids'] = [key for key in pending if isinstance(key, str) and key in live] if isinstance(pending, list) else []
    valid, stale = [],set()
    for row in report.get('results', []):
        item = live.get(row.get('id')) if isinstance(row.get('id'), str) else None
        if not item:
            continue
        if (str(row.get('repository') or '').casefold() != str(item.get('repository') or '').casefold()
                or row.get('installed_version') and row['installed_version'] != item.get('version')
                or row.get('installation_id') and row['installation_id'] != item.get('installation_id')
                or not row.get('installation_id') and row.get('status') in ('update_available','local_modified_upstream_changed')):
            # Never turn a legacy update or an old version into a current prompt.
            stale.add(item['id'])
            continue
        valid.append(dict(row, name=item['name'], kind=item['kind']))
    report['results'] = valid
    recorded = known.intersection(row['id'] for row in valid)
    coverage = dict(total=len(known), recorded=len(recorded), remaining=len(known-recorded),
                    managed=len(items)-len(live))
    if stale:
        coverage['stale_ids'] = sorted(stale)
    return coverage


class InventoryCache:
    """Never block the sidebar handshake on Git, PATH or a cold plugin cache."""
    def __init__(self, home):
        self.home = home
        self._lock = threading.Lock()
        self._index = None
        self._view = {'items':[], 'generated_at':None, 'refreshing':False}
        self._expires = 0

    def read(self, refresh=False):
        with self._lock:
            if not self._view['refreshing'] and (refresh or time.monotonic() >= self._expires):
                self._view = {**self._view, 'refreshing':True}
                threading.Thread(target=self._scan, name='radar-inventory', daemon=True).start()
            return self._view, self._index

    def _scan(self):
        try:
            inventory = scan(self.home, identity_only=True)
            if any(w.startswith('Cannot parse config.toml') for w in inventory.get('warnings', [])):
                raise ValueError('Invalid local configuration')
            items = effective(self.home, inventory['items'])
            index = InstalledIndex(items)
            view = {'items':[_public(row) for row in items], 'refreshing':False,
                    'generated_at':datetime.now(timezone.utc).isoformat()}
        except Exception:
            # A transient read failure must not clear the last known inventory.
            with self._lock:
                self._view = {**self._view, 'refreshing':False, 'error':True}
                self._expires = time.monotonic() + 45
            return
        with self._lock:
            self._view, self._index = view, index
            self._expires = time.monotonic() + 45
