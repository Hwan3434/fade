import json
import os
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


class PermissionGateRebaseTest(unittest.TestCase):
    """rebase 승인 창을 거부할 때 base 를 merge 해 푸는 길을 붙이고, cd 한 워커는 세션을 띄운 폴더로 job 을 알아본다."""

    def setUp(self):
        self.repo = git_repo()
        self.addCleanup(self.repo.cleanup)
        self.cwd = self.repo.name
        self.assertEqual(job(self.cwd, "start", "--base=main", "작업").returncode, 0)

    def message(self, command):
        payload = {"hook_event_name": "PermissionRequest", "tool_name": "Bash", "cwd": self.cwd,
                   "tool_input": {"command": command}}
        return json.loads(hook(PERMISSION, json.dumps(payload)).stdout)["hookSpecificOutput"]["decision"]["message"]

    def test_rebase_승인_창의_거부에는_merge_하는_길을_붙인다(self):
        for command in ("git rebase origin/main", "git -c a=b rebase --continue"):
            message = self.message(command)
            self.assertIn("git fetch origin main", message, command)
            self.assertIn("git merge origin/main", message, command)

    def test_rebase_가_아닌_거부에는_붙이지_않는다(self):
        for command in ("git reset --hard x", 'git commit -m "git rebase 이야기"'):
            self.assertNotIn("git merge origin/", self.message(command), command)

    def test_세션을_띄운_폴더에_job_기록이_있으면_cwd_가_다른_폴더여도_거부한다(self):
        other = git_repo()
        self.addCleanup(other.cleanup)
        payload = {"hook_event_name": "PermissionRequest", "tool_name": "Bash", "cwd": other.name,
                   "tool_input": {"command": "git rebase origin/main"}}
        self.assertEqual(hook(PERMISSION, json.dumps(payload)).stdout.strip(), "")  # 세션 폴더를 모르면 말하지 않는다
        lead = dict(os.environ, CLAUDE_PROJECT_DIR=other.name)  # job 기록이 없는 폴더에서 띄운 세션
        self.assertEqual(hook(PERMISSION, json.dumps(payload), env=lead).stdout.strip(), "")
        env = dict(os.environ, CLAUDE_PROJECT_DIR=self.cwd)
        out = json.loads(hook(PERMISSION, json.dumps(payload), env=env).stdout)["hookSpecificOutput"]
        self.assertEqual(out["decision"]["behavior"], "deny")
        self.assertIn("git merge origin/main", out["decision"]["message"])


if __name__ == "__main__":
    unittest.main()
