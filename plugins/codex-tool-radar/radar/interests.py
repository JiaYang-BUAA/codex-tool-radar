"""Local topic evidence. The only outgoing interest queries are constants below."""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
import re
from typing import NamedTuple

from .history import _date, indexed_threads, weighted_titles
from .state import atomic_json, read_json


class Topic(NamedTuple):
    label: str
    pattern: str
    query: str
    enhancement: str


# Match bilingual titles and tool names, never pass captured text to GitHub.
TOPICS = {
    'modeling': Topic('CAD 与三维建模', r'建模|三维|工程图|图纸|零件|模型更改|参数化设计|几何建构|装配体|CAD|Blender|FreeCAD|OpenSCAD|TPMS|Parasolid|3D|SolidWorks|mesh generation',
                      '3D modeling MCP', 'headless Blender'),
    'simulation': Topic('仿真与科学计算', r'仿真|数值模拟|有限元|网格|流体力学|结构分析|CFD|Fluent|Abaqus|OpenFOAM|ANSYS|simulation|finite element',
                        'CFD simulation automation', 'simulation postprocessing'),
    'thermal': Topic('热管理与换热', r'热管理|热分析|换热|传热|散热|预冷器|热力学|热交换|热流体|thermal|thermodynamics|heat transfer|heat exchanger',
                     'thermal engineering simulation', 'heat exchanger optimization'),
    'research': Topic('文献与学术写作', r'论文|文献|学术|参考书目|研究报告|投稿|Zotero|citation|arxiv|research|literature|academic|paper',
                      'research literature automation', 'citation manager plugins'),
    'data': Topic('数据处理与可视化', r'数据处理|数据分析|数据清洗|实验数据|试验数据|统计分析|绘图|表格|图表|可视化|Excel|spreadsheets?|CSV|pandas|jupyter|visualiz\w*|data analytics',
                  'data analysis automation', 'spreadsheet analysis tools'),
    'documents': Topic('文档与文字识别', r'文档|报告|文字识别|排版|格式转换|文稿|PDF|Word|docx|documents?|OCR|markdown',
                       'document conversion OCR', 'PDF extraction tools'),
    'slides': Topic('演示文稿', r'演示文稿|幻灯片|汇报|答辩|PPTX?|powerpoint|presentations?|slides?',
                    'presentation automation', 'PowerPoint generation tools'),
    'video': Topic('视频与动画', r'视频|剪辑|转码|动画|音频|字幕|抖音|FFmpeg|hyperframes|remotion|video|animation|transcoding|audio',
                   'video automation tools', 'video editing plugins'),
    'image': Topic('图像生成与处理', r'图片|图像|生图|照片|调色|修图|绘画|配图|ComfyUI|stable diffusion|image\w*|photo\w*',
                   'image generation workflow', 'image processing extensions'),
    'agents': Topic('AI 智能体与开发工具', r'智能体|大模型|插件|代理工具|编程助手|Codex|MCP|skills?|agents?|LLM|chatgpt|plugins?',
                    'AI agent tools', 'coding agent workflow'),
    'automation': Topic('桌面与系统自动化', r'桌面|自动化|批处理|脚本|快捷键|远控|远程桌面|Windows|PowerShell|desktop|automation|autohotkey',
                        'desktop automation', 'Windows workflow tools'),
    'systems': Topic('服务器与运维', r'服务器|监视器|监视栏|系统监控|运维|网络配置|集群|容器|docker|kubernetes|monitoring|sysadmin',
                     'system monitoring dashboard', 'server management automation'),
    'web': Topic('网站与前端开发', r'网页|网站|前端|浏览器|界面设计|website|frontend|react|vue|playwright|browser|WebGL|web design',
                 'frontend development tools', 'browser testing automation'),
    'knowledge': Topic('知识库与笔记', r'笔记|知识库|知识管理|个人知识|双链|Obsidian|Notion|notes?|knowledge base',
                       'knowledge management tools', 'note taking plugins'),
}
_PATTERNS = {key: re.compile(r'(?<![a-z0-9])(?:' + topic.pattern + r')(?![a-z0-9])', re.I)
             for key, topic in TOPICS.items()}
MODES = ('auto', 'pin', 'off')
HORIZON_DAYS = 180


def _match(text):
    return [key for key, pattern in _PATTERNS.items() if pattern.search(text)]


def _tool_topics(name):
    # Transport names and generic suffixes are not evidence of agent development.
    name = str(name).casefold().partition('@')[0]
    if name == 'codex-app-tools' or name.startswith('mcp__codex_app__'):
        return []
    name = name.removeprefix('mcp__').removeprefix('codex_apps__')
    return _match(re.sub(r'[-_](?:mcp|skill|plugin)(?=__|$)', '', name))


def _modes(state):
    return read_json(state / 'interests.json', {}, max_bytes=16_384)


def interest_options(state_dir):
    state = Path(state_dir)
    modes = _modes(state)
    try:
        stats = read_json(state / 'interest-stats.json', {}, max_bytes=65_536)
    except (OSError, ValueError):
        stats = {}
    options = []
    for key, topic in TOPICS.items():
        mode = modes.get(key, 'auto')
        counts = stats.get(key)
        weeks = counts.get('weeks') if isinstance(counts, dict) else None
        options.append({'id': key, 'label': topic.label, 'mode': mode if mode in MODES else 'auto',
                        'weeks': weeks if type(weeks) is int and 0 <= weeks <= 26 else 0})
    return options


def save_interests(state_dir, modes):
    """The caller holds interests.lock. A partial update preserves other topics."""
    if not isinstance(modes, dict) or not modes or any(k not in TOPICS or v not in MODES for k, v in modes.items()):
        raise ValueError('Invalid interest or mode')
    state = Path(state_dir)
    settings = {k: v for k, v in _modes(state).items() if k in TOPICS and v in MODES}
    settings.update(modes)
    atomic_json(state / 'interests.json', settings)
    return interest_options(state)


def analyze_interests(home, state_dir, context, installed, records):
    """Recompute rolling evidence; repeated refreshes never multiply counts."""
    home = Path(home)
    state = Path(state_dir) if state_dir else home / 'tool-radar'
    modes = _modes(state)
    recent, weights, usage = Counter(), Counter(), Counter()
    accepted, rejected = Counter(), Counter()
    active_weeks = defaultdict(set)
    for title, weight in weighted_titles(context):
        for key in _match(title):
            recent[key] += 1
            weights[key] += weight
    now = datetime.now(timezone.utc)
    for thread in indexed_threads(home, now - timedelta(days=HORIZON_DAYS), []):
        age = (now - _date(thread['updated_at'])).days
        if age >= 0:
            for key in _match(thread['title']):
                active_weeks[key].add(age // 7)
    from .efficiency import evidence as usage_patterns
    installed = list(installed)
    frequent = Counter()
    for row in usage_patterns(context, installed, state, by_tool=True):
        key = row['key']
        if modes.get(key) != 'off' and row['frequent']:
            frequent[key] = max(frequent[key], row['frequent'])
    available = set()
    for item in installed:
        if (item.get('enabled') is False or item.get('installation_status') == 'cached_not_confirmed_active'
                or item.get('owner') or item.get('name') in ('skill-installer', 'skill-creator')):
            continue
        available.update(_tool_topics(item.get('name', '')))
    for evidence in context.get('usage_evidence', []):
        count = evidence.get('count')
        if (evidence.get('type') not in ('skill_read', 'plugin_call', 'mcp_tool')
                or type(count) is not int or count <= 0):
            continue
        for key in _tool_topics(evidence.get('name', '')):
            usage[key] += count
    # One chat may poll a tool repeatedly. Count its topic once for standing
    # preference, without changing the actual call totals shown in usage stats.
    sessions = defaultdict(set)
    topic_cache = {}
    for hit in getattr(context, 'activity', ()):
        name = hit.name + ('__' + hit.operation if hit.operation else '')
        if name not in topic_cache:
            topic_cache[name] = _tool_topics(name)
        for key in topic_cache[name]:
            sessions[key].add(hit.session)
    for key in sessions:
        usage[key] = min(usage[key],len(sessions[key]))
    for key, value in frequent.items():
        usage[key] = max(usage[key],value)
    for repo, item in records.items():
        feedback = item.get('feedback')
        if feedback in ('accepted', 'rejected'):
            text = ' '.join((repo.split('/')[-1], str(item.get('project_name', '')), str(item.get('project_description', ''))))
            (accepted if feedback == 'accepted' else rejected).update(_match(text))

    topics, stats = [], {}
    for key, topic in TOPICS.items():
        mode = modes.get(key, 'auto')
        if mode not in MODES:
            mode = 'auto'
        weeks = len(active_weeks[key])
        if not (weeks or recent[key] or usage[key] or accepted[key] or mode == 'pin'):
            continue
        stats[key] = dict(weeks=weeks, count=recent[key], weight=weights[key], uses=usage[key],
                          accepted=accepted[key], rejected=rejected[key])
        # Distinct weeks resist bursts. Bound repeated tool calls and feedback so one
        # frequently called tool or a single rejected repo cannot dominate discovery.
        score = min(weeks, 12) + min(weights[key], 6) + min(usage[key], 3)
        score += max(-4, min(4, 2 * (accepted[key] - rejected[key])))
        if frequent[key]:
            stats[key]['frequent_sessions'] = frequent[key]
            score += min(3, frequent[key] - 1)
        topics.append(dict(id=key, label=topic.label, mode=mode, score=score, **stats[key]))
    if home.is_dir() and (stats or (state / 'interest-stats.json').is_file()):
        try:
            atomic_json(state / 'interest-stats.json', stats, backup=False)
        except OSError:
            pass  # This optional summary can be rebuilt; it never blocks discovery.

    # Off disables continuing attention only, not explicit work in the selected window.
    topics = [t for t in topics if t['mode'] != 'off' or t['count'] or t['uses']]
    topics.sort(key=lambda t: (t['mode'] == 'pin', t['score'], t['weeks']), reverse=True)
    by_recency = sorted(topics, key=lambda t: (t['weight'], t['uses']), reverse=True)
    recent_queries = [(TOPICS[t['id']].query, '近期工作涉及' + t['label'])
                      for t in by_recency if t['count'] or t['uses']]
    # Only two tool queries can enter discovery. Prefer complements to tools
    # used across sessions, keeping explicit user priorities ahead of inference.
    tools = sorted(topics, key=lambda t: (t['mode']=='pin', frequent[t['id']]>0, t['score']), reverse=True)
    tool_queries = [(TOPICS[t['id']].enhancement,
                     ('为跨会话常用工具补足' if frequent[t['id']] else '增强或替代现有工具，改进') + t['label'] + '流程')
                    for t in tools if t['id'] in available or t['uses']]

    # The enhancement lane already targets frequently used tools. Favor stable
    # directions that are underrepresented in the recent usage sample here.
    def priority(t):
        return t['mode'] == 'pin', t['score'] - min(4, t['uses'])
    long_queries = []
    for row in sorted(topics, key=priority, reverse=True):
        stable = row['weeks'] >= 2 or row['accepted'] or row['uses'] >= 2
        if row['mode'] == 'pin' or (row['mode'] == 'auto' and stable and row['score'] > 0):
            long_queries.append((TOPICS[row['id']].query, '长期关注' + row['label']))
    return dict(topics=topics, recent_queries=recent_queries, long_queries=long_queries, tool_queries=tool_queries)
