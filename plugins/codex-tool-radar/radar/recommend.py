"""Local topic classification and source-backed GitHub efficiency project discovery."""
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

from .github import GitHub, GitHubError, metadata
from .model_config import ModelError, validate_min_stars
from .history import recent_work, weighted_titles
from . import batches, rec_history, interests
from .discovery import Discovery, channels
from .inventory import scan
from .identity import InstalledIndex, repository_directory
from .installed import effective

# Only these public, generic terms leave the computer. Raw titles never do.
TOPICS = [
    (r'论文|文献|学术|research|paper|citation|zotero', 'research agent skills', '近期有论文、文献或学术研究工作'),
    (r'fluent|cfd|tpms|仿真|传热|热管理', 'simulation scientific computing skills', '近期有仿真或科学计算工作'),
    (r'word|docx|文档|报告|pdf', 'document pdf agent skills', '近期有文档和报告处理工作'),
    (r'ppt|slide|演示|汇报', 'presentation slides agent skills', '近期有演示文稿工作'),
    (r'视频|剪辑|video|remotion|ffmpeg', 'video editing agent skills', '近期有视频制作工作'),
    (r'图片|照片|调色|image|photo', 'image processing agent skills', '近期有图片处理工作'),
    (r'网页|网站|前端|website|frontend|react', 'frontend web agent skills', '近期有网站或前端开发工作'),
    (r'插件|\bskills?\b|\bmcp\b|\bplugin\b|codex', 'codex skill management', '近期有 Codex 工具配置或开发工作'),
]
PROJECT_QUERIES = ['reference manager literature', 'CFD simulation automation', 'document conversion pdf', 'presentation slides generation', 'video editing automation', 'image processing batch', 'frontend testing automation', 'codex session management']
USES = ['管理参考文献、整理论文资料', '组织仿真计算及后处理流程', '批量转换和提取文档内容', '生成或维护演示文稿', '自动化视频剪辑与转码', '批量处理和转换图片', '验证网站行为、减少重复前端操作', '管理 Codex 会话、配置或开发流程']


# Only suggest a comparison exercise for a recognizable task. The text is fixed:
# no repository instructions, command lines, private inputs or inferred dependencies.
_TRIALS = (
    # A matching document, a recognized formula and an extracted table need different checks.
    (r'(?:检索|搜索|查找|定位).{0,24}(?:文档|PDF|段落|页码|摘录)|(?:文档|PDF|段落).{0,25}(?:检索|索引|搜索)|(?:document|pdf) (?:search|retrieval|indexing)',
     '①挑一份公开文档，记下某条数据所在页，另找一个相似但不同的关键词②分别检索两个词并打开命中段落③对照原页核对内容和位置，检查是否把相似条目混在一起。'),
    (r'(?:公式|数学表达式).{0,24}(?:OCR|识别|转写|转为|TeX|MathML)|(?:OCR|识别|转写|提取).{0,12}公式|(?:math|equation|formula) (?:OCR|recognition)|(?:image|equation) to latex',
     '①用自制的公式样图，包含分式、上下标和希腊字母②识别后用对应的公式编辑器打开结果③逐项对照原图，核对分子分母、上下标归属和易混符号。'),
    (r'(?:提取|识别|抽取|OCR).{0,12}(?:表格|字段|数据表)|(?:表格|字段|数据表).{0,10}(?:提取|识别|抽取|OCR)|table (?:extraction|recognition|OCR)|field extraction',
     '①挑一页有表头、单位和空白格的公开样本②试提取一张表或一组字段③对照原页逐项核对数值、单位和空值，记录需要手改的位置。'),
    (r'装配干涉|干涉检查|偏距.{0,12}间隙|间隙.{0,8}(?:量测|测量|检查)|(?:interference|clearance) check',
     '①准备一对简单零件，一种装配位置留有已知间隙，另一种存在重叠②只改变相对位置，分别检查两种状态③用已知尺寸复算间隙，核对干涉判断和对应的零件。'),
    (r'参数化.{0,6}CAD|机械.{0,4}建模|约束草图|几何约束|实体建模|(?:创建|建立|修改).{0,8}OpenSCAD|parametric (?:CAD|modeling)',
     '①用一个尺寸已知的简单零件副本②改一个尺寸并重建模型③对照原图核对修改处和应保持不变的尺寸。'),
    (r'仿真结果|仿真后处理|(?:仿真|算例).{0,10}(?:后处理|结果提取)|simulation post.?processing|CFD results',
     '①选一个已有参考结果的公开算例②按相同工况提取一个关键量③逐项核对单位、取值位置和参考值。'),
    (r'(?:CFD|流体仿真|流动模拟|OpenFOAM).{0,30}(?:算例|求解|建例|计算)|(?:求解|计算).{0,15}OpenFOAM|CFD (?:solver|simulation)',
     '①选一个有公开参考解的简单流动算例②沿用相同几何和工况生成算例，核对单位、网格和边界条件③若已求解，按相同取值位置对比压降或流量，并检查质量收支。'),
    (r'热力系统|热力学循环|换热器.{0,12}(?:工况|计算|建模)|heat exchanger (?:simulation|model)|thermodynamic cycle',
     '①选一组可手算的公开稳态工况②按同一边界和单位试算进出口状态③核对能量收支，再判断是否值得扩展到复杂工况。'),
    (r'合并.{0,5}构建检查|构建.{0,5}(?:汇总|检查)|CI (?:checks|status)|pull request checks',
     '①选一个有已知失败记录的公开变更②用同一提交生成检查摘要③对照原始记录，确认失败步骤和重跑结果没有混淆。'),
    (r'(?:PR|合并请求|pull request).{0,30}(?:待合并|已合并|状态|清单|列表)|pull request (?:list|status|report)',
     '①选一个含已合并、待合并和关闭未合并记录的公开仓库②在同一时间范围生成变更清单③按编号对照原记录，检查关闭未合并的条目有没有被算作已合并。'),
    (r'(?:token|令牌).{0,15}(?:请求|上下文|明细|记录)|(?:请求|上下文).{0,12}token|API 流量.{0,18}提示词',
     '①先检查会保存哪些字段，只用无密钥的模拟请求记录②按请求对照输入、输出和缓存用量③核对合计是否重复计数，并检查日志里是否保留了不需要的正文。'),
    (r'用量.{0,12}(?:限额|趋势|监测|明细)|(?:token|quota) (?:usage|monitor|tracker)',
     '①选一段已有统计的脱敏用量记录②用相同时间范围查看明细和合计③逐条复算，确认时区、重复记录和缺失值的处理。'),
    (r'内存.{0,15}(?:负载|磁盘|进程视图)|(?:系统|主机|服务器)(?:监控|监视器)|system monitor',
     '①选一台获准使用的测试机②在同一时刻记录看板和系统自带工具的读数③核对采样间隔、单位和内存统计口径。'),
    (r'(?:负责人|会议纪要|群聊|消息|聊天记录).{0,18}(?:待办|行动项)|(?:待办|行动项).{0,18}负责人|extract action items',
     '①编一段包含明确指派、临时改期和未指定负责人的对话②按拟用规则提取待办草稿，不发送消息③对照原文检查负责人和最新期限，未明确的信息应当留空。'),
    (r'网页.{0,15}(?:提取|正文|抓取)|网址.{0,18}(?:正文|Markdown)|web scraping|web to markdown',
     '①找一页允许抓取且带列表的公开文档②提取这一页的正文③逐段核对标题层级、列表和链接，检查导航栏是否混进正文。'),
    (r'参考文献|文献管理|文献去重|reference manag|bibliograph|citation manag',
     '①准备两条公开文献记录，其中一条缺少 DOI②按原流程和新工具分别整理题录③核对标题、作者顺序和缺失字段，比较需要手工补录的地方。'),
    (r'(?:字幕|旁白).{0,15}(?:时间线|剪辑|对齐)|(?:时间线|剪辑).{0,15}字幕|subtitle alignment',
     '①用一段带停顿和切镜的自制样片，记下两句对白的起止点②试排字幕并预览切镜处③核对字幕和声音是否对齐，剪掉停顿后再检查后半段是否漂移。'),
    (r'短片|视频剪辑|视频编辑|短视频|视频合成|转码|字幕|video edit|transcod|subtitl',
     '①选一段可公开的样片，记下时长和关键画面②只试一个片段，另存处理结果③对照原片核对起止点、画幅和音画同步。'),
    (r'幻灯片|演示文稿|powerpoint|slide (?:deck|generation)|presentation slides',
     '①用一页含长标题和图表的公开样稿②按原有版式要求生成一页测试稿③预览并检查文字溢出、图表清晰度和可编辑性。'),
    (r'图片处理|图像处理|照片批量|图片转换|image (?:processing|conversion|resize)',
     '①准备两张不同尺寸的公开样图②按相同参数处理副本，另存结果③核对宽高比、边缘细节和颜色，确认原图未改动。'),
    (r'去重.{0,20}(?:误判|清单|重复)|(?:表格|记录|数据).{0,8}去重|deduplicat',
     '①做一份含重复项和同名不同项的模拟清单②分别用旧规则和候选方案去重③对照人工标注，检查误删和漏删的条目。'),
    (r'复现步骤.{0,15}界面|浏览器测试|网页测试|browser testing|end.to.end test',
     '①选一个无账号信息的测试界面②复现一条已知的点击路径，停在目标页面③对照预期画面，检查操作位置及异常状态是否一致。'),
    (r'文字识别|识别.{0,8}文字|提取正文|提取文本|text extraction|(?<![A-Za-z])OCR(?![A-Za-z])',
     '①准备一段包含中英文、数字和标点的公开样文②试识别其中一个段落③逐行对照原文，检查错字、漏字和换行顺序，记录需要人工修正的位置。'),
)


def trial_suggestion(row, *, include_scenario=False):
    """Use only the card's visible descriptions. A broad topic alone is not a feature."""
    description = row.get('project_description') or row.get('skill_description') or row.get('description')
    fields = (row.get('use_case'),description) if include_scenario else (description,)
    texts = [s[:500] for s in fields if isinstance(s,str) and s.strip()]
    if any(re.search(r'不支持|不能|无法|不提供|不具备|\b(?:cannot|unsupported|not|no)\b',s,re.I) for s in texts):
        return None
    # Prefer the proposed task over a secondary capability in the general description.
    for text in texts:
        for pattern, suggestion in _TRIALS:
            if re.search(pattern, text, re.I):
                return suggestion
    return None


def _project_match(repo, readme, topic_index):
    summary = ' '.join([repo.get('full_name') or '', repo.get('description') or _readme_description(readme), ' '.join(repo.get('topics') or [])]).lower()
    words = TERMS[topic_index]
    matches = [w for w in words if re.search(r'(?<![a-z])'+re.escape(w)+r'(?![a-z])', summary)]
    if topic_index == 7:
        # A generic mention of skills/plugins alone does not establish Codex usefulness.
        if 'codex' not in summary or not re.search(r'manag|session|config|workflow|history|monitor|cli|会话|配置', summary):
            return 0, []
    if not matches or len(readme.strip()) < 80:
        return 0, []
    return len(matches), matches


def _readme_description(readme):
    for line in readme.splitlines():
        line = line.strip()
        if len(line) < 50 or line.startswith(('#', '!', '[!', '<', '```', '|', '[[')):
            continue
        line = re.sub(r'\[([^\]]+)\]\([^)]*\)', r'\1', line)
        return line[:400]
    return ''
TERMS = [
    ['research', 'paper', 'citation', 'literature', 'zotero', '论文', '文献'],
    ['simulation', 'scientific', 'cfd', 'fluent', 'physics', '仿真', '计算'],
    ['document', 'pdf', 'docx', 'word', '文档', '报告'],
    ['presentation', 'slides', 'powerpoint', 'ppt', '演示'],
    ['video', 'ffmpeg', 'remotion', '视频'],
    ['image', 'photo', 'painterly', '图片', '照片'],
    ['frontend', 'website', 'react', 'web', '网站', '前端'],
    ['codex', 'skill', 'mcp', 'plugin', '插件'],
]


def _relevance(text, path, query):
    terms = TERMS[next(i for i, row in enumerate(TOPICS) if row[1] == query)]
    header = (str(_skill_header(text) or '') + ' ' + skill_description(text)).lower()
    # Header/path matches dominate; a stray mention deep in a collection does not qualify.
    matched = [word for word in terms if re.search(r'(?<![a-z])'+re.escape(word)+r'(?![a-z])', header+' '+path.rpartition('/')[0].lower())]
    return len(matched), matched


def skill_description(text):
    """Read an inline or folded description from SKILL.md frontmatter."""
    header = text.split('---', 2)
    if len(header) != 3:
        return ''
    match = re.search(r'^description:[ \t]*([^\n]*(?:\n[ \t]+[^\n]*)*)', header[1], re.M)
    if not match:
        return ''
    lines = match[1].strip().splitlines()
    if lines and lines[0].strip() in ('>', '|', '>-', '|-', '>+', '|+'):
        lines.pop(0)
    return ' '.join(line.strip() for line in lines).strip(chr(34) + chr(39))


def _skill_header(text):
    if not text.startswith('---'):
        return None
    parts = text.split('---', 2)
    if len(parts) != 3:
        return None
    name = re.search(r'^name:\s*[\"\']?([a-zA-Z0-9_-]+)[\"\']?\s*$', parts[1], re.M)
    return name.group(1) if name and skill_description(text) else None



def _remaining_skills(tree, name, index, words):
    paths = [e['path'] for e in tree.get('tree', []) if e.get('type') == 'blob'
             and isinstance(e.get('path'), str)
             and (e['path'] == 'SKILL.md' or e['path'].endswith('/SKILL.md'))
             and repository_directory(e['path']) is not None]
    remaining = [path for path in paths if not index.has_skill(name, path)]
    remaining.sort(key=lambda path: (-sum(w in path.lower() for w in words), path))
    return remaining, len(paths) > 1


def _skill_fields(name, branch, path, skill, description):
    url = f'https://github.com/{name}/blob/{quote(branch, safe="")}/{quote(path, safe="/")}'
    return dict(category='skill', skill_name=skill, skill_description=description, skill_url=url,
                skill_path=path, project_name=skill, project_url=url, project_description=description,
                verification='skill_frontmatter_verified_not_tested')


def collection_skill(github, repo, query, index, tree=None):
    """Verify a specific remaining child, never send the already installed bundle to ranking."""
    name = repo['full_name']
    branch = repo.get('default_branch') or 'HEAD'
    if tree is None:
        tree = github.get(f'/repos/{name}/git/trees/{quote(branch, safe="")}?recursive=1')
    words = set(re.findall(r'[a-z0-9]{3,}', query.lower())) - {'agent','agents','skill','skills','tools','tool'}
    for terms in TERMS:
        if words.intersection(terms):
            words.update(terms)
    paths, collection = _remaining_skills(tree, name, index, words)
    best, score = None, 0
    for path in paths[:3]:
        data = github.raw(name, branch, path)
        if len(data) > 150000:
            continue
        text = data.decode('utf-8-sig',errors='replace')
        skill = _skill_header(text)
        if not skill:
            continue
        desc = skill_description(text)[:1000]
        evidence = (skill + ' ' + desc + ' ' + path.rpartition('/')[0]).lower()
        matches = sum(bool(re.search(r'(?<![a-z])'+re.escape(w)+r'(?![a-z])', evidence)) for w in words)
        if matches > score:
            score = matches
            best = metadata(repo) | _skill_fields(name, branch, path, skill, desc)
            best.update(collection_repository=collection, relevance_score=score, matched_queries=[query])
    return best


def recommend(home: Path, limit: int = 8, *, min_stars=0, work_days=7, repeat_days=0, state_dir=None, attempt=None, settings=None) -> dict:
    validate_min_stars(min_stars)
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 30:
        raise ValueError('limit must be an integer from 1 to 30')
    network_budget = min(240, 120 + limit * 4)
    pool_limit = min(60, max(32, limit * 2))
    home = Path(home)
    periods = rec_history.windows({'work_days':work_days, 'repeat_days':repeat_days})
    shown = rec_history.history(state_dir or home/'tool-radar')
    blocked = rec_history.excluded(shown, repeat_days)
    context = recent_work(home, days=work_days, limit=None)
    inventory = scan(home, identity_only=True)
    items = effective(home, inventory.get('items', []), state_dir)
    installed = InstalledIndex(items)
    titles = list(weighted_titles(context))
    ranked = sorted([(sum(weight * len(re.findall(pattern, title, re.I)) for title, weight in titles),
                      query, reason) for pattern, query, reason in TOPICS], reverse=True)
    topics = [(query, reason) for count, query, reason in ranked if count][:3]
    queries = []
    for query, reason in topics:
        index = next(i for i, row in enumerate(TOPICS) if row[1] == query)
        queries.extend([(PROJECT_QUERIES[index], reason, index, False), (query, reason, index, True)])
    state = state_dir or home/'tool-radar'
    profile = interests.analyze_interests(home,state,context,items,shown)
    primary = [(q,reason) for q,reason,*_ in queries]
    primary.extend(profile['recent_queries'][:3])
    tasks = channels(primary,profile)
    stats = dict(titles_analyzed=len(titles),pool_size=0,queries_attempted=0,
                 queries_succeeded=0,rounds=0,verified=0,evaluated=0)
    result = {**periods, 'recommendation_mode':'rules', 'candidates': [], 'errors': [],
              'requested_limit':limit,'min_stars':min_stars,'generated_at':datetime.now(timezone.utc).isoformat(),
              'generic_queries':[], 'search_stats':stats,
              'note':'本地规则根据通用主题核对公开 README 或 SKILL.md，候选尚未安装或实测。'}
    batch = getattr(attempt,'batch',None)
    if not tasks and batch is None:
        result['errors'].append({'error':'未识别出可靠主题，请在设置中选择长期关注方向。'})
        return result
    installed_project_repos = installed.whole_repos - installed.skill_repos
    github = GitHub()
    if hasattr(github, 'configure'):
        github.configure(home)
    started = time.monotonic()
    discovery = Discovery(state, result, blocked, installed_project_repos)
    discovery.prepare(shown,batch)
    queue = discovery.search(github,tasks,started+network_budget)
    by_query = {q:(index,skills) for q,_,index,skills in queries}
    if batch:
        for index, (_,query,_) in enumerate(TOPICS):
            by_query[query] = (index,True)
            by_query[PROJECT_QUERIES[index]] = (index,False)
    active = {t['id'] for t in profile['topics']}
    for item in queue[:pool_limit]:
        if time.monotonic() - started > network_budget:
            result['errors'].append({'code':'network_budget','error':'推荐检索达到时间预算，返回已核实候选。'})
            break
        repo = item['repo']
        name = repo['full_name']
        branch = repo.get('default_branch') or 'HEAD'
        before = len(result['candidates'])
        try:
            if batch:
                repo = batches.refresh_public(github,item,min_stars)
                if not repo:
                    discovery.mark(name,'filtered','仓库已不满足条件。')
                    continue
                branch = repo.get('default_branch') or 'HEAD'
            tree = github.get(f'/repos/{name}/git/trees/{quote(branch, safe="")}?recursive=1')
            if tree.get('truncated'):
                result['errors'].append({'repo': name, 'error': '仓库文件树被截断，候选覆盖不完整。'})
            # Collections can match both the project and Skill queries. Fetch the tree only once.
            partial = name.lower() in installed.skill_repos
            if partial and not any(by_query.get(q, (None, False))[1] for q in item['queries']):
                query = item['queries'][0]
                child = collection_skill(github, repo, query, installed, tree)
                if child:
                    child.update(reason=item['pain'], use_case=child['skill_description'],
                                 already_installed_source=False, previously_shown=name.lower() in shown)
                    result['candidates'].append(child)
            checked_project = partial or installed.matches(repo)
            for query in item['queries']:
                topic_index, skill_search = by_query.get(query,(None,False))
                reason = item['pain']
                if not skill_search and not checked_project:
                    readme_paths = [e['path'] for e in tree.get('tree', []) if e.get('type') == 'blob' and e.get('path', '').lower() in ('readme.md', 'readme.rst', 'readme', 'readme.zh-cn.md')]
                    if readme_paths:
                        readme = github.raw(name, branch, readme_paths[0]).decode('utf-8-sig')[:20000]
                        if topic_index is not None:
                            score, matches = _project_match(repo, readme, topic_index)
                            use = USES[topic_index]
                        else:
                            text = name+' '+str(repo.get('description') or '')+' '+_readme_description(readme)
                            matches = [k for k in interests._match(text) if k in active]
                            score = len(matches) if len(readme.strip()) >= 80 else 0
                            use = '改进' + '、'.join(interests.TOPICS[k].label for k in matches[:2]) + '流程'
                        checked_project = bool(score)
                        if score:
                            description = repo.get('description') or _readme_description(readme)
                            project = metadata(repo)
                            project.update({'project_name': name.split('/')[-1], 'project_url': repo.get('html_url') or 'https://github.com/'+name,
                                'project_description': description, 'category': 'project', 'use_case': use,
                                'reason': reason+'；可评估用于'+use+'。项目简介：'+description[:280],
                                'relevance_score': score, 'matched_queries': [query], 'previously_shown': name.lower() in shown,
                                'already_installed_source': False, 'collection_repository': False,
                                'verification': 'readme_verified_not_tested', 'source_url': f'https://github.com/{name}/blob/{quote(branch, safe="")}/{readme_paths[0]}'})
                            result['candidates'].append(project)
                    continue
                if not skill_search:
                    continue
                # Prefer paths related to the matched domain, then stable path ordering.
                words = TERMS[topic_index]
                paths, collection = _remaining_skills(tree, name, installed, words)
                repo_candidates = []
                for path in paths[:min(12, max(4, limit))]:
                    if time.monotonic() - started > network_budget:
                        break
                    raw = github.raw(name, branch, path)
                    if len(raw) > 150_000:
                        continue
                    text = raw.decode('utf-8-sig')
                    skill_name = _skill_header(text)
                    if not skill_name:
                        continue
                    score, matches = _relevance(text, path, query)
                    if not score:
                        continue
                    candidate = metadata(repo)
                    candidate.update(_skill_fields(name, branch, path, skill_name, skill_description(text)))
                    candidate.update({'use_case': USES[topic_index],
                        'reason': reason+'；该技能的名称、描述或目录匹配 '+', '.join(matches)+'，尚未进行实际任务测试。',
                        'relevance_score': score, 'matched_skill_terms': matches,
                        'matched_queries': [query], 'collection_repository': collection,
                        'already_installed_source': False, 'previously_shown': name.lower() in shown})
                    repo_candidates.append(candidate)
                repo_candidates.sort(key=lambda c: -c['relevance_score'])
                result['candidates'].extend(repo_candidates[:max(1, min(4, (limit+3)//4))])
        except (GitHubError, ValueError, UnicodeError, KeyError) as exc:
            discovery.mark(name,'unverified','无法完整核实仓库文件。')
            code = getattr(exc,'code',None)
            if code not in ('github_rate_limit','github_auth'):
                code = 'readme_unavailable'
            result['errors'].append({'repo':name,'code':code,'error':'候选源码核实失败：'+type(exc).__name__})
            if code in ('github_auth','github_rate_limit'):
                break
            if len(result['candidates']) == before:
                continue
        if len(result['candidates']) == before:
            discovery.mark(name,'filtered','缺少可核实的用途匹配，或对应 Skill 已安装。')
        else:
            stats['verified'] += 1
            stats['evaluated'] += 1
            discovery.mark(name,'not_selected','其他项目的匹配度或功能互补性更高。')
            for row in result['candidates'][before:]:
                row.update(discovery_channels=item['channels'],**item['trend'])
    priority = {query:rank for rank,(query,*_) in enumerate(tasks)}
    result['candidates'].sort(key=lambda x: (-x['relevance_score'], priority.get(x['matched_queries'][0],len(tasks)),
                                             -(x.get('stargazers_count') or 0)))
    # Keep coverage across work topics/types before filling by score; never invent diversity.
    diverse, remaining, covered, urls = [], [], set(), set()
    for candidate in result['candidates']:
        if candidate['project_url'].rstrip('/').lower() in urls:
            continue
        urls.add(candidate['project_url'].rstrip('/').lower())
        key = (candidate['category'], candidate['use_case'])
        if key not in covered:
            diverse.append(candidate)
            covered.add(key)
        else:
            remaining.append(candidate)
    ordered = diverse + remaining
    if repeat_days == rec_history.SMART:
        from .discovery import prefer_new
        ordered = prefer_new(ordered, lambda c: rec_history.repeat_signal(
            shown.get(c['full_name'].lower()),c,c['matched_queries'],'recent' in c['discovery_channels']))
    result['candidates'] = ordered[:limit]
    for row in result['candidates']:
        if trial := trial_suggestion(row):
            row['quick_start'] = trial
    if attempt:
        batches.stage(discovery,attempt.round_id,settings,at=batch['at'] if batch else None)
    if batch and not result['candidates']:
        stats['batch_empty'] = True
    if hasattr(github, 'save_quota'):
        github.save_quota()
    # Keep the last good report when GitHub blocked the entire run, but retain
    # independently verified candidates from a partially completed check.
    issues = {row.get('code') for row in result['errors']}
    problem = next((key for key in ('github_auth','github_rate_limit') if key in issues), None)
    if not stats['queries_succeeded'] and 'search_failed' in issues:
        problem = problem or 'github_search'
    if not stats['verified'] and 'readme_unavailable' in issues:
        problem = problem or 'github_readme'
    if problem:
        if not result['candidates']:
            raise ModelError(problem)
        result['partial_error'] = problem
    discovery.finish()
    result['elapsed_seconds'] = round(time.monotonic()-started, 2)
    return result
