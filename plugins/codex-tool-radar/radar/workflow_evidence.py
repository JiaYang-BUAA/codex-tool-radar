"""Bounded local context for one diagnosis. Never serialize database rows or raw IDs."""
from collections import Counter, defaultdict
from datetime import datetime, timezone
import os
from pathlib import Path
import re
import unicodedata

from .efficiency import _active, _match_active, _safe
from .identity import InstalledIndex
from .inventory import github_repo
from .rec_history import dismissed, stored
from .state import read_json


# Drop suspect fields whole, including fragments after paths with spaces.
_PRIVATE = re.compile(
    r'(?i)[/\\@<>{}=$|\x60%~#]|[\x00-\x1f]|(?:(?<![a-z0-9])sk-|gh[pousr]_|github_pat_|xox[baprs]-|AKIA|oauth|bearer\s|'
    r'password|passwd|secret|credential|private[ _-]*key|api[ _-]*key|access[ _-]*token|'
    r'username|user\s*:|token\s*:|密钥|令牌|口令|密码|用户名|身份证|手机号|收件人|联系人|家庭住址)|'
    r'\d{6,}|[a-z0-9]{28,}|[a-z0-9_-]{42,}|\b[a-f0-9]{8}[-][a-f0-9-]{12,}|\b(?:\d{1,3}\.){3}\d{1,3}\b|'
    r'\.(?:txt|csv|jsonl?|md|zip|pdf|docx?|xlsx?|pptx?|exe|bat|cmd|ps1|py|sh|env|ini|toml|yaml|png|jpg|mp4|log)\b|'
    r'\b(?:pwsh|powershell|bash|cmd|curl|wget|sudo|ssh|python\d*|pip|npm|git)\s+[-\w]|'
    r'\b(?:get|set|invoke|start|remove|import|export)-[a-z]+|\s--?[a-z]\w*|'
    r'(?:\b(?:ssh|git|curl|bash|powershell|python|pip|npm|node|echo|cat|type|print|whoami|dir|ls|env)\b[ (])'
)
_POLL = re.compile(r'(?:^|[._-])(?:status|poll|progress|wait)(?:[._-]|$)',re.I)
_SHELLS = frozenset('pwsh powershell cmd python python3 node bash sh zsh wsl git conhost uv npx npm'.split())
# Mirror calls from host transports cannot identify independent user tasks.
_TRANSPORTS = {'codex-app-tools','unified-computer-use','codex_apps','codex_app','node_repl','cua_repl'}
_WEAK = frozenset(('windows linux macos desktop system application project software version app api tool '
    'tools local plugin skill skills server agent agents helper source file files model models workflow github '
    'action codex mcp data cloud shell script automation client search list create read write check open '
    'task review support processing execute process manager service with from').split())


# A history title can be an automatically copied first message. For long, personal or
# conversational titles keep only recognizable workflow hints, never a prompt excerpt.
_TITLE_RISK = re.compile(
    r'(?i)群聊|微信|家人|同事|朋友|客户|姓名|老师|同学|同事|账号|联系|电话|地址|付款|病历|邮件|聊天|'
    r'私密|保密|个人|私聊|审批|报销|银行|密码|解密|身份证|凭据|邮箱|收款|你|我|请帮|帮忙|'
    r'\b(?:private|confidential|personal|email|login|message|address|contact|customer|patient)\b|[?？]'
)
_HINTS = re.compile(
    r'(?i)整理|对比|核对|核查|批量|查询|查找|筛选|清洗|检查|生成|提取|设计|建模|绘制|修改|优化|转换|'
    r'安装|更新|重复|记录|汇总|下载|统计|恢复|修复|对齐|分享|试验|实验|分工|待办|日程|会议|摘要|'
    r'短片|动画|配音|标志|字幕|视频|图像|图纸|图片|投影|配色|导览|网页|文档|表格|文献|规格|型号|'
    r'测量|尺寸|材料|工况|仿真|算例|渲染|收藏|课件|演示|幻灯片|部署|配置|存储|服务器|进程|进度|'
    r'合并|提交|发布|版本|日志|代码|工具|项目|插件|软件|测试|调用|消耗|用量|'
    r'wechat|微信|聊天记录|群聊|邮件|抖音|小红书|github|pull requests?|PR\b|CI\b|api\b|'
    r'pdf|xlsx|ppt|word|excel|powerpoint|ocr|cad|blender|ffmpeg|image|report|video|analysis|'
    r'review|render|data|extract|merge|deploy|update|status|test|monitor|skill|mcp'
)


def _title(raw, clean):
    title = clean(raw,500)
    if not title or title.casefold() in ('new chat','new conversation','guardian review'):
        return ''
    if len(title)>28 or _TITLE_RISK.search(title):
        return ' '.join(dict.fromkeys(_HINTS.findall(title)))[:64]
    return re.sub(r'(?i)\bPR\s*\d+', 'PR', title)


def _privacy_filter(home):
    usernames = {os.environ.get('USERNAME',''),os.environ.get('USER',''),Path.home().name}
    if Path(home).name == '.codex':
        usernames.add(Path(home).parent.name)
    words = '|'.join(re.escape(n) for n in usernames if n)
    user = re.compile(r'(?<![a-z0-9])(?:'+words+r')(?![a-z0-9])',re.I) if words else None

    def clean(value, limit=72):
        if not isinstance(value,str) or len(value)>500:
            return ''
        value = unicodedata.normalize('NFKC',value).strip()
        if (not value or _PRIVATE.search(value) or (user and user.search(value))
                or any(unicodedata.category(char) in ('Cf','Cs') for char in value)):
            return ''
        return ' '.join(value.split())[:limit]
    return clean


# These gates limit optional repository suggestions, not diagnosis categories. The model
# may always decline. Never associate a repository merely because it supports Windows.
_PAIRS = (
    (r'computer[-_]use|autohotkey|playwright|browser', r'界面操作|操作.{0,6}界面|复现.{0,8}点击|鼠标|快捷键|(?:桌面|网页|浏览器)自动化|browser automation|UI automation'),
    (r'ffmpeg|video|hyperframes|remotion', r'视频|片段剪辑|短片|字幕|转码|ffmpeg|video|transcod'),
    (r'github.*(?:pull|prs?\b|pr_|commit|workflow|build|checks?)', r'合并请求|\bPR\b|pull request|构建检查|持续集成|GitHub Actions'),
    (r'pdf|ocr|document', r'PDF|OCR|扫描件|文档|document|文字识别'),
    (r'excel|spreadsheet|xlsx|pandas', r'Excel|电子表格|工作表|CSV|spreadsheet'),
    (r'presentation|powerpoint|ppt', r'幻灯片|演示文稿|PPT|PowerPoint|slide deck'),
    (r'imagegen|comfyui|image[-_]gen', r'生图|图像生成|图片生成|修图|image generation'),
    (r'blender|freecad|openscad|(?:^|[-_])cad\b',r'三维建模|装配干涉|几何约束|参数化.{0,6}CAD|\b3D model'),
    (r'fluent|openfoam|\bcfd\b', r'网格划分|流体仿真|CFD|OpenFOAM|Fluent'),
)


def _possible(row, candidate):
    signal = row['tool']+' '+row['operation']
    text = ' '.join(candidate[k] for k in ('description','use_case'))
    for source, target in _PAIRS:
        if re.search(source,signal,re.I):
            return bool(re.search(target,text,re.I))
    def terms(value):
        return set(re.findall(r'[a-z][a-z0-9]{3,30}',value.lower()))-_WEAK
    return bool(terms(signal) & terms(text))


def _projects(state, active, clean):
    try:
        report = read_json(state/'reports/recommend.json',{},max_bytes=20_000_000)
        hidden = set(dismissed(stored(state)))
        minimum = read_json(state/'settings.json',{}).get('min_stars',0)
    except (OSError,ValueError,RecursionError):
        return
    rows, stats = report.get('candidates'),report.get('search_stats') or {}
    if (not isinstance(rows,list) or type(minimum) is not int or minimum<0
            or report.get('partial_error') or not isinstance(stats,dict) or stats.get('ranking_fallback')):
        return
    index, seen = InstalledIndex(active), set()
    for row in rows[:30]:
        if (not isinstance(row,dict) or row.get('ranking_fallback') or row.get('installed')
                or row.get('private') or row.get('visibility','public')!='public'
                or row.get('verification') not in ('readme_verified_not_tested','skill_frontmatter_verified_not_tested')):
            continue
        name = github_repo(row.get('full_name'))
        stars = row.get('stargazers_count')
        if (not name or name!=row['full_name'] or name.lower() in hidden or name.lower() in seen
                or any(clean(v,100)!=v for v in name.split('/')) or index.matches(row)
                or minimum and (type(stars) is not int or stars<minimum)):
            continue
        description = clean(row.get('project_description') or row.get('skill_description') or row.get('description'),130)
        use_case = clean(row.get('use_case'),110)
        if description or use_case:
            seen.add(name.lower())
            yield dict(name=name,description=description,use_case=use_case)


def make_evidence(home, context, active, state):
    """Return the minimal model payload and the only evidence and repo IDs it may cite."""
    clean = _privacy_filter(home)
    active = [r for r in active if isinstance(r,dict)]
    catalog = _active(active)
    now = int(datetime.now(timezone.utc).timestamp()*1000)
    cutoff = now - min(max(getattr(context,'days',14),1),365)*86400000
    threads = context.get('recent_threads',[])[:30]
    counts, names, installed = defaultdict(Counter), defaultdict(Counter), {}
    for event in getattr(context,'activity',()):
        kind, op, session = event.kind,event.operation,event.session
        if (kind not in ('mcp','plugin','skill','project') or type(event.at) is not int
                or not cutoff <= event.at <= now or type(session) is not int or not 0<=session<30):
            continue
        tool = event.name.partition('@')[0] if isinstance(event.name,str) else ''
        if (not _safe(tool) or clean(tool,80)!=tool or op and (not _safe(op) or clean(op,80)!=op)
                or kind=='plugin' and tool in _TRANSPORTS
                or kind=='mcp' and tool in _TRANSPORTS and op in ('js','js_reset','read_thread')
                or kind=='project' and tool.casefold() in _SHELLS):
            continue
        key = kind,event.name,op,event.location
        if key not in installed:
            installed[key] = _match_active(catalog,event) is not None
        if kind=='project' and not installed[key]:
            continue
        if _POLL.search(op) and counts[key][session]:
            continue
        counts[key][session] += 1
        names[session][tool+('.'+op if op else '')] += 1

    ordered = sorted(counts, key=lambda k:(-len(counts[k]),-sum(min(n,3) for n in counts[k].values()),k[:3]))
    rows, selected_sessions = [], set()
    for key in ordered:
        by_session = counts[key]
        n = sum(by_session.values())
        if len(by_session)<2 or n<3:
            continue
        kind, name, op, _ = key
        rows.append(dict(id='e'+str(len(rows)+1),kind=kind,tool=name.partition('@')[0],operation=op,
                         threads=len(by_session),count=n,active=installed[key],
                         sessions=['s'+str(i+1) for i in sorted(by_session)],project_ids=[]))
        selected_sessions.update(by_session)
        if len(rows)>=24:
            break

    sessions = []
    for i in sorted(selected_sessions):
        title = _title(threads[i].get('title'),clean) if i<len(threads) and isinstance(threads[i],dict) else ''
        sessions.append(dict(id='s'+str(i+1),title=title,tools=[k for k,_ in names[i].most_common(8)]))

    projects = []
    if rows:
        for project in _projects(Path(state),active,clean):
            related = [r for r in rows if _possible(r, project)]
            if not related:
                continue
            project['id'] = 'p'+str(len(projects)+1)
            projects.append(project)
            for row in related:
                row['project_ids'].append(project['id'])

    # Prefer observed tools, then a bounded list of other unambiguous installations.
    known = {tools[0]['name'] for tools in catalog.values()
             if len(tools)==1 and clean(tools[0]['name'],80)==tools[0]['name']}
    used = {row['tool'] for row in rows if row['active']}
    available = sorted(known | used,key=lambda n:(n not in used,n.casefold(),n))[:96] if rows else []
    return (dict(evidence=rows,sessions=sessions,installed=available,projects=projects),
            dict(evidence={r['id']:r for r in rows},projects={r['id']:r['name'] for r in projects},installed=available))
