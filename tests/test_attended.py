"""사람 확인이 필요한 작업을 사람 없음으로 띄우지 않게 하는 것: 띄우기 전 검사(`job.py hooks`)와, 사람 없음으로 멈춘
작업을 사람이 확인한 뒤 사람 있음으로 바꾸는 기록(`job.py attended`)."""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest

from helpers import PERMISSION, ROOT, commit_and_switch, git_repo, hook, job

LEAD = os.path.join(ROOT, "hooks", "lead_gate.py")


class HooksCheckTest(unittest.TestCase):
    """`job.py hooks <레포> <경로>...`: 대상 레포의 PreToolUse 훅과 permissions 규칙에 편집 도구 입력을 넣어 본다."""

    def setUp(self):
        folders = [tempfile.TemporaryDirectory() for _ in range(3)]
        for f in folders:
            self.addCleanup(f.cleanup)
        self.repo, self.home, self.lead = (os.path.realpath(f.name) for f in folders)
        os.makedirs(os.path.join(self.repo, ".githooks"))
        os.makedirs(os.path.join(self.repo, "src"))
        self.env = dict(os.environ, HOME=self.home)  # 이 PC 의 실제 사용자 설정을 읽지 않는다
        self.seen = os.path.join(self.lead, "seen.jsonl")

    def settings(self, rel, data):
        path = os.path.join(self.home if rel.startswith("~") else self.repo, rel.lstrip("~/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f)

    def script(self, body):
        """stdin 의 JSON 과 환경을 seen.jsonl 에 남기고 body 를 도는 가짜 훅 명령."""
        path = os.path.join(self.lead, "hook%d.py" % len(os.listdir(self.lead)))
        with open(path, "w", encoding="utf-8") as f:
            f.write("import json, os, sys, time\n"
                    "data = json.load(sys.stdin)\n"
                    "data['env_dir'] = os.environ.get('CLAUDE_PROJECT_DIR')\n"
                    "data['real_cwd'] = os.getcwd()\n"
                    "open(%r, 'a').write(json.dumps(data) + '\\n')\n"
                    "path = data['tool_input']['file_path']\n" % self.seen + body)
        return '"%s" "%s"' % (sys.executable, path)

    def hook_settings(self, rel, command, matcher="Edit|Write", **extra):
        self.settings(rel, {"hooks": {"PreToolUse": [
            {"matcher": matcher, "hooks": [dict({"type": "command", "command": command}, **extra)]}]}})

    def check(self, *paths):
        return job(self.lead, "hooks", self.repo, *paths, env=self.env)

    ASK_GITHOOKS = ("if '/.githooks/' in path:\n"
                    "    print(json.dumps({'hookSpecificOutput': {'hookEventName': 'PreToolUse', "
                    "'permissionDecision': 'ask', 'permissionDecisionReason': 'git hook 은 사람이 본다'}}))\n")

    def test_훅이_없는_레포는_통과한다(self):
        r = self.check(".githooks/pre-commit", "src/a.py")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("통과", r.stdout)
        self.assertIn("플러그인", r.stdout)  # 켜진 플러그인의 hooks.json 은 보지 않았다는 것을 적는다

    def test_ask_가_나오는_경로와_이유를_낸다(self):
        self.hook_settings(".claude/settings.json", self.script(self.ASK_GITHOOKS))
        r = self.check(".githooks/pre-commit", "src/a.py")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("ask", r.stdout)
        self.assertIn(".githooks/pre-commit", r.stdout)
        self.assertIn("git hook 은 사람이 본다", r.stdout)
        self.assertNotIn("src/a.py", r.stdout)

    def test_훅에_넣는_입력(self):
        self.hook_settings(".claude/settings.json", self.script(""))
        self.assertEqual(self.check("src/a.py").returncode, 0)
        with open(self.seen) as f:
            rows = [json.loads(line) for line in f]
        self.assertEqual(sorted(r["tool_name"] for r in rows), ["Edit", "Write"])
        for row in rows:
            self.assertEqual(row["hook_event_name"], "PreToolUse")
            self.assertEqual(row["tool_input"]["file_path"], os.path.join(self.repo, "src", "a.py"))
            self.assertEqual(row["cwd"], self.repo)
            self.assertEqual(os.path.realpath(row["real_cwd"]), self.repo)
            self.assertEqual(row["env_dir"], self.repo)

    def test_폴더는_그_안의_가짜_파일로_넣는다(self):
        self.hook_settings(".claude/settings.json", self.script(self.ASK_GITHOOKS))
        r = self.check(".githooks")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        with open(self.seen) as f:
            path = json.loads(f.readline())["tool_input"]["file_path"]
        self.assertEqual(os.path.dirname(path), os.path.join(self.repo, ".githooks"))

    def test_deny_와_종료_코드_2_는_deny_다(self):
        self.hook_settings(".claude/settings.local.json", self.script(
            "print(json.dumps({'hookSpecificOutput': {'hookEventName': 'PreToolUse', "
            "'permissionDecision': 'deny', 'permissionDecisionReason': '막는다'}}))\n"))
        r = self.check("src/a.py")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("deny", r.stdout)
        self.assertIn("막는다", r.stdout)
        self.hook_settings(".claude/settings.local.json", self.script("print('종료 2 이유', file=sys.stderr)\nsys.exit(2)\n"))
        r = self.check("src/a.py")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("deny", r.stdout)
        self.assertIn("종료 2 이유", r.stdout)

    def test_사용자_설정의_훅도_본다(self):
        self.hook_settings("~/.claude/settings.json", self.script(self.ASK_GITHOOKS), matcher="")
        r = self.check(".githooks/pre-commit")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn(os.path.join(self.home, ".claude", "settings.json"), r.stdout)

    def test_matcher_가_맞지_않는_훅은_돌리지_않는다(self):
        self.hook_settings(".claude/settings.json", self.script("sys.exit(2)\n"), matcher="Bash")
        self.assertEqual(self.check("src/a.py").returncode, 0)
        self.assertFalse(os.path.exists(self.seen))
        self.hook_settings(".claude/settings.json", self.script("sys.exit(2)\n"), matcher="*")
        self.assertEqual(self.check("src/a.py").returncode, 1)

    def test_훅_자체가_실패하면_종료_코드_2(self):
        cases = {"다른 종료 코드": ("sys.exit(3)\n", {}),
                 "읽을 수 없는 JSON": ("print('{not json')\n", {}),
                 "시간 초과": ("time.sleep(30)\n", {"timeout": 1})}
        for name, (body, extra) in cases.items():
            self.hook_settings(".claude/settings.json", self.script(body), **extra)
            started = time.time()
            r = self.check("src/a.py")
            self.assertEqual(r.returncode, 2, name + r.stdout + r.stderr)
            self.assertIn("훅 실패", r.stdout, name)
            self.assertLess(time.time() - started, 20, name)  # 훅의 30초를 기다리지 않았다

    def test_훅_실패와_ask_가_함께면_2(self):
        self.settings(".claude/settings.json", {"hooks": {"PreToolUse": [
            {"matcher": "Edit", "hooks": [{"type": "command", "command": self.script(self.ASK_GITHOOKS)},
                                          {"type": "command", "command": self.script("sys.exit(3)\n")}]}]}})
        r = self.check(".githooks/pre-commit")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("ask", r.stdout)
        self.assertIn("훅 실패", r.stdout)

    def test_경로를_하나도_안_주면_2(self):
        r = job(self.lead, "hooks", self.repo, env=self.env)
        self.assertEqual(r.returncode, 2)
        r = job(self.lead, "hooks", env=self.env)
        self.assertEqual(r.returncode, 2)

    def test_없는_레포는_2(self):
        r = job(self.lead, "hooks", os.path.join(self.lead, "없음"), "a.py", env=self.env)
        self.assertEqual(r.returncode, 2)

    def test_permissions_의_ask_와_deny_규칙도_본다(self):
        self.settings(".claude/settings.json", {"permissions": {"ask": ["Edit(.githooks/**)"],
                                                               "deny": ["Edit(/secret/*)", "Bash(git push:*)"]}})
        r = self.check(".githooks/pre-commit", "secret/key.txt", "src/a.py")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("Edit(.githooks/**)", r.stdout)
        self.assertIn("Edit(/secret/*)", r.stdout)
        self.assertNotIn("src/a.py", r.stdout)
        # 괄호 없는 규칙은 그 도구의 모든 경로다
        self.settings("~/.claude/settings.json", {"permissions": {"ask": ["Edit"]}})
        r = self.check("src/a.py")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("src/a.py", r.stdout)

    def test_permissions_규칙의_경로_기준(self):
        # // 는 파일시스템 맨 위 기준의 절대 경로다
        self.settings(".claude/settings.json", {"permissions": {"deny": ["Edit(//%s/src/**)" % self.repo.strip("/")]}})
        self.assertEqual(self.check("src/a.py").returncode, 1)
        self.assertEqual(self.check(".githooks/pre-commit").returncode, 0)
        # ~/ 는 홈 기준이다. 레포가 홈 밖이면 맞지 않는다
        self.settings(".claude/settings.json", {"permissions": {"deny": ["Edit(~/src/**)"]}})
        self.assertEqual(self.check("src/a.py").returncode, 0)
        # 슬래시로 시작하지 않는 ask·deny 규칙은 어느 깊이에서든 맞는다
        self.settings(".claude/settings.json", {"permissions": {"ask": ["Edit(hooks/**)", "Edit(.env)"]}})
        self.assertEqual(self.check("src/hooks/x.sh").returncode, 1)
        self.assertEqual(self.check("src/.env").returncode, 1)
        self.assertEqual(self.check("src/a.py").returncode, 0)
        # * 는 / 를 넘지 않는다
        self.settings(".claude/settings.json", {"permissions": {"ask": ["Edit(/src/*.py)"]}})
        self.assertEqual(self.check("src/a.py").returncode, 1)
        self.assertEqual(self.check("src/deep/a.py").returncode, 0)

    def test_사용자_설정의_슬래시_규칙은_홈의_claude_폴더_기준이다(self):
        self.settings("~/.claude/settings.json", {"permissions": {"deny": ["Edit(/src/**)"]}})
        self.assertEqual(self.check("src/a.py").returncode, 0)

    def test_Read_deny_는_편집도_막고_Write_규칙은_경로에_맞추지_않는다(self):
        # 문서: Read(path) deny 는 같은 경로의 편집도 막는다. Write(path) 규칙은 경로에 맞지 않는다(Edit 규칙이 Write 를 덮는다)
        self.settings(".claude/settings.json", {"permissions": {"deny": ["Read(src/**)"], "ask": ["Write(.githooks/**)"]}})
        self.assertEqual(self.check("src/a.py").returncode, 1)
        self.assertEqual(self.check(".githooks/pre-commit").returncode, 0)

    def test_옛_형식_decision_block_도_deny_다(self):
        self.hook_settings(".claude/settings.json", self.script("print(json.dumps({'decision': 'block', 'reason': '옛 형식'}))\n"))
        r = self.check("src/a.py")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("옛 형식", r.stdout)

    def test_JSON_이_아닌_글만_찍는_훅은_통과다(self):
        self.hook_settings(".claude/settings.json", self.script("print('그냥 글')\n"))
        self.assertEqual(self.check("src/a.py").returncode, 0)

    def test_matcher_의_이름_목록과_정규식(self):
        self.hook_settings(".claude/settings.json", self.script("sys.exit(2)\n"), matcher="Bash, Write")
        self.assertEqual(self.check("src/a.py").returncode, 1)
        self.hook_settings(".claude/settings.json", self.script("sys.exit(2)\n"), matcher="Edi")  # 이름은 정확히 맞춘다
        self.assertEqual(self.check("src/a.py").returncode, 0)
        self.hook_settings(".claude/settings.json", self.script("sys.exit(2)\n"), matcher="^Ed.*")
        self.assertEqual(self.check("src/a.py").returncode, 1)

    def test_command_가_아닌_훅은_검사하지_못했다고_적는다(self):
        self.settings(".claude/settings.json", {"hooks": {"PreToolUse": [
            {"matcher": "", "hooks": [{"type": "prompt", "prompt": "x"}]}]}})
        r = self.check("src/a.py")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("prompt", r.stdout)

    def test_설정_모양이_어긋나도_훅_실패로_2(self):
        # 예외로 죽으면 종료 코드 1 이 「걸림」과 겹친다
        cases = {"command 가 없는 훅": {"hooks": {"PreToolUse": [{"matcher": "", "hooks": [{"type": "command"}]}]}},
                 "객체가 아닌 설정": [],
                 "문자열이 아닌 규칙": {"permissions": {"ask": [1]}},
                 "숫자가 아닌 timeout": {"hooks": {"PreToolUse": [{"matcher": "", "hooks": [
                     {"type": "command", "command": self.script(""), "timeout": "x"}]}]}}}
        for name, data in cases.items():
            self.settings(".claude/settings.json", data)
            r = self.check("src/a.py")
            self.assertEqual(r.returncode, 2, name + r.stdout + r.stderr)
            self.assertIn("훅 실패", r.stdout, name)

    def test_모르는_옵션은_2_로_거부하고_대시_두_개_뒤는_경로다(self):
        # 모든 명령이 모르는 옵션을 받지 않는다. hooks 는 그 거부도 종료 코드 2 로 끝낸다(1 은 걸림)
        r = self.check("--x")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("모르는 옵션: --x", r.stderr)
        r = self.check("--", "--x")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_써_보기_세션에서도_검사한다(self):
        env = dict(self.env, FADE_TRY_REPO=self.home)  # 리드 폴더 밖을 가리키는 써 보기 세션
        r = job(self.lead, "hooks", self.repo, "src/a.py", env=env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_괄호_없는_Write_규칙은_Write_를_건다(self):
        self.settings(".claude/settings.json", {"permissions": {"ask": ["Write"]}})
        r = self.check("src/a.py")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("src/a.py (Write)", r.stdout)

    def test_리드_폴더가_git_레포가_아니어도_돈다(self):
        self.assertFalse(os.path.isdir(os.path.join(self.lead, ".git")))
        self.assertEqual(self.check("src/a.py").returncode, 0)


class AttendedTest(unittest.TestCase):
    """`job.py attended <누가 무엇을 근거로>`: 사람 없음으로 시작한 작업을 사람 있음으로 바꾼다."""

    def setUp(self):
        self.repo = git_repo()
        self.addCleanup(self.repo.cleanup)
        self.cwd = self.repo.name
        commit_and_switch(self.cwd, "feat/x")

    def ask_permission(self):
        payload = {"hook_event_name": "PermissionRequest", "tool_name": "Edit", "cwd": self.cwd,
                   "tool_input": {"file_path": os.path.join(self.cwd, ".githooks", "pre-commit")}}
        r = hook(PERMISSION, json.dumps(payload))
        return json.loads(r.stdout)["hookSpecificOutput"] if r.stdout.strip() else None

    def test_사람_있음으로_바꾸면_승인_창을_사용자에게_넘긴다(self):
        job(self.cwd, "start", "작업", "--unattended")
        self.assertIsNotNone(self.ask_permission())
        r = job(self.cwd, "attended", "사용자가 리드 대화에서 .githooks 편집을 승인하겠다고 했다")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIsNone(self.ask_permission())
        show = job(self.cwd, "show").stdout
        self.assertIn("사람 있음으로 바뀜(커밋 ", show)
        self.assertIn("사용자가 리드 대화에서 .githooks 편집을 승인하겠다고 했다", show)
        self.assertNotIn("- 사람 없음:", show)

    def test_멈춤과_따로다(self):
        job(self.cwd, "start", "작업", "--unattended")
        job(self.cwd, "stop", "확인 창이 거부됐다")
        self.assertEqual(job(self.cwd, "attended", "사용자가 확인했다").returncode, 0)
        self.assertIn("상태: 멈춤", job(self.cwd, "show").stdout)  # 멈춤은 resume 이 푼다
        self.assertEqual(job(self.cwd, "resume", "사용자가 확인했다").returncode, 0)
        self.assertIn("상태: 진행 중", job(self.cwd, "show").stdout)

    def test_근거가_비면_거부한다(self):
        job(self.cwd, "start", "작업", "--unattended")
        self.assertNotEqual(job(self.cwd, "attended", " ").returncode, 0)
        self.assertNotEqual(job(self.cwd, "attended").returncode, 0)
        self.assertIsNotNone(self.ask_permission())

    def test_이미_사람_있음인_작업은_거부한다(self):
        job(self.cwd, "start", "작업")
        r = job(self.cwd, "attended", "사용자가 확인했다")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("이미 사람 있음", r.stderr)
        job2 = git_repo()
        self.addCleanup(job2.cleanup)
        commit_and_switch(job2.name, "feat/y")
        job(job2.name, "start", "작업", "--unattended")
        self.assertEqual(job(job2.name, "attended", "확인").returncode, 0)
        self.assertNotEqual(job(job2.name, "attended", "다시").returncode, 0)

    def test_log_와_red_로_감싸_부르지_않는다(self):
        job(self.cwd, "start", "작업", "--unattended")
        r = job(self.cwd, "log", "기준", 'job.py attended "확인"')
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("attended", r.stderr)


class AttendedLeadOnlyTest(unittest.TestCase):
    """워커와 사람 없는 작업을 돈 세션은 attended 를 스스로 남기지 못한다(lead_gate)."""

    def setUp(self):
        repo = git_repo()
        self.addCleanup(repo.cleanup)
        self.wt = os.path.realpath(repo.name)
        commit_and_switch(self.wt, "feat/x")
        logs = tempfile.TemporaryDirectory()
        self.addCleanup(logs.cleanup)
        self.logs = logs.name

    def transcript(self, first, commands=()):
        path = os.path.join(self.logs, "s%d.jsonl" % len(os.listdir(self.logs)))
        rows = [{"type": "user", "cwd": self.wt, "message": {"role": "user", "content": first}}]
        rows += [{"type": "assistant", "cwd": self.wt, "message": {"role": "assistant", "content": [
            {"type": "tool_use", "id": "t", "name": "Bash", "input": {"command": c}}]}} for c in commands]
        with open(path, "w", encoding="utf-8") as f:
            f.write("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n")
        return path

    def gate(self, transcript):
        payload = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "cwd": self.wt, "transcript_path": transcript,
                   "tool_input": {"command": 'job.py attended "사용자가 승인한다"'}}
        r = hook(LEAD, json.dumps(payload))
        out = json.loads(r.stdout)["hookSpecificOutput"] if r.stdout.strip() else {}
        return out.get("permissionDecision")

    def test_워커가_직접_치면_거부한다(self):
        job(self.wt, "start", "작업", "--unattended")
        worker = self.transcript("fade:job 스킬로 아래 계획서를 수행한다. 사용자: 없음\n\n# 작업: x")
        self.assertEqual(self.gate(worker), "deny")
        own = self.transcript("작업해 줘", ['job.py start --unattended "작업"'])
        self.assertEqual(self.gate(own), "deny")

    def test_리드는_남긴다(self):
        job(self.wt, "start", "작업", "--unattended")
        lead = self.transcript("이슈 39 를 워커에 맡겨 줘")
        self.assertIsNone(self.gate(lead))
        self.assertEqual(subprocess.run([sys.executable, os.path.join(ROOT, "skills", "job", "job.py"), "attended",
                                         "리드가 사용자 확인을 받았다"], cwd=self.wt).returncode, 0)


if __name__ == "__main__":
    unittest.main()
