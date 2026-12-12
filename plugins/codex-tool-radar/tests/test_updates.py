import hashlib
import tempfile
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

from radar.updates import check_updates, _local_tree, ScanLimitError


def blob(text):
    data = text.encode()
    return hashlib.sha1(b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest()


class FakeGithub:
    def __init__(self, text="original"):
        self.text = text
        self.calls = []
        self.other_sha = "unrelated-1"
        self.fail = False
        self.truncated = False
        self.commit_text = "original"

    def get(self, path):
        self.calls.append(path)
        if self.fail:
            raise RuntimeError("secret-token=DO_NOT_LEAK")
        if path.endswith("/trees/HEAD"):
            return {"tree": [{"path": "skill", "type": "tree", "sha": "subtree"},
                             {"path": "other", "type": "tree", "sha": self.other_sha}]}
        if path.endswith("/trees/" + "a" * 40):
            return {"tree": [{"path": "skill", "type": "tree", "sha": "installed-subtree"}]}
        if path.endswith("/trees/installed-subtree?recursive=1"):
            return {"tree": [{"path": "SKILL.md", "type": "blob", "sha": blob(self.commit_text)}]}
        if path.endswith("/trees/subtree?recursive=1"):
            return {"truncated": self.truncated, "tree": [
                {"path": "SKILL.md", "type": "blob", "sha": blob(self.text)}]}
        raise AssertionError(path)


class UpdatesTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        (self.root / "SKILL.md").write_text("original")
        self.item = {"id": "skill:one", "kind": "skill", "name": "one", "path": str(self.root),
                     "source": {"repo": "owner/repo", "subpath": "skill"}}
        self.github = FakeGithub()

    def tearDown(self):
        self.temp.cleanup()

    def run_check(self, baseline=None):
        return check_updates([self.item], self.github, baseline)

    def test_first_mismatch_not_update(self):
        self.github.text = "changed"
        self.assertEqual(self.run_check()["results"][0]["status"], "different_unverified")

    def test_installed_commit_proves_update_on_first_scan(self):
        self.item["source"]["installed_commit"] = "a" * 40
        self.github.text = "new upstream"
        result = self.run_check()["results"][0]
        self.assertEqual(result["status"], "update_available")
        self.assertEqual(result["comparison"]["baseline_origin"], "installed_git_commit")
        self.assertIn("/repos/owner/repo/git/trees/HEAD", self.github.calls)
        self.assertIn("/repos/owner/repo/git/trees/" + "a" * 40, self.github.calls)

    def test_installed_commit_detects_local_customization(self):
        self.item["source"]["installed_commit"] = "a" * 40
        (self.root / "SKILL.md").write_text("local edits")
        self.github.text = "new upstream"
        self.assertEqual(self.run_check()["results"][0]["status"], "local_modified_upstream_changed")
        self.github.text = "original"
        self.assertEqual(self.run_check()["results"][0]["status"], "local_modified")

    def test_missing_installed_commit_tree_does_not_invent_baseline(self):
        self.item["source"]["installed_commit"] = "b" * 40
        self.github.text = "new upstream"
        result = self.run_check()
        self.assertEqual(result["results"][0]["status"], "check_failed")
        self.assertEqual(result["baselines"], {})

    def test_other_directory_change_not_update(self):
        initial = self.run_check()
        self.github.other_sha = "unrelated-2"
        result = self.run_check(initial["baselines"])
        self.assertEqual(result["results"][0]["status"], "up_to_date")
        self.assertFalse(any("HEAD?recursive" in p for p in self.github.calls))

    def test_upstream_change_and_local_change(self):
        baseline = self.run_check()["baselines"]
        self.github.text = "new version"
        self.assertEqual(self.run_check(baseline)["results"][0]["status"], "update_available")
        (self.root / "SKILL.md").write_text("my customization")
        self.assertEqual(self.run_check(baseline)["results"][0]["status"], "local_modified_upstream_changed")

    def test_only_local_change(self):
        baseline = self.run_check()["baselines"]
        (self.root / "SKILL.md").write_text("my customization")
        self.assertEqual(self.run_check(baseline)["results"][0]["status"], "local_modified")

    def test_update_remains_pending_until_local_matches(self):
        baseline = self.run_check()["baselines"]
        self.github.text = "new version"
        detected = self.run_check(baseline)
        repeated = self.run_check(detected["baselines"])
        self.assertEqual(repeated["results"][0]["status"], "update_available")
        (self.root / "SKILL.md").write_text("new version")
        synced = self.run_check(repeated["baselines"])
        self.assertEqual(synced["results"][0]["status"], "up_to_date")
        self.assertFalse(synced["baselines"][self.item["id"]]["upstream_pending"])

    def test_failure_preserves_baseline_and_redacts_error(self):
        baseline = self.run_check()["baselines"]
        self.github.fail = True
        result = self.run_check(baseline)
        self.assertEqual(result["results"][0]["status"], "check_failed")
        self.assertEqual(result["baselines"], baseline)
        self.assertNotIn("DO_NOT_LEAK", str(result))

    def test_truncated_tree_not_latest(self):
        self.github.truncated = True
        self.assertEqual(self.run_check()["results"][0]["status"], "check_failed")

    def test_retired_directory_preserves_baseline(self):
        baseline = self.run_check()["baselines"]
        self.item["source"]["subpath"] = "retired"
        result = self.run_check(baseline)
        self.assertEqual(result["results"][0]["status"], "unverifiable")
        self.assertEqual(result["results"][0]["error_type"], "SourcePathMissing")
        self.assertEqual(result["baselines"], baseline)

    def test_venv_pruned_only_if_untracked_ignored_and_absent_upstream(self):
        (self.root / ".git").mkdir()
        (self.root / ".venv").mkdir()
        (self.root / ".venv" / "dependency").write_text("local")
        def command(code=0, output=b''):
            return subprocess.CompletedProcess([], code, stdout=output)
        with patch("radar.updates.subprocess.run",side_effect=[command(),command()]):
            self.assertEqual(self.run_check()["results"][0]["status"], "up_to_date")
        with patch("radar.updates.subprocess.run",side_effect=[command(),command(0,b'.venv/dependency')]):
            self.assertIn(".venv/dependency", _local_tree(self.root, upstream={}))
        with patch("radar.updates.subprocess.run",return_value=command(1)):
            self.assertIn(".venv/dependency", _local_tree(self.root, upstream={}))
        self.assertIn(".venv/dependency", _local_tree(self.root, upstream={'.venv/dependency':'sha'}))
        self.assertIn(".venv/dependency", _local_tree(self.root))

    def test_changed_provenance_resets_baseline(self):
        baseline = self.run_check()["baselines"]
        self.item["source"]["repo"] = "owner/new"
        self.github.text = "different"
        self.assertEqual(self.run_check(baseline)["results"][0]["status"], "different_unverified")

    def test_unknown_source_does_not_call_github(self):
        self.item["source"] = None
        self.assertEqual(self.run_check()["results"][0]["status"], "unknown_source")
        self.assertEqual(self.github.calls, [])

    def test_managed_remote_unverifiable(self):
        self.item["managed_remote"] = True
        self.assertEqual(self.run_check()["results"][0]["status"], "unverifiable")

    def test_inventory_remote_shape_unverifiable(self):
        self.item.update(status="managed_remote", runtime="remote")
        self.assertEqual(self.run_check()["results"][0]["status"], "unverifiable")
        self.assertEqual(self.github.calls, [])

    def test_unknown_installed_release_version_not_latest(self):
        self.item["source"]["strategy"] = "release"
        class Releases:
            def get(self, path):
                return {"tag_name": "v1.2.0"}
        self.assertEqual(check_updates([self.item], Releases())["results"][0]["status"], "unverifiable")

    def test_metadata_pruned_before_walking(self):
        internal = self.root / ".git" / "objects"
        internal.mkdir(parents=True)
        (internal / "huge").write_text("x" * 1000)
        with patch("radar.updates.MAX_FILE_BYTES", 20):
            self.assertEqual(list(_local_tree(self.root)), ["SKILL.md"])

    def test_dependencies_not_silently_ignored(self):
        dep = self.root / "node_modules"
        dep.mkdir()
        (dep / "file.js").write_text("dependency")
        self.assertIn("node_modules/file.js", _local_tree(self.root))
        with patch("radar.updates.MAX_FILES", 1):
            with self.assertRaises(ScanLimitError):
                _local_tree(self.root)

    def test_byte_limits_fail_not_partial_compare(self):
        with patch("radar.updates.MAX_FILE_BYTES", 3):
            result = self.run_check()
        self.assertEqual(result["results"][0]["status"], "check_failed")
        self.assertEqual(result["results"][0]["error_type"], "ScanLimitError")
        self.assertEqual(result["baselines"], {})
        (self.root / "second").write_text("another")
        with patch("radar.updates.MAX_TOTAL_BYTES", 10):
            with self.assertRaises(ScanLimitError):
                _local_tree(self.root)

    def test_release_comparison_is_explicit(self):
        self.item["source"]["strategy"] = "release"
        self.item["version"] = "1.1.0"
        class Releases:
            def get(self, path):
                return {"tag_name": "v1.2.0"}
        result = check_updates([self.item], Releases(), {})
        self.assertEqual(result["results"][0]["status"], "update_available")
        self.item["version"] = "2.0.0"
        self.assertEqual(check_updates([self.item], Releases(), {})["results"][0]["status"], "installed_ahead")


if __name__ == "__main__":
    unittest.main()
