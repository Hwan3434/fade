"""「PR 까지만」 기록(PR 이 기록됐고 병합 기록은 없음)의 PR 이 GitHub 에서 MERGED 면 그 기록을 끝난 것으로 본다.

사람이 GitHub 에서 병합하면 `job.py merged` 가 남지 않는다. 그 기록이 같은 폴더의 다음 start 와 병합 훅, 승인 창 훅,
ask_gate 를 막지 않게, 막으려는 자리에서만 gh 로 PR 을 보고 MERGED 면 기록에 병합을 적는다(branch 칸은 그대로).
묵은 기록은 링크된 워크트리(wt)에 두고, 메인 체크아웃(self.cwd)은 main 에 둔다.
"""
import fcntl
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

from helpers import ASK, GATE, JOB, PERMISSION, fake_gh, gh_calls, git_repo, hook, job

OID = "0123456789abcdef0123456789abcdef01234567"
MERGED = (0, json.dumps({"mergeCommit": {"oid": OID}, "state": "MERGED"}))
MERGED_NO_OID = (0, json.dumps({"mergeCommit": None, "state": "MERGED"}))
OPEN = (0, json.dumps({"mergeCommit": None, "state": "OPEN"}))
CLOSED = (0, json.dumps({"mergeCommit": None, "state": "CLOSED"}))
FAILED = (1, "")
QUERY = "pr view 7 --json state,mergeCommit"
CI_TEXT = "GitHub 에서 병합됨, gh 로 확인"


def git(cwd, *args):
    return subprocess.run(["git", "-c", "user.name=fade-test", "-c", "user.email=fade-test@example.invalid", *args],
                          cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()


class Base(unittest.TestCase):
    scope = ("--pr-only",)
    pr = True

    def setUp(self):
        self.repo = git_repo()
        self.addCleanup(self.repo.cleanup)
        self.cwd = os.path.realpath(self.repo.name)
        self.wt = os.path.join(self.cwd, ".claude", "worktrees", "old")
        git(self.cwd, "worktree", "add", "-q", "-b", "feat/old", self.wt)
        self.assertEqual(job(self.wt, "start", "--base=main", "작업", *self.scope).returncode, 0)
        if self.pr:
            self.assertEqual(job(self.wt, "pr", "7").returncode, 0)  # 기본 gh 는 실패해 대상 브랜치는 대조하지 않는다
        self.state_path = os.path.join(git(self.wt, "rev-parse", "--absolute-git-dir"), "fade-job.json")
        self.bin = tempfile.TemporaryDirectory()
        self.addCleanup(self.bin.cleanup)

    def env(self, pr_state=None, branch=None, **extra):
        fake_gh(self.bin.name, pr_state=pr_state, branch=branch)
        return dict(os.environ, PATH=self.bin.name + os.pathsep + os.environ["PATH"], **extra)

    def queries(self):
        return gh_calls(self.bin.name).count(QUERY)

    def state(self):
        with open(self.state_path, encoding="utf-8") as f:
            return json.load(f)

    def raw(self):
        with open(self.state_path, "rb") as f:
            return f.read()

    def move(self, to="feat/other"):
        git(self.wt, "switch", "-q", "-c", to)

    def start(self, env, *args):
        return subprocess.run([sys.executable, JOB, "start", *(args or ("--base=main", "다음 작업"))], cwd=self.wt,
                              capture_output=True, text=True, env=env)

    def decision(self, path, command, env, cwd=None):
        payload = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "cwd": cwd or self.wt,
                   "tool_input": {"command": command}}
        r = hook(path, json.dumps(payload), env=env)
        return json.loads(r.stdout)["hookSpecificOutput"]["permissionDecision"] if r.stdout.strip() else None

    def permission(self, env, cwd=None):
        payload = {"hook_event_name": "PermissionRequest", "tool_name": "Bash", "cwd": cwd or self.wt,
                   "tool_input": {"command": "git rebase origin/main"}}
        r = hook(PERMISSION, json.dumps(payload), env=env)
        return json.loads(r.stdout)["hookSpecificOutput"]["decision"]["behavior"] if r.stdout.strip() else None

    def ask_env(self, pr_state):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        config = os.path.join(home.name, "config")
        os.makedirs(config)
        with open(os.path.join(config, "settings.json"), "w", encoding="utf-8") as f:
            json.dump({"permissions": {"ask": ["Bash(git rebase:*)"]}}, f)
        return self.env(pr_state, HOME=home.name, CLAUDE_CONFIG_DIR=config, CLAUDE_PROJECT_DIR=self.wt)


class StartTest(Base):
    def test_MERGED_면_새_기록을_시작하고_옛_작업에_병합을_적었다고_알린다(self):
        self.move()
        r = self.start(self.env(MERGED))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("옛 작업 「작업」 은 GitHub 에서 병합돼 병합을 적었다", r.stdout)
        state = self.state()
        self.assertEqual((state["title"], state["merged"], state["branch"], state["pr"]),
                         ("다음 작업", None, "feat/other", None))

    def test_MERGED_면_start_가_뒤에서_실패해도_옛_기록에_병합을_적고_branch_는_그대로다(self):
        self.move()
        r = self.start(self.env(MERGED), "--base=없는브랜치", "다음 작업")
        self.assertEqual(r.returncode, 1, r.stdout)
        state = self.state()
        self.assertEqual(state["title"], "작업")
        self.assertEqual(state["merged"], {"commit": OID, "ci": CI_TEXT})
        self.assertEqual(state["branch"], "feat/old")  # 지금 브랜치(feat/other)로 바꾸지 않는다

    def test_MERGED_인데_병합_커밋이_없으면_끝난_것으로_보고_커밋_칸에_그_사실을_적는다(self):
        self.move()
        self.start(self.env(MERGED_NO_OID), "--base=없는브랜치", "다음 작업")
        merged = self.state()["merged"]
        self.assertEqual(merged["ci"], CI_TEXT)
        self.assertIn("병합 커밋", merged["commit"])
        self.assertEqual(self.start(self.env(MERGED_NO_OID)).returncode, 0)

    def refused(self, pr_state, *words):
        self.move()
        before = self.raw()
        r = self.start(self.env(pr_state))
        self.assertEqual(r.returncode, 1, r.stdout)
        for w in ("이 워크트리에는 이미 시작한 작업이 있다", "job.py merged <병합 커밋>") + words:
            self.assertIn(w, r.stderr)
        self.assertEqual(self.raw(), before)

    def test_OPEN_이면_거부하고_PR_상태와_merged_로_빠져나가는_길을_알린다(self):
        self.refused(OPEN, "OPEN")

    def test_CLOSED_면_거부하고_PR_상태와_merged_로_빠져나가는_길을_알린다(self):
        self.refused(CLOSED, "CLOSED")

    def test_gh_가_실패하면_거부하고_PR_상태를_보지_못했다고_알린다(self):
        self.refused(FAILED, "보지 못했다")

    def test_gh_를_부를_수_없어도_거부하고_PR_상태를_보지_못했다고_알린다(self):
        self.move()
        os.symlink(shutil.which("git"), os.path.join(self.bin.name, "git"))  # git 만 있고 gh 는 없는 PATH
        before = self.raw()
        r = self.start(dict(os.environ, PATH=self.bin.name))
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("이 워크트리에는 이미 시작한 작업이 있다", r.stderr)
        self.assertIn("PR 7 의 상태를 gh 로 보지 못했다", r.stderr)
        self.assertEqual(self.raw(), before)

    def test_merged_명령은_branch_칸을_고쳐_쓰지_않고_그_뒤_start_는_새_기록이다(self):
        self.move()
        self.assertEqual(job(self.wt, "merged", "abc1234").returncode, 0)
        self.assertEqual(self.state()["branch"], "feat/old")
        self.assertEqual(self.start(self.env(OPEN)).returncode, 0)
        self.assertEqual(self.queries(), 0)


class UnchangedTest(Base):
    """병합까지 가는 작업과 PR 이 없는 「PR 까지만」 기록은 지금과 같다: gh 를 부르지 않고 거부한다."""

    def check(self):
        self.move()
        env = self.env(MERGED)
        r = self.start(env)
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("이 워크트리에는 이미 시작한 작업이 있다", r.stderr)
        self.assertEqual(self.decision(GATE, "gh pr merge 9 --squash", env), "deny")
        self.assertEqual(self.permission(env), "deny")
        self.assertEqual(self.queries(), 0)
        self.assertIsNone(self.state()["merged"])


class MergeScopeTest(UnchangedTest):
    scope = ()

    def test_병합까지_가는_작업은_PR_이_있어도_gh_로_보지_않는다(self):
        self.check()


class NoPrTest(UnchangedTest):
    pr = False

    def test_PR_이_없는_PR_까지만_기록은_gh_로_보지_않는다(self):
        self.check()


class MergeGateTest(Base):
    def twice(self, command, cwd=None, branch=None):
        """MERGED 면 두 번 모두 막지 않고, 둘째는 기록에 적힌 병합으로 gh 없이 판정한다."""
        env, before = self.env(MERGED, branch=branch), self.queries()
        self.assertIsNone(self.decision(GATE, command, env, cwd))
        self.assertEqual(self.state()["merged"], {"commit": OID, "ci": CI_TEXT})
        self.assertEqual(self.state()["branch"], "feat/old")
        self.assertIsNone(self.decision(GATE, command, env, cwd))
        self.assertEqual(self.queries(), before + 1)

    def blocked(self, command, cwd=None, branch=None, pr_state=OPEN):
        self.assertEqual(self.decision(GATE, command, self.env(pr_state, branch=branch), cwd), "deny")
        self.assertIsNone(self.state()["merged"])

    def test_워크트리가_없는_다른_PR_의_gh_pr_merge_를_막지_않는다(self):
        self.move()
        self.blocked("gh pr merge 9 --squash", branch="feat/gone")
        self.blocked("gh pr merge 9 --squash", branch="feat/gone", pr_state=CLOSED)
        self.blocked("gh pr merge 9 --squash", branch="feat/gone", pr_state=FAILED)
        self.twice("gh pr merge 9 --squash", branch="feat/gone")

    def test_해석하지_못한_gh_pr_merge_줄도_막지_않는다(self):
        self.move()
        self.blocked('gh pr merge 9 "x')
        self.twice('gh pr merge 9 "x')

    def test_head_브랜치가_묵은_워크트리에_체크아웃된_PR_의_gh_pr_merge_를_막지_않는다(self):
        self.move()
        self.blocked("gh pr merge 9 --squash", cwd=self.cwd, branch="feat/other")
        self.twice("gh pr merge 9 --squash", cwd=self.cwd, branch="feat/other")

    def test_묵은_워크트리에서_HEAD_를_main_으로_push_해도_막지_않는다(self):
        self.move()
        self.blocked("git push origin HEAD:main")
        self.twice("git push origin HEAD:main")

    def test_메인_체크아웃에서_묵은_워크트리의_브랜치를_merge_해도_막지_않는다(self):
        self.move()
        self.blocked("git merge feat/other", cwd=self.cwd)
        self.twice("git merge feat/other", cwd=self.cwd)

    def test_묵은_워크트리가_공용_브랜치에_있어도_그_브랜치를_base_로_하는_다른_job_의_merge_를_막지_않는다(self):
        git(self.cwd, "branch", "develop")
        git(self.wt, "switch", "-q", "develop")
        other = os.path.join(self.cwd, ".claude", "worktrees", "w2")
        git(self.cwd, "worktree", "add", "-q", "-b", "feat/w2", other, "develop")
        self.assertEqual(job(other, "start", "--base=develop", "다른 작업").returncode, 0)
        self.blocked("git merge develop", cwd=other)
        self.twice("git merge develop", cwd=other)

    def test_막을_것이_없는_Bash_호출에서는_gh_로_PR_을_보지_않는다(self):
        self.move()
        env = self.env(MERGED)
        for command in ("ls", "git status", "git push origin feat/other", "git merge main"):
            self.assertIsNone(self.decision(GATE, command, env), command)
        self.assertEqual(self.queries(), 0)
        self.assertIsNone(self.state()["merged"])


class PermissionTest(Base):
    def test_다른_브랜치로_옮긴_묵은_기록은_MERGED_면_승인_창을_거부하지_않는다(self):
        self.move()
        self.assertEqual(self.permission(self.env(OPEN)), "deny")
        self.assertEqual(self.permission(self.env(CLOSED)), "deny")
        self.assertEqual(self.permission(self.env(FAILED)), "deny")
        env, before = self.env(MERGED), self.queries()
        self.assertIsNone(self.permission(env))
        self.assertIsNone(self.permission(env))
        self.assertEqual(self.queries(), before + 1)
        self.assertEqual(self.state()["branch"], "feat/old")

    def test_기록의_브랜치에_그대로_있으면_병합이_기록된_작업처럼_두_번_모두_거부한다(self):
        env = self.env(MERGED)
        self.assertEqual(self.permission(env), "deny")
        self.assertEqual(self.state()["merged"], {"commit": OID, "ci": CI_TEXT})
        self.assertEqual(self.permission(env), "deny")

    def test_ask_gate_는_MERGED_면_deny_대신_ask_를_낸다(self):
        self.move()
        self.assertEqual(self.decision(ASK, "git -c a=b rebase origin/main", self.ask_env(OPEN)), "deny")
        env, before = self.ask_env(MERGED), self.queries()
        self.assertEqual(self.decision(ASK, "git -c a=b rebase origin/main", env), "ask")
        self.assertEqual(self.decision(ASK, "git -c a=b rebase origin/main", env), "ask")
        self.assertEqual(self.queries(), before + 1)


class WriteGuardTest(Base):
    """훅은 잠금을 기다리지 않고, 써 보기 세션의 레포 밖 기록에는 쓰지 않는다. 그때도 그 판정에서는 끝난 것으로 본다."""

    def test_잠금을_다른_프로세스가_쥐고_있으면_쓰지_않고_그_판정만_통과한다(self):
        self.move()
        before = self.raw()
        with open(self.state_path + ".lock", "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.assertIsNone(self.permission(self.env(MERGED)))
        self.assertEqual(self.raw(), before)

    def note(self, sid):
        """훅이 적는 길(job.note_merged)을 이 프로세스에서 부른다."""
        sys.path.insert(0, os.path.dirname(JOB))
        import job as jobpy
        jobpy.note_merged(self.wt, sid, {"commit": OID, "ci": CI_TEXT})

    def test_다시_읽은_기록이_다른_작업이거나_병합이_이미_적혀_있으면_덮지_않는다(self):
        before = self.raw()
        self.note("다른 작업의 id")  # gh 를 보는 사이 start 가 새 기록을 만든 경우
        self.assertEqual(self.raw(), before)
        sid = self.state()["id"]
        job(self.wt, "merged", "abc1234")
        merged = self.raw()
        self.note(sid)
        self.assertEqual(self.raw(), merged)
        self.note_after_delete(sid)

    def note_after_delete(self, sid):
        """gh 를 기다리는 사이 기록이 지워져도 훅이 죽지 않고 쓰지 않는다."""
        os.remove(self.state_path)
        self.note(sid)
        self.assertFalse(os.path.exists(self.state_path))

    def test_써_보기_세션의_레포_밖_기록에는_쓰지_않는다(self):
        self.move()
        before = self.raw()
        trial = tempfile.TemporaryDirectory()
        self.addCleanup(trial.cleanup)
        self.assertIsNone(self.permission(self.env(MERGED, FADE_TRY_REPO=trial.name)))
        self.assertEqual(self.raw(), before)


if __name__ == "__main__":
    unittest.main()
