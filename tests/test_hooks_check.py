"""띄우기 전 확인 요구 검사(`job.py hooks`): job 기록이 있는 워크트리에서는 승인 창이 거부되니, 걸리는 경로를 띄우기 전에 알린다."""
import json
import os
import sys
import tempfile
import time
import unittest

from helpers import job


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

    def check(self, *paths, repo=None):
        return job(self.lead, "hooks", repo or self.repo, *paths, env=self.env)

    def verdicts(self, r, shown):
        """그 경로의 결과 줄들을 (판정, 줄)로. 요약 줄에는 ask 와 deny 가 늘 함께 나오니 결과 줄만 본다."""
        rows = [line.partition(": ") for line in r.stdout.splitlines()]
        return [(verdict, line) for verdict, _, line in rows if line.startswith(shown + " (")]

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
        [(verdict, line)] = self.verdicts(r, ".githooks/pre-commit")
        self.assertEqual(verdict, "ask")
        self.assertIn("git hook 은 사람이 본다", line)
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
        [(verdict, line)] = self.verdicts(r, "src/a.py")
        self.assertEqual(verdict, "deny")
        self.assertIn("막는다", line)
        self.hook_settings(".claude/settings.local.json", self.script("print('종료 2 이유', file=sys.stderr)\nsys.exit(2)\n"))
        r = self.check("src/a.py")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        [(verdict, line)] = self.verdicts(r, "src/a.py")
        self.assertEqual(verdict, "deny")
        self.assertIn("종료 2 이유", line)

    def test_훅이_깨진_UTF8_을_내도_그_판정을_읽는다(self):
        # 설정을 읽지 못한 것이 아니라 훅이 낸 deny 다
        self.hook_settings(".claude/settings.local.json", self.script(
            "sys.stderr.buffer.write(b'a\\xec\\x9a b \\xeb\\xa7\\x89\\xeb\\x8a\\x94\\xeb\\x8b\\xa4\\n')\nsys.exit(2)\n"))
        r = self.check("src/a.py")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        [(verdict, line)] = self.verdicts(r, "src/a.py")
        self.assertEqual(verdict, "deny")
        self.assertIn("a\ufffd b 막는다", line)

    def test_사용자_설정의_훅도_본다(self):
        self.hook_settings("~/.claude/settings.json", self.script(self.ASK_GITHOOKS), matcher="")
        r = self.check(".githooks/pre-commit")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        [(verdict, line)] = self.verdicts(r, ".githooks/pre-commit")
        self.assertEqual(verdict, "ask")
        self.assertIn(os.path.join(self.home, ".claude", "settings.json") + " PreToolUse 훅", line)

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
        # ~/ 는 홈 기준이다. 레포가 홈 밖이면 맞지 않고, 홈이 레포면 맞는다
        self.settings(".claude/settings.json", {"permissions": {"deny": ["Edit(~/src/**)"]}})
        self.assertEqual(self.check("src/a.py").returncode, 0)
        self.settings("~/.claude/settings.json", {"permissions": {"deny": ["Edit(~/src/**)"]}})
        self.assertEqual(self.check("src/a.py", repo=self.home).returncode, 1)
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
        self.assertEqual(self.check("src/a.py", repo=os.path.join(self.home, ".claude")).returncode, 1)

    def test_Read_deny_는_편집도_막고_Write_규칙은_경로에_맞추지_않는다(self):
        # 문서: Read(path) deny 는 같은 경로의 편집도 막는다. Write(path) 규칙은 경로에 맞지 않는다(Edit 규칙이 Write 를 덮는다)
        self.settings(".claude/settings.json", {"permissions": {"deny": ["Read(src/**)"], "ask": ["Write(.githooks/**)"]}})
        self.assertEqual(self.check("src/a.py").returncode, 1)
        self.assertEqual(self.check(".githooks/pre-commit").returncode, 0)

    def test_옛_형식_decision_block_도_deny_다(self):
        self.hook_settings(".claude/settings.json", self.script("print(json.dumps({'decision': 'block', 'reason': '옛 형식'}))\n"))
        r = self.check("src/a.py")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        [(verdict, line)] = self.verdicts(r, "src/a.py")
        self.assertEqual(verdict, "deny")
        self.assertIn("옛 형식", line)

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


if __name__ == "__main__":
    unittest.main()
