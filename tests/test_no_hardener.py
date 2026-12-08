"""병합 앞 검사 제안(hardener)과 실수 기록을 뺐다. 병합 조건에 검사 제안이 없고, proposed·slip·mark 는 없는 명령이며,
훅과 ask --stop 은 막거나 멈출 때 어떤 파일에도 실수를 적지 않는다. 옛 기록의 proposed 칸은 읽을 때 무시한다."""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest

from helpers import ASK, GATE, JOB, PERMISSION, ROOT, commit_and_switch, commit_file, fake_gh, git_repo, hook, job, must
from test_ask_gate import USER_ASK, USER_DENY
from test_review_runs import REVIEW_GATE, Transcript

GONE = ("proposed", "slip", "mark")


def state_path(cwd):
    git = subprocess.run(["git", "rev-parse", "--absolute-git-dir"], cwd=cwd, capture_output=True, text=True).stdout.strip()
    return os.path.join(git, "fade-job.json")


class MergeConditionTest(unittest.TestCase):
    def setUp(self):
        self.repo = git_repo()
        self.addCleanup(self.repo.cleanup)
        self.cwd = self.repo.name
        commit_and_switch(self.cwd, "feat/x")
        must(job(self.cwd, "start", "--base=main", "작업"))

    def complete(self):
        must(job(self.cwd, "red", "test -f done.txt"))
        open(os.path.join(self.cwd, "done.txt"), "w").close()
        must(job(self.cwd, "green"))
        shot = os.path.join(self.cwd, "s.png")
        open(shot, "w").close()
        must(job(self.cwd, "evidence", "기준", shot))
        must(job(self.cwd, "tried", "써 봄", shot))
        must(job(self.cwd, "review", "0", "작은 변경이라 버그 축만"))
        must(job(self.cwd, "door", "two-way", "스크립트만 바뀐다"))

    def merge_gate(self):
        payload = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "cwd": self.cwd,
                   "tool_input": {"command": "gh pr merge 3 --squash"}}
        bin_ = tempfile.TemporaryDirectory()
        self.addCleanup(bin_.cleanup)
        fake_gh(bin_.name)
        env = dict(os.environ, PATH=bin_.name + os.pathsep + os.environ["PATH"])
        r = hook(GATE, json.dumps(payload), env=env)
        return json.loads(r.stdout)["hookSpecificOutput"] if r.stdout.strip() else None

    def test_check_와_병합_훅은_검사_제안을_빠진_것으로_내지_않는다(self):
        self.assertNotIn("검사 제안", job(self.cwd, "check").stdout)
        self.assertNotIn("검사 제안", self.merge_gate()["permissionDecisionReason"])

    def test_검사_제안_없이_다른_조건을_채우면_병합된다(self):
        self.complete()
        r = job(self.cwd, "check")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertEqual(r.stdout.strip(), "병합 조건을 모두 채웠다")
        self.assertIsNone(self.merge_gate())

    def test_옛_기록의_proposed_칸은_읽을_때_무시한다(self):
        self.complete()
        path = state_path(self.cwd)
        with open(path, encoding="utf-8") as f:
            state = json.load(f)
        state["proposed"] = {"count": 2, "note": "https://github.com/o/r/issues/9", "at": time.time()}
        state["slips"] = [{"source": "review", "what": "옛 slip", "at": time.time()}]
        with open(path, "w", encoding="utf-8") as f:
            json.dump(state, f)
        show = job(self.cwd, "show")
        self.assertEqual(show.returncode, 0, show.stderr)
        self.assertNotIn("검사 제안", show.stdout)
        self.assertNotIn("issues/9", show.stdout)
        self.assertNotIn("옛 slip", show.stdout)
        check = job(self.cwd, "check")
        self.assertEqual((check.returncode, check.stdout.strip()), (0, "병합 조건을 모두 채웠다"), check.stderr)
        self.assertIsNone(self.merge_gate())


class GoneCommandTest(unittest.TestCase):
    def test_지운_명령은_없는_명령과_같이_사용법을_내고_실패한다(self):
        repo = git_repo()
        self.addCleanup(repo.cleanup)
        commit_and_switch(repo.name, "feat/x")
        must(job(repo.name, "start", "--base=main", "작업"))
        unknown = job(repo.name, "nosuch", "1", "x")
        self.assertNotEqual(unknown.returncode, 0)
        for name in GONE:
            with self.subTest(name=name):
                r = job(repo.name, name, "1", "x")
                self.assertEqual(r.returncode, unknown.returncode)
                self.assertEqual(r.stdout, unknown.stdout)
                self.assertEqual(r.stderr, unknown.stderr.replace("nosuch", name, 1))

    def test_사용법_글에_지운_명령과_실수_기록이_없다(self):
        r = subprocess.run([sys.executable, JOB], capture_output=True, text=True)
        doc = r.stdout + r.stderr
        self.assertIn("job.py check", doc)
        for word in ["job.py %s " % n for n in GONE] + ["실수 기록", "FADE_MISTAKES", "mistakes.jsonl", "hardener"]:
            self.assertNotIn(word, doc)


class NoMistakeFileTest(unittest.TestCase):
    """막거나 멈출 때 FADE_MISTAKES 가 가리키는 곳에도, 홈의 기본 자리(~/.claude/fade/)에도 쓰지 않는다."""

    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.home = home.name
        config = os.path.join(self.home, "config")
        os.makedirs(config)
        with open(os.path.join(config, "settings.json"), "w", encoding="utf-8") as f:
            json.dump({"permissions": {"ask": USER_ASK, "deny": USER_DENY}}, f)
        self.log = os.path.join(self.home, "elsewhere", "mistakes.jsonl")
        self.env = dict(os.environ, HOME=self.home, CLAUDE_CONFIG_DIR=config, FADE_MISTAKES=self.log)

    def assertNothingWritten(self):
        self.assertFalse(os.path.exists(os.path.dirname(self.log)), os.listdir(self.home))
        self.assertFalse(os.path.exists(os.path.join(self.home, ".claude", "fade")), os.listdir(self.home))

    def started(self, dir=None):
        repo = tempfile.TemporaryDirectory(dir=dir)
        self.addCleanup(repo.cleanup)
        subprocess.run(["git", "init", "-q", "-b", "main", repo.name], check=True)
        commit_file(repo.name, "a.py", "a = 1\n", "처음")
        commit_and_switch(repo.name, "feat/x")
        commit_file(repo.name, "a.py", "a = 2\n", "구현")
        must(job(repo.name, "start", "--base=main", "작업", env=self.env))
        return repo.name

    def payload(self, cwd, command, **extra):
        return json.dumps(dict({"hook_event_name": "PreToolUse", "tool_name": "Bash", "cwd": cwd,
                                "tool_input": {"command": command}}, **extra))

    def test_병합_훅이_막아도_쓰지_않는다(self):
        cwd = self.started()
        must(job(cwd, "pr", "https://github.com/o/r/pull/3", env=self.env))
        out = json.loads(hook(GATE, self.payload(cwd, "gh pr merge 3 --squash"), env=self.env).stdout)
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertNothingWritten()

    def test_승인_창_훅이_거부해도_쓰지_않는다(self):
        cwd = self.started()
        payload = json.dumps({"hook_event_name": "PermissionRequest", "tool_name": "Bash", "cwd": cwd,
                              "tool_input": {"command": "git push --force origin feat/x"}})
        out = json.loads(hook(PERMISSION, payload, env=self.env).stdout)
        self.assertEqual(out["hookSpecificOutput"]["decision"]["behavior"], "deny")
        self.assertNothingWritten()

    def test_ask_gate_가_거부해도_쓰지_않는다(self):
        cwd = self.started()
        env = dict(self.env, CLAUDE_PROJECT_DIR=cwd)
        out = json.loads(hook(ASK, self.payload(cwd, "git -c a=b rebase origin/main"), env=env).stdout)
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertNothingWritten()

    def test_리뷰_훅이_막아도_쓰지_않는다(self):
        # 리뷰 훅은 OS 임시 폴더의 레포를 판정하지 않으니 이 체크아웃의 git 폴더 안에 레포를 둔다
        common = subprocess.run(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"], cwd=ROOT,
                                capture_output=True, text=True).stdout.strip()
        cwd = self.started(dir=common)
        time.sleep(0.01)
        must(job(cwd, "review-files", "main", env=self.env))
        logs = tempfile.TemporaryDirectory()
        self.addCleanup(logs.cleanup)
        t = Transcript(logs.name)
        out = json.loads(hook(REVIEW_GATE, self.payload(cwd, 'job.py review 0 "x"', transcript_path=t.path),
                              env=self.env).stdout)
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertNothingWritten()

    def test_ask_stop_은_질문만_남기고_쓰지_않는다(self):
        cwd = self.started()
        r = job(cwd, "ask", "--stop", "멈춘 이유", env=self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("실수 기록", r.stdout + r.stderr)
        self.assertIn("멈춘 이유", job(cwd, "show", env=self.env).stdout)
        self.assertNothingWritten()


class ReviewGateTest(unittest.TestCase):
    def test_리뷰_훅은_job_py_proposed_에_말하지_않는다(self):
        common = subprocess.run(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"], cwd=ROOT,
                                capture_output=True, text=True).stdout.strip()
        repo = tempfile.TemporaryDirectory(dir=common)
        self.addCleanup(repo.cleanup)
        subprocess.run(["git", "init", "-q", "-b", "main", repo.name], check=True)
        commit_file(repo.name, "a.py", "a = 1\n", "처음")
        commit_and_switch(repo.name, "feat/x")
        must(job(repo.name, "start", "--base=main", "작업"))
        logs = tempfile.TemporaryDirectory()
        self.addCleanup(logs.cleanup)
        t = Transcript(logs.name)
        payload = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "cwd": repo.name, "transcript_path": t.path,
                   "tool_input": {"command": 'job.py proposed 0 "없음"'}}
        self.assertEqual(hook(REVIEW_GATE, json.dumps(payload)).stdout.strip(), "")


if __name__ == "__main__":
    unittest.main()
