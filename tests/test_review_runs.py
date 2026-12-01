"""버그 축 리뷰어(fade:bug-reviewer)가 실제로 diff 를 읽었을 때만 job.py review 를 받는다(리뷰 훅). 막는 지적 수가 줄면 그 사이 고친 흔적이 있어야 한다."""
import json
import os
import re
import subprocess
import tempfile
import time
import unittest

from helpers import AGENTS, READMES, ROOT, commit_and_switch, commit_file, copied, hook, job, must

REVIEW_GATE = os.path.join(ROOT, "hooks", "review_gate.py")
REVIEWER = "fade:bug-reviewer"


def iso(t):
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(t)) + ".%03dZ" % int((t % 1) * 1000)


def agent_body(name):
    """에이전트 정의의 frontmatter 를 뗀 본문. Claude Code 는 이것을 하위 에이전트 기록의 prompt_snapshot 첫 원소로 남긴다."""
    path = os.path.join(AGENTS, name + ".md")
    if not os.path.isfile(path):
        return "(에이전트 정의 없음: %s)" % path
    with open(path, encoding="utf-8") as f:
        return re.sub(r"\A---\n.*?\n---\n", "", f.read(), flags=re.S).strip()


class Transcript:
    """세션 기록 파일(JSONL)을 꼴만 본떠 쓴다. 하위 에이전트 기록은 <기록 이름>/subagents/agent-<id>.jsonl 에 두고 옆에
    .meta.json 을 둔다. 앱과 CLI 가 같은 자리에 같은 꼴로 남긴다. 다른 것은 Agent 호출의 결과 글과 meta 의 requestShape
    (앱은 background, CLI 는 foreground)다. tool() 과 prompt() 는 path 를 주지 않으면 지금 쓰는 기록(current)에 쓴다."""

    LAUNCHED = {"app": "Async agent launched successfully.\nagentId: %s\nThe agent is working in the background.",
                "cli": "This agent's report was delivered to you as a message from \"%s\" (its SubagentHandback call).\n"
                       "agentId: %s"}

    def __init__(self, folder, name="session"):
        self.path = os.path.join(folder, name + ".jsonl")
        self.sub = os.path.join(folder, name, "subagents")
        self.n = 0
        self.current = self.path
        open(self.path, "w").close()

    def _write(self, path, row):
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")

    def prompt(self, text, path=None):
        self._write(path or self.current, {"type": "user", "timestamp": iso(time.time()),
                                           "message": {"role": "user", "content": [{"type": "text", "text": text}]}})

    def tool(self, name, tool_input, result="ok", error=False, path=None):
        self.n += 1
        tid = "toolu_%d" % self.n
        self._write(path or self.current, {"type": "assistant", "timestamp": iso(time.time()), "message": {
            "role": "assistant", "content": [{"type": "tool_use", "id": tid, "name": name, "input": tool_input}]}})
        self._write(path or self.current, {"type": "user", "timestamp": iso(time.time()), "message": {
            "role": "user", "content": [{"type": "tool_result", "tool_use_id": tid, "content": result, "is_error": error}]}})
        return tid

    def subagent(self, agent, agent_type=None, body=None, tool_use_id=None, shape="app"):
        """하위 에이전트 기록을 만든다. agent_type 이 있으면 옆에 meta.json 을, body 가 있으면 prompt_snapshot 줄을 쓴다."""
        os.makedirs(self.sub, exist_ok=True)
        path = os.path.join(self.sub, "agent-%s.jsonl" % agent)
        open(path, "w").close()
        if agent_type:
            with open(path[:-len(".jsonl")] + ".meta.json", "w", encoding="utf-8") as f:
                json.dump({"agentType": agent_type, "isBuiltIn": False, "description": "리뷰", "toolUseId": tool_use_id,
                           "spawnDepth": 1, "requestShape": "background" if shape == "app" else "foreground",
                           "finished": True}, f, ensure_ascii=False)
        self._write(path, {"type": "user", "timestamp": iso(time.time()), "agentId": agent, "isSidechain": True,
                           "message": {"role": "user", "content": "부르는 쪽이 준 일"}})
        if body is not None:
            self._write(path, {"type": "attachment", "timestamp": iso(time.time()), "agentId": agent, "attachment": {
                "type": "prompt_snapshot", "systemPrompt": [body, "Messages from the agent that launched you", "Notes:"]}})
        return path

    def call(self, subagent_type=REVIEWER, error=False, shape="app", agent="bugrev"):
        """본체 기록에 Agent 호출 하나를 남긴다(하위 기록은 만들지 않는다)."""
        result = "Agent type not found" if error else self.LAUNCHED[shape].replace("%s", agent)
        return self.tool("Agent", {"description": "버그 축 리뷰", "subagent_type": subagent_type, "prompt": "bug.patch"},
                         result=result, error=error, path=self.path)

    def reviewer(self, agent=None, shape="app", meta=True, snapshot=True):
        """본체에서 fade:bug-reviewer 를 부르고 그 하위 기록을 만들어, 뒤의 tool()/prompt() 가 그 기록에 쓰게 한다."""
        agent = agent or "bugrev%d" % (self.n + 1)
        tid = self.call(shape=shape, agent=agent)
        self.current = self.subagent(agent, REVIEWER if meta else None, agent_body("bug-reviewer") if snapshot else None,
                                     tid, shape)
        return self.current


class GateTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # 리뷰 훅은 OS 임시 폴더의 레포(써 보기, 테스트)를 판정하지 않는다. 그래서 이 체크아웃의 git 폴더 안에 레포를 둔다.
        # 레포, 작업 기록, bug.patch 는 한 번 만들고 테스트마다 복사해 쓴다. 테스트가 커밋하고 기록을 바꿔도 원본은 그대로다
        cls.common = subprocess.run(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"], cwd=ROOT,
                                    capture_output=True, text=True).stdout.strip()
        origin = tempfile.TemporaryDirectory(dir=cls.common)
        cls.addClassCleanup(origin.cleanup)
        cls.origin = origin.name
        subprocess.run(["git", "init", "-q", "-b", "main", cls.origin], check=True)
        commit_file(cls.origin, "a.py", "a = 1\n", "처음")
        commit_and_switch(cls.origin, "feat/x")
        commit_file(cls.origin, "a.py", "a = 2\n", "구현")
        must(job(cls.origin, "start", "작업"))
        time.sleep(0.01)
        must(job(cls.origin, "review-files", "main"))

    def setUp(self):
        self.repo = copied(self.origin, dir=self.common)
        self.addCleanup(self.repo.cleanup)
        self.cwd = self.repo.name
        self.logs = tempfile.TemporaryDirectory()
        self.addCleanup(self.logs.cleanup)
        self.t = Transcript(self.logs.name)
        time.sleep(0.01)
        self.patch = os.path.join(self.cwd, ".fade-review", "bug.patch")

    def fresh(self):
        """새 세션 기록으로 바꾼다(같은 테스트 안에서 앱 꼴과 CLI 꼴을 따로 보려고)."""
        logs = tempfile.TemporaryDirectory()
        self.addCleanup(logs.cleanup)
        self.t = Transcript(logs.name)

    def gate(self, command="job.py review 0 \"버그 축만\""):
        payload = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "cwd": self.cwd, "transcript_path": self.t.path,
                   "tool_input": {"command": command}}
        r = hook(REVIEW_GATE, json.dumps(payload))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stderr, "")
        return json.loads(r.stdout)["hookSpecificOutput"] if r.stdout.strip() else None

    def denied(self, command="job.py review 0 \"버그 축만\""):
        out = self.gate(command)
        self.assertIsNotNone(out)
        self.assertEqual(out["permissionDecision"], "deny")
        return out["permissionDecisionReason"]

    def read_patch(self, path=None, shown=None, **extra):
        """Read 도구처럼 줄 번호를 붙인 결과를 남긴다. shown 은 실제로 돌려준 줄 범위다(토큰 한도로 잘리면 앞부분만 온다)."""
        with open(self.patch, encoding="utf-8", newline="") as f:
            lines = f.read().split("\n")[:-1]  # Read 처럼 \n 으로만 줄을 센다
        start = extra.get("offset", 1)
        end = min(len(lines), start - 1 + extra.get("limit", 2000))
        first, last = shown or (start, end)
        result = "\n".join("%6d\t%s" % (i, lines[i - 1]) for i in range(first, last + 1))
        self.t.tool("Read", dict({"file_path": self.patch}, **extra), result=result, path=path)

    def test_끝_줄이_앞줄과_같아도_앞부분만_읽은_것은_받지_않는다(self):
        # 줄을 집합으로 견주면 앞에서 본 같은 글자의 줄이 끝 줄을 덮는다. 같은 줄은 나온 횟수만큼 보여야 한다
        commit_file(self.cwd, "a.py", "a = 2\n" + "pass  # 같은 줄\n" * 6, "반복")
        self.assertEqual(job(self.cwd, "review-files", "main").returncode, 0)
        with open(self.patch, encoding="utf-8") as f:
            n = len(f.read().splitlines())
        self.t.reviewer()
        self.read_patch(shown=(1, n - 3))  # head 처럼 끝 세 줄을 빼고 읽었다
        self.assertIn("a.py", self.denied())
        self.read_patch()
        self.assertIsNone(self.gate())

    def test_접두어를_뗀_내용만_읽은_것은_diff_를_읽은_것이_아니다(self):
        # 바뀐 파일을 cat 으로 읽으면 +, -, 공백 접두어가 없다. 접두어까지 견줘야 diff 를 읽었다고 친다
        text = "\n".join(l[1:] if l[:1] in "+- " else l for l in self.patch_text().splitlines())
        self.t.reviewer()
        self.t.tool("Bash", {"command": "cat a.py"}, result=text)
        self.denied()

    def test_앞_리뷰_전에_읽은_것은_다음_리뷰의_증거가_아니다(self):
        self.t.reviewer()
        early = time.time()
        time.sleep(0.01)
        self.assertEqual(job(self.cwd, "review", "1", "막는 지적 하나").returncode, 0)  # 이 리뷰 뒤로 자른다
        commit_file(self.cwd, "b.py", "b = 1\n", "고친 커밋")
        self.assertEqual(job(self.cwd, "review-files", "main").returncode, 0)
        # 리뷰어 기록에 앞 리뷰 전에 찍힌 출력이 새 bug.patch 의 줄을 다 담고 있어도 치지 않는다
        self.t._write(self.t.current, {"type": "user", "timestamp": iso(early), "message": {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "x", "content": self.patch_text()}]}})
        self.assertIn("부른 흔적이 없다", self.denied())

    def test_같은_커밋에서_리뷰를_다시_남기면_앞_리뷰가_본_것으로_받는다(self):
        # --dropped 를 빠뜨려 같은 커밋에서 다시 적는 경우. 새 커밋이 없으니 앞 리뷰를 받은 그 읽기로 판정한다
        self.t.reviewer()
        self.read_patch()
        self.assertIsNone(self.gate())
        time.sleep(0.01)
        self.assertEqual(job(self.cwd, "review", "1", "막는 지적 하나").returncode, 0)
        time.sleep(0.01)
        self.assertIsNone(self.gate("job.py review 0 \"오탐 하나\" --dropped=1"))

    def test_review_files_가_버그_축의_patch_를_쓴다(self):
        with open(self.patch, encoding="utf-8") as f:
            self.assertIn("+a = 2", f.read())

    def test_리뷰어가_도구를_하나도_부르지_않았으면_받지_않는다(self):
        self.t.reviewer()
        self.assertIn("bug.patch", self.denied())

    def test_리뷰어가_bug_patch_를_끝까지_읽었으면_받는다(self):
        for shape in ("app", "cli"):
            with self.subTest(shape=shape):
                self.fresh()
                self.t.reviewer(shape=shape)
                self.read_patch()
                self.assertIsNone(self.gate())

    def test_리뷰어가_일부만_읽었으면_안_읽은_줄을_알린다(self):
        with open(self.patch, "a") as f:
            f.write("".join("+줄 %d\n" % i for i in range(30)))
        n = len(self.patch_text().splitlines())
        for shape in ("app", "cli"):
            with self.subTest(shape=shape):
                self.fresh()
                self.t.reviewer(shape=shape)
                self.read_patch(shown=(1, n - 10))
                reason = self.denied()
                self.assertIn("a.py: %d-%d" % (n - 9, n), reason)
                self.assertIn("fade:bug-reviewer", reason)

    def test_bug_patch_를_일부만_읽었으면_받지_않는다(self):
        with open(self.patch, "a") as f:
            f.write("".join("+%d\n" % i for i in range(3000)))  # 한 번에 읽는 2000줄을 넘긴다
        self.t.reviewer()
        self.read_patch()
        self.denied()
        self.read_patch(offset=2001, limit=2000)
        self.assertIsNone(self.gate())

    def test_토큰_한도로_앞부분만_돌아온_Read_는_끝까지_읽은_것이_아니다(self):
        with open(self.patch, "a") as f:
            f.write("".join("+%d\n" % i for i in range(300)))
        self.t.reviewer()
        self.read_patch(shown=(1, 259))  # limit 없이 읽었는데 앞 259줄만 왔다(PARTIAL view)
        self.denied()
        self.read_patch(offset=260, limit=259)
        self.assertIsNone(self.gate())

    def test_같은_앞부분을_두_번_읽어도_끝_줄을_읽은_것이_아니다(self):
        # 잘린 Read 를 다시 부르는 일은 흔하다. 끝 줄이 앞부분에 나온 줄과 같아도 그 자리를 읽어야 한다
        commit_file(self.cwd, "a.py", "def f():\n    if x:\n        y()\n    }\n}\n" * 2, "닫는 줄")
        self.assertEqual(job(self.cwd, "review-files", "main").returncode, 0)
        with open(self.patch, encoding="utf-8") as f:
            n = len(f.read().splitlines())
        self.t.reviewer()
        self.read_patch(shown=(1, n - 2))
        self.read_patch(shown=(1, n - 2))
        self.denied()
        self.read_patch(offset=n - 1, limit=2)
        self.assertIsNone(self.gate())

    def test_여러_hunk_파일을_읽다_잘리면_잘린_출력이라고_말한다(self):
        # 가장 흔한 실패(Read 가 앞부분만 돌려줌)에서 원인을 「범위가 다른 diff」로 거꾸로 말하지 않는다
        base = "".join("line %d\n" % i for i in range(80))
        subprocess.run(["git", "switch", "-q", "main"], cwd=self.cwd, check=True)
        commit_file(self.cwd, "b.py", base, "긴 파일")
        subprocess.run(["git", "switch", "-q", "feat/x"], cwd=self.cwd, check=True)
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "merge", "-q", "--no-edit",
                        "main"], cwd=self.cwd, check=True)
        commit_file(self.cwd, "b.py", base.replace("line 5\n", "LINE 5\n").replace("line 40\n", "LINE 40\n")
                    .replace("line 75\n", "LINE 75\n"), "세 군데")
        self.assertEqual(job(self.cwd, "review-files", "main").returncode, 0)
        with open(self.patch, encoding="utf-8") as f:
            n = len(f.read().splitlines())
        self.t.reviewer()
        self.read_patch(shown=(1, n - 6))
        self.assertIn("잘린 출력", self.denied())

    def test_줄_안의_폼피드나_유니코드_줄_구분_글자가_있어도_한_번에_다_읽으면_받는다(self):
        # Read 는 \n 으로만 줄 번호를 센다. splitlines 로 나누면 \x0c, U+2028 에서 줄이 잘려 자리가 어긋났다
        commit_file(self.cwd, "a.py", "a = 2\nx = '\x0c'\ny = '\u2028'\nz = '\u2029'\n" + "".join("v%d = %d\n" % (i, i) for i in range(8)),
                    "특수 글자")
        self.assertEqual(job(self.cwd, "review-files", "main").returncode, 0)
        with open(self.patch, encoding="utf-8", newline="") as f:
            lines = f.read().split("\n")[:-1]
        self.t.reviewer()
        self.t.tool("Read", {"file_path": self.patch},
                    result="\n".join("%6d\t%s" % (i, l) for i, l in enumerate(lines, 1)))
        self.assertIsNone(self.gate())

    def test_빈_문맥_줄이_많은_짧은_조각을_Read_로_다_읽으면_받는다(self):
        # PR 의 리뷰에서 실제로 났다. Read 는 빈 문맥 줄을 「7\t 」로, 끝 빈 줄을 「24\t」로 낸다. 줄 끝 공백을 먼저 지우고
        # 번호 머리를 찾으면 이 줄들이 번호 없는 줄로 잡혀, 짧은 출력은 번호 없는 출력으로 취급되고 한 줄도 맞지 않았다
        subprocess.run(["git", "switch", "-q", "main"], cwd=self.cwd, check=True)
        commit_file(self.cwd, "b.py", "x = 1\n\n\ny = 2\n\n\nz = 3\n", "빈 줄이 많은 파일")
        subprocess.run(["git", "switch", "-q", "feat/x"], cwd=self.cwd, check=True)
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "merge", "-q", "--no-edit",
                        "main"], cwd=self.cwd, check=True)
        commit_file(self.cwd, "b.py", "x = 1\n\n\ny = 20\n\n\nz = 3\n", "가운데 한 줄")
        self.assertEqual(job(self.cwd, "review-files", "main").returncode, 0)
        with open(self.patch, encoding="utf-8", newline="") as f:
            lines = f.read().split("\n")
        self.t.reviewer()
        self.t.tool("Read", {"file_path": self.patch},
                    result="\n".join("%d\t%s" % (i, l) for i, l in enumerate(lines, 1)))
        self.assertIsNone(self.gate())

    def test_첫_줄에_wc_출력이_붙은_파일을_Read_로_읽어도_받는다(self):
        # PR 34 리뷰에서 실제로 났다. `wc -l <조각> && cat <조각>` 의 출력이 파일로 빠져 그 파일을 Read 로 읽으니, 1번 줄이
        # wc 출력이고 2번 줄부터 조각이었다. 첫 줄에만 자리를 맞춰 보던 훅이 한 줄도 읽지 않았다고 막았다
        with open(self.patch, encoding="utf-8", newline="") as f:
            lines = f.read().split("\n")[:-1]
        shown = ["%8d %s" % (len(lines), self.patch)] + lines
        self.t.reviewer()
        self.t.tool("Read", {"file_path": "/tmp/tool-results/out.txt"},
                    result="\n".join("%6d\t%s" % (i, l) for i, l in enumerate(shown, 1)))
        self.assertIsNone(self.gate())

    def test_번호_없는_두_출력으로_앞과_끝을_나눠_읽어도_받는다(self):
        commit_file(self.cwd, "a.py", "def f():\n    if x:\n        y()\n    }\n}\n" * 2, "닫는 줄")
        self.assertEqual(job(self.cwd, "review-files", "main").returncode, 0)
        lines = self.patch_text().splitlines()
        self.t.reviewer()
        self.t.tool("Bash", {"command": "head -n %d bug.patch" % (len(lines) - 2)}, result="\n".join(lines[:-2]))
        self.t.tool("Bash", {"command": "tail -n 2 bug.patch"}, result="\n".join(lines[-2:]))
        self.assertIsNone(self.gate())

    def test_따옴표로_감싼_job_py_경로의_review_도_해석하지_못하면_알린다(self):
        self.passed_with_note({"hook_event_name": "PreToolUse", "tool_name": "Bash", "cwd": self.cwd,
                               "transcript_path": self.t.path, "tool_input": {
                                   "command": 'python3 "${CLAUDE_SKILL_DIR}/job.py" review "x'}}, "판정하지 못했다")

    def test_해석하지_못해도_job_py_review_를_부르지_않는_명령에는_조용하다(self):
        for command in ('grep -rn "job.py review README.md', "echo 'job.py review-files 를 쓴다"):
            payload = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "cwd": self.cwd,
                       "transcript_path": self.t.path, "tool_input": {"command": command}}
            self.assertEqual(self.raw(payload), {}, command)

    def test_오류로_끝나_내용이_없는_읽기는_읽은_것이_아니다(self):
        self.t.reviewer()
        self.t.tool("Read", {"file_path": self.patch}, result="error", error=True)
        self.denied()

    def patch_text(self):
        with open(self.patch, encoding="utf-8") as f:
            return f.read()

    def test_cat_으로_bug_patch_전체를_읽어도_받는다(self):
        self.t.reviewer()
        self.t.tool("Bash", {"command": "cat %s" % self.patch}, result=self.patch_text())
        self.assertIsNone(self.gate())

    def test_git_diff_출력에_diff_내용이_다_있으면_받는다(self):
        self.t.reviewer()
        self.t.tool("Bash", {"command": "git diff main...HEAD"}, result=self.patch_text())
        self.assertIsNone(self.gate())

    def test_나눠_읽은_출력을_합쳐_다_보였으면_받는다(self):
        lines = self.patch_text().splitlines()
        half = len(lines) // 2
        self.t.reviewer()
        self.t.tool("Bash", {"command": "sed -n 1,%dp bug.patch" % half}, result="\n".join(lines[:half]))
        self.t.tool("Bash", {"command": "sed -n %d,$p bug.patch" % (half + 1)}, result="\n".join(lines[half:]))
        self.assertIsNone(self.gate())

    def test_앞부분만_보인_출력은_읽은_것이_아니고_빠진_줄을_알린다(self):
        with open(self.patch, "a") as f:
            f.write("".join("+줄 %d\n" % i for i in range(100)))
        lines = self.patch_text().splitlines()
        self.t.reviewer()
        self.t.tool("Bash", {"command": "head -40 bug.patch"}, result="\n".join(lines[:40]))
        self.t.tool("Bash", {"command": "git diff main...HEAD"},
                    result="Output too large (31.2KB). Full output saved to: x\n<persisted-output>\n" + "\n".join(lines[:20]))
        reason = self.denied()
        self.assertIn("a.py: 41-%d" % len(lines), reason)  # 41번 줄부터 끝까지 보이지 않았다
        self.assertIn("잘린 출력", reason)

    def test_숫자와_탭으로_시작하는_diff_줄도_cat_으로_읽으면_맞는다(self):
        with open(self.patch, "a") as f:
            f.write("12\t표의 한 줄\n")
        self.t.reviewer()
        self.t.tool("Bash", {"command": "cat bug.patch"}, result=self.patch_text())
        self.assertIsNone(self.gate())

    def test_폴더를_알_수_없는_review_는_세션_폴더의_기록으로_판정한다(self):
        self.assertIn("부른 흔적이 없다", self.denied('cd "$WT" && job.py review 0 "x"'))

    def test_다른_파일의_diff_는_치지_않는다(self):
        self.t.reviewer()
        self.t.tool("Bash", {"command": "git diff HEAD~1..HEAD -- other.py"}, result="diff --git a/other.py b/other.py\n+x")
        self.denied()

    def test_같은_리뷰어_기록이라도_받은_리뷰_앞의_읽기는_치지_않는다(self):
        # 리뷰어를 이어 부르면(SendMessage) 한 기록에 앞뒤 리뷰가 다 든다. 줄의 시각으로 거른다
        self.t.reviewer()
        self.read_patch()
        self.assertEqual(job(self.cwd, "review", "1", "버그 축만").returncode, 0)
        time.sleep(0.01)
        commit_file(self.cwd, "a.py", "a = 3\n", "고침")
        job(self.cwd, "review-files", "main")
        self.t.prompt("고친 부분을 다시 봐 달라")
        self.assertIn("bug.patch", self.denied())
        self.t.tool("Bash", {"command": "cat bug.patch"}, result=self.patch_text())
        self.assertIsNone(self.gate())

    def test_명세_리뷰어가_다른_기록에서_읽은_것은_치지_않는다(self):
        self.t.reviewer()
        spec = self.t.subagent("spec", "fade:reviewer", agent_body("reviewer"))
        self.read_patch(path=spec)
        self.denied()

    def test_명세_리뷰어가_읽은_diff_에_리뷰어_정의_글이_있어도_리뷰어_기록이_아니다(self):
        # 이 작업처럼 bug-reviewer.md 를 바꾸는 diff 에는 표식 글자가 든다. 도구 출력의 글은 표식으로 치지 않는다
        spec = self.t.subagent("spec", "fade:reviewer", agent_body("reviewer"))
        self.t.tool("Bash", {"command": "cat agents/bug-reviewer.md"}, result=agent_body("bug-reviewer"), path=spec)
        self.read_patch(path=spec)
        self.assertIn("부른 흔적이 없다", self.denied())

    def test_리뷰어가_git_diff_로_읽어도_출력이_bug_patch_를_덮으면_받는다(self):
        self.t.reviewer(shape="cli")
        self.t.tool("Bash", {"command": "git diff main...feat/x && git ls-files"}, result=self.patch_text() + "\na.py")
        self.assertIsNone(self.gate())

    def test_본체_기록에_리뷰어_출력처럼_보이는_것은_증거가_아니다(self):
        # 본체가 리뷰어 정의 글을 읽고(표식 글자가 본체 기록에 든다) bug.patch 를 끝까지 읽어도 리뷰어가 읽은 것이 아니다
        self.t.reviewer()
        self.t.prompt(agent_body("bug-reviewer"), path=self.t.path)
        self.t._write(self.t.path, {"type": "attachment", "timestamp": iso(time.time()), "attachment": {
            "type": "prompt_snapshot", "systemPrompt": [agent_body("bug-reviewer")]}})
        self.read_patch(path=self.t.path)
        self.t.tool("Bash", {"command": "cat bug.patch"}, result=self.patch_text(), path=self.t.path)
        self.assertIn("bug.patch", self.denied())

    def test_일반_에이전트에_역할_글을_붙여_띄운_것은_리뷰어가_아니다(self):
        self.t.call(subagent_type="general-purpose", agent="gp")
        gp = self.t.subagent("gp", "general-purpose", "You are an agent for Claude Code.")
        self.t.prompt(agent_body("bug-reviewer"), path=gp)  # 역할 글은 사용자 글로 들어간다
        self.read_patch(path=gp)
        self.assertIn("부른 흔적이 없다", self.denied())

    def test_meta_json_만_있어도_리뷰어_기록으로_찾는다(self):
        self.t.reviewer(snapshot=False)
        self.read_patch()
        self.assertIsNone(self.gate())

    def test_systemPrompt_의_표식만_있어도_리뷰어_기록으로_찾는다(self):
        self.t.reviewer(meta=False)
        self.read_patch()
        self.assertIsNone(self.gate())

    def test_리뷰어를_불렀는데_그_기록을_못_찾으면_막고_다시_띄우라고_한다(self):
        for shape in ("app", "cli"):
            with self.subTest(shape=shape):
                self.fresh()
                self.t.call(shape=shape, agent="lost")
                gp = self.t.subagent("other", "general-purpose", "You are an agent for Claude Code.")
                self.read_patch(path=gp)
                reason = self.denied()
                self.assertIn("못 찾았다", reason)
                self.assertIn(os.path.join(self.t.sub, "agent-*.jsonl"), reason)  # 어느 파일을 봤는가
                self.assertIn('agentType == "fade:bug-reviewer"', reason)  # 어떤 표식을 찾았는가
                self.assertIn("prompt_snapshot", reason)
                self.assertIn("`fade:bug-reviewer` 로 다시 띄워라", reason)

    def test_리뷰어_기록_폴더가_아예_없어도_못_찾음으로_막는다(self):
        self.t.call()
        self.assertIn("`fade:bug-reviewer` 로 다시 띄워라", self.denied())

    def test_앞_리뷰의_리뷰어_기록만_있고_새로_부른_기록이_없으면_못_찾음이다(self):
        self.t.reviewer()
        self.read_patch()
        self.assertEqual(job(self.cwd, "review", "1", "버그 축만").returncode, 0)
        time.sleep(0.01)
        commit_file(self.cwd, "a.py", "a = 3\n", "고침")
        job(self.cwd, "review-files", "main")
        self.t.call(agent="lost")
        self.assertIn("못 찾았다", self.denied())

    def test_오류로_끝난_리뷰어_호출은_부른_것이_아니다(self):
        self.t.call(error=True)
        self.assertIn("부른 흔적이 없다", self.denied())

    def test_받은_리뷰보다_앞의_읽기는_다음_리뷰의_증거가_아니다(self):
        self.t.reviewer()
        self.read_patch()
        self.assertEqual(job(self.cwd, "review", "1", "버그 축만").returncode, 0)
        time.sleep(0.01)
        commit_file(self.cwd, "a.py", "a = 3\n", "고침")
        job(self.cwd, "review-files", "main")
        self.denied()
        self.t.reviewer()
        self.t.tool("Bash", {"command": "git diff HEAD~1..HEAD"}, result=self.patch_text())  # 다시 하는 리뷰는 고친 부분만 봐도 된다
        self.assertIsNone(self.gate())

    def test_bug_patch_가_이_커밋에서_만든_것이_아니면_받지_않는다(self):
        self.t.reviewer()
        self.read_patch()
        commit_file(self.cwd, "a.py", "a = 3\n", "고침")
        self.assertIn("review-files", self.denied())

    def test_리뷰어를_부르지도_않았으면_막는다(self):
        self.t.tool("Skill", {"skill": "code-review", "args": "medium bug.patch"})  # 다른 리뷰는 치지 않는다
        self.t.tool("Bash", {"command": "cat bug.patch"}, result=self.patch_text())
        reason = self.denied()
        self.assertIn("부른 흔적이 없다", reason)
        self.assertIn("fade:bug-reviewer", reason)

    def test_오류로_끝난_명령의_출력도_보인_것이다(self):
        # 종료 코드가 0 이 아닌 Bash 결과도 출력은 모델에 그대로 보인다(cat bug.patch; ls 없는파일)
        self.t.reviewer()
        self.t.tool("Bash", {"command": "cat bug.patch; ls 없는파일"},
                    result=self.patch_text() + "\nls: 없는파일: No such file or directory", error=True)
        self.assertIsNone(self.gate())

    def test_두_번에_나눈_리뷰어의_합으로_받는다(self):
        lines = self.patch_text().splitlines()
        self.t.reviewer()
        self.t.tool("Bash", {"command": "head -3 bug.patch"}, result="\n".join(lines[:3]))
        self.t.reviewer(shape="cli")  # 나머지를 새 리뷰어로 마저 읽었다
        self.t.tool("Bash", {"command": "tail -n +4 bug.patch"}, result="\n".join(lines[3:]))
        self.assertIsNone(self.gate())

    def test_합쳐도_덜_덮이면_막고_리뷰어로_마저_읽으라고_한다(self):
        with open(self.patch, "a") as f:
            f.write("".join("+줄 %d\n" % i for i in range(20)))
        lines = self.patch_text().splitlines()
        self.t.reviewer()
        self.t.tool("Bash", {"command": "head"}, result="\n".join(lines[:10]))
        self.t.reviewer()
        self.t.tool("Bash", {"command": "sed"}, result="\n".join(lines[15:]))
        reason = self.denied()
        self.assertIn("a.py: 11-15", reason)
        self.assertIn("`fade:bug-reviewer` 로 마저 읽는다", reason)
        self.assertIn("본체", reason)  # 본체가 읽은 것은 치지 않는다는 것을 알린다

    def test_조각을_부르지_않았으면_그_조각의_절대_경로와_원인을_알린다(self):
        git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
        big = "".join("value_%d = %d\n" % (i, i) for i in range(1500))
        commit_file(self.cwd, "big1.py", big, "큰 파일 하나")
        commit_file(self.cwd, "big2.py", big.replace("value", "other"), "큰 파일 둘")
        r = job(self.cwd, "review-files", "main")
        self.assertIn("parts/", r.stdout)
        first = os.path.join(self.cwd, ".fade-review", "parts", "01.patch")
        with open(first, encoding="utf-8") as f:
            text = f.read()
        self.t.reviewer()
        self.t.tool("Bash", {"command": "cat " + first}, result=text)
        reason = self.denied()
        rest = [n for n in sorted(os.listdir(os.path.dirname(first))) if n != "01.patch"]
        for name in rest:
            self.assertIn("`%s`" % os.path.join(os.path.realpath(self.cwd), ".fade-review", "parts", name), reason)
        self.assertIn("띄우지 않은 것으로 보인다", reason)

    def test_본체가_나머지를_읽은_것은_합에_치지_않는다(self):
        lines = self.patch_text().splitlines()
        self.t.reviewer(shape="cli")
        self.t.tool("Bash", {"command": "head -3"}, result="\n".join(lines[:3]))
        self.t.tool("Bash", {"command": "tail -n +4"}, result="\n".join(lines[3:]), path=self.t.path)  # 본체 기록
        self.denied()

    def test_범위가_다른_diff_를_읽었으면_그렇게_알린다(self):
        # 다시 하는 리뷰에서 bug.patch 대신 브랜치 전체 diff 를 읽으면 파일 머리는 같고 index 줄과 hunk 머리가 다르다
        other = []
        for line in self.patch_text().splitlines():
            if line.startswith("index "):
                line = "index 0000000..1111111 100644"
            elif line.startswith("@@"):
                line = "@@ -1,3 +1,4 @@"
            other.append(line)
        self.t.reviewer()
        self.t.tool("Bash", {"command": "git diff main...HEAD"}, result="\n".join(other))
        reason = self.denied()
        self.assertIn("범위가 다른 diff", reason)
        self.assertNotIn("잘린 출력", reason)

    def test_Binary_files_differ_줄은_읽을_줄로_치지_않는다(self):
        text = self.patch_text()
        with open(self.patch, "a") as f:
            f.write("Binary files a/logo.png and b/logo.png differ\n")
        self.t.reviewer()
        self.t.tool("Bash", {"command": "cat bug.patch"}, result=text)
        self.assertIsNone(self.gate())

    def test_표시된_파일만_바뀌어_bug_patch_가_비면_리뷰어_없이_받는다(self):
        git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
        subprocess.run(["git", "switch", "-q", "main"], cwd=self.cwd, check=True)
        commit_file(self.cwd, ".gitattributes", "gen.txt linguist-generated\n", "표시")
        subprocess.run(["git", "switch", "-q", "feat/x"], cwd=self.cwd, check=True)
        subprocess.run(git + ["reset", "-q", "--hard", "main"], cwd=self.cwd, check=True)
        commit_file(self.cwd, "gen.txt", "생성된 줄\n", "생성")
        r = job(self.cwd, "review-files", "main")
        self.assertIn("bug.patch 가 비었다", r.stdout)
        self.assertIsNone(self.gate())

    def test_같은_커밋에서_다시_만든_bug_patch_는_앞_리뷰가_본_범위라_비지_않는다(self):
        # 비면 리뷰어 없이 받힐 수 있다. 앞 리뷰와 같은 범위로 다시 만들어, 앞 리뷰가 본 리뷰어 기록으로 판정한다
        before = self.patch_text()
        self.t.reviewer()
        self.read_patch()
        self.assertEqual(job(self.cwd, "review", "0", "버그 축만").returncode, 0)
        time.sleep(0.01)
        job(self.cwd, "review-files", "main")
        self.assertEqual(self.patch_text(), before)
        self.assertIsNone(self.gate())

    def test_같은_커밋의_다시_남기기도_앞_리뷰_뒤의_리뷰어가_없으면_받지_않는다(self):
        self.assertEqual(job(self.cwd, "review", "0", "버그 축만").returncode, 0)  # 훅 없이 남긴 리뷰
        time.sleep(0.01)
        self.assertIn("부른 흔적이 없다", self.denied())

    def test_job_과_무관한_명령은_해석하지_못해도_조용하다(self):
        for command in ("echo 'oops", "cat <<'END-NOTES'\nit's\nEND-NOTES"):
            payload = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "cwd": self.cwd,
                       "transcript_path": self.t.path, "tool_input": {"command": command}}
            self.assertEqual(self.raw(payload), {}, command)

    def test_해석하지_못한_review_는_막지_않되_알린다(self):
        self.passed_with_note({"hook_event_name": "PreToolUse", "tool_name": "Bash", "cwd": self.cwd,
                               "transcript_path": self.t.path, "tool_input": {"command": "job.py review 0 \"x"}},
                              "판정하지 못했다")

    def test_python3_로_부른_review_도_보고_review_files_와_다른_명령은_보지_않는다(self):
        self.denied("python3 /x/skills/job/job.py review 0 \"버그 축만\"")
        self.assertIsNone(self.gate("job.py review-files main"))
        self.assertIsNone(self.gate("job.py show"))

    def raw(self, payload, crash=False):
        r = hook(REVIEW_GATE, json.dumps(payload), crash=crash)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout) if r.stdout.strip() else {}

    def passed_with_note(self, payload, word, crash=False):
        """판정할 수 없으면 막지 않되, 그 사실과 이유가 에이전트와 사용자에게 보인다."""
        out = self.raw(payload, crash)
        self.assertNotIn("permissionDecision", out.get("hookSpecificOutput", {}))
        self.assertIn(word, out.get("hookSpecificOutput", {}).get("additionalContext", ""))
        self.assertIn(word, out.get("systemMessage", ""))

    def test_기록_경로가_없으면_막지_않되_판정하지_못했다고_알린다(self):
        self.passed_with_note({"hook_event_name": "PreToolUse", "tool_name": "Bash", "cwd": self.cwd,
                               "tool_input": {"command": "job.py review 0 \"x\""}}, "세션 기록")

    def test_bug_patch_가_없으면_막지_않되_판이_다를_수_있다고_알린다(self):
        os.remove(self.patch)  # PATH 의 다른 판 job.py 가 review-files 를 돌리면 bug.patch 가 없다
        self.passed_with_note({"hook_event_name": "PreToolUse", "tool_name": "Bash", "cwd": self.cwd,
                               "transcript_path": self.t.path, "tool_input": {"command": "job.py review 0 \"x\""}},
                              "bug.patch")

    def test_훅이_죽어도_막지_않되_죽었다고_알린다(self):
        with open(self.t.path, "w") as f:
            f.write("{}\n")
        os.chmod(self.t.path, 0)  # 세션 기록을 읽지 못한다
        self.addCleanup(os.chmod, self.t.path, 0o644)
        payload = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "cwd": self.cwd,
                   "transcript_path": self.t.path, "tool_input": {"command": "job.py review 0 \"x\""}}
        with self.assertRaises(AssertionError):  # 다른 훅처럼 stderr 에도 죽었다고 남겨 테스트가 죽음을 잡는다
            hook(REVIEW_GATE, json.dumps(payload))
        self.passed_with_note(payload, "판정하지 못했다", crash=True)

    def test_막은_뒤_실수_기록이_실패해도_JSON_은_하나다(self):
        self.t.reviewer()
        blocker = os.path.join(self.logs.name, "파일")
        open(blocker, "w").close()
        env = dict(os.environ, FADE_MISTAKES=os.path.join(blocker, "mistakes.jsonl"))  # 파일 아래에는 쓸 수 없다
        payload = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "cwd": self.cwd, "transcript_path": self.t.path,
                   "tool_input": {"command": "job.py review 0 \"x\""}}
        r = hook(REVIEW_GATE, json.dumps(payload), env=env, crash=True)
        out = json.loads(r.stdout)  # JSON 이 둘이면 여기서 깨진다
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_임시_폴더의_레포는_막지_않되_판정하지_않았다고_알린다(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        subprocess.run(["git", "init", "-q", d.name], check=True)
        commit_and_switch(d.name, "feat/x")
        job(d.name, "start", "작업")
        self.passed_with_note({"hook_event_name": "PreToolUse", "tool_name": "Bash", "cwd": d.name,
                               "transcript_path": self.t.path, "tool_input": {"command": "job.py review 0 \"x\""}},
                              "임시 폴더")

    def test_훅이_등록되어_있다(self):
        with open(os.path.join(ROOT, "hooks", "hooks.json"), encoding="utf-8") as f:
            self.assertIn("review_gate.py", f.read())


class DropTest(unittest.TestCase):
    """남은 막는 지적 수가 앞 리뷰보다 줄었는데 그 사이 slip 도 새 red 도 없으면 받지 않는다. 오탐이나 결정과 어긋나
    빼는 수는 --dropped=<수> 로 따로 받는다."""

    @classmethod
    def setUpClass(cls):
        # 레포와 「막는 지적 둘」 리뷰까지 남긴 기록을 한 번 만들고 테스트마다 복사해 쓴다
        origin = tempfile.TemporaryDirectory()
        cls.addClassCleanup(origin.cleanup)
        cls.origin = origin.name
        subprocess.run(["git", "init", "-q", cls.origin], check=True)
        commit_and_switch(cls.origin, "feat/x")
        must(job(cls.origin, "start", "작업"))
        must(job(cls.origin, "review", "2", "막는 지적 둘"))

    def setUp(self):
        d = copied(self.origin)
        self.addCleanup(d.cleanup)
        self.cwd = d.name
        self.log = os.path.join(self.cwd, ".git", "mistakes.jsonl")
        self.env = dict(os.environ, FADE_MISTAKES=self.log)
        time.sleep(0.01)

    def review(self, *args):
        return job(self.cwd, "review", *args, env=self.env)

    def test_고친_흔적_없이_줄면_받지_않는다(self):
        r = self.review("0", "다 고쳤다")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("slip", r.stderr)

    def test_slip_이_있으면_받는다(self):
        job(self.cwd, "slip", "review", "k", "고침", env=self.env)
        r = self.review("0", "고쳤다")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_새_red_가_있으면_받는다(self):
        self.assertEqual(job(self.cwd, "red", "false").returncode, 0)
        r = self.review("1", "하나 고쳤다")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_뺀_수는_인자로_받고_고친_것이_없으면_흔적이_없어도_된다(self):
        r = self.review("0", "둘 다 계획서의 결정과 어긋남", "--dropped=2")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("뺀 막는 지적 2개", job(self.cwd, "show").stdout)

    def test_뺀_수보다_더_줄면_흔적이_있어야_한다(self):
        self.assertNotEqual(self.review("0", "하나는 오탐", "--dropped=1").returncode, 0)

    def test_새_지적이_나와_수가_늘거나_같으면_흔적이_없어도_된다(self):
        self.assertEqual(self.review("3", "새 지적이 하나 더").returncode, 0)
        self.assertEqual(self.review("3", "그대로").returncode, 0)

    def test_앞_리뷰_전의_slip_과_red_는_고친_흔적이_아니다(self):
        job(self.cwd, "slip", "review", "k", "앞 리뷰 전에 고침", env=self.env)
        self.assertEqual(job(self.cwd, "red", "false").returncode, 0)
        time.sleep(0.01)
        self.assertEqual(self.review("2", "그대로").returncode, 0)
        time.sleep(0.01)
        r = self.review("0", "다 고쳤다")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("slip", r.stderr)

    def test_값을_받는_옵션만_이름_등호_값_꼴을_받는다(self):
        r = job(self.cwd, "review", "2", "x", "--spec=1")
        self.assertIn("모르는 옵션: --spec=1", r.stderr)

    def test_dropped_는_0_이상의_정수다(self):
        for bad in ("--dropped=x", "--dropped=-1", "--dropped"):
            self.assertNotEqual(self.review("2", "x", bad).returncode, 0, bad)


class TestChangeTest(unittest.TestCase):
    """막는 지적을 고치며(남은 수가 줄며) 앞 리뷰의 커밋 뒤로 테스트 파일이 바뀌었으면, 앞 리뷰 뒤에 찍은 새 red 가
    있어야 받는다. slip review 만으로는 받지 않는다. 테스트 파일은 이 job 의 red 들이 pending 에 적은 파일이다.
    PR 44 에서 리뷰 지적을 고치며 더한 테스트가 고치기 전 코드에서도 통과했는데 red 없이 리뷰를 통과했다."""

    @classmethod
    def setUpClass(cls):
        # 테스트 파일(t.py)을 커밋 전 상태로 두고 red 를 찍어 pending 에 적힌 뒤, 테스트와 구현을 커밋하고
        # 「막는 지적 둘」 리뷰까지 남긴 레포를 한 번 만들어 테스트마다 복사해 쓴다
        origin = tempfile.TemporaryDirectory()
        cls.addClassCleanup(origin.cleanup)
        cls.origin = origin.name
        subprocess.run(["git", "init", "-q", cls.origin], check=True)
        commit_and_switch(cls.origin, "feat/x")
        must(job(cls.origin, "start", "작업"))
        with open(os.path.join(cls.origin, "t.py"), "w", encoding="utf-8") as f:
            f.write("테스트 1\n")
        must(job(cls.origin, "red", "false"))
        commit_file(cls.origin, "t.py", "테스트 1\n", "테스트")
        commit_file(cls.origin, "impl.py", "구현 1\n", "구현")
        must(job(cls.origin, "review", "2", "막는 지적 둘"))

    def setUp(self):
        d = copied(self.origin)
        self.addCleanup(d.cleanup)
        self.cwd = d.name
        self.env = dict(os.environ, FADE_MISTAKES=os.path.join(self.cwd, ".git", "mistakes.jsonl"))
        time.sleep(0.01)

    def review(self, *args):
        return job(self.cwd, "review", *args, env=self.env)

    def slip(self):
        must(job(self.cwd, "slip", "review", "k", "고침", env=self.env))

    def git(self, *args):
        subprocess.run(["git", "-c", "user.name=fade-test", "-c", "user.email=fade-test@example.invalid", *args],
                       cwd=self.cwd, check=True, capture_output=True)

    def test_테스트를_바꾸고_slip_만_있으면_받지_않고_파일과_할_일을_알린다(self):
        commit_file(self.cwd, "t.py", "테스트 2\n", "지적을 고치며 테스트를 바꿈")
        commit_file(self.cwd, "impl.py", "구현 2\n", "고침")
        self.slip()
        r = self.review("0", "다 고쳤다")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("t.py", r.stderr)
        self.assertIn("구현을 뺀 채 바꾼 테스트로 red 를 다시 찍는다", r.stderr)

    def test_커밋하지_않은_테스트_변경도_바뀐_것이다(self):
        with open(os.path.join(self.cwd, "t.py"), "w", encoding="utf-8") as f:
            f.write("테스트 2\n")
        self.slip()
        r = self.review("0", "다 고쳤다")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("t.py", r.stderr)

    def test_slip_도_red_도_없이_테스트만_바꿔도_파일을_알린다(self):
        commit_file(self.cwd, "t.py", "테스트 2\n", "테스트를 바꿈")
        r = self.review("1", "하나 고쳤다")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("t.py", r.stderr)
        self.assertIn("구현을 뺀 채", r.stderr)

    def test_테스트를_바꾸고_새_red_가_있으면_받는다(self):
        with open(os.path.join(self.cwd, "t.py"), "w", encoding="utf-8") as f:
            f.write("테스트 2\n")
        self.assertEqual(job(self.cwd, "red", "false").returncode, 0)
        self.git("commit", "-qam", "테스트를 바꿈")
        commit_file(self.cwd, "impl.py", "구현 2\n", "고침")
        r = self.review("0", "다 고쳤다")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_테스트를_안_바꾸고_slip_만_있으면_받는다(self):
        commit_file(self.cwd, "impl.py", "구현 2\n", "구현만 고침")
        self.slip()
        r = self.review("0", "다 고쳤다")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_줄어든_수가_모두_뺀_수면_테스트를_바꿨어도_받는다(self):
        commit_file(self.cwd, "t.py", "테스트 2\n", "테스트를 바꿈")
        r = self.review("0", "둘 다 오탐", "--dropped=2")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_앞_리뷰가_없으면_검사하지_않는다(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        subprocess.run(["git", "init", "-q", d.name], check=True)
        commit_and_switch(d.name, "feat/x")
        must(job(d.name, "start", "작업"))
        with open(os.path.join(d.name, "t.py"), "w", encoding="utf-8") as f:
            f.write("테스트 1\n")
        must(job(d.name, "red", "false"))
        commit_file(d.name, "t.py", "테스트 2\n", "테스트를 바꿈")
        r = job(d.name, "review", "0", "첫 리뷰", env=self.env)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_amend_로_앞_리뷰_커밋이_조상이_아니어도_객체가_있으면_견준다(self):
        with open(os.path.join(self.cwd, "t.py"), "w", encoding="utf-8") as f:
            f.write("테스트 2\n")
        self.git("commit", "-q", "--amend", "-am", "구현과 테스트를 다시 씀")
        self.slip()
        r = self.review("0", "다 고쳤다")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("t.py", r.stderr)

    def test_앞_리뷰_커밋의_객체가_없으면_검사하지_않는다(self):
        with open(os.path.join(self.cwd, "t.py"), "w", encoding="utf-8") as f:
            f.write("테스트 2\n")
        self.git("commit", "-q", "--amend", "-am", "구현과 테스트를 다시 씀")
        self.git("reflog", "expire", "--expire=now", "--all")
        self.git("gc", "-q", "--prune=now")
        self.slip()
        r = self.review("0", "다 고쳤다")
        self.assertEqual(r.returncode, 0, r.stderr)


class ReviewFilesTest(unittest.TestCase):
    """레포가 .gitattributes 로 읽을 대상이 아니라고 표시한 파일은 리뷰용 diff 에서 빼고, 뺀 이름과 줄 수를 남긴다.
    bug.patch 가 한 번에 읽기 어려운 크기면 파일 단위로 나눈 조각도 쓴다."""

    @classmethod
    def setUpClass(cls):
        # 레포와 작업 기록을 한 번 만들고 테스트마다 복사해 쓴다
        origin = tempfile.TemporaryDirectory()
        cls.addClassCleanup(origin.cleanup)
        cls.origin = origin.name
        subprocess.run(["git", "init", "-q", "-b", "main", cls.origin], check=True)
        commit_file(cls.origin, "a.py", "a = 1\n", "처음")
        commit_and_switch(cls.origin, "feat/x")
        must(job(cls.origin, "start", "작업"))

    def setUp(self):
        d = copied(self.origin)
        self.addCleanup(d.cleanup)
        self.cwd = d.name

    def files(self, attributes, branch_attributes=None, **changes):
        """attributes 는 base(main)에 둔 표시, branch_attributes 는 이 브랜치가 더한 표시다."""
        if attributes is not None:
            subprocess.run(["git", "switch", "-q", "main"], cwd=self.cwd, check=True)
            commit_file(self.cwd, ".gitattributes", attributes, "표시")
            subprocess.run(["git", "switch", "-q", "feat/x"], cwd=self.cwd, check=True)
            subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "merge", "-q", "--no-edit",
                            "main"], cwd=self.cwd, check=True)
        if branch_attributes is not None:
            commit_file(self.cwd, ".gitattributes", branch_attributes, "브랜치의 표시")
        for name, text in changes.items():
            commit_file(self.cwd, name.replace("_", "."), text, name)
        r = job(self.cwd, "review-files", "main")
        self.assertEqual(r.returncode, 0, r.stderr)
        folder = os.path.join(self.cwd, ".fade-review")
        with open(os.path.join(folder, "bug.patch"), encoding="utf-8") as f, \
                open(os.path.join(folder, "diff.patch"), encoding="utf-8") as g:
            return r.stdout, f.read(), g.read()

    def test_linguist_generated_로_표시된_파일은_빠지고_이름과_줄_수가_남는다(self):
        out, bug, spec = self.files("gen_txt linguist-generated\n".replace("_", "."), gen_txt="1\n2\n3\n", b_py="b = 1\n")
        self.assertNotIn("b/gen.txt", bug)
        self.assertNotIn("b/gen.txt", spec)
        self.assertIn("b = 1", bug)
        self.assertIn("3\t0\tgen.txt", out)
        self.assertIn("gen.txt(3줄, linguist-generated)", job(self.cwd, "show").stdout)

    def test_이_브랜치가_더한_표시는_빼지_않고_그_사실을_알린다(self):
        # 브랜치가 스스로 표시를 더해 자기 파일을 리뷰에서 빼지 못하게, base 의 .gitattributes 에 있는 표시만 본다
        out, bug, spec = self.files(None, branch_attributes="gen.txt linguist-generated\n", gen_txt="1\n2\n")
        self.assertIn("b/gen.txt", bug)
        self.assertIn("b/gen.txt", spec)
        self.assertIn("b/.gitattributes", bug)  # 표시의 변경 자체도 리뷰에 남는다
        self.assertIn("이 브랜치가 .gitattributes 를 바꿨다", out)
        self.assertNotIn("뺀 파일", out)

    def test_base_의_표시를_이_브랜치가_지워도_base_의_표시로_뺀다(self):
        out, bug, _ = self.files("gen_txt linguist-generated\n".replace("_", "."), branch_attributes="", gen_txt="1\n")
        self.assertNotIn("b/gen.txt", bug)
        self.assertIn("이 브랜치가 .gitattributes 를 바꿨다", out)

    def test_이_브랜치가_더한_diff_끄기_표시로_내용을_숨기지_못한다(self):
        # git diff 도 base 의 표시로 만든다. 브랜치가 -diff 를 더하면 Binary files ... differ 한 줄만 남았다
        out, bug, spec = self.files(None, branch_attributes="b.py -diff\nc.py binary\n", b_py="b = 1\n", c_py="c = 2\n")
        self.assertIn("+b = 1", bug)
        self.assertIn("+c = 2", bug)
        self.assertIn("+b = 1", spec)

    def test_표시된_폴더로_옮기거나_빼낸_파일의_변경도_리뷰에_든다(self):
        # 이름 바꿈으로 읽으면 새 경로만 보고 걸러, 옮긴 파일의 지움이나 새 내용이 리뷰에서 빠진다
        subprocess.run(["git", "switch", "-q", "main"], cwd=self.cwd, check=True)
        commit_file(self.cwd, ".gitattributes", "gen/** linguist-generated\n", "표시")
        commit_file(self.cwd, "gen/old.py", "".join("g%d = %d\n" % (i, i) for i in range(30)), "생성")
        commit_file(self.cwd, "src/x.py", "".join("s%d = %d\n" % (i, i) for i in range(30)), "소스")
        subprocess.run(["git", "switch", "-q", "feat/x"], cwd=self.cwd, check=True)
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "merge", "-q", "--no-edit",
                        "main"], cwd=self.cwd, check=True)
        git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
        subprocess.run(["git", "mv", "src/x.py", "gen/x.py"], cwd=self.cwd, check=True)
        subprocess.run(["git", "mv", "gen/old.py", "src/old.py"], cwd=self.cwd, check=True)
        subprocess.run(git + ["commit", "-q", "-m", "옮김"], cwd=self.cwd, check=True)
        r = job(self.cwd, "review-files", "main")
        with open(os.path.join(self.cwd, ".fade-review", "bug.patch"), encoding="utf-8") as f:
            bug = f.read()
        self.assertIn("-s29 = 29", bug)  # 표시된 폴더로 옮긴 소스의 지움
        self.assertIn("+g29 = 29", bug)  # 표시된 폴더에서 빼낸 파일의 새 내용
        self.assertNotIn("bug.patch 가 비었다", r.stdout)

    def test_diff_접두어_설정과_HEAD_라는_파일에_흔들리지_않는다(self):
        subprocess.run(["git", "config", "diff.noprefix", "true"], cwd=self.cwd, check=True)
        out, bug, _ = self.files("gen_txt linguist-generated\n".replace("_", "."), gen_txt="1\n", HEAD="x\n", b_py="b = 1\n")
        self.assertNotIn("gen.txt", bug)
        self.assertIn("gen.txt(1줄, linguist-generated)", out)
        self.assertIn("+b = 1", bug)
        self.assertEqual(job(self.cwd, "review", "0", "버그 축만").returncode, 0)
        commit_file(self.cwd, "HEAD", "y\n", "다시 하는 리뷰")  # 범위 [앞 리뷰 커밋, HEAD] 에서 HEAD 가 파일 이름과 겹친다
        r = job(self.cwd, "review-files", "main")
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(os.path.join(self.cwd, ".fade-review", "bug.patch"), encoding="utf-8") as f:
            self.assertIn("+y", f.read())

    def test_이_브랜치가_더한_diff_끄기_표시도_줄_수에서_빠지지_않는다(self):
        out, _, _ = self.files(None, branch_attributes="b.py -diff\n", b_py="b = 1\nb2 = 2\n")
        self.assertIn("2\t0\tb.py", out)

    def test_한글_이름_파일도_뺀_줄_수와_조각_목록이_바로_나온다(self):
        out, bug, _ = self.files("한글_생성.txt linguist-generated\n".replace("_생성", "생성"), **{"한글생성_txt": "1\n2\n"})
        self.assertIn("한글생성.txt(2줄, linguist-generated)", out)
        big = "".join("v_%d = %d\n" % (i, i) for i in range(2500))
        out, _, _ = self.files(None, **{"큰파일_py": big, "작은_py": "s = 1\n"})
        self.assertIn("큰파일.py", out)
        self.assertNotIn("\\3", out)

    def test_표시된_파일이_아주_많아도_리뷰_파일을_만든다(self):
        subprocess.run(["git", "switch", "-q", "main"], cwd=self.cwd, check=True)
        commit_file(self.cwd, ".gitattributes", "gen/** linguist-generated\n", "표시")
        subprocess.run(["git", "switch", "-q", "feat/x"], cwd=self.cwd, check=True)
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "merge", "-q", "--no-edit",
                        "main"], cwd=self.cwd, check=True)
        gen = os.path.join(self.cwd, "gen")
        os.makedirs(gen)
        name = "a_generated_file_with_a_rather_long_name_%05d.txt"
        for i in range(40000):  # 뺄 경로를 인자로 넘기면 인자 한도(macOS 1MB, Linux 2MB)를 넘는 길이
            with open(os.path.join(gen, name % i), "w") as f:
                f.write("x\n")
        subprocess.run(["git", "add", "gen"], cwd=self.cwd, check=True)
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", "생성"],
                       cwd=self.cwd, check=True)
        r = job(self.cwd, "review-files", "main")
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        self.assertIn("bug.patch 가 비었다", r.stdout)

    def test_linguist_generated_true_도_빠지고_표시가_남는다(self):
        out, bug, _ = self.files("gen_txt linguist-generated=true\n".replace("_", "."), gen_txt="1\n")
        self.assertNotIn("b/gen.txt", bug)
        self.assertIn("gen.txt(1줄, linguist-generated)", out)

    def test_diff_를_끈_글_파일도_줄_수가_남고_binary_는_바이너리로_남는다(self):
        out, _, _ = self.files("lock_txt -diff\nimg_dat binary\n".replace("_", "."), lock_txt="x\ny\n", img_dat="\0\1")
        self.assertIn("lock.txt(2줄, -diff)", out)
        self.assertIn("img.dat(binary)", out)

    def test_명세_리뷰어에게_주는_show_에_이번에_뺀_파일이_나온다(self):
        self.files("gen_txt linguist-generated\n".replace("_", "."), gen_txt="1\n")
        with open(os.path.join(self.cwd, ".fade-review", "show.txt"), encoding="utf-8") as f:
            self.assertIn("gen.txt(1줄, linguist-generated)", f.read())

    def test_diff_를_끈_파일과_binary_도_빠진다(self):
        out, bug, _ = self.files("lock_txt -diff\nimg_dat binary\n".replace("_", "."), lock_txt="x\n", img_dat="y\n")
        self.assertNotIn("b/lock.txt", bug)
        self.assertNotIn("b/img.dat", bug)

    def test_표시가_없거나_false_면_빠지지_않는다(self):
        out, bug, _ = self.files("gen_txt linguist-generated=false\n".replace("_", "."), gen_txt="1\n", other_txt="2\n")
        self.assertIn("b/gen.txt", bug)
        self.assertIn("b/other.txt", bug)
        self.assertNotIn("뺀 파일", out)

    def test_bug_patch_의_줄_수를_알린다(self):
        out, bug, _ = self.files(None, b_py="b = 1\n")
        self.assertIn("bug.patch: %d줄" % len(bug.splitlines()), out)

    def test_큰_bug_patch_는_파일_단위_조각으로도_쓴다(self):
        big = "".join("line_%d = %d\n" % (i, i) for i in range(1500))
        out, bug, _ = self.files(None, big1_py=big, big2_py=big, small_py="s = 1\n")
        parts = os.path.join(self.cwd, ".fade-review", "parts")
        names = sorted(os.listdir(parts))
        self.assertGreater(len(names), 1)
        joined = []
        for name in names:
            with open(os.path.join(parts, name), encoding="utf-8") as f:
                text = f.read()
            self.assertTrue(text.startswith("diff --git "), name)  # 파일 경계에서 나눈다
            joined.append(text)
            self.assertIn(os.path.join(".fade-review", "parts", name), out)
        self.assertEqual("".join(joined), bug)

    def test_한글이_많은_bug_patch_는_바이트로_재어_조각마다_한_번에_보이는_크기로_쓴다(self):
        # PR 34 에서 한글·일본어·중국어 README 가 든 조각(19481자, 32487바이트)을 cat 하니 Bash 출력이 파일로 빠지고 앞부분만
        # 보였다. 크기가 다른 출력으로 재 보니 Bash 도구의 한도는 글자가 아니라 바이트(약 30000)였다
        text = "".join("가나다라마바사 %d\n" % i for i in range(600))
        self.files(None, ko1_md=text, ko2_md=text)
        parts = os.path.join(self.cwd, ".fade-review", "parts")
        names = sorted(os.listdir(parts))
        self.assertGreater(len(names), 1)
        for name in names:
            with open(os.path.join(parts, name), "rb") as f:
                self.assertLessEqual(len(f.read()), 20000, name)

    def test_작은_bug_patch_는_조각을_쓰지_않고_앞의_조각을_지운다(self):
        big = "".join("line_%d = %d\n" % (i, i) for i in range(3000))
        self.files(None, big_py=big)
        self.files(None, big_py="b = 1\n")
        self.assertFalse(os.path.exists(os.path.join(self.cwd, ".fade-review", "parts")))


class TextTest(unittest.TestCase):
    def read(self, *parts):
        with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
            return f.read()

    def test_리뷰_지적을_계획서와_대조한다(self):
        review = self.read("skills", "job", "stages", "review.md")
        self.assertIn("결정과 어긋남", review)
        self.assertIn("결정이 필요한 것", review)
        self.assertIn("--dropped", review)
        self.assertIn("bug.patch", review)

    def test_CI_는_끝날_때까지_막고_기다리는_명령으로_본다(self):
        # 앱의 PR 상태 도구는 알림으로 답해, 그것을 기다리며 앱 워커가 턴을 끝냈다(PR 25). gh pr checks --watch 는 앱에서도 막고 기다린다
        pr = self.read("skills", "job", "stages", "pr.md")
        step = [line for line in pr.splitlines() if line.startswith("4. CI 가 끝날 때까지")][0]
        self.assertIn("gh pr checks <번호> --watch", step)
        self.assertNotIn("PR 상태 도구로", step)

    def test_보고는_SKILL_md_의_보고_단계_번호로_적는다(self):
        review = self.read("skills", "job", "stages", "review.md")
        skill = self.read("skills", "job", "SKILL.md")
        n = re.search(r"^(\d+)\. \*\*보고\*\*", skill, re.M).group(1)
        self.assertIn("SKILL.md 의 %s번 보고" % n, review)
        self.assertEqual(re.findall(r"(\d+)번 보고", review), [n])

    def test_큰_diff_는_나눠_리뷰하고_표시는_레포가_정한다(self):
        review = self.read("skills", "job", "stages", "review.md")
        for word in ("parts/", "linguist-generated", ".gitattributes", "명세 리뷰어", "쪼갤 것을 권한다"):
            self.assertIn(word, review, word)

    def test_파이썬_파일이_문법_경고를_내지_않는다(self):
        # "\$" 같은 잘못된 이스케이프는 Python 3.12 부터 SyntaxWarning 이다
        import glob
        import warnings
        for path in glob.glob(os.path.join(ROOT, "**", "*.py"), recursive=True):
            with open(path, encoding="utf-8") as f, warnings.catch_warnings():
                warnings.simplefilter("error")
                compile(f.read(), path, "exec")

    def test_지적을_고치며_바꾼_테스트는_red_를_다시_찍는다고_글이_말한다(self):
        # job.py review 가 막는 규칙(테스트를 바꿨으면 앞 리뷰 뒤의 새 red)과 글이 어긋나지 않게 한다
        skill = self.read("skills", "job", "SKILL.md")
        self.assertNotIn("테스트를 더했으면 1부터", skill)
        self.assertIn("테스트를 더하거나 바꿨으면 1부터", skill)
        self.assertIn("구현을 뺀 채", self.read("skills", "job", "stages", "review.md"))
        help = self.read("skills", "job", "job.py").split("  job.py review  ")[1].split("  job.py door")[0]
        self.assertIn("테스트 파일", help)
        self.assertIn("새 red", help)

    def test_기다리는_명령으로_턴을_잇지_않는다(self):
        self.assertNotIn("기다리는 명령을 돌려 턴을 잇는다", self.read("skills", "job", "SKILL.md"))


if __name__ == "__main__":
    unittest.main()
