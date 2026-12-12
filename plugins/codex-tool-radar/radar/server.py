"""Local stdio MCP + sidebar application bridge. Python standard library only."""
from __future__ import annotations
import base64
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
from . import __version__ as VERSION
from .scheduler import ACTIONS, BusyError, load_settings, read_json, run_action, save_settings

LEGACY_URIS = ('ui://tool-radar/app.html', 'ui://tool-radar/0.4.1/app.html',
               'ui://tool-radar/0.5.0/app.html', 'ui://tool-radar/0.5.1/app.html',
               'ui://tool-radar/0.5.2/app.html')
URI = f'ui://tool-radar/{VERSION}/app.html'
MIME = 'text/html;profile=mcp-app'
REPORT_NAMES = {'context': '使用统计', 'inventory': '本地工具', 'discover': '搜索',
                'updates': '更新检查', 'recommend': '推荐'}
REPORT_LISTS = {'context': 'usage_evidence', 'inventory': 'items', 'discover': 'candidates',
                'updates': 'results', 'recommend': 'candidates'}
ICON = 'data:image/svg+xml;base64,' + base64.b64encode((Path(__file__).resolve().parents[1] / 'assets' / 'radar.svg').read_bytes()).decode()


def stamp():
    return datetime.now(timezone.utc).isoformat()


def panel_report(action, report):
    """Keep the full local report on disk. Only pass dashboard fields to the iframe."""
    if report is None:
        return None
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
        return result
    if action == 'updates':
        fields = ('id', 'kind', 'name', 'status', 'installed_version', 'upstream_version',
                  'checked_this_run', 'error_type')
        return {'generated_at': report.get('generated_at'),
                'deferred_ids': report.get('deferred_ids', []),
                key: [{k: row[k] for k in fields if k in row} for row in rows]}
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
    settings = tool('radar_settings', '保存工具雷达定期检查设置',
                    {**{key: {'type': 'integer', 'enum': [0, 6, 12, 24, 72, 168]}
                        for key in ('recommend_hours', 'updates_hours')},
                     'use_codex_model': {'type': 'boolean', 'description': '使用已登录 Codex 模型生成推荐；未提供则保留原设置。'},
                     'recommendation_count': {'type': 'integer', 'minimum': 1, 'maximum': 30, 'description': '每次最多推荐数量；未提供则保留原设置，默认8。'}},
                    ['recommend_hours', 'updates_hours'])
    settings['annotations']['readOnlyHint'] = False
    return [opening, tool('radar_snapshot', '读取工具雷达上次结果'), settings,
            tool('radar_run', '运行工具雷达只读检查',
                 {'action': {'type': 'string', 'enum': list(ACTIONS)},
                  'query': {'type': 'string', 'maxLength': 200}}, ['action']),
            tool('radar_job', '读取工具雷达检查进度', {'job_id': {'type': 'string'}}, ['job_id'])]


class RadarServer:
    def __init__(self, home=None, root=None, runner=None):
        self.home = Path(home or os.environ.get('CODEX_HOME') or Path.home()/'.codex')
        self.root = Path(root or Path(__file__).resolve().parents[1])
        self.report_dir = self.home/'tool-radar'/'reports'
        self.jobs = {}
        self.lock = threading.Lock()
        self.executor = None
        self._dashboard = None
        self.runner = runner or subprocess.run

    def snapshot(self):
        reports, warnings = {}, []
        for action in ACTIONS:
            path = self.report_dir / (action + '.json')
            try:
                report = read_json(path, None, warnings=warnings, max_bytes=20_000_000)
                reports[action] = panel_report(action, report)
            except (OSError, ValueError, RecursionError):
                reports[action] = None
                warnings.append(f'{REPORT_NAMES[action]}记录暂时无法读取，请重新运行该项。')
        try:
            settings = load_settings(self.home, warnings=warnings)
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
        schedule_info['last_runs'] = runs
        return {'reports': reports, 'settings': settings, 'scheduler': schedule_info,
                'version': VERSION, 'warnings': warnings}

    def start(self, action, query=None):
        if action not in ACTIONS:
            raise ValueError('Unknown action')
        if action == 'discover':
            if not isinstance(query, str) or not query.strip() or len(query) > 200:
                raise ValueError('Search requires 1–200 generic keyword characters')
            if re.search(r'https?://|[A-Za-z]:[\\/]|sk-[A-Za-z0-9]|gh[pousr]_|[\r\n]', query):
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
        self.executor.submit(self._run, ident, action, query)
        return {'job_id': ident, 'status': 'queued', 'action': action}

    def _run(self, ident, action, query):
        with self.lock:
            self.jobs[ident]['status'] = 'running'
        try:
            result = run_action(self.home, self.root, action, query, runner=self.runner)
            with self.lock:
                self.jobs[ident].update(status='completed', result=panel_report(action, result), completed_at=stamp())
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
            return dict(self.jobs[ident])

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
            if uri != URI and uri not in LEGACY_URIS:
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
            elif name == 'radar_run': result = self.start(args['action'], args.get('query'))
            elif name == 'radar_settings':
                if 'use_codex_model' in args and type(args['use_codex_model']) is not bool:
                    raise ValueError('Model setting must be boolean')
                if 'recommendation_count' in args and (type(args['recommendation_count']) is not int or not 1 <= args['recommendation_count'] <= 30):
                    raise ValueError('Recommendation count must be an integer from 1 to 30')
                result = save_settings(self.home, self.root, args['recommend_hours'], args['updates_hours'], use_codex_model=args.get('use_codex_model'), recommendation_count=args.get('recommendation_count'))
            else: result = self.job(args['job_id'])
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
        if self.executor is not None:
            self.executor.shutdown(wait=True, cancel_futures=True)


def main():
    if hasattr(sys.stdin, 'reconfigure'): sys.stdin.reconfigure(encoding='utf-8')
    if hasattr(sys.stdout, 'reconfigure'): sys.stdout.reconfigure(encoding='utf-8')
    server = RadarServer()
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
