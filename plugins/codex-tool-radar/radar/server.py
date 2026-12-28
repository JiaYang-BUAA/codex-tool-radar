"""Local stdio MCP + sidebar application bridge. Python standard library only."""
from __future__ import annotations
import base64
from datetime import datetime, timezone
import json
import os
import re
from pathlib import Path
import subprocess
import sys
import threading
from . import __version__ as VERSION, releases
from .model_config import API_EFFORTS, EFFORTS, PLANNING_FIELDS, PROVIDERS, ModelError, api_models, codex_catalog, key_status
from . import batches, diagnostics, interests, rec_history, retry, usage
from .github import brief, is_noise
from .installed import InventoryCache, current_updates
from .key_store import Exchange, github_token_path, save_github_token
from .scheduler import process_lock, ACTIONS, BusyError, load_settings, read_json, run_action, save_settings

# The host may keep old tool metadata across a live plugin update. Versioned
# aliases are names only, never interpreted as filesystem paths.
URI = 'ui://tool-radar/app.html'
VERSIONED_URI = re.compile(r'ui://tool-radar/' + releases.VERSION + r'/app\.html')
MIME = 'text/html;profile=mcp-app'
PANEL_LOG_LIMIT = 1024
REPORT_NAMES = {'diagnose': '效率诊断', 'context': '使用统计', 'inventory': '本地工具', 'discover': '搜索',
                'updates': '更新检查', 'recommend': '推荐'}
REPORT_LISTS = {'context': 'usage_evidence', 'inventory': 'items', 'discover': 'candidates',
                'updates': 'results', 'recommend': 'candidates'}
ICON = 'data:image/svg+xml;base64,' + base64.b64encode((Path(__file__).resolve().parents[1] / 'assets' / 'radar.svg').read_bytes()).decode()


def stamp():
    return datetime.now(timezone.utc).isoformat()


def panel_quota(quota):
    """Never send raw upstream headers, bodies or token metadata to the panel."""
    if not isinstance(quota, dict):
        return None
    auth, status = quota.get('auth'), quota.get('status')
    if auth not in ('token','gh','anonymous','unknown') or status not in ('ok','limited','unavailable','unauthorized'):
        return None
    try:
        checked = datetime.fromisoformat(quota['checked_at'])
        if not checked.tzinfo:
            return None
    except (KeyError, TypeError, ValueError):
        return None
    view = {'auth':auth, 'status':status, 'checked_at':checked.isoformat()}
    for field in ('retry_at','cache_hits'):
        value = quota.get(field)
        if type(value) is int and 0 <= value <= 253402300799:
            view[field] = value
    for resource in ('core','search'):
        row = quota.get(resource)
        view[resource] = {}
        if isinstance(row, dict):
            for name in ('limit','remaining','reset'):
                value = row.get(name)
                if type(value) is int and 0 <= value <= 253402300799:
                    view[resource][name] = value
    return view


def _failed_preview(directory, run, installed, dismissed):
    """A failed attempt can only supply a read-only preview, never the main cards."""
    if not (isinstance(run, dict) and run.get('status') == 'partial' and run.get('ranking_preview') is True
            and retry.valid_id(run.get('run_id'))):
        return None
    try:
        preview = read_json(directory/'ranking-preview.json', None, max_bytes=20_000_000)
        if not isinstance(preview, dict) or preview.get('preview_id') != run['run_id']:
            return None
        stats = preview.get('search_stats')
        if not isinstance(stats, dict) or stats.get('ranking_fallback') is not True:
            return None
        # Versions through 1.0.9 put the raw preview in candidates.
        rows = preview.get('preview_candidates', preview.get('candidates'))
        if not isinstance(rows, list):
            return None
        safe = [row for row in retry.preview_rows(rows, limit=30)
                if row['full_name'].lower() not in dismissed and (installed is None or not installed.matches(row))]
        evaluated, verified = stats.get('evaluated', 0), stats.get('verified', len(rows))
        if not (type(evaluated) is int and type(verified) is int and 0 <= evaluated <= verified <= 60):
            return None
        return dict(candidates=safe, total=len(safe), evaluated=evaluated, verified=verified)
    except (OSError, ValueError, RecursionError):
        return None


def panel_report(action, report, installed=None):
    """Keep the full local report on disk. Only pass dashboard fields to the iframe."""
    if report is None:
        return None
    if action == 'diagnose':
        from .ai_diagnosis import panel
        return panel(report)
    key = REPORT_LISTS[action]
    rows = report.get(key, [])
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise ValueError('Invalid report rows')
    if action == 'inventory':
        return {'generated_at': report.get('generated_at'),
                'items': [{'kind': row.get('kind')} for row in rows]}
    if action == 'context':
        fields = ('generated_at', 'days', 'window_start', 'coverage')
        result = {k: report[k] for k in fields if k in report}
        result[key] = [row for row in rows if row.get('type') == 'skill_read']
        if 'efficiency' in report:
            from .efficiency import panel
            result['efficiency'] = panel(report['efficiency'])
        return result
    if action == 'updates':
        fields = ('id', 'kind', 'name', 'status', 'installed_version', 'upstream_version',
                  'checked_this_run', 'error_type')
        compact = []
        for row in rows:
            entry = {k:row[k] for k in fields if k in row}
            token = row.get('installation_id')
            if isinstance(token,str) and re.fullmatch('[a-f0-9]{24}', token):
                entry['installation_id'] = token
            url = row.get('repository')
            if (isinstance(url, str) and re.fullmatch(r'https://github\.com/[a-zA-Z0-9-]{1,39}/[a-zA-Z0-9_.-]{1,100}', url)
                    and url.rsplit('/',1)[-1] not in ('.','..')
                    and not re.search(r'(?i)gh[pousr]_|github_pat_|(?:/|^)sk-',url)):
                entry['repository'] = url
            compact.append(entry)
        return {'generated_at': report.get('generated_at'),
                'deferred_ids': report.get('deferred_ids', []), key: compact}
    if action == 'recommend':
        # The full audit can contain README excerpts and intermediate ranking data.
        # The panel only needs final cards, counters and compact decision records.
        fields = ('generated_at', 'work_days', 'recommendation_mode', 'model', 'reasoning_effort',
                  'planning_model', 'planning_effort', 'requested_limit', 'elapsed_seconds', 'repeat_days', 'min_stars', 'summary', 'search_stats')
        result = {k: report[k] for k in fields if k in report}
        if report.get('partial_error'):
            result['partial_error'] = True
        card_fields = ('full_name', 'html_url', 'project_name', 'project_url', 'project_description',
                       'skill_name', 'skill_url', 'skill_description', 'description', 'stargazers_count',
                       'is_collection', 'collection_repository', 'reason', 'use_case',
                       'existing_tools_comparison', 'requirements', 'limitations',
                       'discovery_channels', 'ranking_fallback')
        descriptions = ('description','skill_description','project_description')
        result[key] = []
        visible = [row for row in rows if installed is None or not installed.matches(row)]
        for row in visible:
            if row.get('ranking_fallback') or any(is_noise(row.get(k)) for k in descriptions):
                continue
            result[key].append({k:brief(row[k]) if k in descriptions else row[k]
                                for k in card_fields if k in row})
        if rows and not visible:
            result['all_installed'] = True
        if isinstance(report.get('errors'), list):
            result['errors'] = [{'code': e.get('code')} for e in report['errors'] if isinstance(e, dict)]
        log = report.get('discovery_log')
        if isinstance(log, list):
            result['discovery_log'] = [
                {k: row[k] for k in ('repo', 'channels', 'stage', 'reason') if k in row}
                for row in log[:PANEL_LOG_LIMIT] if isinstance(row, dict)]
            if len(log) > PANEL_LOG_LIMIT:
                result['discovery_log_total'] = len(log)
        return result
    return report


def tool(name, title, properties=None, required=None):
    return {'name': name, 'title': title, 'description': title,
            'inputSchema': {'type': 'object', 'properties': properties or {},
                            'required': required or [], 'additionalProperties': False},
            'annotations': {'readOnlyHint': True, 'destructiveHint': False,
                            'idempotentHint': name != 'radar_run', 'openWorldHint': name == 'radar_run'},
            '_meta': {'ui': {'visibility': ['app']}, 'openai/widgetAccessible': True}}


def tools():
    opening = tool('radar_open', '工具雷达')
    opening['icons'] = [{'src': ICON, 'mimeType': 'image/svg+xml', 'sizes': ['any']}]
    opening['_meta'] = {'ui': {'resourceUri': URI, 'visibility': ['app']},
                        'openai/outputTemplate': URI,
                        'openai/ui': {'entrypoints': [{'type': 'global'}]}}
    settings = tool('radar_settings', '保存工具雷达推荐与定期检查设置',
                    {**{key: {'type': 'integer', 'enum': [0, 6, 12, 24, 72, 168]}
                        for key in ('recommend_hours', 'updates_hours')},
                     'auto_update': {'type':'boolean'},
                     'notify_recommendations': {'type':'boolean'},
                     'use_codex_model': {'type': 'boolean', 'description': '使用所选模型生成推荐和手动效率诊断。'},
                     'model_provider': {'type': 'string', 'enum': list(PROVIDERS)},
                     'reasoning_effort': {'type': 'string', 'enum': list(EFFORTS)},
                     'codex_model': {'type': 'string', 'minLength': 1, 'maxLength': 100},
                     'api_key_encrypted': {'type': 'string', 'minLength': 512, 'maxLength': 512},
                     'remove_api_key': {'type': 'boolean'},
                     'api_model': {'type': 'string', 'minLength': 1, 'maxLength': 100},
                     'work_days': {'type':'integer', 'minimum':1, 'maximum':365},
                     'repeat_days': {'type':'integer','enum':list(rec_history.REPEAT_DAYS)},
                     'min_stars': {'type': 'integer', 'minimum': 0, 'maximum': 9007199254740991,
                                   'description': '只推荐达到此 Star 数的 GitHub 仓库。0 表示不限。'},
                     'recommendation_count': {'type': 'integer', 'minimum': 1, 'maximum': 30, 'description': '每次最多推荐数量；未提供则保留原设置，默认8。'}},
                    ['recommend_hours', 'updates_hours'])
    settings['annotations']['readOnlyHint'] = False
    props = settings['inputSchema']['properties']
    for model_key, effort_key in PLANNING_FIELDS.values():
        props[model_key] = {'type':'string', 'maxLength':100}
        props[effort_key] = {'type':'string', 'enum':['', *EFFORTS]}
    topics = tool('radar_interests', '调整工具雷达长期关注方向', {
        'modes': {'type': 'object', 'minProperties': 1, 'additionalProperties': False,
                  'properties': {k: {'type': 'string', 'enum': list(interests.MODES)}
                                 for k in interests.TOPICS}}
    }, ['modes'])
    topics['annotations']['readOnlyHint'] = False
    history = tool('radar_history', '读取工具雷达推荐历史', {
        'offset':{'type':'integer','minimum':0}, 'limit':{'type':'integer','minimum':1,'maximum':50},
        'filter':{'type':'string','enum':['all','dismissed']},
        'sort':{'type':'string','enum':['time','count','stars']},
        'direction':{'type':'string','enum':['desc','asc']}})
    feedback = tool('radar_feedback', '记录工具推荐偏好', {
        'repo':{'type':'string'}, 'dismissed':{'type':'boolean'}, 'useful':{'type':'boolean'}}, ['repo','dismissed'])
    feedback['annotations']['readOnlyHint'] = False
    models = tool('radar_models', '读取模型列表', {
        'provider': {'type':'string', 'enum':list(PROVIDERS)}, 'refresh': {'type':'boolean'}}, ['provider'])
    models['annotations']['openWorldHint'] = True
    probe = tool('radar_test_connection', '测试 OpenAI API 连接和模型列表权限，不生成推荐')
    probe['annotations']['openWorldHint'] = True
    quota = tool('radar_github_quota', '刷新 GitHub API 额度，不生成推荐')
    quota['annotations']['openWorldHint'] = True
    token = tool('radar_github_token', '保存或移除本机 GitHub 个人访问令牌', {
        'github_token_encrypted': {'type':'string', 'minLength':512, 'maxLength':512},
        'remove_github_token': {'type':'boolean'}})
    token['annotations']['readOnlyHint'] = False
    token['annotations']['idempotentHint'] = False
    public = tool('radar_key_public', '获取本次保存所需的加密公钥', {
        'purpose':{'type':'string', 'enum':['openai','github']}})
    sync = tool('radar_sync_updates', '按已保存的选择配置雷达版本检查任务')
    sync['annotations']['readOnlyHint'] = False
    pause = tool('radar_pause_updates', '暂停本轮检查更新', {'job_id':{'type':'string','pattern':'^[0-9a-f]{32}$'}}, ['job_id'])
    pause['annotations']['readOnlyHint'] = False
    seen = tool('radar_recommendation_seen', '确认工作台已显示本次推荐结果', {
        'run_id': {'type':'string','pattern':'^[0-9a-f]{32}$'}}, ['run_id'])
    seen['annotations']['readOnlyHint'] = False
    return [opening, tool('radar_snapshot', '读取工具雷达上次结果'), settings, seen,
            tool('radar_installed', '读取已安装的工具', {'refresh': {'type':'boolean'}}),
            tool('radar_run', '运行工具雷达检查，生成推荐和效率诊断可能消耗所选模型额度',
                 {'action': {'type': 'string', 'enum': list(ACTIONS)},
                  'resume_id': {'type':'string','pattern':'^[a-f0-9]{32}$'},
                  'next_batch': {'type':'boolean'},
                  'query': {'type': 'string', 'maxLength': 200}}, ['action']),
            tool('radar_job', '读取工具雷达检查进度', {'job_id': {'type': 'string'}}, ['job_id']),
            public, history, feedback, models, topics, probe, quota, token, sync, pause]


class RadarServer:
    def __init__(self, home=None, root=None, runner=None):
        self.home = Path(home or os.environ.get('CODEX_HOME') or Path.home()/'.codex')
        self.root = Path(root or Path(__file__).resolve().parents[1])
        self.report_dir = self.home/'tool-radar'/'reports'
        self.installed = InventoryCache(self.home)
        self.jobs = {}
        self.lock = threading.Lock()
        self.executor = None
        self._dashboard = None
        self._exchanges = {}
        self.runner = runner or subprocess.run

    def _github_status(self, *, refresh=False):
        if refresh:
            from .github import GitHub, GitHubError
            quota = None
            try:
                client = GitHub()
                client.configure(self.home)
                quota = panel_quota(client.preflight())
            except (OSError, ValueError, GitHubError, subprocess.TimeoutExpired):
                pass
            if quota is None:
                quota = {'auth':'unknown','status':'unavailable','checked_at':stamp(),'core':{},'search':{}}
        else:
            try:
                quota = panel_quota(read_json(self.report_dir.parent/'github-quota.json', None, max_bytes=16384))
            except (ValueError, OSError):
                quota = None
        return {'github_token_saved':github_token_path(self.home).is_file(), 'github_quota':quota}

    def _seal(self, purpose, ciphertext):
        exchange = self._exchanges.pop(purpose, None)
        if exchange is None:
            raise ValueError('Key exchange expired')
        try:
            return exchange.seal(ciphertext, purpose=purpose)
        finally:
            exchange.close()

    def _save_github_token(self, args):
        if set(args) == {'github_token_encrypted'}:
            sealed = self._seal('github', args['github_token_encrypted'])
        elif set(args) == {'remove_github_token'} and args['remove_github_token'] is True:
            sealed = None
            pending = self._exchanges.pop('github', None)
            if pending:
                pending.close()
        else:
            raise ValueError('Invalid credential operation')
        directory = self.report_dir.parent
        with process_lock(directory/'github-token.lock'):
            # Never show the previous account's quota after a credential change.
            for name in ('github-quota.json','github-quota.json.bak'):
                (directory/name).unlink(missing_ok=True)
            save_github_token(self.home, sealed)
        return {'github_token_saved':sealed is not None, 'github_quota':None}

    def snapshot(self):
        inventory, installed = self.installed.read()
        reports, warnings = {}, []
        round_id = None
        for action in ACTIONS:
            path = self.report_dir / (action + '.json')
            try:
                report = read_json(path, None, warnings=warnings, max_bytes=20_000_000)
                reports[action] = panel_report(action, report, installed)
                if action == 'recommend' and report:
                    round_id = report.get('round_id')
            except (OSError, ValueError, RecursionError):
                reports[action] = None
                warnings.append(f'{REPORT_NAMES[action]}记录暂时无法读取，请重新运行该项。')
        catalog = codex_catalog(self.home)
        try:
            settings = load_settings(self.home, warnings=warnings, catalog=catalog, root=self.root)
        except (OSError, ValueError):
            settings = None
            warnings.append('设置读取失败，请检查本机设置文件后刷新。')
        directory = self.report_dir.parent
        try:
            schedule_info = read_json(directory/'schedule-info.json', {'registered': False}, warnings=warnings)
        except (OSError, ValueError):
            schedule_info = {'registered': None}
            warnings.append('暂时无法读取定时任务的注册状态。')
        try:
            runs = read_json(directory/'schedule-runs.json', {}, warnings=warnings)
        except (OSError, ValueError):
            runs = {}
            warnings.append('上次运行记录损坏，下次手动检查时将重建。')
        run = runs.get('recommend')
        failures = diagnostics.public(runs)
        runs.pop(diagnostics.KEY, None)
        schedule_info['last_runs'] = runs
        from .self_update import summary as update_summary
        schedule_info['self_update'] = update_summary(directory)
        from .scheduler import needs_update_setup, stale_service
        if stale_service(self.home,self.root,schedule_info):
            schedule_info['error'] = '工具雷达已升级，后台切换完成后即可修改设置。'
        elif needs_update_setup(self.home, self.root, settings, schedule_info):
            schedule_info['setup_updates'] = True
        try:
            records = rec_history.stored(directory, warnings)
            dismissed = rec_history.dismissed(records)
            rec_history.card_counts(directory, reports.get('recommend'), records, round_id=round_id)
        except (ValueError, OSError):
            dismissed = []
            warnings.append('推荐历史暂时无法读取，请检查本地记录。')
        try:
            topics = interests.interest_options(directory)
        except (ValueError, OSError):
            topics = []
            warnings.append('长期关注方向暂时无法读取，请检查本地记录。')
        from .ai_diagnosis import run_status
        diagnosis = run_status(directory, runs.get('diagnose'))
        coverage = current_updates(reports.get('updates'),inventory['items']) if installed is not None else {}
        return {'batch': batches.info(directory,settings,round_id),
                'ranking_preview':_failed_preview(self.report_dir,run,installed,dismissed),
                'update_coverage':coverage, 'update_progress':self._update_progress(runs.get('updates')),
                'installed': inventory, 'reports': reports, 'settings': settings, 'scheduler': schedule_info, 'interests': topics,
                'recommendation_run': self._status(directory, runs.get('recommend'), settings),
                'recommendation_failures': failures, 'notification_supported': os.name == 'nt',
                'diagnosis_run':diagnosis,
                'usage_runs':usage.history(directory, warnings, active=runs.get('recommend'), diagnosis=diagnosis),
                'dismissed_repos':dismissed,
                'codex_models': list(catalog), 'effort_options': {'openai': API_EFFORTS, 'codex': catalog},
                **key_status(self.home),
                **self._github_status(),
                'version': VERSION, 'warnings': warnings}

    @staticmethod
    def _status(directory, run, settings):
        view = retry.status(directory, run, settings)
        if view and view.get('status') in ('failed', 'partial'):
            view.update(diagnostics.network(run))
            if run.get('error_code') in ('api_timeout','api_network'):
                view['error'] = diagnostics.message(run)
        return view

    def recommendation_status(self, ident=None):
        directory = self.report_dir.parent
        try:
            run = read_json(directory/'schedule-runs.json', {}).get('recommend')
            if not isinstance(run, dict) or (ident and run.get('run_id') != ident):
                return None
            settings = load_settings(self.home) if run.get('status') in ('failed', 'partial') else None
            return self._status(directory, run, settings)
        except (OSError, ValueError):
            return None

    def _update_progress(self, run=None):
        from .update_run import update_progress
        data = update_progress(self.report_dir.parent)
        if data.get('status') == 'running':
            if not isinstance(run,dict):
                try:
                    run = read_json(self.report_dir.parent/'schedule-runs.json',{}).get('updates')
                except (OSError, ValueError):
                    run = None
            try:
                age = (datetime.now(timezone.utc)-datetime.fromisoformat(run['started_at'])).total_seconds()
                live = run.get('run_id')==data['run_id'] and run.get('status')=='running' and -60 <= age < 420
            except (TypeError,KeyError,ValueError):
                live = False
            if not live:
                data['status'] = 'paused'
        return data

    def start(self, action, query=None, resume_id=None, next_batch=False):
        if action not in ACTIONS:
            raise ValueError('Unknown action')
        if type(next_batch) is not bool or (next_batch and (action != 'recommend' or resume_id is not None)):
            raise ValueError('Invalid next batch request')
        if resume_id is not None and (action != 'recommend' or not retry.valid_id(resume_id)):
            raise ValueError('Invalid resume ID')
        if action == 'discover':
            from .github import safe_search_text
            if not safe_search_text(query) or not query.strip():
                raise ValueError('Use generic keywords without paths, URLs or credentials')
        elif query is not None:
            raise ValueError('Query applies only to discovery')
        with self.lock:
            # Only one check may be queued/running; repeated clicks cannot create a flood.
            active = next((j for j in self.jobs.values() if j['status'] in ('queued', 'running')), None)
            if active:
                if active['action'] != action:
                    raise BusyError('已有其他检查正在运行，请稍后再试。')
                return {'job_id': active['job_id'], 'status': active['status'], 'action': active['action'], 'already_running': True}
            while len(self.jobs) >= 20:
                self.jobs.pop(next(iter(self.jobs)))
            # The sidebar and periodic snapshots never need the job machinery.
            if self.executor is None:
                from concurrent.futures import ThreadPoolExecutor
                self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='radar')
            ident = os.urandom(16).hex()
            self.jobs[ident] = {'job_id': ident, 'action': action, 'status': 'queued', 'created_at': stamp()}
        self.executor.submit(self._run, ident, action, query, resume_id, next_batch)
        return {'job_id': ident, 'status': 'queued', 'action': action}

    def _run(self, ident, action, query, resume_id=None, next_batch=False):
        with self.lock:
            self.jobs[ident]['status'] = 'running'
        try:
            result = run_action(self.home, self.root, action, query, runner=self.runner,
                                run_id=ident, resume_id=resume_id, next_batch=next_batch)
            if action in ('updates', 'recommend', 'inventory'):
                self.installed.read(refresh=True)
            if action == 'recommend' and result.get('search_stats',{}).get('ranking_fallback'):
                # Never briefly render fallback cards between the final poll and snapshot.
                status = self.recommendation_status(ident)
                with self.lock:
                    self.jobs[ident].update(status if status and status.get('status') == 'partial'
                                            else {'status':'partial'}, completed_at=stamp())
                return
            panel = panel_report(action, result)
            if action == 'recommend':
                directory = self.report_dir.parent
                try:
                    rec_history.card_counts(directory, panel, rec_history.stored(directory),
                                            round_id=result.get('round_id'))
                except (OSError, ValueError):
                    pass  # Missing counts cannot invalidate a completed run.
            with self.lock:
                self.jobs[ident].update(status='completed', result=panel, completed_at=stamp())
        except ModelError as exc:
            with self.lock:
                self.jobs[ident].update(status='failed', error=str(exc), completed_at=stamp())
        except BusyError:
            with self.lock:
                self.jobs[ident].update(status='failed', error='后台已有检查正在运行，请稍后刷新结果。', completed_at=stamp())
        except Exception:
            with self.lock:
                self.jobs[ident].update(status='failed', error='检查未完成。请重试；若仍失败，请在聊天中诊断工具雷达。', completed_at=stamp())

    def job(self, ident):
        if not isinstance(ident, str): raise ValueError('Invalid job ID')
        with self.lock:
            if ident not in self.jobs: raise ValueError('Unknown job ID')
            job = dict(self.jobs[ident])
        if job['action'] == 'updates':
            progress = self._update_progress()
            if progress.get('run_id') == ident:
                job['update_progress'] = progress
        if job['action'] == 'diagnose':
            from .ai_diagnosis import run_status
            directory = self.report_dir.parent
            job['usage_runs'] = usage.history(directory, diagnosis={'run_id':ident, 'status':job['status']})
            if job['status'] in ('running','failed'):
                try:
                    current = run_status(directory, read_json(directory/'schedule-runs.json',{}).get('diagnose'))
                except (OSError, ValueError):
                    current = None
                if current and current.get('run_id') == ident and current['status'] == job['status']:
                    job.update(current)
        if job['action'] == 'recommend':
            job['usage_runs'] = usage.history(self.report_dir.parent, active={'run_id':ident, 'status':job['status']})
        if job['action'] == 'recommend' and job['status'] in ('running','failed'):
            progress = self.recommendation_status(ident)
            if progress and progress['status'] == job['status']:
                job.update(progress)
            elif job['status'] == 'failed':
                job['unstarted'] = True
        return job

    def dispatch(self, method, params):
        if method == 'initialize':
            requested = params.get('protocolVersion')
            protocol = requested if requested in ('2024-11-05', '2025-03-26', '2025-06-18', '2025-11-25') else '2025-06-18'
            return {'protocolVersion': protocol, 'capabilities': {'tools': {}, 'resources': {}},
                    'serverInfo': {'name': 'codex-tool-radar', 'title': '工具雷达', 'version': VERSION},
                    'instructions': 'Read-only tool discovery and version checks. Sidebar tools are for the app UI.'}
        if method == 'ping': return {}
        if method == 'tools/list': return {'tools': tools()}
        if method in ('resources/list', 'resources/templates/list'):
            return {'resources': [{'uri': URI, 'name': 'tool-radar', 'title': '工具雷达', 'mimeType': MIME}]} if method == 'resources/list' else {'resourceTemplates': []}
        if method == 'resources/read':
            uri = params.get('uri')
            if uri != URI and (not isinstance(uri, str) or not VERSIONED_URI.fullmatch(uri)):
                raise ValueError('Unknown resource')
            # A host may request the same resource after retiring the old version directory.
            if self._dashboard is None:
                self._dashboard = (self.root/'ui'/'app.html').read_text(encoding='utf-8')
            return {'contents': [{
                'uri': uri,
                'mimeType': MIME,
                'text': self._dashboard,
                '_meta': {'ui': {'csp': {'connectDomains': [], 'resourceDomains': []}}},
            }]}
        if method == 'tools/call':
            name = params.get('name')
            args = params.get('arguments', {})
            if not isinstance(args, dict): raise ValueError('Arguments must be an object')
            spec = next((t for t in tools() if t['name'] == name), None)
            if spec is None: raise ValueError('Unknown tool')
            if set(args) - set(spec['inputSchema']['properties']): raise ValueError('Unknown argument')
            if set(spec['inputSchema']['required']) - set(args): raise ValueError('Missing argument')
            if name == 'radar_open':
                return {'content': [{'type': 'text', 'text': '工具雷达'}],
                        'structuredContent': {'version': VERSION}}
            if name == 'radar_snapshot': result = self.snapshot()
            elif name == 'radar_github_quota':
                result = self._github_status(refresh=True)
            elif name == 'radar_github_token':
                result = self._save_github_token(args)
            elif name == 'radar_test_connection':
                from .api_transport import check_connection
                result = check_connection(self.home)
            elif name == 'radar_models':
                if args['provider'] not in PROVIDERS or type(args.get('refresh', False)) is not bool:
                    raise ValueError('Invalid model source')
                if args['provider'] == 'openai':
                    result = api_models(self.home, args.get('refresh', False))
                else:
                    catalog = codex_catalog(self.home)
                    result = {'models': list(catalog), 'efforts': catalog}
            elif name == 'radar_interests':
                modes = args['modes']
                if not isinstance(modes, dict) or not modes:
                    raise ValueError('Invalid interest modes')
                directory = self.report_dir.parent
                with process_lock(directory/'interests.lock'):
                    result = {'interests': interests.save_interests(directory, modes)}
            elif name == 'radar_installed':
                refresh = args.get('refresh', False)
                if type(refresh) is not bool:
                    raise ValueError('Invalid refresh option')
                result, _ = self.installed.read(refresh)
            elif name == 'radar_history':
                _, index = self.installed.read()
                result = rec_history.page(self.report_dir.parent, installed=index, **args)
            elif name == 'radar_feedback':
                if (type(args['dismissed']) is not bool or type(args.get('useful', False)) is not bool
                        or ('useful' in args and args['dismissed'])):
                    raise ValueError('Invalid feedback')
                value = 'rejected' if args['dismissed'] else 'shown'
                if 'useful' in args:
                    value = 'accepted' if args['useful'] else 'clear_accepted'
                with process_lock(self.report_dir.parent/'record.lock'):
                    result = rec_history.feedback(self.report_dir.parent, args['repo'], value, existing_only=True)
            elif name == 'radar_key_public':
                purpose = args.get('purpose','openai')
                if purpose not in ('openai','github'):
                    raise ValueError('Invalid key purpose')
                old = self._exchanges.pop(purpose, None)
                if old:
                    old.close()
                self._exchanges[purpose] = Exchange()
                result = {'jwk': self._exchanges[purpose].public()}
            elif name == 'radar_run':
                if 'resume_id' in args and not retry.valid_id(args['resume_id']):
                    raise ValueError('Invalid resume ID')
                result = self.start(args['action'], args.get('query'), args.get('resume_id'), args.get('next_batch',False))
            elif name == 'radar_pause_updates':
                from .update_run import pause_updates
                if not retry.valid_id(args['job_id']):
                    raise ValueError('Invalid job ID')
                result = {'paused':pause_updates(self.report_dir.parent,args['job_id'])}
            elif name == 'radar_sync_updates':
                synced = save_settings(self.home, self.root, 0, 0, _sync_updates=True)
                result = {'auto_update':synced['settings']['auto_update'],
                          'registered':synced['scheduler'].get('registered') is True}
            elif name == 'radar_recommendation_seen':
                from .scheduler import acknowledge_recommendation
                result = {'seen': acknowledge_recommendation(self.report_dir.parent, args['run_id'])}
            elif name == 'radar_settings':
                if 'notify_recommendations' in args and type(args['notify_recommendations']) is not bool:
                    raise ValueError('Invalid notification preference')
                if 'auto_update' in args and type(args['auto_update']) is not bool:
                    raise ValueError('Invalid version update switch')
                if 'use_codex_model' in args and type(args['use_codex_model']) is not bool:
                    raise ValueError('Model setting must be boolean')
                if 'recommendation_count' in args and (type(args['recommendation_count']) is not int or not 1 <= args['recommendation_count'] <= 30):
                    raise ValueError('Recommendation count must be an integer from 1 to 30')
                if any(k in args and args[k] is None for k in ('min_stars','work_days','repeat_days')):
                    raise ValueError('Numeric preferences cannot be null')
                args = dict(args)
                remove = args.pop('remove_api_key', False)
                if type(remove) is not bool or (remove and 'api_key_encrypted' in args):
                    raise ValueError('Invalid key operation')
                sealed = b'' if remove else None
                if 'api_key_encrypted' in args:
                    sealed = self._seal('openai', args.pop('api_key_encrypted'))
                if sealed is not None and (args.get('model_provider') != 'openai' or args.get('use_codex_model') is not True):
                    raise ValueError('Key changes require explicit API selection')
                result = save_settings(self.home, self.root, sealed_key=sealed, **args)
                result.update(key_status(self.home))
            else: result = self.job(args['job_id'])
            if name in ('radar_settings','radar_interests','radar_feedback'):
                result['recommendation_run'] = self.recommendation_status()
                try:
                    result['batch'] = batches.info(self.report_dir.parent,result.get('settings') or load_settings(self.home))
                except (OSError,ValueError):
                    result['batch'] = {'available':False,'remaining':0}
            return {'content': [{'type': 'text', 'text': spec['title']}], 'structuredContent': result}
        raise LookupError('Method not found')

    def handle(self, request):
        if not isinstance(request, dict) or request.get('jsonrpc') != '2.0' or not isinstance(request.get('method'), str):
            return {'jsonrpc': '2.0', 'id': None, 'error': {'code': -32600, 'message': 'Invalid request'}}
        if 'id' not in request: return None
        ident = request['id']
        try:
            params = request.get('params', {})
            if not isinstance(params, dict): raise ValueError('Invalid params')
            result = self.dispatch(request['method'], params)
            return {'jsonrpc': '2.0', 'id': ident, 'result': result}
        except BusyError:
            return {'jsonrpc': '2.0', 'id': ident, 'result': {
                'isError': True, 'content': [{'type': 'text', 'text': '已有任务正在运行，请稍后重试。'}]}}
        except LookupError:
            error = {'code': -32601, 'message': 'Method not found'}
        except (ValueError, TypeError):
            error = {'code': -32602, 'message': 'Invalid parameters or unknown resource/job'}
        except Exception:
            error = {'code': -32603, 'message': 'Local tool radar operation unavailable'}
        return {'jsonrpc': '2.0', 'id': ident, 'error': error}

    def close(self):
        for exchange in self._exchanges.values():
            exchange.close()
        self._exchanges.clear()
        if self.executor is not None:
            self.executor.shutdown(wait=True, cancel_futures=True)


def main(factory=RadarServer):
    if hasattr(sys.stdin, 'reconfigure'): sys.stdin.reconfigure(encoding='utf-8')
    if hasattr(sys.stdout, 'reconfigure'): sys.stdout.reconfigure(encoding='utf-8')
    server = factory()
    try:
        for line in sys.stdin:
            try:
                if len(line) > 1_000_000: raise ValueError()
                request = json.loads(line)
                result = server.handle(request)
            except ValueError:
                result = {'jsonrpc': '2.0', 'id': None, 'error': {'code': -32700, 'message': 'Parse error'}}
            if result is not None:
                print(json.dumps(result, ensure_ascii=False, separators=(',', ':')), flush=True)
    finally:
        server.close()


if __name__ == '__main__': main()
