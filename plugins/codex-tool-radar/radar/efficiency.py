"""Local workflow suggestions from verified activity, never from raw prompts."""
from collections import defaultdict
from datetime import datetime, timezone
from hashlib import sha256
import os
from pathlib import Path
import re

from .history import _date, _local_path
from .identity import InstalledIndex
from .inventory import github_repo
from .state import atomic_json, read_json

# Advice is intentionally independent of user-provided command text or repository prose.
# The wording suggests a pilot, not a claim that the user repeated an identical task.
_GUIDES = {
    'documents': ('文档处理', '核对样本的页码、字段和单位', '按文件批量提取字段，保留页码并单列异常项'),
    'data': ('表格与数据整理', '核对一张表的字段、单位和缺失值', '按字段映射合并同类表格，输出重复行与缺失项清单'),
    'simulation': ('仿真结果整理', '核对一组算例的工况、收敛状态和输出字段', '从已有日志批量汇总收敛状态和关键指标，分开记录异常工况'),
    'thermal': ('热管理数据复核', '核对一组工况的单位和能量收支', '按工况整理温压和流量，逐项复算能量平衡残差'),
    'modeling': ('三维模型检查', '检查一个样件的单位、尺寸和零件数', '对模型副本批量核对尺寸、单位和零件数量，标出差异'),
    'research': ('文献整理', '核对一条文献的 DOI、标题和出处', '按 DOI 和标题去重，将信息缺失的条目列入复核清单'),
    'slides': ('演示文稿检查', '核对一页样稿的字号、对齐和图表清晰度', '批量检查版式与文字溢出，导出需复核的页码和缩略图'),
    'video': ('音视频处理', '核对一个样片的尺寸、帧率和编码', '按素材参数分组，生成批量处理清单并对照输出时长与编码'),
    'image': ('图像处理', '核对一张样图的尺寸、透明度和颜色空间', '批量检查图片规格，按用途生成副本及对照预览'),
    'agents': ('开发工具管理', '核对一个已启用工具的版本和配置', '只读汇总已启用工具及版本差异，标出冲突与缺失依赖'),
    'automation': ('重复操作整理', '从一项已完成的任务中核对输入和输出', '把确认可重复的步骤做成带预览和失败记录的批处理'),
    'systems': ('运行状态汇总', '对照一次成功运行与一次失败运行的记录', '汇总状态和异常，只在状态变化或采集超时时提示'),
    'web': ('网页检查', '核对一个页面的关键操作和预期结果', '把重复检查做成可复跑的浏览器测试，保留失败截图'),
    'knowledge': ('知识库整理', '核对一条笔记的标题、来源和链接', '生成索引并列出重复标题、孤立条目和失效链接'),
}
_KIND = {'skill':'读取 Skill', 'plugin':'调用插件', 'mcp':'调用 MCP 工具', 'project':'执行命令'}
_MIN_CALLS, _MIN_THREADS = 3, 2


def _safe(value):
    return (isinstance(value, str) and re.fullmatch(r'[a-zA-Z0-9_][\w.-]{0,79}',value)
            and not re.search(r'(?i)(?:^|[._-])(?:sk-|gh[pousr]_|github_pat_|AKIA|xox[baprs]-)',value))


def _topic(kind, name, operation=''):
    from .interests import _tool_topics
    text = name + ('__' + operation if operation else '')
    if 'github' in text.lower() and re.search(r'workflow|action|build|check_run|run_job', text, re.I):
        return 'systems'
    if re.search(r'(?i)^(?:computer-use|autohotkey)$', name):
        return 'automation'
    if re.search(r'(?i)^(?:douyin-|ffmpeg-)', name):
        return 'video'
    if re.search(r'(?i)^(?:nature-reviewer|nature-literature-|nature-citation|nature-writing)', name):
        return 'research'
    if kind == 'mcp':
        text = 'mcp__' + text
    return next(iter(_tool_topics(text)), None)


def _active(items):
    result = defaultdict(list)
    for row in items:
        if (not isinstance(row,dict) or row.get('kind') not in _KIND or row.get('enabled') is False or
                row.get('installation_status') == 'cached_not_confirmed_active' or not _safe(row.get('name'))):
            continue
        result[row['kind'],row['name'].casefold()].append(row)
    return result


def _observations(state, catalog, now):
    """Retain first sight of this installation, not a guessed installation date."""
    path = state/'observed-tools.json'
    try:
        old = read_json(path, {}, max_bytes=1_000_000)
    except (ValueError, OSError):
        old = {}
    known, times = {}, {}
    for rows in catalog.values():
        for item in rows:
            key = item.get('id')
            if not isinstance(key, str) or not key:
                continue
            source = item.get('source') or {}
            identity = [key, item.get('kind'), item.get('name'), item.get('version'),
                        source.get('repo'),source.get('subpath'),source.get('installed_commit')]
            digest = sha256(repr(identity).encode()).hexdigest()
            since = old.get(digest)
            if type(since) is not int or not 0 < since <= now:
                since = now
            known[digest] = since
            stamp = _date(item.get('installed_at'))
            if stamp:
                since = int(stamp.timestamp()*1000)
            times[id(item)] = since
    if old != known:
        try:
            atomic_json(path, known, backup=False)
        except OSError:
            pass  # Optional evidence must not block manual recommendations.
    return times


def _match_active(catalog, event):
    rows = catalog.get((event.kind, event.name.partition('@')[0].casefold()), [])
    if event.kind in ('skill','project'):
        rows = [item for item in rows if item.get('path') and event.location and
                (_local_path(item['path']) == (event.location if event.kind == 'skill'
                                              else str(Path(event.location).parent)))]
    elif event.kind == 'plugin' and '@' in event.name:
        market = event.name.partition('@')[2].casefold()
        rows = [item for item in rows if market == Path(item.get('path') or '').parent.parent.name.casefold()]
    return rows[0] if len(rows) == 1 else None


def _frequent(events):
    sessions = {e.session for e in events}
    if len(events) < _MIN_CALLS or len(sessions) < _MIN_THREADS:
        return 0
    # Polling one run repeatedly is one observation for this threshold.
    polls, other = set(), 0
    for event in events:
        if re.search(r'(?:^|_)(?:status|poll|progress|wait)(?:_|$)',event.operation,re.I):
            polls.add((event.session,event.operation))
        else:
            other += 1
    return len(sessions) if other + len(polls) >= _MIN_CALLS else 0


def evidence(context, items, state, *, by_tool=False):
    """Rank one repeated operation per direction, with each conversation capped."""
    catalog = _active(items)
    now = int(datetime.now(timezone.utc).timestamp()*1000)
    since = _observations(Path(state), catalog, now)
    calls, installed, earliest, matches = defaultdict(list), {}, {}, {}
    for event in getattr(context, 'activity', ()):
        if not 0 < event.at <= now or event.kind not in _KIND:
            continue
        name = event.name.partition('@')[0]
        if not _safe(name) or (event.operation and not _safe(event.operation)):
            continue
        signature = (event.kind, event.name, event.operation, event.location)
        if signature not in matches:
            matches[signature] = _topic(event.kind,name,event.operation), _match_active(catalog,event)
        key, item = matches[signature]
        if not key or (not item and (by_tool or event.kind == 'project')):
            continue
        # Different operations may establish frequent use of the same installation.
        # Workflow advice, in contrast, requires the same operation across chats.
        group = (key, event.kind, event.name, '' if by_tool else event.operation, event.location)
        calls[group].append(event)
        if item is not None:
            installed[group] = item
            if id(item) not in earliest:
                start = since.get(id(item), now)
                # A successful absolute-path read is itself evidence of presence.
                # Do not backdate a newer file or an explicitly dated installation.
                if event.location and not item.get('installed_at'):
                    try:
                        file = Path(item['path'])/'SKILL.md' if event.kind=='skill' else Path(item['path'])
                        stat = file.stat()
                        born = getattr(stat, 'st_birthtime_ns', stat.st_ctime_ns if os.name=='nt' else 0)
                        start = born//1_000_000 or start
                    except (ValueError, OSError):
                        pass
                earliest[id(item)] = start
    results = []
    for group, events in calls.items():
        key, kind, name, operation, _ = group
        threads = _frequent(events)
        if not threads:
            continue
        active = installed.get(group)
        after = [e for e in events if e.at >= earliest[id(active)]] if active is not None else []
        repeated = _frequent(after)
        results.append(dict(key=key,kind=kind,tool=name.partition('@')[0],operation=operation,count=len(events),threads=threads,
                            active=active is not None, frequent=repeated))
    # A long poll in one chat cannot beat broad use in multiple chats.
    return sorted(results,key=lambda r:(-r['threads'], -r['frequent'], -min(r['count'],r['threads']*2),
                                        r['key'],r['tool']))


def _candidates(state, active):
    from .interests import _match
    from .rec_history import dismissed, stored
    try:
        report = read_json(state/'reports/recommend.json', {}, max_bytes=20_000_000)
        hidden = set(dismissed(stored(state)))
        minimum = read_json(state/'settings.json',{}).get('min_stars',0)
    except (OSError,ValueError):
        return {}
    stats = report.get('search_stats')
    rows = report.get('candidates')
    if (not isinstance(rows,list) or type(minimum) is not int or
            (isinstance(stats,dict) and stats.get('ranking_fallback'))):
        return {}
    index, choices = InstalledIndex(active), {}
    for row in rows[:30]:
        if (not isinstance(row,dict) or row.get('ranking_fallback') or
                row.get('verification') not in ('readme_verified_not_tested','skill_frontmatter_verified_not_tested')):
            continue
        repo = github_repo(row.get('full_name'))
        stars = row.get('stargazers_count')
        if (not repo or repo.lower() in hidden or index.matches(row) or
                (minimum and (type(stars) is not int or stars<minimum))):
            continue
        text = ' '.join(str(row.get(k) or '')[:500] for k in ('project_name','project_description','use_case'))
        for topic in _match(text):
            # Operating-system compatibility does not make e.g. a CAD application
            # a desktop automation tool.
            if topic == 'automation' and not re.search(
                    r'自动化|批处理|快捷键|操作.{0,6}界面|界面操作|autohotkey|(?:desktop|ui|browser) automation',
                    text,re.I):
                continue
            choices.setdefault(topic,repo)
    return choices


def _describe(key, kind, tool, count, threads, active, repo):
    title, sample, pilot = _GUIDES[key]
    if key == 'systems' and 'github' in tool.casefold():
        title, sample, pilot = ('GitHub 构建检查', '核对已有构建记录中的提交、状态和失败步骤',
                                '按提交合并构建状态与日志链接，只把变化和失败项列入摘要')
    action = _KIND[kind]
    name = tool.partition(' / ')[0]
    entry = dict(id=key, title=title, count=count, threads=threads, tool=tool, kind=kind, active=active,
                 evidence=f'{threads} 个会话中，成功{action} {count} 次（{tool}）。',
                 reuse=(f'先用已安装的 {name}，' if active else '先核对本机现有工具，') + sample + '。',
                 project=f'可对照上次推荐中的 {repo}，用同一份样本验证。' if repo else '上次推荐中没有可核对的同类候选。',
                 automation=pilot+'。',
                 prompt=f'请评估「{title}」能否简化。本机在 {threads} 个会话中成功{action} {count} 次。'
                        f'先了解实际重复步骤，检查现有工具能否复用。选取一份非敏感样本，{sample}。'
                        f'如有必要，在单独目录试做一个可重复运行的小流程，{pilot}。'
                        '保留原件，不安装工具、不联网、不上传资料、不调用付费服务。'
                        '对比处理前后的结果和实际耗时，说明适用范围、例外和恢复方法。')
    if repo:
        entry['repository'] = 'https://github.com/' + repo
    return entry


def panel(data):
    """Rebuild all prose and prompts from trusted templates, never from stored text."""
    if not isinstance(data, dict) or not isinstance(data.get('items'),list):
        return None
    days, examined = data.get('days'), data.get('threads_examined')
    if type(days) is not int or not 1 <= days <= 365 or type(examined) is not int or not 0 <= examined <= 30:
        return None
    result = []
    for row in data['items'][:4]:
        if not isinstance(row,dict):
            continue
        key, kind, tool = row.get('id'), row.get('kind'), row.get('tool')
        count, threads = row.get('count'), row.get('threads')
        if (not isinstance(key,str) or key not in _GUIDES or not isinstance(kind,str) or kind not in _KIND
                or type(count) is not int or type(threads) is not int
                or not _MIN_THREADS <= threads <= examined or not max(_MIN_CALLS,threads) <= count <= 500*threads
                or not isinstance(tool,str) or not all(_safe(v) for v in tool.split(' / ',1))):
            continue
        url = row.get('repository')
        repo = github_repo(url) if isinstance(url,str) and url.startswith('https://github.com/') else None
        result.append(_describe(key, kind, tool, count, threads, row.get('active') is True, repo))
    return dict(items=result,partial=True,days=days,threads_examined=examined)


def diagnose(home, context, active, state):
    """Only fixed guidance, validated identifiers and aggregate counts reach the app."""
    state = Path(state) if state else Path(home)/'tool-radar'
    active = list(active)
    rows = evidence(context, active, state)
    choices = _candidates(state,active) if rows else {}
    seen, result = set(), []
    for row in rows:
        key, name = row['key'], row['tool']
        if key in seen:
            continue
        seen.add(key)
        display = name if not row['operation'] else name + ' / ' + row['operation']
        result.append(_describe(key, row['kind'], display, row['count'], row['threads'],
                                row['active'], choices.get(key)))
        if len(result)==4:
            break
    return {'items':result,'partial':True,'days':getattr(context,'days',14),
            'threads_examined':context.get('coverage',{}).get('db_threads_examined',0)}
