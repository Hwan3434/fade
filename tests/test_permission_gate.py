import json
import unittest

from helpers import PERMISSION, commit_and_switch, git_repo, hook, job


class PermissionGateTest(unittest.TestCase):
    def setUp(self):
        self.repo = git_repo()
        self.addCleanup(self.repo.cleanup)
        self.cwd = self.repo.name

    def ask(self, command="git rebase origin/main", env=None, crash=False):
        payload = {"hook_event_name": "PermissionRequest", "tool_name": "Bash", "cwd": self.cwd,
                   "tool_input": {"command": command}}
        r = hook(PERMISSION, json.dumps(payload), env=env, crash=crash)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)["hookSpecificOutput"] if r.stdout.strip() else None

    def test_job_에서는_승인_창_대신_거부한다(self):
        job(self.cwd, "start", "--base=main", "작업")
        out = self.ask()
        self.assertEqual(out["hookEventName"], "PermissionRequest")
        self.assertEqual(out["decision"]["behavior"], "deny")
        self.assertIn("git rebase origin/main", out["decision"]["message"])
        self.assertIn("job.py ask --stop", out["decision"]["message"])

    def test_job_기록이_없으면_말하지_않는다(self):
        self.assertIsNone(self.ask())

    def test_병합이_기록되지_않은_작업은_다른_브랜치로_옮겨도_거부한다(self):
        job(self.cwd, "start", "--base=main", "작업")
        commit_and_switch(self.cwd, "other")
        self.assertEqual(self.ask()["decision"]["behavior"], "deny")

    def test_병합이_기록된_작업은_다른_브랜치에서_말하지_않는다(self):
        job(self.cwd, "start", "--base=main", "작업")
        job(self.cwd, "merged", "abc1234")
        commit_and_switch(self.cwd, "other")
        self.assertIsNone(self.ask())

    def test_입력이_깨져도_막지_않는다(self):
        r = hook(PERMISSION, "{깨진", crash=True)
        self.assertEqual(r.returncode, 0)
        self.assertEqual(r.stdout.strip(), "")


if __name__ == "__main__":
    unittest.main()
