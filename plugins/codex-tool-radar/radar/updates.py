"""Read-only, provenance-aware GitHub update checks (Python standard library).

``github`` supplies get(api_path)->JSON. No requests are made for unknown sources.
Returned baselines are proposals for the caller to persist, never filesystem writes.
A first content mismatch is not proof of an update: it may be a local customization.
"""
from __future__ import annotations

import hashlib
import os
import re
import stat
import subprocess
from pathlib import Path, PurePosixPath
from urllib.parse import quote


IGNORED = {".git", "__pycache__"}
MAX_FILES = 5_000
MAX_ENTRIES = 10_000
MAX_FILE_BYTES = 20 * 1024 * 1024
MAX_TOTAL_BYTES = 100 * 1024 * 1024


class ScanLimitError(ValueError):
    """Installation exceeds the deliberately bounded content-check budget."""


class SourcePathMissing(ValueError):
    """The repository is readable but the registered directory is absent."""


def _ignored_venv(root: Path, upstream: dict[str, str]) -> bool:
    # Only prune a real checkout's ignored, untracked environment. A dependency
    # committed on either side must remain part of the content comparison.
    if not (root / '.git').exists() or not (root / '.venv').is_dir():
        return False
    if _is_link(root / '.venv') or any(p.split('/')[0].casefold() == '.venv' for p in upstream):
        return False
    def git(*args):
        return subprocess.run(['git', '-C', str(root), *args], stdin=subprocess.DEVNULL,
                              capture_output=True, timeout=4, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    try:
        if git('check-ignore', '-q', '--', '.venv/').returncode != 0:
            return False
        tracked = git('ls-files', '--cached', '--', '.venv/')
        return tracked.returncode == 0 and not tracked.stdout
    except (OSError, subprocess.SubprocessError):
        return False


def _is_link(path: Path) -> bool:
    info = path.lstat()
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    )


def _ignored(name: str) -> bool:
    p = PurePosixPath(name)
    return any(part in IGNORED for part in p.parts) or p.suffix == ".pyc"


def _signature(entries: dict[str, str]) -> str:
    content = "\n".join(f"{path}\0{sha}" for path, sha in sorted(entries.items()))
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def _local_tree(root: Path, *, upstream=None) -> dict[str, str]:
    if not root.is_dir() or _is_link(root):
        raise ValueError("Local directory unavailable")
    entries = {}
    total_bytes = visited = 0
    skip_venv = upstream is not None and _ignored_venv(root, upstream)

    def fail_walk(error):
        raise error

    # Prune metadata before walking it; never silently skip dependencies that
    # upstream may track. Large installations fail clearly instead of comparing
    # an incomplete subset. Windows junctions are reparse points, not symlinks.
    for directory, dirs, files in os.walk(root, topdown=True, followlinks=False, onerror=fail_walk):
        dirs[:] = [name for name in dirs if name not in IGNORED]
        if skip_venv and Path(directory) == root and '.venv' in dirs:
            dirs.remove('.venv')
        files = [name for name in files if not _ignored(name)]
        visited += len(dirs) + len(files)
        if visited > MAX_ENTRIES:
            raise ScanLimitError("Too many filesystem entries")
        for name in dirs:
            if _is_link(Path(directory) / name):
                raise ValueError("Linked directory requires separate verification")
        for name in files:
            p = Path(directory) / name
            if _is_link(p) or not p.is_file():
                raise ValueError("Linked or special file requires separate verification")
            if len(entries) >= MAX_FILES:
                raise ScanLimitError("Too many files")
            size = p.stat().st_size
            if size > MAX_FILE_BYTES or total_bytes + size > MAX_TOTAL_BYTES:
                raise ScanLimitError("Content byte budget exceeded")
            # Bounded read also protects against a file growing after stat().
            remaining = min(MAX_FILE_BYTES, MAX_TOTAL_BYTES - total_bytes)
            with p.open("rb") as stream:
                data = stream.read(remaining + 1)
            if len(data) > remaining:
                raise ScanLimitError("Content grew beyond byte budget")
            total_bytes += len(data)
            relative = p.relative_to(root).as_posix()
            entries[relative] = hashlib.sha1(
                b"blob " + str(len(data)).encode("ascii") + b"\0" + data
            ).hexdigest()
    return entries


def installation_id(item):
    """Join only results tied to this installation and repository directory."""
    src = item.get('source') or {}
    root = item.get('path')
    parts = [item.get('id'),item.get('kind'),item.get('version'),root,
             str(src.get('repo','')).lower(),src.get('subpath'),src.get('strategy'),
             src.get('ref') if src.get('evidence')=='explicit_source_registration' else None]
    if root:
        folder = Path(root)
        for name in ('', 'SKILL.md','.codex-plugin/plugin.json','plugin.json',
                     'METADATA','package.json','pyproject.toml'):
            try:
                metadata = (folder/name).stat()
                parts.append((name, metadata.st_size, metadata.st_mtime_ns))
            except OSError:
                continue
    return hashlib.sha256(repr(parts).encode()).hexdigest()[:24]


class SharedTrees:
    """A common branch fetch for sibling installations, with directory-scoped comparisons."""
    def __init__(self, items):
        refs = {}
        for item in items:
            src = item.get('source') or {}
            if src.get('repo') and src.get('strategy') != 'release':
                for ref in (src.get('ref') or 'HEAD', src.get('installed_commit')):
                    if ref:
                        key = (src['repo'].lower(),str(ref))
                        refs.setdefault(key,set()).add(src.get('subpath',''))
        self.shared = {key for key,paths in refs.items() if len(paths) > 1}
        self.snapshots = {}

    def read(self, github, repo, ref, subpath):
        key = (repo.lower(),ref)
        if key not in self.shared:
            return _upstream_tree(github,repo,ref,subpath)
        if key not in self.snapshots:
            result = github.get(f"/repos/{repo}/git/trees/{quote(ref,safe='')}?recursive=1")
            self.snapshots[key] = None if result.get('truncated') else result['tree']
        tree = self.snapshots[key]
        if tree is None:
            # Large monorepos: resolve just the needed subtree, never use a partial tree.
            return _upstream_tree(github,repo,ref,subpath)
        prefix = subpath+'/' if subpath else ''
        return _tree_entries(tree,prefix)


def _upstream_tree(github, repo: str, ref: str, subpath: str) -> dict[str, str]:
    # Walk to the exact subtree first: unrelated repository folders do not affect
    # signatures, and large monorepositories need not return their entire tree.
    tree_ref = quote(ref, safe="")
    for part in PurePosixPath(subpath).parts:
        tree = github.get(f"/repos/{repo}/git/trees/{tree_ref}")
        if tree.get("truncated"):
            raise ValueError("Incomplete upstream tree")
        matches = [e for e in tree["tree"] if e["path"] == part and e["type"] == "tree"]
        if not matches:
            raise SourcePathMissing("Source directory missing")
        if len(matches) != 1:
            raise ValueError("Ambiguous source directory")
        tree_ref = matches[0]["sha"]
    tree = github.get(f"/repos/{repo}/git/trees/{tree_ref}?recursive=1")
    if tree.get("truncated"):
        raise ValueError("Incomplete upstream tree")
    return _tree_entries(tree["tree"])


def _tree_entries(entries_in, prefix=''):
    entries = {}
    found = False
    for entry in entries_in:
        path = entry['path']
        if prefix and not path.startswith(prefix):
            if prefix.startswith(path+'/') and (entry.get('type')!='tree' or entry.get('mode')=='120000'):
                raise ValueError('Ambiguous or linked subtree')
            continue
        found = True
        path = path[len(prefix):]
        if _ignored(path):
            continue
        if entry["type"] == "commit" or entry.get("mode") == "120000":
            raise ValueError("Submodule or symlink requires separate verification")
        if entry["type"] == "blob":
            entries[path] = entry["sha"]
            if len(entries) > MAX_FILES:
                raise ScanLimitError("Too many upstream files")
    if not found and prefix:
        raise SourcePathMissing("Source directory missing")
    if not entries:
        raise ValueError("Empty upstream directory")
    return entries


def _version(value):
    """Compare stable numeric tags only; custom and prerelease tags stay unverified."""
    match = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)(?:\+[0-9A-Za-z.-]+)?", str(value))
    return tuple(map(int, match.groups())) if match else None


def check_updates(items, github, baselines=None, *, trees=None) -> dict:
    items = list(items)
    trees = trees or SharedTrees(items)
    results = []
    proposals = dict(baselines or {})
    for item in items:
        key = item["id"]
        result = {"id": key, "name": item.get("name", key), "kind": item.get("kind"),
                  "status": "unknown_source", "installation_id": installation_id(item)}
        results.append(result)
        source = item.get("source") or {}
        if item.get("managed_by"):
            result["status"] = "managed_by_plugin"
            continue
        if (item.get("managed_remote") or item.get("status") == "managed_remote"
                or item.get("runtime") in {"managed_remote", "remote"}
                or source.get("strategy") == "managed_remote"
                or item.get("kind") == "managed_remote"):
            result["status"] = "unverifiable"
            result["reason"] = "Remote service does not expose an installed version."
            continue
        repo = source.get("repo", "")
        if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo):
            continue
        ref = source.get("ref") or "HEAD"
        subpath = source.get("subpath", "").strip("/")
        if ".." in PurePosixPath(subpath).parts or "\\" in subpath:
            result["reason"] = "Invalid source directory."
            continue
        result["repository"] = f"https://github.com/{repo}"
        try:
            if source.get("strategy") == "release":
                release = github.get(f"/repos/{repo}/releases/latest")
                latest = release["tag_name"]
                installed = item.get("version")
                if not isinstance(latest, str) or not latest.strip():
                    raise ValueError("No release version available")
                current_v, latest_v = _version(installed), _version(latest)
                result.update(installed_version=installed, upstream_version=latest)
                if not isinstance(installed, str) or not installed.strip():
                    result.update(status="unverifiable", reason="Installed version is unknown; a configured package or release is not proof of installation.")
                    continue
                if installed == latest or (current_v and current_v == latest_v):
                    result["status"] = "up_to_date"
                elif current_v and latest_v:
                    result["status"] = "update_available" if latest_v > current_v else "installed_ahead"
                else:
                    result["status"] = "different_unverified"
                continue
            upstream = trees.read(github, repo, str(ref), subpath)
            local = _local_tree(Path(item["path"]), upstream=upstream)
            up_sig, local_sig = _signature(upstream), _signature(local)
            old = (baselines or {}).get(key, {})
            provenance = {"repo": repo, "ref": ref, "subpath": subpath}
            if old.get("source") != provenance:
                old = {}
            baseline_origin = "previous_scan" if old else "none"
            installed_commit = source.get("installed_commit")
            if not old and isinstance(installed_commit, str) and re.fullmatch(r"[0-9a-fA-F]{40}(?:[0-9a-fA-F]{24})?", installed_commit):
                # A verified Git checkout records its actual installed snapshot.
                # Compare both the working files and upstream to that snapshot,
                # avoiding a blind first-run mismatch for known installations.
                installed = trees.read(github, repo, installed_commit, subpath)
                installed_sig = _signature(installed)
                old = {"source": provenance, "upstream": installed_sig, "local": installed_sig}
                baseline_origin = "installed_git_commit"
            changed_up = bool(old and old.get("upstream") != up_sig)
            changed_local = bool(old and old.get("local") != local_sig)
            upstream_pending = changed_up or bool(old.get("upstream_pending"))
            local_pending = changed_local or bool(old.get("local_pending"))
            if upstream == local:
                result["status"] = "up_to_date"
                upstream_pending = local_pending = False
            elif upstream_pending:
                result["status"] = ("local_modified_upstream_changed" if local_pending
                                    else "update_available")
            elif local_pending:
                result["status"] = "local_modified"
            else:
                result["status"] = "different_unverified"
            result["comparison"] = {
                "upstream_files": len(upstream), "local_files": len(local),
                "added_upstream": sorted(upstream.keys() - local.keys()),
                "local_only": sorted(local.keys() - upstream.keys()),
                "different": sorted(p for p in local.keys() & upstream.keys() if local[p] != upstream[p]),
                "baseline_available": bool(old),
                "baseline_origin": baseline_origin,
            }
            proposals[key] = {"source": provenance, "upstream": up_sig, "local": local_sig,
                              "upstream_pending": upstream_pending, "local_pending": local_pending}
        except SourcePathMissing:
            result.update(status="unverifiable", error_type="SourcePathMissing",
                          reason="The registered path is absent from a source tree. Verify the installation source.")
        except Exception as exc:
            # URLs and exception messages may contain credential-bearing endpoints.
            result.update(status="check_failed", error_type=type(exc).__name__,
                          reason="Could not verify source or local content; retry after inspecting connectivity and provenance.")
            if getattr(exc,'code',None) in ('github_rate_limit','github_auth'):
                result['error_code'] = exc.code
            if isinstance(exc, ScanLimitError):
                result["reason"] = "Content check exceeded its file or byte budget; no partial comparison was accepted."
    return {"results": results, "baselines": proposals}
