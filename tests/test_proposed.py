"""검사 제안(hardener)은 병합 앞에서 돈다. job.py proposed 가 그 결과를 남기고, 병합 조건이 그 기록을 본다.
리뷰 훅은 job.py proposed 직전에 세션 기록에서 fade:hardener 를 부른 흔적을 본다."""
import json
import os
import subprocess
import tempfile
import time
import unittest

from helpers import ROOT, commit_and_switch, commit_file, fake_gh, gh_calls, git_repo, hook, job, must
from test_review_runs import REVIEW_GATE, Transcript

HARDENER = "fade:hardener"
MISSING = "검사 제안: 기록이 없다"


class ProposedTest(unittest.TestCase):
    def setUp(self):
        self.repo = git_repo()
        self.addCleanup(self.repo.cleanup)
        self.cwd = self.repo.name
        commit_and_switch(self.cwd, "feat/x")
        must(job(self.cwd, "start", "--base=main", "작업"))

    def check(self):
        return job(self.cwd, "check").stdout

    def test_기록이_없으면_병합_조건에서_빠진_것으로_나오고_채우는_방법을_알린다(self):
        line = [l for l in self.check().splitlines() if MISSING in l]
        self.assertEqual(len(line), 1, self.check())
        for word in ("`fade:hardener`", "job.py proposed", "ask --stop"):
            self.assertIn(word, line[0])

    def gh(self, api):
        """api 는 gh api 경로에서 (종료 코드, stdout, stderr) 로 가는 dict. 그 가짜 gh 를 PATH 앞에 둔 환경을 돌려준다."""
        bin_ = tempfile.TemporaryDirectory()
        self.addCleanup(bin_.cleanup)
        self.bin = fake_gh(bin_.name, api=api)
        return dict(os.environ, PATH=self.bin + os.pathsep + os.environ["PATH"])

    @staticmethod
    def body(text):
        return (0, json.dumps({"body": text}), "")

    def test_제안_수와_요약을_남기면_채워지고_show_에_나온다(self):
        env = self.gh({"repos/o/r/issues/9": self.body("검사 초안:\n```py\nassert x\n```\n돌린 곳: <임시 폴더>/a.py")})
        r = job(self.cwd, "proposed", "2", "https://github.com/o/r/issues/9", env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(gh_calls(self.bin), ["api repos/o/r/issues/9"])
        self.assertNotIn("검사 제안", self.check())
        self.assertIn("- 검사 제안: 2개 — https://github.com/o/r/issues/9", job(self.cwd, "show").stdout)

    def test_제안이_없어도_0_으로_남긴다(self):
        env = self.gh({})
        must(job(self.cwd, "proposed", "0", "늦게 잡힌 것이 없다", env=env))
        self.assertNotIn("검사 제안", self.check())
        self.assertEqual(gh_calls(self.bin), [])

    def test_올린_이슈_본문에_OS_임시_폴더_경로가_있으면_거부하고_기록하지_않는다(self):
        temp = tempfile.gettempdir()
        for path, text in (("/tmp/tmp.abc/test_x.py", None), ("/private/tmp/claude-501/s/1/scratchpad/draft.py", None),
                           ("/var/folders/xy/T/tmp.1/a.sh", None), ("/private/var/folders/xy/T/b", None), ("/tmp", None),
                           (os.path.join(temp, "c.py"), None),
                           ("/tmp", "초안은 /tmp에 두었다"), ("/var/folders", "재현 파일은 /var/folders에 있다"),
                           ("/tmp", "경로는 /tmp."), ("/tmp/x.py", "초안:/tmp/x.py"),
                           ("/tmp/x", "초안을/tmp/x 에"), ("/tmp/a.py", "(/tmp/a.py)")):
            with self.subTest(path=path, text=text):
                env = self.gh({"repos/o/r/issues/9": self.body(text or "검사 초안: `%s` 를 보라" % path)})
                r = job(self.cwd, "proposed", "1", "https://github.com/o/r/issues/9", env=env)
                self.assertNotEqual(r.returncode, 0, r.stdout)
                self.assertNotIn("Traceback", r.stderr)
                self.assertIn("https://github.com/o/r/issues/9", r.stderr)
                self.assertIn(": " + path + "\n", r.stderr)  # 경로 뒤의 따옴표나 구두점은 경로가 아니다
                self.assertIn(MISSING, self.check())

    def test_이_기계의_임시_폴더도_찾는다(self):
        # TMPDIR 을 고정 뿌리 밖 폴더로 두면 그 폴더 아래 경로도 임시 폴더다
        common = subprocess.run(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"], cwd=ROOT,
                                capture_output=True, text=True).stdout.strip()
        own = tempfile.TemporaryDirectory(dir=common)
        self.addCleanup(own.cleanup)
        env = self.gh({"repos/o/r/issues/9": self.body("초안: %s/d.py" % own.name)})
        env["TMPDIR"] = own.name
        r = job(self.cwd, "proposed", "1", "https://github.com/o/r/issues/9", env=env)
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn(own.name + "/d.py", r.stderr)

    def test_github_주소의_다른_꼴도_읽는다(self):
        for url in ("http://github.com/o/r/issues/9", "https://www.github.com/o/r/issues/9"):
            with self.subTest(url=url):
                env = self.gh({"repos/o/r/issues/9": self.body("/tmp/x")})
                r = job(self.cwd, "proposed", "1", url, env=env)
                self.assertNotEqual(r.returncode, 0, r.stdout)

    def test_제안_0개면_이유에_든_주소를_읽지_않는다(self):
        env = self.gh({})
        must(job(self.cwd, "proposed", "0", "계획서 이슈 https://github.com/o/r/issues/5 에 이미 있다", env=env))
        self.assertEqual(gh_calls(self.bin), [])

    def test_주소_여럿_가운데_하나만_걸려도_거부한다(self):
        env = self.gh({"repos/o/r/issues/9": self.body("초안 내용"), "repos/o/r/issues/10": self.body("/tmp/x/draft.py")})
        r = job(self.cwd, "proposed", "2", "https://github.com/o/r/issues/9 https://github.com/o/r/issues/10", env=env)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("- https://github.com/o/r/issues/10: /tmp/x/draft.py", r.stderr)
        self.assertNotIn("issues/9:", r.stderr)
        self.assertIn(MISSING, self.check())

    def test_댓글_주소는_그_댓글만_읽는다(self):
        # 「다시 일어남」 댓글을 단 옛 이슈의 본문에 임시 경로가 있어도, 이번에 올린 것은 댓글이다
        env = self.gh({"repos/o/r/issues/comments/55": self.body("다시 일어남: 작업 X, PR https://github.com/o/r/pull/3"),
                       "repos/o/r/issues/9": self.body("/tmp/old/draft.py")})
        r = job(self.cwd, "proposed", "1", "https://github.com/o/r/issues/9#issuecomment-55", env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(gh_calls(self.bin), ["api repos/o/r/issues/comments/55"])
        env = self.gh({"repos/o/r/issues/comments/55": self.body("재현: /private/tmp/q/in.txt")})
        r = job(self.cwd, "proposed", "1", "https://github.com/o/r/issues/9#issuecomment-55", env=env)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("/private/tmp/q/in.txt", r.stderr)

    def test_레포_안_경로나_주소_속_tmp_는_임시_폴더로_보지_않는다(self):
        text = "repo/tmp/x.py, build/tmp, https://host/tmp/x, /tmpl/a, ~/tmp/b, ./tmp/c, <임시 폴더>/d"
        env = self.gh({"repos/o/r/issues/9": self.body(text)})
        r = job(self.cwd, "proposed", "1", "https://github.com/o/r/issues/9", env=env)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_본문이_비어도_받는다(self):
        env = self.gh({"repos/o/r/issues/9": (0, json.dumps({"body": None}), "")})
        r = job(self.cwd, "proposed", "1", "https://github.com/o/r/issues/9", env=env)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_올린_이슈를_읽지_못하면_거부하고_까닭을_알린다(self):
        env = self.gh({"repos/o/r/issues/9": (1, "", "HTTP 404: Not Found")})
        r = job(self.cwd, "proposed", "1", "https://github.com/o/r/issues/9", env=env)
        self.assertNotEqual(r.returncode, 0)
        self.assertNotIn("Traceback", r.stderr)
        self.assertIn("HTTP 404", r.stderr)
        self.assertIn(MISSING, self.check())

    def test_주소가_없는_요약은_gh_없이_기록한다(self):
        # 원격이 없거나 GitHub 이 아닌 레포, 이슈를 남기지 못한 작업은 요약만 적는다
        env = self.gh({})
        must(job(self.cwd, "proposed", "2", "원격이 없어 보고에 옮겼다", env=env))
        self.assertEqual(gh_calls(self.bin), [])

    def test_제안_수가_0_이상의_정수가_아니거나_요약이_비면_받지_않는다(self):
        for args in (("둘", "요약"), ("-1", "요약"), ("1.5", "요약"), ("1", " "), ("1",)):
            r = job(self.cwd, "proposed", *args)
            self.assertNotEqual(r.returncode, 0, args)
            self.assertNotIn("Traceback", r.stderr, args)
            self.assertIn("job.py proposed", r.stderr, args)
        self.assertIn(MISSING, self.check())

    def test_이_칸이_없는_옛_기록도_읽고_빠진_것으로_본다(self):
        path = os.path.join(subprocess.run(["git", "rev-parse", "--absolute-git-dir"], cwd=self.cwd, capture_output=True,
                                           text=True).stdout.strip(), "fade-job.json")
        with open(path, encoding="utf-8") as f:
            state = json.load(f)
        del state["proposed"]
        with open(path, "w", encoding="utf-8") as f:
            json.dump(state, f)
        r = job(self.cwd, "show", "--full")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("검사 제안", r.stdout)
        self.assertIn(MISSING, self.check())

    def test_fade_플러그인_레포에서는_검사_제안을_요구하지_않는다(self):
        # fade 가 스스로 도는 hardener 로 자기를 고치지 않게, 플러그인 자신의 레포에서는 이 조건이 없다
        self.assertIn(MISSING, self.check())
        commit_file(self.cwd, ".claude-plugin/plugin.json", json.dumps({"name": "fade"}), "매니페스트")
        self.assertNotIn("검사 제안", self.check())

    def test_다른_플러그인의_레포에서는_요구한다(self):
        commit_file(self.cwd, ".claude-plugin/plugin.json", json.dumps({"name": "other"}), "매니페스트")
        self.assertIn(MISSING, self.check())
        commit_file(self.cwd, ".claude-plugin/plugin.json", "{깨진", "깨진 매니페스트")
        self.assertIn(MISSING, self.check())


class ProposedGateTest(unittest.TestCase):
    """리뷰 훅은 OS 임시 폴더의 레포를 판정하지 않는다. 그래서 이 체크아웃의 git 폴더 안에 레포를 둔다."""

    def setUp(self):
        common = subprocess.run(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"], cwd=ROOT,
                                capture_output=True, text=True).stdout.strip()
        repo = tempfile.TemporaryDirectory(dir=common)
        self.addCleanup(repo.cleanup)
        self.cwd = repo.name
        subprocess.run(["git", "init", "-q", "-b", "main", self.cwd], check=True)
        commit_file(self.cwd, "a.py", "a = 1\n", "처음")
        commit_and_switch(self.cwd, "feat/x")
        self.logs = tempfile.TemporaryDirectory()
        self.addCleanup(self.logs.cleanup)
        self.t = Transcript(self.logs.name)
        self.t.call(HARDENER)  # 작업을 시작하기 전의 호출은 이 작업의 것이 아니다
        time.sleep(0.01)
        must(job(self.cwd, "start", "--base=main", "작업"))
        time.sleep(0.01)

    def raw(self, command='job.py proposed 0 "없음"', transcript=True):
        payload = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "cwd": self.cwd,
                   "tool_input": {"command": command}}
        if transcript:
            payload["transcript_path"] = self.t.path
        r = hook(REVIEW_GATE, json.dumps(payload))
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout) if r.stdout.strip() else {}

    def denied(self, **kw):
        out = self.raw(**kw).get("hookSpecificOutput", {})
        self.assertEqual(out.get("permissionDecision"), "deny", out)
        return out["permissionDecisionReason"]

    def test_작업을_시작한_뒤_hardener_를_부른_흔적이_없으면_막고_띄우라고_알린다(self):
        self.t.call("fade:reviewer")
        self.assertIn("`fade:hardener`", self.denied())

    def test_오류로_끝난_호출은_부른_것으로_치지_않는다(self):
        self.t.call(HARDENER, error=True)
        self.denied()

    def test_hardener_를_부른_뒤에는_받는다(self):
        for shape in ("app", "cli"):
            with self.subTest(shape=shape):
                self.t.call(HARDENER, shape=shape)
                self.assertEqual(self.raw(), {})

    def test_경로로_부르거나_다른_명령과_이어_불러도_본다(self):
        self.denied(command='cd %s && python3 /x/skills/job/job.py proposed 1 "이슈"' % self.cwd)

    def test_proposed_가_아닌_명령에는_말하지_않는다(self):
        for command in ("job.py check", "job.py show", 'echo "job.py proposed 0"'):
            self.assertEqual(self.raw(command=command), {}, command)

    def test_세션_기록을_받지_못하면_막지_않고_판정하지_못했다고_알린다(self):
        out = self.raw(transcript=False)
        self.assertNotIn("permissionDecision", out.get("hookSpecificOutput", {}))
        self.assertIn("판정하지 못했다", out["systemMessage"])


if __name__ == "__main__":
    unittest.main()
