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
        self.assertFalse(self.team("one", "request", "A", "PR 1")["writers"])
        self.team("one", "pass", "A", "OK", error="own work")
        self.git("-C", "one", "-c", "user.name=Test", "-c", "user.email=test@example.com",
                 "commit", "--no-gpg-sign", "--allow-empty", "-m", "New head")
        self.team("one", "pass", "B", "OK", error="exact commit")
        self.team("one", "request", "A", "PR 1 updated")
        self.team("one", "revise", "B", "One issue")
        self.team("one", "pass", "B", "OK", error="already recorded")
        self.assertFalse(self.team("one", "claim", "A")["reviews"])
        self.team("one", "request", "A", "New review")
        self.assertEqual(self.team("one", "pass", "B", "OK")["reviews"]["one"]["result"], "pass")


if __name__ == "__main__":
    unittest.main()
