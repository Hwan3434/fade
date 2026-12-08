"""작업 도중 브랜치 이름을 바꾸거나(`git branch -m`) 같은 워크트리에서 다른 브랜치로 옮겨도(`git switch -c`) 같은 job 이다.

기록은 워크트리마다 하나다. 병합이 기록되지 않은 기록이면 브랜치 이름과 상관없이 그 워크트리의 작업으로 본다.
병합이 기록된 기록은 기록의 branch 칸이 지금 브랜치와 같을 때만 그 job 으로 본다(같은 워크트리를 다른 일에 다시 쓴 경우).
훅 테스트는 job.py 를 한 번도 돌리기 전(기록의 branch 칸이 아직 옛 이름)에 훅을 부른다.
"""
import glob
import json
import os
import subprocess
import tempfile
import unittest

from helpers import (ASK, GATE, PERMISSION, ROOT, STASH, commit_and_switch, fake_gh, git_repo, hook, job)

AGENT_REPORT = os.path.join(ROOT, "hooks", "agent_report.py")
USER_ASK = ["Bash(git rebase:*)", "Bash(git reset --hard:*)"]


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()


class Base(unittest.TestCase):
    def setUp(self):
        self.repo = git_repo()
        self.addCleanup(self.repo.cleanup)
        self.cwd = os.path.realpath(self.repo.name)
        commit_and_switch(self.cwd, "feat/old")
        self.assertEqual(job(self.cwd, "start", "--base=main", "작업").returncode, 0)
        self.state_path = os.path.join(git(self.cwd, "rev-parse", "--absolute-git-dir"), "fade-job.json")

    def rename(self, new="feat/new"):
        git(self.cwd, "branch", "-m", new)

    def state(self):
        with open(self.state_path, encoding="utf-8") as f:
            return json.load(f)

    def decision(self, path, command, env=None, cwd=None):
        payload = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "cwd": cwd or self.cwd,
                   "tool_input": {"command": command}}
        r = hook(path, json.dumps(payload), env=env)
        return json.loads(r.stdout)["hookSpecificOutput"]["permissionDecision"] if r.stdout.strip() else None


class StartTest(Base):
    def test_이름을_바꾼_뒤_start_는_거부하고_기록을_덮지_않는다(self):
        self.rename()
        with open(self.state_path, "rb") as f:
            before = f.read()
        r = job(self.cwd, "start", "--base=main", "새 작업")
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("이 워크트리에는 이미 시작한 작업이 있다", r.stderr)
        with open(self.state_path, "rb") as f:
            self.assertEqual(f.read(), before)

    def test_이름을_바꾼_뒤_다른_명령은_기존_기록을_이어_쓰고_branch_칸이_새_이름이_된다(self):
        started = self.state()["id"]
        self.rename()
        self.assertEqual(job(self.cwd, "no-test", "장치 없음").returncode, 0)
        state = self.state()
        self.assertEqual((state["id"], state["title"], state["no_test"]), (started, "작업", "장치 없음"))
        self.assertEqual(state["branch"], "feat/new")
        self.assertIn("feat/old", state["branches"])

    def test_같은_워크트리에서_다른_브랜치로_옮겨도_같은_작업이다(self):
        git(self.cwd, "switch", "-q", "-c", "feat/other")
        r = job(self.cwd, "start", "--base=main", "다른 작업")
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertEqual(self.state()["title"], "작업")

    def test_병합이_기록된_뒤_다른_브랜치에서_시작하면_새_기록이다(self):
        job(self.cwd, "merged", "abc1234")
        git(self.cwd, "switch", "-q", "-c", "feat/next")
        r = job(self.cwd, "start", "--base=main", "다음 작업")
        self.assertEqual(r.returncode, 0, r.stderr)
        state = self.state()
        self.assertEqual((state["title"], state["merged"], state["branch"]), ("다음 작업", None, "feat/next"))


class HookTest(Base):
    """이름을 바꾼 직후(job.py 를 돌리기 전)에도 훅이 그 job 을 찾는다."""

    def report(self):
        payload = {"hook_event_name": "PostToolUse", "tool_name": "SubagentHandback", "cwd": self.cwd,
                   "agent_type": "fade:reviewer", "agent_id": "a1b2c3", "tool_input": {"message": "판정: 막는 지적 0건"},
                   "tool_response": {"success": True}, "tool_use_id": "toolu_01"}
        hook(AGENT_REPORT, json.dumps(payload, ensure_ascii=False))
        return glob.glob(os.path.join(self.cwd, ".git", "fade-jobs", "*", "agent-reports", "*.md"))

    def ask_env(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        config = os.path.join(home.name, "config")
        os.makedirs(config)
        with open(os.path.join(config, "settings.json"), "w", encoding="utf-8") as f:
            json.dump({"permissions": {"ask": USER_ASK}}, f)
        return dict(os.environ, HOME=home.name, CLAUDE_CONFIG_DIR=config, CLAUDE_PROJECT_DIR=self.cwd)

    def merge_env(self):
        bin_ = tempfile.TemporaryDirectory()
        self.addCleanup(bin_.cleanup)
        fake_gh(bin_.name)
        return dict(os.environ, PATH=bin_.name + os.pathsep + os.environ["PATH"])

    def test_에이전트_보고를_남긴다(self):
        self.rename()
        self.assertEqual(len(self.report()), 1)

    def test_병합_승인_창_stash_확인_규칙_훅이_job_을_찾는다(self):
        self.rename()
        self.assertEqual(self.decision(GATE, "gh pr merge 3 --squash", self.merge_env()), "deny")
        self.assertEqual(self.decision(STASH, "git stash"), "deny")
        self.assertEqual(self.decision(ASK, "git -c a=b rebase origin/main", self.ask_env()), "deny")
        payload = {"hook_event_name": "PermissionRequest", "tool_name": "Bash", "cwd": self.cwd,
                   "tool_input": {"command": "git rebase origin/main"}}
        out = json.loads(hook(PERMISSION, json.dumps(payload)).stdout)["hookSpecificOutput"]
        self.assertEqual(out["decision"]["behavior"], "deny")

    def test_병합이_기록된_작업은_다른_브랜치에서_job_으로_보지_않는다(self):
        job(self.cwd, "merged", "abc1234")
        git(self.cwd, "switch", "-q", "-c", "feat/next")
        self.assertEqual(self.report(), [])
        self.assertEqual(self.decision(ASK, "git -c a=b rebase origin/main", self.ask_env()), "ask")

    def test_옛_이름으로의_push_는_저장_전에도_뒤에도_막고_지금_이름은_막지_않는다(self):
        self.rename()
        env = self.merge_env()
        self.assertEqual(self.decision(GATE, "git push origin HEAD:feat/old", env), "deny")
        self.assertIsNone(self.decision(GATE, "git push origin HEAD:feat/new", env))
        job(self.cwd, "no-test", "장치 없음")
        self.assertEqual(self.decision(GATE, "git push origin HEAD:feat/old", env), "deny")
        self.assertIsNone(self.decision(GATE, "git push origin HEAD:feat/new", env))

    def test_병합_전_기록이_남은_워크트리가_base_에_있으면_base_를_들이는_병합은_그_작업의_병합이_아니다(self):
        # 기록은 그대로 둔 채 이 워크트리가 base 로 돌아왔다. 다른 job 워크트리가 base 를 들이는 길(rebase 거부가 권하는
        # git merge origin/main)이 이 묵은 기록의 병합으로 잡혀 막히면 안 된다
        git(self.cwd, "switch", "-q", "main")
        other = os.path.join(self.cwd, ".claude", "worktrees", "w2")
        git(self.cwd, "worktree", "add", "-q", "-b", "feat/w2", other)
        self.assertEqual(job(other, "start", "--base=main", "다른 작업").returncode, 0)
        for command in ("git merge main", "git pull origin main"):
            self.assertIsNone(self.decision(GATE, command, self.merge_env(), cwd=other), command)


if __name__ == "__main__":
    unittest.main()
