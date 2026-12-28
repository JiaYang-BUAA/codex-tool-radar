"""Bounded GitHub reads. Never sends local history or executes repository code."""
from pathlib import Path
from http.client import HTTPException
import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import time
from datetime import datetime, timezone
from urllib.parse import quote, urlencode
from ssl import SSLCertVerificationError
from urllib.request import Request, urlopen, ProxyHandler, build_opener
from urllib.error import HTTPError, URLError

from .api_transport import proxy_route
from .model_config import without_api_credentials
from .gh_quota import GitHubError, Quota
from .key_store import get_github_token
from .state import read_json, atomic_json


class GitHub:
    def __init__(self):
        self.cache = {}
        self.deadline = None
        self._state = None
        self._public = {}
        self._files = {}
        self._dirty = False
        self._last_save = 0
        self._token = os.environ.get('GH_TOKEN') or os.environ.get('GITHUB_TOKEN')
        self._quota = Quota('token' if self._token else 'gh' if shutil.which('gh') else 'anonymous')
        # urllib can ignore Windows settings when only NO_PROXY is inherited.
        route, proxy = proxy_route('api.github.com')
        self.system_proxy = proxy if route == 'system' else None

    def configure(self, home):
        """Attach one user's saved token and public cache to this job. No network I/O."""
        if self._state is not None:
            if self._state != Path(home)/'tool-radar':
                raise ValueError('GitHub client belongs to a different profile')
            return self
        self._state = Path(home)/'tool-radar'
        try:
            saved = get_github_token(home)
        except (ValueError, OSError):
            self._quota.auth = 'token'
            self._quota.unavailable(unauthorized=True)
            return self
        if saved:
            self._token = saved
            self._quota.auth = 'token'
        try:
            files = read_json(self._state/'github-public-cache.json', {}, max_bytes=5_000_000)
            now = time.time()
            for key, row in files.items():
                if (re.fullmatch('[0-9a-f]{64}', key) and isinstance(row,dict)
                        and type(row.get('at')) is int and now-21600 < row['at'] <= now
                        and self._content(row)):
                    self._files[key] = dict(at=row['at'],content=row['content'])
        except (OSError, ValueError):
            pass
        return self

    @staticmethod
    def _content(row):
        data = row.get('content')
        if isinstance(data,str) and 0 < len(data) <= 180_000:
            try:
                return bool(base64.b64decode(''.join(data.split()),validate=True))
            except ValueError:
                pass
        return False

    def mark_public(self, name, revision=None):
        try:
            key = valid_repo(name).lower()
        except ValueError:
            return
        with self._quota.lock:
            if isinstance(revision, str):
                self._public[key] = revision
            else:
                self._public.setdefault(key,'')

    def _cache_keys(self, path):
        # Only the owner and repository are case insensitive. Preserve file names,
        # refs and search terms exactly, including the casing of SKILL.md folders.
        repo = re.match(r'/repos/([a-zA-Z0-9_.-]+/[a-zA-Z0-9_.-]+)(?=/|$)', path)
        if not repo:
            return path, None
        name = repo[1].lower()
        suffix = path[repo.end():]
        rev = self._public.get(name)
        canonical = '/repos/' + name + suffix
        memory = (canonical, rev)
        if not self._state or rev is None:
            return memory, None
        # Only public documentation goes to disk. Collections can contain many
        # nested skills; require a known push revision for these additional paths.
        if suffix != '/readme':
            match = re.fullmatch(r'/contents/([a-zA-Z0-9_./-]+)\?ref=[^&#?\s]+', suffix)
            if not match:
                return memory, None
            file = match[1]
            if '/' in file:
                if not rev or not file.endswith('/SKILL.md') or any(
                        part in ('', '.', '..') for part in file.split('/')):
                    return memory, None
            elif file != 'SKILL.md' and not re.fullmatch(r'readme(?:\.md|\.rst|\.zh-cn\.md)?', file, re.I):
                return memory, None
        key = hashlib.sha256((canonical+'\n'+rev).encode('utf8')).hexdigest()
        if canonical != path and key not in self._files:
            # Re-key v0.10 entries without extending their original 6 h lifetime.
            legacy = hashlib.sha256((path+'\n'+rev).encode('utf8')).hexdigest()
            if legacy in self._files:
                self._files[key] = self._files.pop(legacy)
                self._dirty = True
        return memory, key

    def quota_status(self):
        return self._quota.snapshot()

    def save_quota(self):
        if self._state is None:
            return
        with self._quota.lock:
            self._last_save = time.monotonic()
            try:
                snapshot = self.quota_status()
                if snapshot.get('checked_at'):
                    atomic_json(self._state/'github-quota.json',snapshot,backup=False)
                if self._dirty:
                    keep, size = {}, 0
                    for k,v in sorted(self._files.items(),key=lambda item:item[1]['at'],reverse=True):
                        size += len(v['content'])
                        if len(keep) >= 128 or size > 4_000_000:
                            break
                        keep[k] = v
                    atomic_json(self._state/'github-public-cache.json',keep,backup=False)
                    self._dirty = False
            except (OSError, ValueError):
                pass  # Optional local telemetry must not invalidate a successful request.

    def preflight(self):
        try:
            self._quota.load(self.get('/rate_limit'))
        except GitHubError as exc:
            if exc.code != 'github_rate_limit':
                self._quota.unavailable(unauthorized=exc.code == 'github_auth')
        self.save_quota()
        return self.quota_status()

    def wait_for_quota(self):
        for bucket in ('search','core'):
            self._quota.reserve(bucket,self.deadline,consume=False)
        self.save_quota()
        return self.quota_status()

    def _timeout(self, default, discovery):
        if self.deadline is None:
            return default
        left = self.deadline - time.monotonic()
        if left <= 0:
            raise GitHubError('GitHub time budget exceeded')
        return min(left, discovery)

    def _cli_get(self, path):
        env = without_api_credentials()
        for var in ('GH_DEBUG','GH_TOKEN','GITHUB_TOKEN','GH_ENTERPRISE_TOKEN','GITHUB_ENTERPRISE_TOKEN'):
            env.pop(var,None)
        if self.system_proxy:
            env['HTTPS_PROXY'] = self.system_proxy
        env['GH_PROMPT_DISABLED'] = '1'
        p = subprocess.run(['gh','api','--hostname','github.com','--include',path],
                           capture_output=True,text=True,encoding='utf-8',errors='replace',
                           timeout=self._timeout(12 if path=='/rate_limit' else 25,8), stdin=subprocess.DEVNULL,
                           env=env,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        # gh --include also writes the HTTP status and headers on error responses.
        head, sep, body = p.stdout.replace('\r\n','\n').partition('\n\n')
        status = re.match(r'HTTP/[\d.]+\s+(\d{3})',head)
        if status and sep:
            headers = {k.strip().lower():v.strip() for k,v in
                       (line.split(':',1) for line in head.splitlines()[1:] if ':' in line)}
            return int(status[1]),headers,body
        if p.returncode == 0:
            return 200,{},p.stdout
        error = p.stderr.lower()
        if 'to get started with github cli' in error or 'not logged into any github hosts' in error:
            self._quota.auth = 'anonymous'
            return None
        if match := re.search(r'\bhttp\s+(\d{3})',error):
            return int(match[1]),{},error
        raise GitHubError('GitHub CLI unavailable')

    def _fetch(self,path):
        if self._quota.auth == 'gh':
            reply = self._cli_get(path)
            if reply is not None:
                return reply
        request = Request('https://api.github.com'+path,
                          headers={'Accept':'application/vnd.github+json','User-Agent':'codex-tool-radar'})
        if self._token:
            if not self._token.isascii() or any(ord(c)<33 or ord(c)==127 for c in self._token):
                self._quota.unavailable(unauthorized=True)
                raise GitHubError('Invalid GitHub credential','github_auth')
            request.add_unredirected_header('Authorization', 'Bearer '+self._token)
        fetch = (build_opener(ProxyHandler({'https':self.system_proxy})).open
                 if self.system_proxy else urlopen)
        try:
            response = fetch(request,timeout=self._timeout(10 if path=='/rate_limit' else 20,5))
        except HTTPError as exc:
            response = exc
        with response as r:
            headers = {k.lower():v.strip() for k,v in (getattr(r,'headers',None) or {}).items()}
            status = getattr(r,'code',200)
            if status >= 400:
                try:
                    raw = r.read(8192)
                except (OSError, HTTPException):
                    raw = b''  # Do not lose the known rate limit or authorization response.
            else:
                raw = r.read()
            return status,headers,raw.decode('utf8',errors='replace')

    def get(self, path):
        if not path.startswith('/') or path.startswith('//') or '\n' in path or '\r' in path:
            raise GitHubError('Invalid GitHub API path')
        if self._quota.status == 'unauthorized':
            raise GitHubError('GitHub authentication failed','github_auth')
        probe = path == '/rate_limit'
        bucket = None if probe else 'search' if path.startswith('/search/') else 'core'
        with self._quota.lock:
            memory, key = self._cache_keys(path)
            if not probe and memory in self.cache:
                return self.cache[memory]
            if key and key in self._files:
                self._quota.cache_hits += 1
                return {'encoding':'base64','content':self._files[key]['content']}
        for attempt in range(2):
            if bucket and self._state:
                self._quota.reserve(bucket,self.deadline)
            try:
                status,headers,body = self._fetch(path)
                self._quota.observe(bucket,status,headers,body)
                if status == 200:
                    result = json.loads(body)
                    break
                if attempt or probe or status not in (502,503,504):
                    raise GitHubError(f'GitHub HTTP {status}')
            except GitHubError as exc:
                if self._state and exc.code in ('github_rate_limit','github_auth'):
                    self.save_quota()
                if probe or not self._state or attempt or exc.code != 'github_rate_limit':
                    raise
                continue
            except (subprocess.TimeoutExpired, URLError, HTTPException, ValueError, OSError) as exc:
                reason = getattr(exc,'reason',exc)
                if attempt or probe or isinstance(reason,(ValueError,SSLCertVerificationError)):
                    raise GitHubError('GitHub request failed; network or response unavailable') from None
            if self.deadline is not None and self.deadline-time.monotonic() <= .4:
                raise GitHubError('GitHub time budget exceeded')
            time.sleep(.25)
        with self._quota.lock:
            if not probe:
                self.cache[memory] = result
                if key and isinstance(result,dict) and result.get('encoding') == 'base64' and self._content(result):
                    self._files[key] = dict(at=int(time.time()),content=''.join(result['content'].split()))
                    self._dirty = True
                if self._state and time.monotonic()-self._last_save >= 10:
                    self.save_quota()
        return result

    def raw(self, repo, ref, path):
        data = self.get(f'/repos/{valid_repo(repo)}/contents/{quote(path, safe="/")}?ref={quote(ref, safe="")}')
        if not isinstance(data, dict) or data.get('encoding') != 'base64':
            raise GitHubError('GitHub content unavailable or too large')
        return base64.b64decode(data['content'])


def recommendation_repos(github, query, limit, min_stars, excluded=(), *, best_match=False, warnings=None, sort_stars=False):
    term = query + ' archived:false'
    if min_stars:
        term += f' stars:>={min_stars}'
    # Ask for additional public candidates without sending local repository history.
    size = min(100, max(8, limit * 2) + len(excluded))
    params = {'q': term, 'per_page': size}
    if best_match:
        # Keep GitHub's relevance order for AI discovery. Never send private README text to a model.
        params['q'] += ' is:public'
    if sort_stars or not best_match:
        params['sort'] = 'stars'
    found = github.get('/search/repositories?' + urlencode(params))
    if not isinstance(found, dict) or not isinstance(found.get('items'), list):
        raise GitHubError('Invalid repository search response')
    if found.get('incomplete_results') and warnings is not None:
        warnings.append({'query':query, 'code':'search_incomplete', 'error':'GitHub 仅返回了部分结果。'})
    for repo in found['items']:
        if (not isinstance(repo,dict)
                or (best_match and (repo.get('private') or repo.get('visibility','public') != 'public'))):
            continue
        if str(repo.get('full_name','')).lower() in excluded:
            continue
        stars = repo.get('stargazers_count')
        if not min_stars or (type(stars) is int and stars >= min_stars):
            if (repo.get('private') is False and repo.get('visibility','public') == 'public'
                    and hasattr(github,'mark_public')):
                github.mark_public(repo.get('full_name'), repo.get('pushed_at'))
            yield repo


def valid_repo(value):
    if (not isinstance(value,str) or not re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+', value)
            or any(part in ('.','..') for part in value.split('/'))):
        raise ValueError('Expected owner/repository')
    return value


def is_noise(text):
    """Reject machine output, not tools that happen to mention configs, logs or code."""
    if not isinstance(text, str) or not text:
        return False
    # Inspect the original prefix before clipping display text or ranking by keywords.
    # A real introduction followed by a fenced usage example is still useful.
    sample = text[:1600].lstrip('\ufeff \t\r\n')
    intro, fence, _ = sample.partition('```')
    if fence and len(intro.strip()) >= 60:
        sample = intro
    # Badge-heavy READMEs often contain dozens of href=, src= and alt= attributes.
    if '<' in sample:
        sample = re.sub(r'</?[a-zA-Z][^>\n]{0,500}>', ' ', sample)
    if re.match(r'[#/*! \t-]*(?:automatically generated file|auto-generated file|code generated\b)'
                r'.{0,100}\bdo not edit\b', sample, re.I | re.S):
        return True
    if len(sample) < 60:
        return False
    if len(re.findall(r'\bCONFIG_[\w.-]+\s*(?:=|is not set\b)', sample)) >= 4:
        return True
    if len(re.findall(r'(?<!\S)[\w.-]{1,64}\s*=(?!=)\s*\S+', sample)) >= 10:
        return True
    if len(re.findall(r'\b\d{2}:\d{2}:\d{2}\b|(?:^|\[)(?:INFO|DEBUG|TRACE|WARN(?:ING)?|ERROR|FATAL)\b',
                      sample, re.M)) >= 6:
        return True
    # Dense JSON or source listings, including minified one-line payloads.
    syntax = len(re.findall(r'[;{}()\[\]<>:=]', sample))
    return syntax >= 20 and syntax * 8 > len(sample) and (
        sample.count(';') >= 6 or sample.count('":') >= 6
        or len(re.findall(r'\b(?:def|return|import|function|class|const|var|let)\s', sample)) >= 6)


def brief(text, limit=500):
    """Bound public summaries and strip control characters even for legacy cached data."""
    if not isinstance(text, str) or limit <= 0 or is_noise(text):
        return ''
    sample = re.sub(r'[\x00-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]', ' ', text[:max(2048, limit*4)])
    value = ' '.join(sample.split())
    return value if len(value) <= limit else value[:limit-1].rstrip() + '…'


def metadata(data):
    return {k: data.get(k) for k in ('full_name', 'html_url', 'stargazers_count',
            'pushed_at', 'archived', 'default_branch', 'topics')} | {
        'description': brief(data.get('description')),
        'license': (data.get('license') or {}).get('spdx_id'),
        'checked_at': datetime.now(timezone.utc).isoformat(),
        'verification': 'metadata_only_not_tested',
    }


def safe_search_text(value):
    return (isinstance(value, str) and 0 < len(value) <= 200
            and not re.search(r'https?://|[A-Za-z]:[\\/]|(?<![a-z])sk-[A-Za-z0-9]|gh[pousr]_|github_pat_|[\r\n]',
                              value, re.I))


def search(github, queries, installed, shown, limit=15, *, excluded=()):
    results, errors = {}, []
    known = {i.get('source', {}).get('repo', '').lower() for i in installed if isinstance(i.get('source'), dict)}
    for query in queries[:4]:
        # Queries must be deliberately supplied generic terms, never constructed from local files.
        if not safe_search_text(query):
            errors.append({'query': '[omitted]', 'error': 'Use short generic keywords without paths, URLs or credentials'})
            continue
        try:
            data = github.get('/search/repositories?' + urlencode({'q': query + ' archived:false', 'per_page': min(limit, 30), 'sort': 'updated'}))
            for repo in data.get('items', []):
                name = repo['full_name']
                if name.lower() in excluded or is_noise(repo.get('description')):
                    continue
                item = results.setdefault(name, metadata(repo) | {'matched_queries': []})
                item['matched_queries'].append(query)
                item['already_installed_source'] = name.lower() in known
                item['previously_shown'] = name.lower() in shown
        except GitHubError as e:
            errors.append({'query': query, 'error': str(e)})
    return {'candidates': list(results.values()), 'errors': errors,
            'note': 'Candidates are unranked. Codex must inspect source, evaluate task fit and distinguish collection repositories.'}
