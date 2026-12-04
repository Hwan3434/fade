"""job 이 도는 워크트리에서 stash 를 새로 만드는 명령만 막는다. 명령은 어느 것도 실행하지 않고, 훅에 JSON 입력만 넣는다."""
import json
import os
import subprocess
import tempfile
import unittest

from helpers import STASH, commit_file, git_repo, hook, job


class StashGateTest(unittest.TestCase):
    def setUp(self):
        self.repo = git_repo()
        self.addCleanup(self.repo.cleanup)
        self.main = os.path.realpath(self.repo.name)
        subprocess.run(["git", "checkout", "-q", "-b", "main"], cwd=self.main, check=True)
        commit_file(self.main, "a.txt", "a\n", "처음")
        self.wt = os.path.join(self.main, ".claude", "worktrees", "x")
        subprocess.run(["git", "worktree", "add", "-q", "-b", "feat/x", self.wt], cwd=self.main, check=True)
        self.sub = os.path.join(self.wt, "src")
        os.makedirs(self.sub)
        self.assertEqual(job(self.wt, "start", "작업").returncode, 0)

    def gate(self, command, cwd, tool="Bash", crash=False):
        payload = {"hook_event_name": "PreToolUse", "tool_name": tool, "cwd": cwd, "tool_input": {"command": command}}
        r = hook(STASH, json.dumps(payload), crash=crash)
        return json.loads(r.stdout)["hookSpecificOutput"] if r.stdout.strip() else None

    def test_job_이_도는_워크트리에서_stash_를_새로_만드는_명령을_막는다(self):
        for command, cwd in (("git stash", self.wt),
                             ("git stash push -m 잠깐", self.wt),
                             ("git stash push -- a.txt", self.wt),
                             ("git stash save 잠깐", self.wt),
                             ("git stash -u", self.wt),
                             ("git stash --include-untracked", self.wt),
                             ("git stash", self.sub),
                             ("git -C %s stash" % self.wt, self.main),
                             ("cd %s && git stash" % self.wt, self.main),
                             ("git add a.txt && git stash push -k", self.wt),
                             ("git -c core.editor=true --no-pager stash", self.wt),
                             ("timeout 5 git stash", self.wt)):
            out = self.gate(command, cwd)
            self.assertIsNotNone(out, command)
            self.assertEqual(out["permissionDecision"], "deny", command)
            self.assertIn("stash", out["permissionDecisionReason"], command)
            self.assertIn("커밋", out["permissionDecisionReason"], command)

    def test_보기와_꺼내기는_막지_않는다(self):
        for command in ("git stash list", "git stash show -p", "git stash apply", "git stash pop",
                        "git stash drop stash@{0}", "git stash branch tmp"):
            self.assertIsNone(self.gate(command, self.wt), command)

    def test_job_기록이_없는_폴더에서_만드는_stash_는_막지_않는다(self):
        outside = tempfile.TemporaryDirectory()
        self.addCleanup(outside.cleanup)
        for command, cwd in (("git stash", self.main),
                             ("git -C %s stash" % self.main, self.wt),
                             ("cd %s && git stash push -u" % self.main, self.wt),
                             ("git stash", outside.name)):
            self.assertIsNone(self.gate(command, cwd), command)

    def test_병합이_기록된_작업은_막지_않는다(self):
        self.assertEqual(job(self.wt, "merged", "abc1234", "CI 통과").returncode, 0)
        self.assertIsNone(self.gate("git stash", self.wt))

    def test_PR_까지만인_작업은_PR_을_올릴_때까지만_막는다(self):
        wt = os.path.join(self.main, ".claude", "worktrees", "y")
        subprocess.run(["git", "worktree", "add", "-q", "-b", "feat/y", wt], cwd=self.main, check=True)
        self.assertEqual(job(wt, "start", "작업", "--pr-only").returncode, 0)
        self.assertEqual(self.gate("git stash", wt)["permissionDecision"], "deny")
        self.assertEqual(job(wt, "pr", "https://github.com/o/r/pull/7").returncode, 0)
        self.assertIsNone(self.gate("git stash", wt))

    def test_병합까지인_작업은_PR_을_올린_뒤에도_막는다(self):
        self.assertEqual(job(self.wt, "pr", "https://github.com/o/r/pull/7").returncode, 0)
        self.assertEqual(self.gate("git stash", self.wt)["permissionDecision"], "deny")

    def test_stash_라는_글자만_든_명령은_막지_않는다(self):
        for command in ("echo git stash", "git commit -m 'stash 대신 커밋'", "grep -rn stash .", "git log --grep=stash",
                        "git checkout stash"):
            self.assertIsNone(self.gate(command, self.wt), command)

    def test_Bash_가_아니거나_입력이_깨지거나_명령을_해석하지_못하면_판정하지_않는다(self):
        self.assertIsNone(self.gate("git stash", self.wt, tool="Read"))
        r = hook(STASH, "{깨진", crash=True)
        self.assertEqual((r.returncode, r.stdout.strip()), (0, ""))
        self.assertIn("fade stash_gate:", r.stderr)
        self.assertIsNone(self.gate('git stash push -m "잠깐', self.wt, crash=True))  # 닫히지 않은 따옴표


if __name__ == "__main__":
    unittest.main()
