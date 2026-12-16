"""Bounded GitHub reads. Never sends local history or executes repository code."""
import base64
import json
import os
import re
import shutil
import subprocess
import time
from datetime import datetime, timezone
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError

from .model_config import without_api_credentials


class GitHubError(RuntimeError):
    pass


class GitHub:
    def __init__(self):
        self.cache = {}
        self.deadline = None

    def _timeout(self, default, discovery):
        if self.deadline is None:
            return default
        left = self.deadline - time.monotonic()
        if left <= 0:
            raise GitHubError('GitHub time budget exceeded')
        return min(left, discovery)

    def get(self, path):
        if not path.startswith('/') or path.startswith('//') or '\n' in path:
            raise GitHubError('Invalid GitHub API path')
        if path in self.cache:
            return self.cache[path]
        token = os.environ.get('GH_TOKEN') or os.environ.get('GITHUB_TOKEN')
        if not token and shutil.which('gh'):
            # gh reads its own credential store; no token is printed or persisted.
            try:
                p = subprocess.run(['gh', 'api', '--hostname', 'github.com', path],
                                   capture_output=True, text=True, encoding='utf-8', timeout=self._timeout(25, 8),
                                   stdin=subprocess.DEVNULL, env=without_api_credentials(), creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
                if p.returncode == 0:
                    result = json.loads(p.stdout)
                    self.cache[path] = result
                    return result
            except (subprocess.TimeoutExpired, OSError, ValueError):
                pass
        headers = {'Accept': 'application/vnd.github+json', 'User-Agent': 'codex-tool-radar/0.1'}
        if token:
            headers['Authorization'] = 'Bearer ' + token
        try:
            with urlopen(Request('https://api.github.com' + path, headers=headers), timeout=self._timeout(20, 5)) as r:
                result = json.load(r)
        except HTTPError as e:
            raise GitHubError(f'GitHub HTTP {e.code}; authentication, rate limit or repository access may require attention') from None
        except (URLError, TimeoutError, ValueError, OSError):
            raise GitHubError('GitHub request failed; network or response unavailable') from None
        self.cache[path] = result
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
        if not isinstance(repo, dict) or (best_match and repo.get('private')):
            continue
        if str(repo.get('full_name','')).lower() in excluded:
            continue
        stars = repo.get('stargazers_count')
        if not min_stars or (type(stars) is int and stars >= min_stars):
            yield repo


def valid_repo(value):
    if not re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+', value):
        raise ValueError('Expected owner/repository')
    return value


def metadata(data):
    return {k: data.get(k) for k in ('full_name', 'html_url', 'description', 'stargazers_count',
            'pushed_at', 'archived', 'default_branch', 'topics')} | {
        'license': (data.get('license') or {}).get('spdx_id'),
        'checked_at': datetime.now(timezone.utc).isoformat(),
        'verification': 'metadata_only_not_tested',
    }


def search(github, queries, installed, shown, limit=15, *, excluded=()):
    results, errors = {}, []
    known = {i.get('source', {}).get('repo', '').lower() for i in installed if isinstance(i.get('source'), dict)}
    for query in queries[:4]:
        # Queries must be deliberately supplied generic terms, never constructed from local files.
        if len(query) > 200 or re.search(r'https?://|[A-Za-z]:[\\/]|sk-[A-Za-z0-9]|gh[pousr]_', query):
            errors.append({'query': '[omitted]', 'error': 'Use short generic keywords without paths, URLs or credentials'})
            continue
        try:
            data = github.get('/search/repositories?' + urlencode({'q': query + ' archived:false', 'per_page': min(limit, 30), 'sort': 'updated'}))
            for repo in data.get('items', []):
                name = repo['full_name']
                if name.lower() in excluded:
                    continue
                item = results.setdefault(name, metadata(repo) | {'matched_queries': []})
                item['matched_queries'].append(query)
                item['already_installed_source'] = name.lower() in known
                item['previously_shown'] = name.lower() in shown
        except GitHubError as e:
            errors.append({'query': query, 'error': str(e)})
    return {'candidates': list(results.values()), 'errors': errors,
            'note': 'Candidates are unranked. Codex must inspect source, evaluate task fit and distinguish collection repositories.'}
