"""Installation matching by GitHub repository and case-sensitive tool directory."""
import re
from urllib.parse import unquote, urlsplit


def repository_key(value):
    if (isinstance(value, str) and re.fullmatch(r'[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}', value)
            and not any(part in ('.', '..') for part in value.split('/'))):
        return value.lower()
    return None


def repository_directory(value):
    """Empty string is an explicit root. None means unknown or invalid."""
    if not isinstance(value, str) or len(value) > 1024 or value.startswith('/'):
        return None
    value = value.removeprefix('./').removesuffix('/')
    if value in ('', '.', 'SKILL.md'):
        return ''
    if (re.search(r'[\x00-\x1f\x7f\\:?#%]', value) or
            re.search(r'(?i)(?:^|/)(?:sk-|gh[pousr]_|github_pat_)', value)):
        return None
    directory = value.removesuffix('/SKILL.md')
    if not directory or any(part in ('', '.', '..') for part in directory.split('/')):
        return None
    return directory


def _github_directory(url, repo):
    """The generators quote the branch as one component, even if it contains a slash."""
    if not isinstance(url, str) or len(url) > 2048:
        return None
    try:
        link = urlsplit(url)
        if (link.scheme != 'https' or link.netloc.lower() != 'github.com' or
                link.query or link.fragment or not link.path.startswith('/')):
            return None
        parts = link.path[1:].split('/', 4)
        if (len(parts) != 5 or '/'.join(parts[:2]).lower() != repo
                or parts[2] not in ('blob', 'tree') or not parts[3]):
            return None
        path = unquote(parts[4], errors='strict')
        if parts[2] == 'blob' and path != 'SKILL.md' and not path.endswith('/SKILL.md'):
            return None
        return repository_directory(path)
    except ValueError:
        return None


def candidate_target(row):
    """Keep only the public type/identity needed to recompute a historical badge."""
    repo = repository_key(row.get('full_name'))
    project_url = row.get('project_url')
    skill = ('skill_path' in row or row.get('skill_url') or row.get('skill_name')
             or row.get('category') == 'skill'
             or isinstance(project_url, str) and project_url.endswith('/SKILL.md'))
    if skill:
        result = {'category': 'skill'}
        if 'skill_path' in row:
            path = repository_directory(row['skill_path'])
        else:
            path = _github_directory(row.get('skill_url') or project_url, repo)
        if path is not None:
            result['skill_path'] = path + '/SKILL.md' if path else 'SKILL.md'
        elif ('skill_path' not in row and not row.get('skill_url') and
              (not project_url or (isinstance(project_url, str) and
                                   project_url.rstrip('/').lower() == f'https://github.com/{repo}'))):
            # Name-only matching is restricted to legacy records without a path.
            name = row.get('skill_name')
            if (isinstance(name, str) and re.fullmatch(r'[A-Za-z0-9_.-]{1,128}', name)
                    and repository_directory(name)):
                result['skill_name'] = name
        return result
    kind = row.get('category')
    result = {'category': kind if kind in ('plugin', 'mcp') else 'project'}
    if row.get('collection_repository') or row.get('is_collection'):
        result['collection_repository'] = True
    if 'subpath' in row:
        result['subpath'] = repository_directory(row['subpath'])
    elif isinstance(project_url, str) and '/tree/' in project_url:
        result['subpath'] = _github_directory(project_url, repo)
    return result


class InstalledIndex:
    """Immutable view of one scan. No paths, names or flags live across scans."""
    def __init__(self, items):
        self.skill_repos = set()
        self._roots = set()
        self._tools = set()
        self._skill_paths = set()
        self._skill_names = set()
        partial = set()
        for item in items:
            if (not isinstance(item, dict) or item.get('enabled') is False
                    or item.get('installation_status') == 'cached_not_confirmed_active'):
                continue
            source = item.get('source')
            if not isinstance(source, dict):
                continue
            repo = repository_key(source.get('repo'))
            kind = item.get('kind')
            if not repo or kind not in ('skill', 'mcp', 'plugin', 'project'):
                continue
            directory = repository_directory(source.get('subpath'))
            if kind == 'skill':
                self.skill_repos.add(repo)
                if directory is not None:
                    self._skill_paths.add((repo, directory))
                name = item.get('name')
                if isinstance(name, str) and name:
                    self._skill_names.add((repo, name.casefold()))
            elif directory is not None:
                self._tools.add((repo, kind, directory))
            if directory != '' or item.get('owner') or item.get('collection_repository'):
                partial.add(repo)
            else:
                self._roots.add(repo)
        self.whole_repos = self._roots - partial

    def has_skill(self, repo, directory, name=None):
        repo = repository_key(repo)
        if not repo:
            return False
        if directory is not None:
            return (repo, repository_directory(directory)) in self._skill_paths
        return bool(isinstance(name, str) and name and (repo, name.casefold()) in self._skill_names)

    def matches(self, candidate):
        if not isinstance(candidate, dict):
            return False
        repo = repository_key(candidate.get('full_name'))
        if not repo:
            return False
        target = candidate_target(candidate)
        kind = target['category']
        if kind == 'skill':
            return self.has_skill(repo, target.get('skill_path'), target.get('skill_name'))
        directory = target.get('subpath', '')
        if directory is None:
            return False
        if kind in ('plugin', 'mcp'):
            return (repo, kind, directory) in self._tools
        if directory:
            return ((repo, directory) in self._skill_paths or
                    any((repo, k, directory) in self._tools for k in ('project', 'mcp', 'plugin')))
        return repo in (self.whole_repos if target.get('collection_repository') else self._roots)
