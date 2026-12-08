"""두 Bash 훅(merge_gate, destructive_gate)이 못 읽은 줄과 훅 오류를 한 규칙으로 다룬다.

shlex 가 못 읽은 줄이나 훅이 예상하지 못한 오류로 죽은 줄은, 그 훅의 위험한 낱말이 있으면 거부하고 없으면 아무 판정도
내지 않는다. 병합 훅은 `gh pr merge` 만, 삭제 훅은 나머지를 본다. job 기록과 상관없이 모든 세션에 건다."""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from helpers import DESTRUCTIVE, GATE, ROOT, fake_gh, git_repo, hook, job

sys.path.insert(0, os.path.join(ROOT, "hooks"))
import destructive_gate  # noqa: E402
import merge_gate  # noqa: E402

UNREAD = "이 명령 줄을 읽지 못했다"  # 못 읽은 줄의 거부 글. 평소 거부 글과 가른다

# 이슈 132 의 원래 꼴: 큰따옴표 안 명령 치환 속 따옴표, 백틱 속 따옴표
ISSUE_132 = ('%s; echo "x $(grep -o \'"a":"[^"]*"\' f) y"',
             'echo "$f $(grep -o -m1 \'"entrypoint":"[^"]*"\' "$f")"; %s',
             'echo "`echo \'a"b\'`" && %s')

# 위험한 낱말이 없는 못 읽은 줄과 평범한 줄
PLAIN = ("git add x && git commit -m 'don't'",
         "git commit -m \"$(cat <<'EOF'\nsay \"hi\n\n고친 것을 적는다\nEOF\n)\"",
         'echo "x',
         'echo "a \'b\' c" "it\'s"',
         "git status  # 상태를 본다\nls -la",
         "ls && git log --oneline -3 | tail -1")


class Base(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.home = home.name
        work = tempfile.TemporaryDirectory()  # git 레포가 아니고 job 기록도 없는 폴더
        self.addCleanup(work.cleanup)
        self.cwd = work.name
        fake = tempfile.TemporaryDirectory()  # job 워크트리의 병합 판정이 진짜 gh 로 네트워크를 타지 않게 한다
        self.addCleanup(fake.cleanup)
        fake_gh(fake.name)
        self.env = dict(os.environ, HOME=self.home, CLAUDE_PROJECT_DIR=self.cwd,
                        PATH=fake.name + os.pathsep + os.environ["PATH"])

    def decide(self, path, command, cwd=None, tool="Bash", tool_input=None):
        payload = {"hook_event_name": "PreToolUse", "tool_name": tool, "cwd": cwd or self.cwd,
                   "tool_input": {"command": command} if tool_input is None else tool_input}
        r = hook(path, json.dumps(payload), env=self.env)
        self.assertEqual(r.stderr, "", command)  # 못 읽은 줄은 stderr 없이 거부하거나 넘긴다
        return json.loads(r.stdout)["hookSpecificOutput"] if r.stdout.strip() else None

    def denied(self, path, command, cwd=None):
        out = self.decide(path, command, cwd)
        self.assertIsNotNone(out, command)
        self.assertEqual(out["permissionDecision"], "deny", command)
        return out["permissionDecisionReason"]


class UnreadTest(Base):
    def test_못_읽은_줄에_삭제_낱말이_있으면_삭제_훅만_막는다(self):
        for command in ('rm -rf build; echo "x', "rm -r build && printf $'it\\'s'", 'git worktree remove ../x; echo "x',
                        "git push -f origin feat/x; echo 'x", "dd if=a of=b; echo 'x", "mkfs.ext4 x; echo 'x"):
            self.assertIn(UNREAD, self.denied(DESTRUCTIVE, command), command)
            self.assertIsNone(self.decide(GATE, command), command)

    def test_못_읽은_줄에_병합_낱말이_있으면_job_기록이_없어도_병합_훅만_막는다(self):
        command = 'gh pr merge 3 --squash; echo "x'
        self.assertIn(UNREAD, self.denied(GATE, command))
        self.assertIsNone(self.decide(DESTRUCTIVE, command))

    def test_거부_글은_나눠_다시_쓰고_긴_본문은_Write_로_넘기고_그래도_막히면_멈추라고_알린다(self):
        reason = self.denied(DESTRUCTIVE, 'rm -rf build; echo "x')
        for word in ("나눠", "Write", "멈추고 보고"):
            self.assertIn(word, reason)
        self.assertNotIn("rm -rf", reason)  # 거부 글에는 명령을 담지 않는다

    def test_못_읽은_줄이라도_위험한_낱말이_없으면_두_훅_모두_판정하지_않는다(self):
        for command in PLAIN:
            self.assertIsNone(self.decide(DESTRUCTIVE, command), command)
            self.assertIsNone(self.decide(GATE, command), command)

    def test_이슈_132_꼴과_같은_줄의_홈_삭제를_막는다(self):
        for form in ISSUE_132:
            self.denied(DESTRUCTIVE, form % "rm -rf ~")

    def test_job_워크트리에서_이슈_132_꼴과_같은_줄의_병합을_막는다(self):
        repo = git_repo()
        self.addCleanup(repo.cleanup)
        subprocess.run(["git", "switch", "-q", "-c", "feat/x"], cwd=repo.name, check=True)
        self.assertEqual(job(repo.name, "start", "--base=main", "작업").returncode, 0)
        for form in ISSUE_132:
            self.denied(GATE, form % "gh pr merge 3 --squash", cwd=repo.name)


class WordsTest(unittest.TestCase):
    """낱말은 줄 어디서든 찾되 낱말 경계를 둔다. 두 훅의 낱말은 겹치지 않는다."""

    def test_삭제_훅의_낱말(self):
        for line in ("rm -rf x", "rm -r x", "rm -fR x", "rm --recursive x", "rm -f -r x", "git worktree remove x",
                     "git push -f origin main", "git push --force", "git push --mirror origin", "git push origin +main",
                     "dd if=a of=/dev/disk2", "mkfs.ext4 /dev/x", "sudo mkfs -t ext4 /dev/x", "echo x; rm -rf ~"):
            self.assertTrue(destructive_gate.WORDS.search(line), line)
            self.assertFalse(merge_gate.WORDS.search(line), line)

    def test_병합_훅의_낱말(self):
        for line in ("gh pr merge 3", "gh  pr merge --squash", "cd x && gh pr merge"):
            self.assertTrue(merge_gate.WORDS.search(line), line)
            self.assertFalse(destructive_gate.WORDS.search(line), line)

    def test_위험하지_않은_낱말은_걸리지_않는다(self):
        for line in ("git add x && git commit -m 'don't'", "rm -f x", "git push origin feat/x", "git push -u origin x",
                     "echo address", "gh pr view 3", "gh pr merged", "firm -rf", "xdd x", "git worktree list",
                     "git rm -r --cached build", "date +%Y-mm-dd", "cat /tmp/dd", "ls dd.txt", "echo mkfs-notes.md"):
            self.assertFalse(destructive_gate.WORDS.search(line), line)
            self.assertFalse(merge_gate.WORDS.search(line), line)


class CrashTest(Base):
    """훅이 예상하지 못한 오류로 죽어도 stderr 에 `fade <훅>:` 을 남기고 같은 규칙을 따른다."""

    def call(self, module, broken, command):
        payload = json.dumps({"hook_event_name": "PreToolUse", "tool_name": "Bash", "cwd": self.cwd,
                              "tool_input": {"command": command}})
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(module, broken, side_effect=RuntimeError("일부러 죽인다")), \
                mock.patch.object(sys, "stdin", io.StringIO(payload)), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            module.main()
        return (json.loads(out.getvalue())["hookSpecificOutput"] if out.getvalue().strip() else None), err.getvalue()

    def test_삭제_훅이_죽어도_삭제_낱말이_있으면_막는다(self):
        out, err = self.call(destructive_gate, "problem", "rm -rf build")
        self.assertEqual(out["permissionDecision"], "deny")
        self.assertIn(UNREAD, out["permissionDecisionReason"])
        self.assertIn("fade destructive_gate: 일부러 죽인다", err)

    def test_삭제_훅이_죽어도_낱말이_없으면_판정하지_않는다(self):
        out, err = self.call(destructive_gate, "problem", "ls -la")
        self.assertIsNone(out)
        self.assertIn("fade destructive_gate: 일부러 죽인다", err)

    def test_병합_훅이_죽어도_병합_낱말이_있으면_막는다(self):
        out, err = self.call(merge_gate, "problems", "gh pr merge 3")
        self.assertEqual(out["permissionDecision"], "deny")
        self.assertIn(UNREAD, out["permissionDecisionReason"])
        self.assertIn("fade merge_gate: 일부러 죽인다", err)

    def test_병합_훅이_죽어도_낱말이_없으면_판정하지_않는다(self):
        out, err = self.call(merge_gate, "problems", "rm -rf build")
        self.assertIsNone(out)
        self.assertIn("fade merge_gate: 일부러 죽인다", err)


class EmptyTest(Base):
    def test_빈_명령과_명령_칸이_없는_입력과_Bash_가_아닌_도구는_판정하지_않는다(self):
        for path in (DESTRUCTIVE, GATE):
            self.assertIsNone(self.decide(path, ""))
            self.assertIsNone(self.decide(path, None, tool_input={}))
            self.assertIsNone(self.decide(path, 'rm -rf ~; gh pr merge 3; echo "x', tool="Read"))
            r = hook(path, json.dumps({"hook_event_name": "PreToolUse", "tool_name": "Bash", "cwd": self.cwd}),
                     env=self.env)
            self.assertEqual((r.stdout.strip(), r.stderr), ("", ""), path)


if __name__ == "__main__":
    unittest.main()
