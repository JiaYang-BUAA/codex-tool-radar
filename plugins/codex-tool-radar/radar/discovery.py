"""Shared metadata-only discovery. Queries contain public technical terms only."""
from collections import defaultdict, deque
from itertools import zip_longest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import math
import re
import time

from .github import GitHubError, brief, is_noise, recommendation_repos, valid_repo
from .state import atomic_json, read_json

# Only explicitly recognised technical words can contain digits. GitHub qualifiers
# are added by application code after validation, never by a model.
TECH = {'2d','3d','4d','2fa','3mf','h264','h265','h.264','h.265','av1','vp9','webgl2',
        'webgpu','gltf2','html5','css3','ipv6','utf8','utf-8','mp3','mp4','ffmpeg','openmp',
        'sqlite3','python3','pytorch3d','ros2','qt5','qt6','d3.js','d3','three.js','oauth2','node.js','next.js','vue.js','asp.net','.net'}


def query_text_allowed(query):
    # Whole technical words like HTTP and GitHub are normal search terms.
    # Never strip forbidden fragments and send the rest of a suspect query.
    return bool(isinstance(query, str) and re.fullmatch(r'[a-zA-Z0-9 +#.-]{1,100}', query)
                and not re.search(r'(?<![a-z])sk-|sk-(?:proj|svcacct|admin)-|gh[pousr]_|github_pat_|'
                                  r'password|secret|credentials?|\bowner\b|api[ -]?key|private[ -]?key|'
                                  r'(?:access|auth|bearer|github|refresh|session)[ -]?token|https?[-.]',
                                  query, re.I))


def valid_query(query):
    if not query_text_allowed(query) or len(query) < 4:
        return False
    terms = query.lower().split()
    # Permit familiar public usage phrases, not arbitrary values after "token".
    if any('token' in word and word not in ('tokenizer','tokenization','tokens') for word in terms):
        if ' '.join(terms) not in ('token counting','token usage','token counter','token estimation',
                                    'token tracking','token cost','llm token counting','llm token usage'):
            return False
    return 2 <= len(terms) <= 8 and all(word in TECH or re.fullmatch(
        r'[a-z][a-z-]{0,29}(?:\+\+|#)?', word) for word in terms)


def channels(recent, profile, *, trending=True):
    """Plan independent channels before deciding whether a supplement is needed."""
    # Rotate the less frequent directions so the same seven never monopolise discovery.
    long_term = profile['long_queries']
    if len(long_term) > 7:
        rest = long_term[5:]
        day = datetime.now(timezone.utc).date().toordinal() % len(rest)
        long_term = long_term[:5] + (rest + rest)[day:day+2]
    groups = [('recent',recent), ('long_term',long_term),
              ('tools',profile['tool_queries'][:2])]
    if trending and any(rows for _,rows in groups):
        groups.append(('trending',[('MCP','近期新建的高星 Agent 工具'),('AI agent','近期活跃的 Agent 工具')]))
    tasks = {}
    for source, pairs in groups:
        for term,pain in pairs:
            if source != 'trending' and not valid_query(term):
                continue
            key = (term.lower(),source == 'trending')
            if key not in tasks:
                tasks[key] = (term,pain,[])
            if source not in tasks[key][2]:
                tasks[key][2].append(source)
    return list(tasks.values())


def interleave(items):
    # Weighted round robin, then diversify by query within each source.
    buckets = defaultdict(lambda:defaultdict(list))
    for item in items:
        for source in item['channels']:
            buckets[source][item['queries'][0]].append(item)
    queues = {}
    for source,groups in buckets.items():
        queues[source] = deque(row for items in zip_longest(*groups.values()) for row in items if row)
    order = ('recent','long_term','trending','tools','recent','long_term','trending','recent')
    queue, seen = [], set()
    while any(queues.values()):
        for source in order:
            rows = queues.get(source)
            while rows:
                item = rows.popleft()
                key = item['repo']['full_name'].lower()
                if key not in seen:
                    queue.append(item)
                    seen.add(key)
                    break
    return queue


def prefer_new(items, score, *, fraction=0.7):
    """A soft share for fresh hits. Every item stays eligible, including changed projects."""
    new, seen, cool = deque(), [], []
    for pos, row in enumerate(items):
        penalty, novelty = score(row)
        if novelty == 'new':
            new.append(row)
        elif penalty >= 4:
            cool.append(row)  # Repeated, unchanged hits stay available if the pool runs short.
        else:
            seen.append((pos + penalty * 4, pos, row))
    known = deque(row for _,_,row in sorted(seen))
    ordered = []
    fresh = 0
    while new or known:
        if new and (not known or fresh < round((len(ordered)+1) * fraction)):
            ordered.append(new.popleft())
            fresh += 1
        else:
            ordered.append(known.popleft())
    return ordered + cool


class Discovery:
    """One instance per recommendation. Keep only public evidence in the trace."""
    def __init__(self, state, result, blocked, installed):
        self.state = state
        self.result = result
        self.blocked = blocked
        self.installed = installed
        self.entries = {}
        self.reserves = []
        self.records = {}
        self.batch = None
        self.recent_misses = {}
        self.at = datetime.now(timezone.utc)
        self.samples = {}
        try:
            self.history = read_json(state/'star-samples.json', {}, max_bytes=4_000_000)
        except (OSError, ValueError):
            self.history = {}

    def growth(self,key,stars):
        if type(stars) is not int or stars < 0:
            return {}
        today = self.at.date().isoformat()
        samples = self.history.get(key)
        start = (self.at.date()-timedelta(days=7)).isoformat()
        kept = {d:n for d,n in samples.items() if start <= d < today and type(n) is int and n >= 0} if isinstance(samples,dict) else {}
        self.samples[key] = {**kept,today:stars}
        if kept:
            first = min(kept)
            try:
                days = (self.at.date()-datetime.fromisoformat(first).date()).days
            except ValueError:
                return {}
            if days > 0:
                return {'star_delta':stars-kept[first], 'sample_days':days}
        return {}

    def mark(self,name,stage,reason):
        self.entries[name.lower()].update(stage=stage,reason=reason)

    def prepare(self, records, batch=None):
        self.records = records
        self.batch = batch
        if self.result.get('repeat_days') != -2:
            return
        # Only rotate out recurrent misses when both previous decisions and queries agree.
        from .rec_history import _read_report
        earlier = _read_report(self.state, 'recommend.json.bak')
        latest = _read_report(self.state, 'recommend.json')
        def misses(report):
            log = report.get('discovery_log')
            return {r['repo'].lower():(r.get('reason'),r.get('queries'),r.get('revision'))
                    for r in log if isinstance(r,dict) and isinstance(r.get('repo'),str)
                    and r.get('stage')=='not_selected'} if isinstance(log,list) else {}
        old = misses(earlier)
        self.recent_misses = {k:v for k,v in misses(latest).items() if old.get(k)==v and v[2]}

    def prioritize(self, queue):
        if self.result.get('repeat_days') == -2:
            from .rec_history import repeat_signal
            def score(item):
                name = item['repo']['full_name'].lower()
                return repeat_signal(self.records.get(name), item['repo'], item['queries'],
                                     'recent' in item['channels'], now=self.at)
            def unchanged_miss(item):
                name = item['repo']['full_name'].lower()
                miss = self.recent_misses.get(name)
                return bool(miss and miss[1] == self.entries[name].get('queries')
                            and miss[2] == item['repo'].get('pushed_at'))
            queue = prefer_new(sorted(queue,key=unchanged_miss),score)
        self.reserves.extend(queue)
        return queue

    def search(self,github,tasks,deadline):
        if self.batch is not None:
            from .batches import take
            github.deadline = deadline
            return self.prioritize(take(self, self.batch))
        stats = self.result['search_stats']
        stats['rounds'] += 1
        github.deadline = deadline
        def fetch(task):
            term,_,sources = task
            if time.monotonic() >= deadline:
                return None
            warnings = []
            trend = 'trending' in sources
            query = term
            if trend:
                field, days = ('created',45) if term=='MCP' else ('pushed',14)
                query += f' {field}:>={(self.at.date()-timedelta(days=days)).isoformat()}'
            try:
                hits = list(recommendation_repos(github,query,20,self.result['min_stars'],
                            best_match=True,warnings=warnings,sort_stars=trend))
                return hits,warnings,query
            except (GitHubError,ValueError,KeyError) as exc:
                code = getattr(exc,'code',None)
                if code not in ('github_rate_limit','github_auth'):
                    code = 'search_failed'
                return None,[{'query':query,'code':code,'error':'GitHub 搜索请求失败。'}],query

        grouped = {}
        with ThreadPoolExecutor(max_workers=3) as pool:
            for (term,pain,sources),response in zip(tasks,pool.map(fetch,tasks)):
                if response is None:
                    continue
                hits,warnings,query = response
                stats['queries_attempted'] += 1
                self.result['generic_queries'].append(query)
                self.result['errors'].extend(warnings)
                if hits is None:
                    continue
                stats['queries_succeeded'] += 1
                for rank,repo in enumerate(hits):
                    name = repo.get('full_name')
                    if not isinstance(name,str) or len(name)>201 or repo.get('private'):
                        continue
                    try:
                        valid_repo(name)
                    except ValueError:
                        continue
                    key = name.lower()
                    entry = self.entries.setdefault(key,dict(repo=name,channels=[],queries=[],stage='queued',
                        reason='未进入本轮核实名额或时间不足。'))
                    if query not in entry['queries']:
                        entry['queries'].append(query)
                    for source in sources:
                        if source not in entry['channels']:
                            entry['channels'].append(source)
                    if entry['stage'] != 'queued':
                        continue
                    if key in self.blocked or key in self.installed or repo.get('archived') or repo.get('disabled'):
                        reason = ('已隐藏或在重复推荐间隔内。' if key in self.blocked else
                                  '已安装这个仓库的工具。' if key in self.installed else '仓库已归档或停用。')
                        self.mark(name,'filtered',reason)
                        continue
                    if is_noise(repo.get('description')):
                        grouped.pop(key, None)
                        self.mark(name,'filtered','仓库简介疑似配置、日志或代码片段，缺少有效用途说明。')
                        continue
                    stars = repo.get('stargazers_count')
                    if key not in grouped:
                        repo = dict(repo, description=brief(repo.get('description')))
                        trend = self.growth(key,stars)
                        entry.update(trend)
                        if isinstance(repo.get('pushed_at'), str):
                            entry['revision'] = repo['pushed_at'][:40]
                        grouped[key] = dict(repo=repo,queries=[],channels=entry['channels'],pain=pain,
                                            score=0,trend=trend)
                    item = grouped[key]
                    item['queries'].append(term)
                    # A strong hit deep in a single result list can overtake weak top hits.
                    # A long metadata dump can match every query by accident. Only count
                    # the opening description for relevance and reward corroborated hits.
                    text = ' '.join([name,item['repo']['description'][:300], ' '.join(repo.get('topics') or [])]).lower()
                    overlap = sum(w in text for w in term.lower().split()) / len(term.split())
                    if overlap >= .5:
                        item['strong_hits'] = item.get('strong_hits', 0) + 1
                    delta = item['trend'].get('star_delta',0)/item['trend'].get('sample_days',1)
                    active = str(repo.get('pushed_at') or '')[:10] >= (self.at.date()-timedelta(days=180)).isoformat()
                    quality = min(5,math.log10(max(1,stars))) if type(stars) is int else 0
                    score = 4*overlap + 4/(1+rank/5) + .6*quality + .5*active + min(3,math.log10(1+max(0,delta)))
                    item['score'] = max(item['score'],score)
        ranked = sorted(grouped.values(),key=lambda i:i['score']+min(2,max(0,i.get('strong_hits',0)-1)),reverse=True)
        queue = interleave(ranked)
        return self.prioritize(queue)

    def finish(self, *, before_samples=None):
        for item in self.result['candidates']:
            if self.result['search_stats'].get('ranking_fallback'):
                self.mark(item['full_name'],'verified','已核实项目说明，AI 筛选未完成。')
            else:
                self.mark(item['full_name'],'selected','已通过核验并入选。')
        self.result['discovery_log'] = list(self.entries.values())
        self.result['search_stats']['pool_size'] = len(self.entries)
        if before_samples:
            before_samples()
        if self.samples and self.state.parent.exists():
            start = (self.at.date()-timedelta(days=7)).isoformat()
            history = {k:v for k,v in self.history.items() if isinstance(v,dict) and any(d>=start for d in v)}
            history = {**{k:v for k,v in history.items() if k not in self.samples}, **self.samples}
            try:
                atomic_json(self.state/'star-samples.json', dict(list(history.items())[-3000:]), backup=False)
            except OSError:
                self.result['errors'].append({'code':'star_sample_failed','error':'未能保存本次 Star 观察值。'})
