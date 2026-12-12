"""Local topic classification and source-backed GitHub efficiency project discovery."""
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

from .github import GitHub, GitHubError, metadata, recommendation_repos
from .model_config import validate_min_stars
from .history import recent_work, weighted_titles
from . import rec_history
from .inventory import scan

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


def recommend(home: Path, limit: int = 8, *, min_stars=0, work_days=7, repeat_days=0, state_dir=None) -> dict:
    validate_min_stars(min_stars)
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 30:
        raise ValueError('limit must be an integer from 1 to 30')
    network_budget = min(240, 120 + limit * 4)
    pool_limit = max(20, limit * 3)
    home = Path(home)
    periods = rec_history.windows({'work_days':work_days, 'repeat_days':repeat_days})
    shown = rec_history.history(state_dir or home/'tool-radar')
    blocked = rec_history.excluded(shown, repeat_days)
    context = recent_work(home, days=work_days, limit=300)
    inventory = scan(home)
    items = inventory.get('items', [])
    titles = list(weighted_titles(context))
    ranked = sorted([(sum(weight * len(re.findall(pattern, title, re.I)) for title, weight in titles),
                      query, reason) for pattern, query, reason in TOPICS], reverse=True)
    topics = [(query, reason) for count, query, reason in ranked if count][:min(8, max(3, (limit+3)//4))]
    queries = []
    for query, reason in topics:
        index = next(i for i, row in enumerate(TOPICS) if row[1] == query)
        queries.extend([(PROJECT_QUERIES[index], reason, index, False), (query, reason, index, True)])
    result = {**periods, 'recommendation_mode':'rules', 'candidates': [], 'errors': [], 'requested_limit': limit, 'min_stars': min_stars, 'generated_at': datetime.now(timezone.utc).isoformat(),
              'generic_queries': [q[0] for q in queries], 'note': '根据近期工作检索普通开源项目及 Skills；普通项目核实 README，技能核实 SKILL.md。候选尚未安装或实测，Stars 属于仓库。'}
    if not topics:
        result['errors'].append({'error': '近期标题未识别出可靠主题；请提供一个工作领域后再检索。'})
        return result
    installed_names = {str(i.get('name', '')).lower() for i in items if i.get('kind') == 'skill'}
    installed_paths = {(str((i.get('source') or {}).get('repo', '')).lower(), str((i.get('source') or {}).get('subpath', '')).strip('/')) for i in items if i.get('kind') == 'skill'}
    installed_project_repos = {str((i.get('source') or {}).get('repo', '')).lower() for i in items if i.get('kind') != 'skill'}
    github = GitHub()
    started = time.monotonic()
    seen = set()
    inspected = 0
    for query, reason, topic_index, skill_search in queries:
        if time.monotonic() - started > network_budget:
            result['errors'].append({'error': '推荐检索达到时间预算，返回已核实候选。'})
            break
        try:
            found = list(recommendation_repos(github, query, limit, min_stars, blocked))
        except GitHubError as exc:
            result['errors'].append({'query': query, 'error': str(exc)})
            continue
        for repo in found:
            name = repo.get('full_name', '')
            if (name, skill_search) in seen or repo.get('archived') or inspected >= pool_limit or time.monotonic() - started > network_budget:
                continue
            seen.add((name, skill_search))
            inspected += 1
            branch = repo.get('default_branch') or 'HEAD'
            try:
                tree = github.get(f'/repos/{name}/git/trees/{quote(branch, safe="")}?recursive=1')
                paths = [e['path'] for e in tree.get('tree', []) if e.get('type') == 'blob' and (e.get('path') == 'SKILL.md' or e.get('path', '').endswith('/SKILL.md'))]
                if tree.get('truncated'):
                    result['errors'].append({'repo': name, 'error': '仓库文件树被截断，候选覆盖不完整。'})
                if not skill_search and name.lower() not in installed_project_repos:
                    readme_paths = [e['path'] for e in tree.get('tree', []) if e.get('type') == 'blob' and e.get('path', '').lower() in ('readme.md', 'readme.rst', 'readme', 'readme.zh-cn.md')]
                    if readme_paths:
                        readme = github.raw(name, branch, readme_paths[0]).decode('utf-8-sig')[:20000]
                        score, matches = _project_match(repo, readme, topic_index)
                        if score:
                            description = repo.get('description') or _readme_description(readme)
                            project = metadata(repo)
                            project.update({'project_name': name.split('/')[-1], 'project_url': repo.get('html_url') or 'https://github.com/'+name,
                                'project_description': description, 'category': 'project', 'use_case': USES[topic_index],
                                'reason': reason+'；可评估用于'+USES[topic_index]+'。项目简介：'+description[:280],
                                'relevance_score': score, 'matched_queries': [query], 'previously_shown': name.lower() in shown,
                                'already_installed_source': False, 'collection_repository': False,
                                'verification': 'readme_verified_not_tested', 'source_url': f'https://github.com/{name}/blob/{quote(branch, safe="")}/{readme_paths[0]}'})
                            result['candidates'].append(project)
                    continue
                if not skill_search:
                    continue
                # Prefer paths related to the matched domain, then stable path ordering.
                words = TERMS[topic_index]
                paths.sort(key=lambda p: (-sum(w in p.lower() for w in words), p))
                repo_candidates = []
                for path in paths[:min(12, max(4, limit))]:
                    if time.monotonic() - started > network_budget:
                        break
                    directory = path.rsplit('/', 1)[0] if '/' in path else ''
                    if (name.lower(), directory) in installed_paths:
                        continue
                    raw = github.raw(name, branch, path)
                    if len(raw) > 150_000:
                        continue
                    text = raw.decode('utf-8-sig')
                    skill_name = _skill_header(text)
                    if not skill_name or skill_name.lower() in installed_names:
                        continue
                    score, matches = _relevance(text, path, query)
                    if not score:
                        continue
                    candidate = metadata(repo)
                    candidate.update({'skill_name': skill_name, 'skill_description': skill_description(text), 'skill_url': f'https://github.com/{name}/blob/{quote(branch, safe="")}/{quote(path, safe="/")}',
                        'reason': reason+'；该技能的名称、描述或目录匹配 '+', '.join(matches)+'，尚未进行实际任务测试。',
                        'relevance_score': score, 'matched_skill_terms': matches,
                        'matched_queries': [query], 'collection_repository': len(paths) > 1,
                        'already_installed_source': False, 'previously_shown': name.lower() in shown,
                        'verification': 'skill_frontmatter_verified_not_tested'})
                    candidate.update({'project_name': skill_name, 'project_url': candidate['skill_url'], 'project_description': skill_description(text), 'category': 'skill', 'use_case': USES[topic_index]})
                    repo_candidates.append(candidate)
                repo_candidates.sort(key=lambda c: -c['relevance_score'])
                result['candidates'].extend(repo_candidates[:max(1, min(4, (limit+3)//4))])
            except (GitHubError, ValueError, UnicodeError, KeyError) as exc:
                result['errors'].append({'repo': name, 'error': '候选源码核实失败：'+type(exc).__name__})
    # Break ties by the recent work signal before considering popularity.
    priority = {query: rank for rank, (query, *_) in enumerate(queries)}
    result['candidates'].sort(key=lambda x: (-x['relevance_score'], priority[x['matched_queries'][0]],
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
    result['candidates'] = (diverse + remaining)[:limit]
    result['elapsed_seconds'] = round(time.monotonic()-started, 2)
    return result
