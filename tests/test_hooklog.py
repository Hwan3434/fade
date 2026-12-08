"""hooklog: 세션 기록 파일에서 fade 훅이 막거나 확인을 내거나 죽은 일만 뽑는다."""
import datetime
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest

from helpers import HOOKLOG, ROOT

SCRIPT = os.path.join(ROOT, "skills", "hooklog", "hooklog.py")
OLD_SKILL = "/fade:" + "disp" "atch"  # 지운 스킬 이름. 레포 전체 검사에 걸리지 않게 나눠 쓴다
OLD_PERMISSION = "사람" " 없는 fade job 이라 승인을 기다리지 않고 거부했다: Bash `git clean -n`"  # 옛 permission_gate 문구

DESTRUCTIVE = "fade 가 되돌릴 수 없는 명령을 막았다: 세션의 현재 폴더가 든 워크트리의 삭제 (`rm -rf x`). 형태를 바꿔 다시 시도하지 않는다."
ASK = ("`git rebase main` 는 ~/.claude/settings.json 의 permissions.ask `Bash(git rebase:*)` 에 걸린다. "
       "git 의 전역 옵션이나 옵션 순서를 바꿔도 같은 명령이다.")
PERMISSION = "fade job 이라 승인을 기다리지 않고 거부했다: Bash `git rebase main`. 형태를 바꿔 다시 시도하지 않는다."
NOTE = "fade 리뷰 훅이 판정하지 못했다. 막지 않는다: 세션 기록 파일이 없다: x"


def stamp(n):
    return "2026-12-07T10:%02d:00.000Z" % n


class Session:
    """세션 기록 파일 한 개의 줄을 쌓는다."""

    def __init__(self):
        self.lines = []
        self.n = 0

    def raw(self, text):
        self.lines.append(text)

    def add(self, entry, blob=False):
        self.n += 1
        if blob:
            entry = dict(entry, type="api-request-blob")
        else:
            entry = dict(entry, timestamp=stamp(self.n), cwd="/w", sessionId="s1", version="2.1.337")
        self.lines.append(json.dumps(entry, ensure_ascii=False))
        return len(self.lines)

    def use(self, tid, command):
        return self.add({"type": "assistant", "message": {"role": "assistant", "content": [
            {"type": "tool_use", "id": tid, "name": "Bash", "input": {"command": command}}]}})

    def result(self, tid, text, error=True, blob=False):
        return self.add({"type": "user", "message": {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": tid, "content": text, "is_error": error}]}}, blob)

    def attach(self, attachment):
        return self.add({"type": "attachment", "attachment": attachment})

    def say(self, text):
        return self.add({"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": text}]}})

    def hook_deny(self, tid, command, reason, tool="Bash"):
        self.use(tid, command)
        line = self.result(tid, "PreToolUse:%s hook error: %s" % (tool, reason))
        self.result(tid, "PreToolUse:%s hook error: %s" % (tool, reason), blob=True)
        return line

    def crash(self, tid, stderr, hook="PreToolUse:Bash"):
        return self.attach({"type": "hook_success", "hookName": hook, "toolUseID": tid, "hookEvent": "PreToolUse",
                            "content": "", "stdout": "", "stderr": stderr, "exitCode": 0})

    def ask(self, tid, reason, hook="PreToolUse:Bash"):
        out = json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "ask",
                                                 "permissionDecisionReason": reason}}, ensure_ascii=False)
        return self.attach({"type": "hook_success", "hookName": hook, "toolUseID": tid, "hookEvent": "PreToolUse",
                            "content": "", "stdout": out, "stderr": "", "exitCode": 0})

    def write(self, path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write("\n".join(self.lines) + "\n")


class Base(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.home = os.path.realpath(d.name)
        self.config = os.path.join(self.home, "cfg")
        self.mark = os.path.join(self.home, "mark")
        self.env = dict(os.environ, HOME=self.home, CLAUDE_CONFIG_DIR=self.config, FADE_HOOKLOG_MARK=self.mark)

    def session(self, name="s1", project="-w"):
        return os.path.join(self.config, "projects", project, name + ".jsonl")

    def run_log(self, *args, env=None):
        return subprocess.run([sys.executable, HOOKLOG] + list(args), capture_output=True, text=True,
                              env=env or self.env)

    def canary(self, env=None):
        """스킬처럼 `hooklog.py canary` 로 표지를 받는다. (표지, 돌릴 명령)."""
        r = self.run_log("canary", env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        command = r.stdout.strip()
        self.assertRegex(command, r"^FADE_HOOKLOG_CANARY=\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z cat$")
        return command.split("=", 1)[1].split()[0], command

    def blocked(self, command, prefix="PreToolUse:Bash hook error: ", name="canary", env=None, when=None):
        """명령을 지금 stdin_gate 에 넣어 나온 거부 글로, 그 명령이 막힌 세션 기록을 지금 시각으로 쓴다."""
        r = subprocess.run([sys.executable, os.path.join(ROOT, "hooks", "stdin_gate.py")], capture_output=True, text=True,
                           input=json.dumps({"tool_name": "Bash", "tool_input": {"command": command}}))
        reason = json.loads(r.stdout)["hookSpecificOutput"]["permissionDecisionReason"]
        when = when or datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
        tid = "c-" + when
        lines = [{"type": "assistant", "timestamp": when, "message": {"content": [
                     {"type": "tool_use", "id": tid, "name": "Bash", "input": {"command": command}}]}},
                 {"type": "user", "timestamp": when, "message": {"content": [
                     {"type": "tool_result", "tool_use_id": tid, "content": prefix + reason, "is_error": True}]}}]
        root = (env or self.env).get("CLAUDE_CONFIG_DIR") or os.path.join(self.home, ".claude")
        path = os.path.join(root, "projects", "-c", name + ".jsonl")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write("".join(json.dumps(l, ensure_ascii=False) + "\n" for l in lines))

    def scan(self, env=None):
        """스킬의 순서대로 표지를 받고, 카나리아가 막힌 기록을 남기고, 그 표지로 훑는다."""
        mark, command = self.canary(env=env)
        self.blocked(command, env=env)
        return self.run_log(mark, env=env)

    def events(self, env=None):
        r = self.scan(env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        return [json.loads(l) for l in r.stdout.splitlines() if l.startswith("{")]

    def assertStopped(self, r, *said):
        """멈춤: 0 이 아닌 코드, 「없다」도 일도 표시 명령도 내지 않고, 알아보지 못했다는 뜻과 못 찾은 것을 알린다."""
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertEqual(r.stdout, "")
        self.assertIn("세션 기록 모양을 알아보지 못했다", r.stderr)
        self.assertNotIn("없다", r.stderr)
        for s in said:
            self.assertIn(s, r.stderr)


class FindTest(Base):
    def test_PreToolUse_거부는_사용자_줄과_blob_줄을_합쳐_한_번_낸다(self):
        s = Session()
        s.say("앞의 말")
        s.use("t0", "ls")
        line = s.hook_deny("t1", "rm -rf x", DESTRUCTIVE)
        s.say("막혔으니 다른 길로 간다")
        s.write(self.session())
        found = self.events()
        self.assertEqual(len(found), 1, found)
        e = found[0]
        self.assertEqual((e["kind"], e["hook"], e["command"], e["line"]), ("거부", "destructive_gate", "rm -rf x", line))
        self.assertEqual(e["time"], stamp(4))
        self.assertEqual(e["version"], "2.1.337")
        self.assertTrue(e["reason"].startswith("fade 가 되돌릴 수 없는 명령을 막았다"), e["reason"])
        self.assertEqual(e["file"], "~/cfg/projects/-w/s1.jsonl")
        self.assertEqual(e["before"], "ls")
        self.assertIn("다른 길로 간다", e["after"])

    def test_blob_줄이_사용자_줄보다_앞에_있어도_한_번이고_시각은_사용자_줄의_것이다(self):
        s = Session()
        s.use("t1", "git rebase main")
        s.result("t1", "PreToolUse:Bash hook error: fade job 이라 확인을 기다리지 않고 거부했다: " + ASK, blob=True)
        line = s.result("t1", "PreToolUse:Bash hook error: fade job 이라 확인을 기다리지 않고 거부했다: " + ASK)
        s.write(self.session())
        found = self.events()
        self.assertEqual([(e["hook"], e["line"]) for e in found], [("ask_gate", line)])

    def test_확인을_낸_것(self):
        s = Session()
        s.use("t1", "git rebase main")
        line = s.ask("t1", ASK)
        s.write(self.session())
        found = self.events()
        self.assertEqual([(e["kind"], e["hook"], e["line"], e["command"]) for e in found],
                         [("확인", "ask_gate", line, "git rebase main")])

    def test_승인_창_훅의_거부는_attachment_와_tool_result_를_합쳐_한_번이다(self):
        s = Session()
        s.use("t1", "git rebase main")
        line = s.attach({"type": "hook_permission_decision", "decision": "deny", "toolUseID": "t1",
                         "hookEvent": "PermissionRequest"})
        s.result("t1", PERMISSION)
        s.result("t1", PERMISSION, blob=True)
        s.write(self.session())
        found = self.events()
        self.assertEqual(len(found), 1, found)
        e = found[0]
        self.assertEqual((e["kind"], e["hook"], e["line"], e["command"]), ("승인 거부", "permission_gate", line, "git rebase main"))
        self.assertTrue(e["reason"].startswith("fade job 이라 승인을"), e["reason"])

    def test_훅이_except_에서_죽은_것은_훅마다_낸다(self):
        s = Session()
        s.use("t1", 'echo "x')
        a = s.crash("t1", "fade merge_gate: No closing quotation\n")
        b = s.crash("t1", "fade destructive_gate: No closing quotation\n")
        s.write(self.session())
        found = self.events()
        self.assertEqual(sorted((e["kind"], e["hook"], e["line"]) for e in found),
                         [("죽음", "destructive_gate", b), ("죽음", "merge_gate", a)])
        self.assertIn("No closing quotation", found[0]["reason"])
        self.assertEqual(found[0]["command"], 'echo "x')

    def test_리뷰_훅의_판정하지_못했다_알림은_한_번이다(self):
        s = Session()
        s.use("t1", "job.py review")
        line = s.attach({"type": "hook_system_message", "content": NOTE, "hookName": "PreToolUse:Bash", "toolUseID": "t1",
                         "hookEvent": "PreToolUse"})
        s.attach({"type": "hook_additional_context", "content": [NOTE], "hookName": "PreToolUse:Bash", "toolUseID": "t1",
                  "hookEvent": "PreToolUse"})
        s.write(self.session())
        found = self.events()
        self.assertEqual([(e["kind"], e["hook"], e["line"]) for e in found], [("죽음", "review_gate", line)])

    def test_except_전에_죽은_fade_훅(self):
        s = Session()
        s.use("t1", "ls")
        line = s.attach({"type": "hook_non_blocking_error", "hookName": "PreToolUse:Bash", "toolUseID": "t1",
                         "hookEvent": "PreToolUse", "stderr": "Failed with non-blocking status code: Traceback "
                         "(most recent call last):\n  File \"/p/plugins/cache/fade/fade/abc/hooks/stdin_gate.py\", "
                         "line 3, in <module>\nSyntaxError: x"})
        s.write(self.session())
        found = self.events()
        self.assertEqual([(e["kind"], e["hook"], e["line"]) for e in found], [("죽음", "stdin_gate", line)])

    def test_하위_에이전트_기록도_읽는다(self):
        s = Session()
        s.hook_deny("t1", "git stash push -m x", "fade job 이 도는 워크트리라 stash 를 새로 만드는 명령을 막았다(`git stash push -m x`).")
        s.write(os.path.join(self.config, "projects", "-w", "s1", "subagents", "agent-a.jsonl"))
        found = self.events()
        self.assertEqual([(e["hook"], e["file"]) for e in found], [("stash_gate", "~/cfg/projects/-w/s1/subagents/agent-a.jsonl")])

    def test_다른_리뷰_거부와_병합_거부와_stdin_거부도_가린다(self):
        s = Session()
        s.hook_deny("t1", "job.py review", "버그 축 리뷰가 bug.patch(9줄)를 다 읽지 않았다. x")
        s.hook_deny("t2", "gh pr merge 1", "fade job 의 병합 조건이 채워지지 않았다.\n- 리뷰: 기록이 없다")
        s.hook_deny("t3", "cat > a", "fade 가 입력 없는 cat 을 막았다(`cat > a`). x")
        s.hook_deny("t4", "job.py review", "앞 리뷰 뒤의 세션 기록에 버그 축 리뷰어 `fade:bug-reviewer` 를 부른 흔적이 없다. x")
        s.hook_deny("t5", "git commit", "`git commit` 는 ~/.claude/settings.json 의 permissions.deny `Bash(git commit:*)` 에 "
                    "걸린다. git 의 전역 옵션이나 옵션 순서를 바꿔도 같은 명령이다. 형태를 바꿔 다시 시도하지 않는다.")
        s.hook_deny("t6", "gh pr merge 1 'x", "fade 병합 훅이 이 명령 줄을 해석하지 못했다. x")
        s.hook_deny("t7", "gh pr create", "fade job: 이 작업의 HEAD 가 origin/main 와 충돌한다(a.py). x")
        s.hook_deny("t9", "job.py review", "bug.patch 가 이 커밋(abc)에서 만든 것이 아니다. `job.py review-files <base>` 로 다시 "
                    "만들고, `fade:bug-reviewer` 가 x")
        s.hook_deny("t10", "job.py review", "앞 리뷰 뒤에 `fade:bug-reviewer` 를 부른 흔적(오류 아닌 Agent 호출 2개)은 있는데 그 "
                    "리뷰어 기록을 못 찾았다. x")
        s.write(self.session())
        self.assertEqual([e["hook"] for e in self.events()], ["review_gate", "merge_gate", "stdin_gate", "review_gate",
                                                               "ask_gate", "merge_gate", "merge_gate", "review_gate",
                                                               "review_gate"])


class NotFadeTest(Base):
    def test_fade_가_아닌_훅과_옛_문구와_도구_출력은_내지_않는다(self):
        s = Session()
        s.hook_deny("t1", "repl", "레딧 검색은 repl 로 긁지 않는다.", tool="mcp__aside__repl")
        s.hook_deny("t2", "touch a", "권한 거절이 아니라 작업 경로 규칙이다. 프로젝트를 바꾸는 일은 %s 로 맡긴다." % OLD_SKILL,
                    tool="Write")
        s.use("t3", "a")
        s.attach({"type": "hook_non_blocking_error", "hookName": "PreToolUse:Edit", "toolUseID": "t3",
                  "hookEvent": "PreToolUse", "stderr": "Failed with non-blocking status code: Traceback:\n  File "
                  "\"%s/workspace/.claude/hooks/lead_guard.py\", line 2" % self.home})
        s.use("t4", "git clean -n")
        s.attach({"type": "hook_permission_decision", "decision": "deny", "toolUseID": "t4", "hookEvent": "PermissionRequest"})
        s.result("t4", OLD_PERMISSION)
        s.use("t5", "edit")
        s.ask("t5", "리드가 workspace 밖 파일을 고치려 한다", hook="PreToolUse:Edit")
        s.use("t6", "grep -r hook ~/.claude/projects")
        s.result("t6", "PreToolUse:Bash hook error: " + DESTRUCTIVE, error=False)
        s.hook_deny("t7", "job.py review", "bug.patch 가 이 커밋(e35db2a)에서 만든 것이 아니다. `job.py review-files <base>` "
                    "로 다시 만들고, code-review 로 `.fade-review/bug.patch` 를 끝까지 읽은 뒤 남긴다")
        s.use("t8", "x")
        s.crash("t8", "fade lead_guard: 옛 훅\n")
        s.crash("t8", "other hook: fade merge_gate: x\n")
        s.use("t9", "y")
        s.attach({"type": "hook_non_blocking_error", "hookName": "PreToolUse:Bash", "toolUseID": "t9",
                  "hookEvent": "PreToolUse", "stderr": "Failed with non-blocking status code: Traceback:\n  File "
                  "\"%s/workspace/.claude/hooks/destructive_gate.py\", line 2" % self.home})  # fade 와 이름만 같은 사용자 훅
        s.attach({"type": "hook_system_message", "content": "Tip: Run /ultrareview", "hookName": "PostToolUse:Bash",
                  "toolUseID": "t8", "hookEvent": "PostToolUse"})
        s.write(self.session())
        r = self.scan()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual([l for l in r.stdout.splitlines() if l.startswith("{")], [])


class MarkTest(Base):
    def write_two(self):
        s = Session()
        s.hook_deny("t1", "rm -rf a", DESTRUCTIVE)  # 시각 2
        s.hook_deny("t2", "rm -rf b", DESTRUCTIVE)  # 시각 5
        s.write(self.session())

    def test_표시가_없으면_모두_낸다(self):
        self.write_two()
        self.assertEqual([e["command"] for e in self.events()], ["rm -rf a", "rm -rf b"])
        self.assertFalse(os.path.exists(self.mark))  # 훑기만으로는 표시를 옮기지 않는다

    def test_표시보다_앞선_일은_내지_않는다(self):
        self.write_two()
        r = self.run_log("mark", stamp(3))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual([e["command"] for e in self.events()], ["rm -rf b"])

    def test_훑기는_옮길_시각을_알리고_그_시각으로_옮기면_다음에_나오지_않는다(self):
        self.write_two()
        out = self.scan().stdout
        self.assertIn("hooklog.py mark ", out)
        when = out.split("hooklog.py mark ")[-1].split()[0]
        self.assertEqual(self.run_log("mark", when).returncode, 0)
        r = self.scan()
        self.assertEqual([l for l in r.stdout.splitlines() if l.startswith("{")], [])

    def test_mark_는_시각_꼴이_아니면_거부한다(self):
        # 밀리초가 없으면 줄의 시각(…00.500Z)과 글자로 견줄 때 '.' 이 'Z' 보다 앞서 표시 뒤의 일을 뺀다
        for bad in ("어제", "2026-12-07T10:00:00Z", "2026-12-07"):
            r = self.run_log("mark", bad)
            self.assertNotEqual(r.returncode, 0, bad)
            self.assertFalse(os.path.exists(self.mark), bad)

    def test_알린_표시_시각_뒤의_일은_이번에_내지_않는다(self):
        # 훑는 사이 다른 세션에서 난 일은 알린 시각 뒤라, 그 시각으로 옮겨도 다음 훑기에 다시 나온다. 이번에는 내지 않는다
        s = Session()
        s.use("t1", "rm -rf a")
        s.raw(json.dumps({"type": "user", "timestamp": "2999-01-01T00:00:00.000Z", "message": {"content": [
            {"type": "tool_result", "tool_use_id": "t1", "content": "PreToolUse:Bash hook error: " + DESTRUCTIVE,
             "is_error": True}]}}, ensure_ascii=False))
        s.write(self.session())
        self.assertEqual(self.events(), [])

    def test_표시_파일_기본_자리는_홈의_claude_fade_아래다(self):
        env = dict(self.env)
        del env["FADE_HOOKLOG_MARK"]
        self.assertEqual(self.run_log("mark", stamp(1), env=env).returncode, 0)
        self.assertTrue(os.path.isfile(os.path.join(self.home, ".claude", "fade", "hooklog-mark")))


class OutputTest(Base):
    def test_홈_경로는_물결표로_토큰은_가린다(self):
        s = Session()
        token = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.abcdefghijk"
        s.hook_deny("t1", "rm -rf %s/proj && curl -H 'Authorization: Bearer abcdefghijklmnopqrstuvwxyz' %s"
                    % (self.home, token), DESTRUCTIVE)
        s.write(self.session())
        r = self.scan()
        self.assertNotIn(self.home, r.stdout)
        self.assertNotIn(token, r.stdout)
        self.assertNotIn("abcdefghijklmnopqrstuvwxyz", r.stdout)
        self.assertIn("rm -rf ~/proj", self.events()[0]["command"])

    def test_카나리아_말고_낼_일이_없으면_없다고_알리고_0_으로_끝난다(self):
        s = Session()
        s.say("아무 일 없음")
        s.write(self.session())
        r = self.scan()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("없다", r.stdout)
        self.assertIn("hooklog.py mark ", r.stdout)

    def test_세션_기록_폴더가_없으면_멈춘다(self):
        # 카나리아를 돌렸는데 기록 폴더가 없으면 세션 기록 자리가 바뀐 것이다
        self.assertStopped(self.run_log(self.canary()[0]))


class CanaryTest(Base):
    """카나리아(이번 실행의 표지를 단 막히는 cat)가 막힌 기록을 찾아야 「없다」와 표시 명령을 낸다."""

    def test_카나리아는_일_목록과_개수에_넣지_않는다(self):
        s = Session()
        s.hook_deny("t1", "rm -rf a", DESTRUCTIVE)
        s.write(self.session())
        self.blocked("FADE_HOOKLOG_CANARY=2026-12-08T00:00:00.000Z cat", name="old")  # 표시를 옮기지 않은 앞선 실행의 것
        r = self.scan()
        self.assertEqual(r.returncode, 0, r.stderr)
        found = [json.loads(l) for l in r.stdout.splitlines() if l.startswith("{")]
        self.assertEqual([e["command"] for e in found], ["rm -rf a"])
        self.assertIn("일: 1개", r.stdout)
        self.assertIn("hooklog.py mark ", r.stdout)

    def test_카나리아를_돌리지_않고_훑으면_멈춘다(self):
        s = Session()
        s.say("아무 일 없음")
        s.write(self.session())
        mark, command = self.canary()
        self.assertStopped(self.run_log(mark), command)

    def test_표지_없이_훑으면_멈춘다(self):
        s = Session()
        s.hook_deny("t1", "rm -rf a", DESTRUCTIVE)
        s.write(self.session())
        self.blocked(self.canary()[1])
        self.assertStopped(self.run_log(), "hooklog.py canary")

    def test_거부_글_머리가_바뀐_기록이면_멈춘다(self):
        mark, command = self.canary()
        self.blocked(command, prefix="PreToolUse:Bash hook blocked: ")
        self.assertStopped(self.run_log(mark), command)

    def test_앞선_실행의_카나리아로는_통과하지_않는다(self):
        old, command = self.canary()
        self.blocked(command)
        mark = self.canary()[0]
        self.assertGreater(mark, old)
        self.assertStopped(self.run_log(mark), "FADE_HOOKLOG_CANARY=%s cat" % mark)

    def test_하위_에이전트가_돌린_카나리아도_찾는다(self):
        mark, command = self.canary()
        self.blocked(command, name=os.path.join("s1", "subagents", "agent-a"))
        r = self.run_log(mark)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("없다", r.stdout)

    def test_모르는_훅_attachment_종류가_있으면_그_이름을_알리고_멈춘다(self):
        s = Session()
        s.use("t1", "ls")
        s.attach({"type": "hook_blocking_error", "hookName": "PreToolUse:Bash", "toolUseID": "t1", "hookEvent": "PreToolUse",
                  "blockingError": "x"})
        s.write(self.session())
        self.assertStopped(self.scan(), "hook_blocking_error")

    def test_표시_앞의_모르는_종류는_보지_않는다(self):
        s = Session()
        s.attach({"type": "hook_blocking_error", "toolUseID": "t1"})  # 시각 1
        s.hook_deny("t2", "rm -rf b", DESTRUCTIVE)
        s.write(self.session())
        self.assertEqual(self.run_log("mark", stamp(1)).returncode, 0)
        self.assertEqual([e["command"] for e in self.events()], ["rm -rf b"])

    def test_알려진_훅_attachment_종류는_멈추지_않는다(self):
        s = Session()
        s.use("t1", "ls")
        for kind in ("hook_success", "hook_additional_context", "hook_system_message", "hook_permission_decision",
                     "hook_non_blocking_error"):
            s.attach({"type": kind, "toolUseID": "t1", "hookName": "PreToolUse:Bash", "content": "", "stderr": ""})
        s.attach({"type": "skill_listing", "content": "hook 아님"})
        s.write(self.session())
        self.assertEqual(self.events(), [])

    def test_깨진_줄은_건너뛴다(self):
        s = Session()
        s.raw('{"type": "user", "message": ')
        s.raw("\xff 깨짐")
        s.raw("null")
        s.raw('{"type": "user", "message": null}')
        for content in ("null", "[null, 3]", "{}"):
            s.raw('{"type": "user", "timestamp": "%s", "message": {"content": [{"type": "tool_result", "tool_use_id": "t0", '
                  '"content": %s, "is_error": true}]}}' % (stamp(0), content))
        s.raw('{"type": "attachment", "timestamp": "%s", "attachment": {"type": "hook_success", "toolUseID": "t0", '
              '"stdout": "[1]", "stderr": null}}' % stamp(0))
        s.hook_deny("t1", "rm -rf a", DESTRUCTIVE)
        s.write(self.session())
        with open(self.session(), "ab") as f:
            f.write(b"\xff\xfe broken\n")
        self.assertEqual([e["command"] for e in self.events()], ["rm -rf a"])

    def test_세션_기록_파일_경로는_열_수_있다(self):
        # Claude 는 프로젝트 폴더 이름을 경로의 글자를 - 로 바꿔 짓는다. 그 안의 홈까지 가리면 파일을 열 수 없다
        project = "".join(c if c.isalnum() else "-" for c in self.home) + "-w"
        s = Session()
        s.hook_deny("t1", "rm -rf a", DESTRUCTIVE)
        s.write(self.session(project=project))
        path = self.events()[0]["file"]
        self.assertTrue(path.startswith("~/"), path)
        self.assertTrue(os.path.isfile(self.home + path[1:]), path)

    def test_CLAUDE_CONFIG_DIR_가_없으면_홈의_claude_를_읽는다(self):
        s = Session()
        s.hook_deny("t1", "rm -rf a", DESTRUCTIVE)
        s.write(os.path.join(self.home, ".claude", "projects", "-w", "s1.jsonl"))
        env = dict(self.env)
        del env["CLAUDE_CONFIG_DIR"]
        self.assertEqual([e["file"] for e in self.events(env=env)], ["~/.claude/projects/-w/s1.jsonl"])


class HeadsTest(unittest.TestCase):
    """가려내는 머리 글은 지금 훅 소스에 글자 그대로 있는 것만 쓴다(옛 문구를 이미 고쳐진 일로 낸다)."""

    def test_머리_글마다_그_훅의_소스에_있다(self):
        spec = importlib.util.spec_from_file_location("hooklog", SCRIPT)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        self.assertTrue(mod.HEADS)
        for hook, kind, parts in mod.HEADS:
            with open(os.path.join(ROOT, "hooks", hook + ".py"), encoding="utf-8") as f:
                source = f.read()
            for part in parts:
                self.assertIn(part, source, (hook, part))


if __name__ == "__main__":
    unittest.main()
