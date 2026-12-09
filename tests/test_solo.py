"""job 하나가 세션 역할을 가리지 않고 혼자 병합까지 간다. 사람이 확인했다는 기록 대신 질문 하나로 멈추고 잇는다."""
import json
import os
import subprocess
import tempfile
import unittest

from helpers import DESTRUCTIVE, GATE, PERMISSION, commit_and_switch, commit_file, fake_gh, git_repo, hook, job, saved

GONE = ("human", "human-done", "resume", "attended", "contrasted", "hardened", "stop")


def state_file(cwd):
    d = subprocess.run(["git", "rev-parse", "--absolute-git-dir"], cwd=cwd, capture_output=True, text=True).stdout.strip()
    return os.path.join(d, "fade-job.json")


class Base(unittest.TestCase):
    def setUp(self):
        self.repo = git_repo()
        self.addCleanup(self.repo.cleanup)
        self.cwd = os.path.realpath(self.repo.name)
        commit_and_switch(self.cwd, "feat/x")
        self.bin = tempfile.TemporaryDirectory()
        self.addCleanup(self.bin.cleanup)

    def complete(self):
        """병합 조건을 모두 채운 작업."""
        self.assertEqual(job(self.cwd, "start", "--base=main", "작업").returncode, 0)
        job(self.cwd, "red", "test -f done.txt")
        commit_file(self.cwd, "done.txt", "", "구현")
        job(self.cwd, "green")
        shot = os.path.join(self.cwd, ".git", "s.png")
        open(shot, "w").close()
        job(self.cwd, "evidence", "기준", shot)
        job(self.cwd, "tried", "써 봄", shot)
        job(self.cwd, "review", "0", "작은 변경이라 버그 축만")
        job(self.cwd, "door", "two-way", "스크립트만 바뀐다")
        self.assertEqual(self.check().returncode, 0, self.check().stdout)

    def check(self):
        return job(self.cwd, "check")

    def gate(self, command="gh pr merge 3 --squash"):
        head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=self.cwd, capture_output=True, text=True).stdout.strip()
        fake_gh(self.bin.name, head=head)
        env = dict(os.environ, PATH=self.bin.name + os.pathsep + os.environ["PATH"])
        payload = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "cwd": self.cwd,
                   "tool_input": {"command": command}}
        r = hook(GATE, json.dumps(payload), env=env)
        return json.loads(r.stdout)["hookSpecificOutput"] if r.stdout.strip() else None


class NumberTest(Base):
    """번호와 수를 받는 자리는 ² 같은 숫자 모양 글자를 traceback 없이 거부한다."""

    def test_숫자_모양_글자는_거부한다(self):
        self.assertEqual(job(self.cwd, "start", "--base=main", "작업").returncode, 0)
        for args in (("review", "²", "요약"), ("review", "0", "요약", "--dropped=²")):
            r = job(self.cwd, *args)
            self.assertNotEqual(r.returncode, 0, args)
            self.assertNotIn("Traceback", r.stderr, args)


class GoneCommandsTest(Base):
    def test_지운_명령은_모르는_명령으로_거부한다(self):
        self.assertEqual(job(self.cwd, "start", "--base=main", "작업").returncode, 0)
        for name in GONE:
            r = job(self.cwd, name, "1", "근거")
            self.assertNotEqual(r.returncode, 0, name)
            self.assertIn("모르는 명령: " + name, r.stderr, name)

    def test_start_는_사람_없음_옵션을_모른다(self):
        r = job(self.cwd, "start", "--base=main", "작업", "--unattended")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("모르는 옵션: --unattended", r.stderr)

    def test_도움말에_지운_명령이_없다(self):
        r = job(self.cwd, "nope")
        self.assertIn("모르는 명령: nope", r.stderr)
        for name in GONE:
            self.assertNotIn("job.py %s " % name, r.stderr, name)
        self.assertNotIn("--unattended", r.stderr)


class OldRecordTest(Base):
    """옛 기록의 모르는 칸은 무시하고, 옛 멈춤은 답 없는 질문으로 승격한다."""

    def write_old(self, **extra):
        self.assertEqual(job(self.cwd, "start", "--base=main", "작업").returncode, 0)
        with open(state_file(self.cwd), encoding="utf-8") as f:
            state = json.load(f)
        state.update({"unattended": True, "human": ["앱 화면은 사람이 본다"], "human_done": {},
                      "resumed": [{"stop": "x", "by": "y", "at": 0, "head": "abc", "dirty": False}],
                      "attended": [{"by": "y", "at": 0, "head": "abc", "dirty": False}],
                      "contrasted": {"note": "대조", "at": 0, "head": "abc", "dirty": False},
                      "hardened": {"note": "제안", "at": 0, "head": "abc", "dirty": False}}, **extra)
        with open(state_file(self.cwd), "w", encoding="utf-8") as f:
            json.dump(state, f)

    def test_옛_칸이_든_기록도_show_와_check_가_돈다(self):
        self.write_old(stopped=None)
        for args in (("show",), ("show", "--save"), ("check",)):
            r = job(self.cwd, *args)
            self.assertNotIn("Traceback", r.stderr, args)
        out = saved(self.cwd)
        self.assertEqual(out.splitlines()[0], "상태: 진행 중")
        for word in ("사람이 볼 것", "사람 없음", "대조", "hardener"):
            self.assertNotIn(word, out, word)
        self.assertNotIn("사람이 볼 것", job(self.cwd, "check").stdout)

    def test_옛_멈춤은_답_없는_질문이_되고_답하면_풀린다(self):
        self.write_old(stopped="레포의 승인 규칙이 병합에 사람의 확인을 요구한다")
        out = job(self.cwd, "show").stdout.splitlines()
        self.assertTrue(out[0].startswith("상태: 멈춤"), out[0])
        self.assertIn("1. 레포의 승인 규칙이 병합에 사람의 확인을 요구한다", out)
        self.assertIn("레포의 승인 규칙", job(self.cwd, "check").stdout)
        r = job(self.cwd, "answered", "1", "사용자가 확인했다. 병합해도 된다")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("레포의 승인 규칙", job(self.cwd, "check").stdout)
        with open(state_file(self.cwd), encoding="utf-8") as f:
            self.assertNotIn("stopped", json.load(f))

    def test_질문_없이_한쪽_문만_있는_옛_기록도_막는다(self):
        self.complete()
        with open(state_file(self.cwd), encoding="utf-8") as f:
            state = json.load(f)
        state["door"] = {"kind": "one-way", "why": "저장 형식을 바꾼다"}
        with open(state_file(self.cwd), "w", encoding="utf-8") as f:
            json.dump(state, f)
        self.assertEqual(self.check().returncode, 1)
        self.assertIn("병합해도 되는가", self.check().stdout)
        self.assertEqual(self.gate()["permissionDecision"], "deny")


class StopQuestionTest(Base):
    def test_멈춤_질문이_남으면_병합을_막고_답하면_통과한다(self):
        self.complete()
        r = job(self.cwd, "ask", "--stop", "보안 문제: 토큰이 로그에 찍힌다. 고칠까")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(job(self.cwd, "show").stdout.startswith("상태: 멈춤"))
        self.assertEqual(self.check().returncode, 1)
        out = self.gate()
        self.assertEqual(out["permissionDecision"], "deny")
        self.assertIn("토큰이 로그에 찍힌다", out["permissionDecisionReason"])
        self.assertEqual(job(self.cwd, "answered", "1", "고치지 않아도 된다").returncode, 0)
        self.assertEqual(self.check().returncode, 0, self.check().stdout)
        self.assertIsNone(self.gate())

    def test_멈추지_않는_질문도_답이_없으면_병합을_막는다(self):
        self.complete()
        job(self.cwd, "ask", "A 와 B 중 무엇으로 할까")
        self.assertEqual(self.check().returncode, 1)
        self.assertEqual(self.gate()["permissionDecision"], "deny")

    def test_기록이_없어도_멈춤_질문을_남기고_다시_딴_뒤의_start_가_덮는다(self):
        r = job(self.cwd, "ask", "--stop", "다른 PR 위에 딴 브랜치라 시작하지 못했다")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(job(self.cwd, "show").stdout.startswith("상태: 멈춤"))
        self.assertEqual(job(self.cwd, "start", "--base=main", "작업").returncode, 0)
        self.assertEqual(job(self.cwd, "show").stdout.splitlines()[0], "상태: 진행 중")


class DoorTest(Base):
    def test_한쪽_문은_병합해도_되는가를_묻고_답하면_통과한다(self):
        self.complete()
        r = job(self.cwd, "door", "one-way", "저장 형식을 바꾼다. 옛 기록은 읽지 못한다")
        self.assertEqual(r.returncode, 0, r.stderr)
        show = job(self.cwd, "show").stdout
        self.assertIn("병합해도 되는가", show)
        self.assertEqual(self.check().returncode, 1)
        self.assertEqual(self.gate()["permissionDecision"], "deny")
        self.assertEqual(job(self.cwd, "answered", "1", "병합해도 된다").returncode, 0)
        self.assertEqual(self.check().returncode, 0, self.check().stdout)
        self.assertIsNone(self.gate())

    def test_양쪽_문으로_바꾸면_그_질문이_닫힌다(self):
        self.complete()
        job(self.cwd, "door", "one-way", "저장 형식을 바꾼다")
        self.assertEqual(self.check().returncode, 1)
        self.assertEqual(job(self.cwd, "door", "two-way", "옛 기록도 읽는다. revert 로 돌아간다").returncode, 0)
        self.assertEqual(self.check().returncode, 0, self.check().stdout)
        self.assertNotIn("답을 받지 못한 질문", job(self.cwd, "show").stdout)


class HumanTriedTest(Base):
    """tester 가 띄울 수 없으면 사람에게 써 봐 달라고 묻고, 받은 답을 써 보기로 남긴다."""

    def test_파일_없는_써_보기는_답을_받은_질문을_가리킬_때만_받는다(self):
        self.assertEqual(job(self.cwd, "start", "--base=main", "작업").returncode, 0)
        r = job(self.cwd, "tried", "사람이 앱에서 눌러 봤다")
        self.assertNotEqual(r.returncode, 0)
        job(self.cwd, "ask", "--stop", "macOS 앱을 띄울 수 없다. 설정 화면을 눌러 보고 결과를 알려 달라")
        r = job(self.cwd, "tried", "사람이 앱에서 눌러 봤다", "--from=1")
        self.assertNotEqual(r.returncode, 0)  # 아직 답이 없다
        for bad in ("--from=2", "--from=x", "--from=²"):
            r = job(self.cwd, "tried", "x", bad)
            self.assertNotEqual(r.returncode, 0, bad)
            self.assertNotIn("Traceback", r.stderr, bad)
        job(self.cwd, "answered", "1", "설정 화면이 열리고 저장된다")
        r = job(self.cwd, "tried", "사람이 앱에서 설정 화면을 눌러 봤다: 열리고 저장된다", "--from=1")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("사람이 앱에서 설정 화면", job(self.cwd, "show").stdout)

    def test_사람이_써_본_기록도_커밋이_바뀌면_낡는다(self):
        self.complete()
        job(self.cwd, "drop", "--tried")
        job(self.cwd, "ask", "--stop", "써 봐 달라")
        job(self.cwd, "answered", "1", "된다")
        job(self.cwd, "tried", "사람이 써 봤다", "--from=1")
        self.assertEqual(self.check().returncode, 0, self.check().stdout)
        commit_file(self.cwd, "more.txt", "x\n")
        self.assertIn("직접 써 보기: 낡은 기록", self.check().stdout)


class PermissionTest(Base):
    def ask(self, cwd=None):
        payload = {"hook_event_name": "PermissionRequest", "tool_name": "Bash", "cwd": cwd or self.cwd,
                   "tool_input": {"command": "git rebase origin/main"}}
        r = hook(PERMISSION, json.dumps(payload))
        return json.loads(r.stdout)["hookSpecificOutput"] if r.stdout.strip() else None

    def test_병합된_기록이_있는_워크트리에서도_거부한다(self):
        job(self.cwd, "start", "--base=main", "작업")
        self.assertEqual(job(self.cwd, "merged", "abc1234").returncode, 0)
        self.assertEqual(self.ask()["decision"]["behavior"], "deny")


LAUNCHED = "를 담은 경로의 삭제"  # (가) 세션을 띄운 폴더를 담은 경로
JOB_RECORD = "job 기록이 있는 세션의 현재 워크트리"  # (나)
UNKNOWN_LAUNCH = "세션을 띄운 폴더(CLAUDE_PROJECT_DIR)를 몰라"  # CLAUDE_PROJECT_DIR 가 없을 때의 옛 규칙


class SelfWorktreeTest(unittest.TestCase):
    """세션을 띄운 폴더(CLAUDE_PROJECT_DIR)를 담은 경로와, 세션의 현재 폴더가 든 job 기록 있는 워크트리의 삭제만 막는다.
    CLAUDE_PROJECT_DIR 가 없으면 세션의 현재 폴더가 든 워크트리의 삭제를 모두 막는다."""

    def setUp(self):
        self.repo = git_repo()
        self.addCleanup(self.repo.cleanup)
        self.main = os.path.realpath(self.repo.name)
        commit_file(self.main, "a.txt", "a\n", "처음")
        self.wt = os.path.join(self.main, ".claude", "worktrees", "x")
        subprocess.run(["git", "worktree", "add", "-q", "-b", "feat/x", self.wt], cwd=self.main, check=True)
        os.makedirs(os.path.join(self.wt, "build"))
        scratch = git_repo()  # job 기록 없는 시험용 레포. OS 임시 폴더 아래에 있다
        self.addCleanup(scratch.cleanup)
        self.scratch = os.path.realpath(scratch.name)

    def run_hook(self, command, cwd, launch=None):
        """launch 는 세션을 띄운 폴더(CLAUDE_PROJECT_DIR). None 이면 그 변수를 주지 않는다."""
        env = dict(os.environ)
        if launch is not None:
            env["CLAUDE_PROJECT_DIR"] = launch
        payload = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "cwd": cwd, "tool_input": {"command": command}}
        r = hook(DESTRUCTIVE, json.dumps(payload), env=env)
        return json.loads(r.stdout)["hookSpecificOutput"] if r.stdout.strip() else None

    def assertDenied(self, command, cwd, launch, why):
        """why 는 막은 규칙을 가리는 거부 글 조각이다."""
        out = self.run_hook(command, cwd, launch)
        self.assertIsNotNone(out, (command, cwd, launch))
        self.assertEqual(out["permissionDecision"], "deny", command)
        self.assertIn(why, out["permissionDecisionReason"], command)

    def write_job_record(self, worktree, text="{}"):
        """job 기록 파일만 둔다. 훅은 파일이 있는지만 보고 내용은 읽지 않는다."""
        gitdir = subprocess.run(["git", "rev-parse", "--absolute-git-dir"], cwd=worktree, capture_output=True,
                                text=True, check=True).stdout.strip()
        with open(os.path.join(gitdir, "fade-job.json"), "w", encoding="utf-8") as f:
            f.write(text)

    def self_removals(self):
        """세션의 현재 폴더가 든 워크트리(self.wt)를 지우는 명령과 그때의 현재 폴더."""
        sub = os.path.join(self.wt, "build")
        return (("git worktree remove %s" % self.wt, self.wt),
                ("git -C %s worktree remove --force %s" % (self.main, self.wt), self.wt),
                ("cd %s && git worktree remove .claude/worktrees/x" % self.main, self.wt),
                ("rm -rf %s" % self.wt, self.wt),
                ("rm -rf .", self.wt),
                ("rm -r ../x", self.wt),
                ("rm -rf ../../../worktrees", sub),
                ("rm -rf %s" % self.wt, sub))

    def test_세션을_띄운_워크트리를_지우는_명령을_막는다(self):
        for command, cwd in self.self_removals():
            self.assertDenied(command, cwd, self.wt, LAUNCHED)

    def test_세션을_띄운_폴더나_그것을_담은_폴더의_삭제는_현재_폴더가_어디든_막는다(self):
        for cwd in (self.main, self.wt, self.scratch):
            for command in ("rm -rf %s" % self.main, "rm -rf %s" % os.path.dirname(self.main),
                            "cd %s && rm -rf *" % self.main, "cd %s && rm -rf ." % self.main):
                self.assertDenied(command, cwd, self.main, LAUNCHED)
        self.assertDenied("rm -rf *", self.main, self.main, LAUNCHED)
        self.assertDenied("git worktree remove %s" % self.wt, self.main, self.wt, LAUNCHED)

    def test_세션을_띄운_폴더가_git_레포가_아니어도_막는다(self):
        plain = tempfile.TemporaryDirectory()
        self.addCleanup(plain.cleanup)
        launch = os.path.realpath(plain.name)
        self.assertDenied("rm -rf %s" % launch, self.scratch, launch, LAUNCHED)
        self.assertDenied("rm -rf .", launch, launch, LAUNCHED)

    def test_job_기록_없는_시험용_레포는_현재_폴더라도_지울_수_있다(self):
        sub = os.path.join(self.scratch, "ig")
        os.makedirs(sub)
        for command, cwd in (("rm -rf %s" % self.scratch, self.scratch),
                             ("rm -rf .", self.scratch),
                             ("rm -rf %s" % self.scratch, sub),
                             ("cd %s && rm -rf %s" % (self.main, self.scratch), self.scratch),
                             ("cd %s && rm -rf ig && mkdir ig && cd ig && git init -q" % self.scratch, sub)):
            self.assertIsNone(self.run_hook(command, cwd, launch=self.main), command)

    def test_job_기록_없는_워크트리는_현재_폴더라도_다른_폴더에서_띄운_세션이_지울_수_있다(self):
        for command, cwd in self.self_removals():
            self.assertIsNone(self.run_hook(command, cwd, launch=self.main), command)

    def test_현재_폴더가_든_워크트리에_job_기록이_있으면_막는다(self):
        self.write_job_record(self.wt, "깨진 JSON")  # 내용은 보지 않는다
        for command, cwd in self.self_removals():
            self.assertDenied(command, cwd, self.main, JOB_RECORD)

    def test_다른_워크트리의_job_기록은_보지_않는다(self):
        self.write_job_record(self.wt)
        self.assertIsNone(self.run_hook("rm -rf %s" % self.scratch, self.scratch, launch=self.main))

    def test_세션을_띄운_폴더를_모르면_현재_폴더가_든_워크트리의_삭제를_막는다(self):
        for launch in (None, ""):
            for command, cwd in self.self_removals():
                self.assertDenied(command, cwd, launch, UNKNOWN_LAUNCH)
            self.assertDenied("rm -rf %s" % self.scratch, self.scratch, launch, UNKNOWN_LAUNCH)

    def test_다른_폴더에서_하는_정리와_워크트리_안의_지우기는_막지_않는다(self):
        for launch in (None, self.main):
            for command, cwd in (("git worktree remove %s" % self.wt, self.main),
                                 ("rm -rf .claude/worktrees/x", self.main),
                                 ("rm -rf build", self.wt),
                                 ("rm -rf %s/build" % self.wt, self.wt),
                                 ("git worktree list", self.wt)):
                self.assertIsNone(self.run_hook(command, cwd, launch=launch), (command, launch))


if __name__ == "__main__":
    unittest.main()
