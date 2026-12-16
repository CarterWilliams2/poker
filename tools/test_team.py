"""Run with python3 tools/test_team.py. Uses disposable linked worktrees."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).with_name("team.py").resolve()


class TeamTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name)
        self.git("init", "-b", "main", "main")
        self.git("-C", "main", "-c", "user.name=Test", "-c", "user.email=test@example.com",
                 "commit", "--no-gpg-sign", "--allow-empty", "-m", "Initial")
        for name in ("one", "two", "three"):
            self.git("-C", "main", "worktree", "add", "-b", name, "../" + name)

    def git(self, *args):
        subprocess.run(["git", *args], check=True, cwd=self.base, capture_output=True)

    def team(self, tree, *args, error=None):
        result = subprocess.run([sys.executable, SCRIPT, *args], cwd=self.base / tree,
                                capture_output=True, text=True)
        if error:
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(error, result.stderr)
        else:
            self.assertEqual(result.returncode, 0, result.stderr)
            return json.loads(result.stdout)

    def test_brief_output_preserves_the_full_queue(self):
        self.team("two", "claim", "B")
        pending = self.team("one", "request", "A", "details", "--brief")
        item = pending["reviews"]["one"]
        self.assertEqual(set(item), {"author", "head"})
        done = self.team("one", "pass", "C", "checks", "--reviewed-head", item["head"], "--brief")
        self.assertEqual(done, self.team("main", "status", "--brief"))
        self.assertEqual(done["writers"], {"two": "B"})
        self.assertEqual(done["reviews"]["one"], dict(item, reviewer="C", result="pass"))
        full = self.team("main", "status")["reviews"]["one"]
        self.assertEqual(full, dict(done["reviews"]["one"], request="details", evidence="checks"))

    def test_shared_slots(self):
        self.team("main", "claim", "root", error="feature worktree")
        self.team("one", "claim", "A")
        self.team("one", "claim", "B", error="assigned")
        self.team("two", "claim", "A", error="another branch")
        self.team("two", "claim", "B")
        self.team("three", "claim", "C", error="Both writer slots")
        self.team("one", "release", "C", error="recorded writer")
        self.team("one", "release", "A")
        self.team("three", "claim", "C")
        self.assertEqual(self.team("main", "status")["writers"], {"two": "B", "three": "C"})

    def test_review_follows_commit(self):
        self.team("one", "claim", "A")
        dirty = self.base / "one" / "dirty"
        dirty.touch()
        self.team("one", "request", "A", "PR 1", error="clean worktree")
        dirty.unlink()
        request = self.team("one", "request", "A", "PR 1")
        self.assertFalse(request["writers"])
        old = request["reviews"]["one"]["head"]
        self.team("one", "pass", "B", "OK", error="--reviewed-head")
        self.team("one", "request", "A", "PR 1", "--reviewed-head", old, error="only to pass")
        self.team("one", "pass", "A", "OK", "--reviewed-head", old, error="own work")
        self.git("-C", "one", "-c", "user.name=Test", "-c", "user.email=test@example.com",
                 "commit", "--no-gpg-sign", "--allow-empty", "-m", "New head")
        head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=self.base / "one",
                                       text=True).strip()
        self.team("one", "pass", "B", "OK", "--reviewed-head", head, error="exact commit")
        updated = self.team("one", "request", "A", "PR 1 updated")
        # A reviewer finishes after a new commit AND a new review request arrived.
        for command in ("pass", "revise"):
            for stale in (old, head[:7], "HEAD"):
                self.team("one", command, "B", "OK", "--reviewed-head", stale,
                          error="differs from HEAD")
        self.assertEqual(updated, self.team("main", "status"))
        self.team("one", "revise", "B", "One issue", "--reviewed-head", head)
        self.team("one", "pass", "B", "OK", "--reviewed-head", head, error="already recorded")
        self.assertFalse(self.team("one", "claim", "A")["reviews"])
        self.team("one", "request", "A", "New review")
        passed = self.team("one", "pass", "B", "OK", "--reviewed-head", head)
        self.assertEqual(passed["reviews"]["one"]["result"], "pass")


if __name__ == "__main__":
    unittest.main()
