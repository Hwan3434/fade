"""기록이 공개 PR 에 사용자명을 올리지 않고, 실수 기록이 진짜 실수만 받게 한다."""
import fcntl
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from helpers import (GATE, PERMISSION, ROOT, commit_and_switch, copied, fake_gh, flock_on, git_repo, hook, job, mistakes,
                     must, saved, spied_job)

sys.path.insert(0, os.path.join(ROOT, "skills", "job"))
import job as job_py  # noqa: E402  레포 자리를 알리는 함수를 바꿔 끼우는 단위 테스트가 쓴다


def git_dir(cwd):
    return subprocess.run(["git", "rev-parse", "--absolute-git-dir"], cwd=cwd, capture_output=True,
                          text=True).stdout.strip()


def try_file(cwd, name="out.txt"):
    """tester 가 남기는 자리(`job.py folder try`)의 파일."""
    path = os.path.join(job(cwd, "folder", "try").stdout.strip(), name)
    open(path, "w").close()
    return path


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # 레포와 작업 기록을 클래스마다 한 번 만들고 테스트마다 복사해 쓴다. 테스트가 바꿔도 원본은 그대로다
        origin = git_repo()
        cls.addClassCleanup(origin.cleanup)
        cls.origin = origin.name
        commit_and_switch(cls.origin, "feat/x")
        must(job(cls.origin, "start", "--base=main", "작업"))

    def setUp(self):
        self.repo = copied(self.origin)
        self.addCleanup(self.repo.cleanup)
        self.cwd = self.repo.name
        self.home = tempfile.TemporaryDirectory()  # 진짜 홈의 실수 기록에 닿지 않게 홈도 바꾼다
        self.addCleanup(self.home.cleanup)

    def own_log(self):
        path = os.path.join(self.home.name, "log", "mistakes.jsonl")
        return path, dict(os.environ, FADE_MISTAKES=path)

    def no_log_env(self, home=None):
        """FADE_MISTAKES 를 정하지 않은 환경. 홈은 임시 폴더라 ~/.claude/fade 가 진짜 홈이 아니다."""
        env = {k: v for k, v in os.environ.items() if k != "FADE_MISTAKES"}
        env["HOME"] = home or self.home.name
        return env

    def default_log(self, home=None):
        return os.path.join(home or self.home.name, ".claude", "fade", "mistakes.jsonl")


class MaskTest(Base):
    """show 는 공개 PR 의 기록 댓글로 간다. 사용자명이 든 경로를 두 꼴 모두 가린다."""

    def show_with_home(self, home, text):
        job(self.cwd, "log", "기준", "echo " + text, env=dict(os.environ, HOME=home))
        return saved(self.cwd, env=dict(os.environ, HOME=home))

    def test_임시_폴더_이름에_든_사용자명을_가린다(self):
        out = self.show_with_home("/Users/fade-user", "/private/tmp/claude-501/-Users-fade-user-workspace-x/a.txt")
        self.assertNotIn("fade-user", out)
        self.assertIn("/private/tmp/claude-501/-~-workspace-x/a.txt", out)

    def test_점과_밑줄이_든_홈도_가린다(self):
        # Claude 는 폴더 이름을 만들 때 영숫자가 아닌 글자를 모두 - 로 바꾼다 (/Users/a.b_c → -Users-a-b-c)
        out = self.show_with_home("/Users/a.b_c", "/tmp/claude-501/-Users-a-b-c--claude/x /Users/a.b_c/y")
        self.assertNotIn("a-b-c", out)
        self.assertNotIn("a.b_c", out)
        self.assertIn("/tmp/claude-501/-~--claude/x ~/y", out)

    def test_문장_끝_마침표가_붙은_홈도_가린다(self):
        out = self.show_with_home("/Users/ab", "in /Users/ab. and /Users/ab.c/x")
        self.assertIn("in ~. and /Users/ab.c/x", out)

    def test_이름이_더_긴_다른_사용자는_건드리지_않는다(self):
        out = self.show_with_home("/Users/ab", "-Users-abc-x /Users/abc/y /Users/ab")
        self.assertIn("-Users-abc-x /Users/abc/y ~", out)


JWT_REST = "hbGciOiJIUzI1NiJ9.eyJzdWIiOiJmYWRlLXRlc3QifQ.c2lnbmF0dXJl"
JWT = "eyJ" + JWT_REST  # 가짜 토큰. 머리는 {"alg":"HS256"}, 몸은 {"sub":"fade-test"}, 서명 자리는 글자 signature 다
OPAQUE = "abcDEF0123456789ghij"  # Bearer 뒤에 오는, JWT 꼴이 아닌 가짜 값
HIDDEN = "[토큰 가림]"


class RedactTest(Base):
    """job.py 가 쓰는 파일과 내보내는 기록에 토큰(JWT, Bearer 뒤의 값)이 원문으로 남지 않는다."""

    def read(self, *parts):
        with open(os.path.join(git_dir(self.cwd), *parts), encoding="utf-8") as f:
            return f.read()

    def log(self):
        with open(os.path.join(job(self.cwd, "folder").stdout.strip(), "logs", "01.log"), encoding="utf-8") as f:
            return f.read()

    def test_토큰_꼴만_가리고_비슷한_글은_그대로_둔다(self):
        same = ("Bearer token is missing", "bearer authentication", "Bearer $TOKEN", "Bearer <token>", "Bearer 뒤의 값",
                "monkeyJumpingAroundHere", "eyJabc", "eyJ 로 시작하는 꼴",
                "끝이 Bearer\n/Users/someone/workspace/project")  # 줄이 바뀌면 Bearer 의 값이 아니다
        cases = [(JWT, HIDDEN),
                 ("token=%s 끝" % JWT, "token=%s 끝" % HIDDEN),
                 ('"access_token": "%s"' % JWT, '"access_token": "%s"' % HIDDEN),
                 ("eyJhbGciOiJIUzI1NiJ9", HIDDEN),  # 점 없이 머리만 있는 꼴
                 ("Authorization: Bearer %s" % OPAQUE, "Authorization: Bearer " + HIDDEN),
                 ("authorization: bearer %s" % OPAQUE, "authorization: bearer " + HIDDEN),
                 ("Bearer %s" % JWT, "Bearer " + HIDDEN),
                 ("-H 'Authorization: Bearer %s' -H 'X: y'" % OPAQUE, "-H 'Authorization: Bearer %s' -H 'X: y'" % HIDDEN)]
        for text, want in cases + [(s, s) for s in same]:
            with self.subTest(text=text):
                self.assertEqual(job_py.redact(text), want)
                self.assertEqual(job_py.redact(want), want)  # 한 번 가린 글은 다시 가려도 그대로다

    def test_log_는_명령_출력의_토큰을_가려_파일에_쓴다(self):
        # 토큰은 출력에만 나온다. 명령 글에는 둘로 갈라 적어, 가려진 것이 명령 글이 아니라 출력임을 본다
        r = job(self.cwd, "log", "기준", "printf 'token=eyJ%s\\nAuthorization: Bearer abcDEF%s\\n일반 문장: Bearer token is "
                "missing\\n' " + JWT_REST + " 0123456789ghij; exit 3")
        self.assertEqual(r.returncode, 0, r.stderr)
        log = self.log()
        for text in (log, r.stdout):  # 실패한 log 는 출력의 끝을 세션에도 찍는다
            self.assertIn("token=%s\nAuthorization: Bearer %s\n일반 문장: Bearer token is missing" % (HIDDEN, HIDDEN), text)
            self.assertNotIn(JWT, text)
            self.assertNotIn(OPAQUE, text)

    def test_red_와_green_이_기록에_남기는_출력_끝에도_토큰이_없다(self):
        r = job(self.cwd, "red", "printf 'token=eyJ%s\\n' " + JWT_REST + "; test -f done.txt")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("token=" + HIDDEN, r.stdout)  # red 는 실패 출력의 끝을 세션에 찍는다
        self.assertNotIn(JWT, r.stdout)
        open(os.path.join(self.cwd, "done.txt"), "w").close()
        self.assertEqual(job(self.cwd, "green").returncode, 0)
        raw = self.read("fade-job.json")
        self.assertNotIn(JWT, raw)
        state = json.loads(raw)
        self.assertEqual(state["red"]["tail"], "token=" + HIDDEN)
        self.assertEqual(state["green"]["tail"], "token=" + HIDDEN)

    def test_명령에_적은_토큰은_로그_파일과_내보내는_기록에서_가린다(self):
        self.assertEqual(job(self.cwd, "log", "기준", "echo Authorization: Bearer %s >/dev/null" % OPAQUE).returncode, 0)
        log = self.log()
        self.assertIn("$ echo Authorization: Bearer %s >/dev/null" % HIDDEN, log)
        self.assertNotIn(OPAQUE, log)
        for out in (job(self.cwd, "show").stdout, saved(self.cwd)):
            self.assertNotIn(OPAQUE, out)
        self.assertIn("명령 `echo Authorization: Bearer %s >/dev/null`" % HIDDEN, out)

    def test_요약이_줄인_명령_이름에도_토큰과_홈_경로가_남지_않는다(self):
        # 요약은 명령을 80자로 줄여 보인다. 줄인 뒤에 가리면 잘린 토큰과 홈 경로는 가림 꼴에 맞지 않아 앞부분이 남는다
        home = "/Users/fade-user"
        env = dict(os.environ, HOME=home)
        job(self.cwd, "log", "토큰", "echo %s Bearer %s >/dev/null" % ("x" * 57, OPAQUE), env=env)  # 토큰이 70번째 글자부터
        job(self.cwd, "log", "경로", "echo %s %s/a.txt" % ("x" * 61, home), env=env)  # /Users/fad 에서 잘린다
        out = job(self.cwd, "show", env=env).stdout
        self.assertIn("/Users/fad", job(self.cwd, "show").stdout)  # 홈이 다르면 가리지 않는다: 자르는 자리가 맞다
        self.assertNotIn(OPAQUE[:7], out)
        self.assertNotIn("/Users/fad", out)

    def test_show_는_써_보기_로그와_적은_글의_토큰을_가려_내보내고_그_파일은_고치지_않는다(self):
        # 써 보기 폴더의 파일은 tester 가 쓴다. job.py 는 경로만 받고, 내보낼 때만 가린다
        path = try_file(self.cwd, "out.log")
        with open(path, "w", encoding="utf-8") as f:
            f.write("token=%s\n" % JWT)
        self.assertEqual(job(self.cwd, "tried", "헤더 Authorization: Bearer %s 로 불러 봄" % OPAQUE, path).returncode, 0)
        full = saved(self.cwd)
        self.assertIn("token=" + HIDDEN, full)
        self.assertIn("Bearer %s 로 불러 봄" % HIDDEN, full)
        for text in (full, job(self.cwd, "show").stdout):
            self.assertNotIn(JWT, text)
            self.assertNotIn(OPAQUE, text)
        with open(path, encoding="utf-8") as f:
            self.assertEqual(f.read(), "token=%s\n" % JWT)

    def test_실수_기록에_남기는_글의_토큰도_가린다(self):
        path, env = self.own_log()
        asked = "curl -H 'Authorization: Bearer %s' 가 401 을 낸다"
        self.assertEqual(job(self.cwd, "ask", asked % OPAQUE, "--stop", env=env).returncode, 0)
        [row] = mistakes(path)
        self.assertEqual(row["what"], asked % HIDDEN)


class TempRepoTest(Base):
    """OS 임시 폴더의 레포(테스트, 써 보기)는 FADE_MISTAKES 를 정하지 않으면 진짜 실수 기록에 쓰지 않는다."""

    def test_멈춤_질문과_slip_은_임시_레포에서_기본_실수_기록에_쓰지_않는다(self):
        env = self.no_log_env()
        r = job(self.cwd, "slip", "user", "브랜치 이름을 어겼다", env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("임시 폴더", r.stdout)
        self.assertEqual(job(self.cwd, "ask", "--stop", "멈춤", env=env).returncode, 0)
        self.assertFalse(os.path.exists(self.default_log()))

    def test_pr_과_mark_도_임시_레포에서는_기본_실수_기록을_건드리지_않는다(self):
        env = self.no_log_env()
        log = self.default_log()
        os.makedirs(os.path.dirname(log))
        row = {"time": "2999-01-01T00:00:00+0000", "repo": os.path.realpath(self.cwd), "branch": "feat/x", "pr": "",
               "source": "ci", "what": "진짜 기록의 줄", "handled": ""}
        with open(log, "w", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
        self.assertEqual(job(self.cwd, "pr", "https://github.com/o/r/pull/7", env=env).returncode, 0)
        r = job(self.cwd, "mark", "1", "x", env=env)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("임시 폴더", r.stderr)
        self.assertEqual(mistakes(log), [row])
        self.assertFalse(os.path.exists(log + ".lock"))

    def test_mark_는_git_레포_밖에서는_임시_폴더라도_기본_실수_기록을_고친다(self):
        # hardener 는 세션 임시 폴더 같은 레포 밖에서 mark 를 부를 수 있다. 고치는 것은 전역 기록이다
        env = self.no_log_env()
        log = self.default_log()
        os.makedirs(os.path.dirname(log))
        with open(log, "w", encoding="utf-8") as f:
            f.write(json.dumps({"time": "2026-01-01T00:00:00+0000", "what": "x", "handled": ""}) + "\n")
        outside = tempfile.TemporaryDirectory()
        self.addCleanup(outside.cleanup)
        r = subprocess.run([sys.executable, os.path.join(ROOT, "skills", "job", "job.py"), "mark", "1", "처리됨"],
                           cwd=outside.name, env=env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(mistakes(log)[0]["handled"], "처리됨")

    def test_FADE_MISTAKES_를_정하면_임시_레포에서도_쓴다(self):
        path, env = self.own_log()
        self.assertEqual(job(self.cwd, "slip", "user", "지적", env=env).returncode, 0)
        self.assertEqual(len(mistakes(path)), 1)

    def test_macOS_의_tmp_링크_아래_레포도_임시_레포다(self):
        if not os.path.isdir("/tmp"):
            self.skipTest("/tmp 가 없다")
        d = tempfile.TemporaryDirectory(dir="/tmp")  # macOS 에서 /tmp 는 /private/tmp 를 가리키는 링크다
        self.addCleanup(d.cleanup)
        subprocess.run(["git", "init", "-q", "-b", "main", d.name], check=True)
        commit_and_switch(d.name, "feat/x")
        job(d.name, "start", "--base=main", "작업")
        self.assertEqual(job(d.name, "slip", "user", "지적", env=self.no_log_env()).returncode, 0)
        self.assertFalse(os.path.exists(self.default_log()))

    def hook(self, script, payload, env):
        payload = dict(payload, cwd=self.cwd)
        r = hook(script, json.dumps(payload), env=env)
        return json.loads(r.stdout)["hookSpecificOutput"]

    def test_훅도_임시_레포에서는_기본_실수_기록에_쓰지_않고_막기는_한다(self):
        env = self.no_log_env()
        bin_ = tempfile.TemporaryDirectory()  # 검사 줄이 없는 가짜 gh. PATH 에서 폴더를 빼면 같은 폴더의 git 도 사라진다
        self.addCleanup(bin_.cleanup)
        env["PATH"] = fake_gh(bin_.name, 0) + os.pathsep + env["PATH"]
        gate = self.hook(GATE, {"hook_event_name": "PreToolUse", "tool_name": "Bash",
                                "tool_input": {"command": "gh pr merge 3 --squash"}}, env)
        self.assertEqual(gate["permissionDecision"], "deny")
        ask = self.hook(PERMISSION, {"hook_event_name": "PermissionRequest", "tool_name": "Bash",
                                     "tool_input": {"command": "git rebase origin/main"}}, env)
        self.assertEqual(ask["decision"]["behavior"], "deny")
        self.assertFalse(os.path.exists(self.default_log()))

    def test_써_보기_세션은_임시_폴더_밖의_레포에서도_기본_실수_기록에_쓰지_않는다(self):
        # 임시 폴더도 다른 레포의 .git 안도 아닌 자리는 이 체크아웃의 작업 폴더뿐이다. 그 자리여야 표시만으로 걸러진다
        outside = tempfile.TemporaryDirectory(dir=ROOT, prefix=".fade-test-")
        self.addCleanup(outside.cleanup)
        subprocess.run(["git", "init", "-q", "-b", "main", outside.name], check=True)
        commit_and_switch(outside.name, "feat/x")
        if job_py.throwaway(outside.name):
            self.skipTest("이 체크아웃이 임시 폴더나 .git 안에 있어 표시 없이도 걸러진다")
        env = dict(self.no_log_env(), FADE_TRY_REPO=outside.name)
        job(outside.name, "start", "--base=main", "작업", env=env)
        r = job(outside.name, "slip", "user", "써 보기의 지적", env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(os.path.exists(self.default_log()))
        r = job(outside.name, "slip", "user", "표시가 없는 세션의 지적", env=self.no_log_env())
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual([m["what"] for m in mistakes(self.default_log())], ["표시가 없는 세션의 지적"])

    def in_git_dir(self):
        """이 체크아웃의 git 폴더 안(임시 폴더 밖)에 만든 레포. PR 42 의 써 보기 레포가 이 자리에 있었다."""
        common = subprocess.run(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"], cwd=ROOT,
                                capture_output=True, text=True).stdout.strip()
        inside = tempfile.TemporaryDirectory(dir=common)
        self.addCleanup(inside.cleanup)
        subprocess.run(["git", "init", "-q", "-b", "main", inside.name], check=True)
        commit_and_switch(inside.name, "feat/x")
        job(inside.name, "start", "--base=main", "작업")
        return inside.name

    def test_다른_레포의_git_폴더_안_레포는_기본_실수_기록에_쓰지_않는다(self):
        inside = self.in_git_dir()
        r = job(inside, "slip", "user", "지적", env=self.no_log_env())
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(".git 안", r.stdout)
        self.assertIn("임시 폴더", r.stdout)
        self.assertEqual(job(inside, "ask", "--stop", "멈춤", env=self.no_log_env()).returncode, 0)
        self.assertFalse(os.path.exists(self.default_log()))

    def test_다른_레포의_git_폴더_안_레포에서는_훅도_쓰지_않고_막기는_한다(self):
        inside = self.in_git_dir()
        env = self.no_log_env()
        bin_ = tempfile.TemporaryDirectory()
        self.addCleanup(bin_.cleanup)
        env["PATH"] = fake_gh(bin_.name, 0) + os.pathsep + env["PATH"]
        payload = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "cwd": inside,
                   "tool_input": {"command": "gh pr merge 3 --squash"}}
        gate = json.loads(hook(GATE, json.dumps(payload), env=env).stdout)["hookSpecificOutput"]
        self.assertEqual(gate["permissionDecision"], "deny")
        self.assertFalse(os.path.exists(self.default_log()))

    def test_다른_레포의_git_폴더_안_레포에서는_mark_도_기본_실수_기록을_고치지_않는다(self):
        inside = self.in_git_dir()
        log = self.default_log()
        os.makedirs(os.path.dirname(log))
        with open(log, "w", encoding="utf-8") as f:
            f.write(json.dumps({"time": "2026-01-01T00:00:00+0000", "what": "x", "handled": ""}) + "\n")
        r = job(inside, "mark", "1", "처리됨", env=self.no_log_env())
        self.assertNotEqual(r.returncode, 0)
        self.assertIn(".git 안", r.stderr)
        self.assertEqual(mistakes(log)[0]["handled"], "")

    def test_FADE_MISTAKES_를_정하면_git_폴더_안_레포도_그_파일에_쓴다(self):
        inside = self.in_git_dir()
        path, env = self.own_log()
        self.assertEqual(job(inside, "slip", "user", "지적", env=env).returncode, 0)
        self.assertEqual([m["what"] for m in mistakes(path)], ["지적"])


class OrdinaryRepoTest(Base):
    """임시 폴더도 다른 레포의 .git 안도 아닌 보통 레포는 기본 실수 기록에 쓴다. 테스트의 레포는 모두 임시 폴더에 있어,
    레포 자리를 알리는 두 함수를 바꿔 끼워 본다."""

    def test_보통_레포는_기본_실수_기록에_쓴다(self):
        ordinary = "/Users/someone/workspace/app"
        saved = {k: os.environ.get(k) for k in ("FADE_MISTAKES", "FADE_TRY_REPO", "HOME")}
        self.addCleanup(lambda: [os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
                                 for k, v in saved.items()])
        os.environ.pop("FADE_MISTAKES")
        os.environ.pop("FADE_TRY_REPO", None)
        os.environ["HOME"] = self.home.name  # 진짜 홈의 실수 기록에 닿지 않게
        with mock.patch.object(job_py, "under_temp", lambda path: False), \
                mock.patch.object(job_py, "main_checkout", lambda cwd: ordinary), \
                mock.patch.object(job_py, "top_dir", lambda cwd: ordinary):
            self.assertFalse(job_py.skips_default(self.cwd))
            self.assertEqual(job_py.add_mistake(self.cwd, {}, "user", "지적"), self.default_log())
        self.assertEqual([m["what"] for m in mistakes(self.default_log())], ["지적"])

    def test_top_dir_이나_main_checkout_이_git_폴더_안이면_건너뛴다(self):
        env = {k: v for k, v in os.environ.items() if k not in ("FADE_MISTAKES", "FADE_TRY_REPO")}
        with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(job_py, "under_temp", lambda path: False):
            for top, main, skips in (("/w/app/.git/worktrees/x/try", "/w/app", True), ("/w/app", "/w/app/.git/try", True),
                                     ("/w/app", "/w/app", False), ("/w/app.git/x", "/w/app.git/x", False)):
                with mock.patch.object(job_py, "main_checkout", lambda cwd: main), \
                        mock.patch.object(job_py, "top_dir", lambda cwd: top):
                    self.assertEqual(job_py.skips_default(self.cwd), skips, (top, main))


GIT = ["git", "-c", "user.name=fade-test", "-c", "user.email=fade-test@example.invalid"]


def git(cwd, *args):
    subprocess.run(GIT + list(args), cwd=cwd, check=True, capture_output=True)


class SubmoduleTest(unittest.TestCase):
    """진짜 git 서브모듈 안의 작업. 서브모듈의 git 폴더는 <바깥>/.git/modules/<이름> 이라, 그 경로를 레포로 남기면
    연습용 레포(다른 레포의 .git 안)로 걸러졌다. 레포는 서브모듈의 작업 폴더(<바깥>/<이름>)다."""

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = d.name
        self.home = os.path.join(self.root, "home")  # 진짜 홈의 실수 기록에 닿지 않게
        self.repo = os.path.join(self.root, "lib-src")  # 보통 레포. 서브모듈의 원본도 된다
        self.outer = os.path.join(self.root, "outer")
        self.sub = os.path.join(self.outer, "lib")
        self.repo_wt, self.sub_wt = os.path.join(self.root, "lib-src-wt"), os.path.join(self.root, "lib-wt")
        for path in (self.repo, self.outer):
            git(self.root, "init", "-q", path)
            git(path, "commit", "-q", "--allow-empty", "-m", "x")
        # 주소를 절대 경로로 준다. 상대 주소는 바깥 레포의 원격 유무에 따라 다르게 풀린다
        git(self.outer, "-c", "protocol.file.allow=always", "submodule", "add", "-q", self.repo, "lib")
        git(self.repo, "worktree", "add", "-q", "-b", "feat/y", self.repo_wt)
        git(self.sub, "worktree", "add", "-q", "-b", "feat/x", self.sub_wt)

    def env(self, **extra):
        """FADE_MISTAKES 와 FADE_TRY_REPO 를 빼고 홈을 임시 폴더로 바꾼 환경. extra 로 다시 넣는다."""
        env = {k: v for k, v in os.environ.items() if k not in ("FADE_MISTAKES", "FADE_TRY_REPO")}
        return mock.patch.dict(os.environ, dict(env, HOME=self.home, **extra), clear=True)

    def default_log(self):
        return os.path.join(self.home, ".claude", "fade", "mistakes.jsonl")

    def assertSamePath(self, got, want):
        self.assertEqual(os.path.realpath(got), os.path.realpath(want))

    def test_main_checkout_은_작업_폴더를_돌려주고_모르면_git_폴더를_돌려준다(self):
        bare = os.path.join(self.root, "bare.git")
        git(self.root, "init", "-q", "--bare", bare)
        for cwd, want in ((self.repo, self.repo), (self.repo_wt, self.repo), (self.sub, self.sub),
                          (self.sub_wt, self.sub), (bare, bare)):
            with self.subTest(cwd=os.path.relpath(cwd, self.root)):
                self.assertSamePath(job_py.main_checkout(cwd), want)

    def test_core_worktree_가_절대_경로여도_그_폴더를_돌려준다(self):
        common = os.path.join(self.outer, ".git", "modules", "lib")
        git(self.root, "--git-dir=" + common, "config", "core.worktree", os.path.realpath(self.sub))
        for cwd in (self.sub, self.sub_wt):
            with self.subTest(cwd=os.path.relpath(cwd, self.root)):
                self.assertSamePath(job_py.main_checkout(cwd), self.sub)

    def test_서브모듈의_작업_폴더가_지워져도_그_워크트리에서는_작업_폴더_경로를_돌려준다(self):
        # git 은 core.worktree 의 폴더로 옮겨 가려다 없으면 죽는다. 그 실패를 값 없음으로 읽으면 git 폴더로 돌아가 걸러진다
        shutil.rmtree(self.sub)
        self.assertSamePath(job_py.main_checkout(self.sub_wt), self.sub)

    def test_core_worktree_가_config_worktree_로_옮겨져도_읽는다(self):
        # git 2.36 부터 sparse-checkout init 이 core.worktree 를 공통 git 폴더의 config 에서 config.worktree 로 옮긴다.
        # git 판에 기대지 않게 그 꼴을 직접 만든다. config 만 읽으면(--file <공통>/config) 이 값을 놓친다
        common = os.path.join(self.outer, ".git", "modules", "lib")
        for args in (("core.repositoryFormatVersion", "1"), ("extensions.worktreeConfig", "true"),
                     ("--unset", "core.worktree")):
            git(self.root, "--git-dir=" + common, "config", *args)
        git(self.root, "config", "--file", os.path.join(common, "config.worktree"), "core.worktree", "../../../lib")
        r = subprocess.run(["git", "config", "--file", os.path.join(common, "config"), "core.worktree"],
                           capture_output=True, text=True)
        self.assertEqual((r.returncode, r.stdout), (1, ""))  # 전제: config 에는 값이 없다
        for cwd in (self.sub, self.sub_wt):
            with self.subTest(cwd=os.path.relpath(cwd, self.root)):
                self.assertSamePath(job_py.main_checkout(cwd), self.sub)

    def test_서브모듈과_그_워크트리의_실수는_기본_실수_기록에_서브모듈의_작업_폴더로_쓴다(self):
        pr = "https://github.com/o/r/pull/9"
        # 테스트 레포는 모두 임시 폴더라 under_temp 만 바꿔 끼운다. 다른 레포의 .git 안인지는 그대로 본다
        with self.env(), mock.patch.object(job_py, "under_temp", lambda path: False):
            for cwd in (self.sub, self.sub_wt):
                self.assertFalse(job_py.skips_default(cwd), cwd)
                self.assertEqual(job_py.add_mistake(cwd, {}, "user", cwd), self.default_log())
            job_py.fill_pr(self.sub_wt, {"pr": pr, "started": 0})  # 같은 레포, 이 브랜치(feat/x)의 줄만 채운다
        rows = mistakes(self.default_log())
        self.assertEqual([r["what"] for r in rows], [self.sub, self.sub_wt])
        for row in rows:
            self.assertSamePath(row["repo"], self.sub)
        self.assertEqual(rows[0]["repo"], rows[1]["repo"])  # fill_pr 는 repo 칸을 글자 그대로 견준다
        self.assertEqual([r["pr"] for r in rows], ["", pr])

    def test_다른_레포의_git_폴더_안_레포는_워크트리를_git_폴더_밖에_두어도_쓰지_않는다(self):
        host = os.path.join(self.root, "host")
        inner, inner_wt = os.path.join(host, ".git", "try"), os.path.join(self.root, "try-wt")
        git(self.root, "init", "-q", host)
        git(self.root, "init", "-q", inner)
        git(inner, "commit", "-q", "--allow-empty", "-m", "x")
        git(inner, "worktree", "add", "-q", "-b", "feat/x", inner_wt)
        with self.env(), mock.patch.object(job_py, "under_temp", lambda path: False):
            for cwd in (inner, inner_wt):
                self.assertTrue(job_py.skips_default(cwd), cwd)
                self.assertIsNone(job_py.add_mistake(cwd, {}, "user", "지적"))
        self.assertFalse(os.path.exists(self.default_log()))

    def test_임시_폴더_아래_서브모듈은_FADE_MISTAKES_를_주어야_그_파일에_쓴다(self):
        with self.env():
            for cwd in (self.sub, self.sub_wt):
                self.assertTrue(job_py.skips_default(cwd), cwd)
                self.assertIsNone(job_py.add_mistake(cwd, {}, "user", "지적"))
        self.assertFalse(os.path.exists(self.default_log()))
        own = os.path.join(self.root, "own", "mistakes.jsonl")
        with self.env(FADE_MISTAKES=own):
            self.assertEqual(job_py.add_mistake(self.sub_wt, {}, "user", "지적"), own)
        rows = mistakes(own)
        self.assertEqual(len(rows), 1)
        self.assertSamePath(rows[0]["repo"], self.sub)


class SlipTest(Base):
    def test_slip_은_출처와_내용을_그_줄에_적는다(self):
        path, env = self.own_log()
        r = job(self.cwd, "slip", "review", "빈 목록에서 첫 원소를 읽었다", env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        row = mistakes(path)[0]
        self.assertEqual((row["source"], row["what"], row["handled"]), ("review", "빈 목록에서 첫 원소를 읽었다", ""))
        self.assertNotIn("key", row)

    def test_실수_기록에_깨진_줄이_있어도_slip_과_pr_이_돈다(self):
        path, env = self.own_log()
        os.makedirs(os.path.dirname(path))
        with open(path, "w", encoding="utf-8") as f:
            f.write('{"source": "ci", "what": "잘린 줄\n')
        self.assertEqual(job(self.cwd, "slip", "review", "이번", env=env).returncode, 0)
        self.assertEqual(job(self.cwd, "pr", "https://github.com/o/r/pull/7", env=env).returncode, 0)
        with open(path, encoding="utf-8") as f:
            last = json.loads(f.read().splitlines()[-1])
        self.assertEqual((last["what"], last["pr"]), ("이번", "https://github.com/o/r/pull/7"))

    def test_실수_기록에_객체가_아닌_줄이_있어도_slip_과_mark_가_죽지_않는다(self):
        path, env = self.own_log()
        job(self.cwd, "slip", "review", "앞", env=env)
        with open(path, "a", encoding="utf-8") as f:
            f.write("[1, 2]\n")
        r = job(self.cwd, "slip", "review", "뒤", env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        r = job(self.cwd, "mark", "2", "x", env=env)
        self.assertNotEqual(r.returncode, 0)
        self.assertNotIn("Traceback", r.stderr)

    def test_tester_가_찾은_버그는_try_로_남긴다(self):
        path, env = self.own_log()
        self.assertEqual(job(self.cwd, "slip", "try", "빈 입력에서 죽었다", env=env).returncode, 0)
        self.assertEqual(mistakes(path)[0]["source"], "try")

    def test_slip_은_job_기록에도_남는다(self):
        # 임시 레포라 실수 기록 파일에 쓰지 않아도, 이 작업에서 slip 이 있었다는 것은 job 기록에 남는다
        job(self.cwd, "slip", "review", "지적", env=self.no_log_env())
        with open(os.path.join(git_dir(self.cwd), "fade-job.json"), encoding="utf-8") as f:
            slips = json.load(f)["slips"]
        self.assertEqual([(s["source"], s["what"]) for s in slips], [("review", "지적")])


class PrFillTest(Base):
    """리뷰 slip 은 PR 을 열기 전에 찍힌다. PR 을 기록하면 이 작업의 줄에 PR 을 채운다."""

    def test_pr_을_기록하면_이_작업의_빈_pr_칸을_채운다(self):
        path, env = self.own_log()
        job(self.cwd, "slip", "review", "리뷰 지적", env=env)
        self.assertEqual(job(self.cwd, "pr", "https://github.com/o/r/pull/7", env=env).returncode, 0)
        self.assertEqual(mistakes(path)[0]["pr"], "https://github.com/o/r/pull/7")

    def test_같은_브랜치_이름의_예전_작업_줄과_다른_레포의_줄은_바꾸지_않는다(self):
        path, env = self.own_log()
        old = {"time": "2020-01-01T00:00:00+0000", "repo": os.path.realpath(self.cwd), "branch": "feat/x", "pr": "",
               "source": "review", "what": "예전", "handled": ""}
        other = dict(old, time="2999-01-01T00:00:00+0000", repo="/elsewhere", what="다른 레포")
        os.makedirs(os.path.dirname(path))
        with open(path, "w", encoding="utf-8") as f:
            f.write(json.dumps(old, ensure_ascii=False) + "\n" + json.dumps(other, ensure_ascii=False) + "\n")
        job(self.cwd, "slip", "review", "이번", env=env)
        job(self.cwd, "pr", "https://github.com/o/r/pull/7", env=env)
        self.assertEqual([(m["what"], m["pr"]) for m in mistakes(path)],
                         [("예전", ""), ("다른 레포", ""), ("이번", "https://github.com/o/r/pull/7")])

    def test_다른_브랜치의_줄은_바꾸지_않는다(self):
        path, env = self.own_log()
        job(self.cwd, "slip", "review", "이번", env=env)
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps({"time": "2999-01-01T00:00:00+0000", "repo": os.path.realpath(self.cwd),
                                "branch": "feat/other", "pr": "", "source": "ci", "what": "다른 브랜치"}) + "\n")
        job(self.cwd, "pr", "https://github.com/o/r/pull/7", env=env)
        self.assertEqual([(m["what"], m["pr"]) for m in mistakes(path)],
                         [("이번", "https://github.com/o/r/pull/7"), ("다른 브랜치", "")])

    def test_시간대가_다르게_찍힌_줄도_시각으로_견준다(self):
        import time as t
        path, env = self.own_log()
        env = dict(env, TZ="Asia/Seoul")
        later = t.gmtime(t.time() + 60 - 12 * 3600)  # 작업 시작 1분 뒤를 UTC-12 로 적은 시각
        os.makedirs(os.path.dirname(path))
        with open(path, "w", encoding="utf-8") as f:
            f.write(json.dumps({"time": t.strftime("%Y-%m-%dT%H:%M:%S-1200", later), "repo": os.path.realpath(self.cwd),
                                "branch": "feat/x", "pr": "", "source": "ci", "what": "다른 시간대"}) + "\n")
        job(self.cwd, "pr", "https://github.com/o/r/pull/7", env=env)
        self.assertEqual(mistakes(path)[0]["pr"], "https://github.com/o/r/pull/7")

    def test_브랜치_이름을_바꾸기_전에_찍힌_이_작업의_줄도_채운다(self):
        path, env = self.own_log()
        job(self.cwd, "slip", "review", "바꾸기 전", env=env)
        subprocess.run(["git", "branch", "-m", "feat/renamed"], cwd=self.cwd, check=True)
        job(self.cwd, "slip", "ci", "바꾼 뒤", env=env)
        job(self.cwd, "pr", "https://github.com/o/r/pull/7", env=env)
        self.assertEqual([m["pr"] for m in mistakes(path)], ["https://github.com/o/r/pull/7"] * 2)

    def test_base_에서_시작해_브랜치를_딴_작업은_base_의_줄을_채우지_않는다(self):
        path, env = self.own_log()
        other = tempfile.TemporaryDirectory()
        self.addCleanup(other.cleanup)
        subprocess.run(["git", "init", "-q", other.name], check=True)
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@x", "commit", "-q", "--allow-empty", "-m", "x"],
                       cwd=other.name, check=True)
        subprocess.run(["git", "switch", "-q", "-C", "main"], cwd=other.name, check=True)
        job(other.name, "start", "--base=main", "작업", env=env)
        job(other.name, "slip", "ci", "main 에서 찍힌 다른 줄", env=env)
        subprocess.run(["git", "switch", "-q", "-c", "feat/z"], cwd=other.name, check=True)
        job(other.name, "slip", "ci", "이 작업", env=env)
        job(other.name, "pr", "https://github.com/o/r/pull/9", env=env)
        self.assertEqual([(m["what"], m["pr"]) for m in mistakes(path)],
                         [("main 에서 찍힌 다른 줄", ""), ("이 작업", "https://github.com/o/r/pull/9")])

    def test_이미_pr_이_있는_줄은_그대로다(self):
        path, env = self.own_log()
        job(self.cwd, "pr", "https://github.com/o/r/pull/7", env=env)
        job(self.cwd, "slip", "ci", "CI", env=env)
        job(self.cwd, "pr", "https://github.com/o/r/pull/8", env=env)
        self.assertEqual(mistakes(path)[0]["pr"], "https://github.com/o/r/pull/7")


class RewriteTest(Base):
    """실수 기록을 다시 쓰는 명령(pr, mark)은 줄바꿈 글자로만 줄을 나눈다. 기록이 이상해도 pr 은 PR 을 작업 기록에 남긴다."""

    def test_줄_구분이_아닌_유니코드_줄바꿈_글자에서_줄을_끊지_않는다(self):
        path, env = self.own_log()
        for what in ("앞\u2028뒤", "가\u2029나\x85다"):
            self.assertEqual(job(self.cwd, "slip", "review", what, env=env).returncode, 0)
        job(self.cwd, "slip", "ci", "셋째", env=env)
        self.assertEqual(job(self.cwd, "pr", "https://github.com/o/r/pull/7", env=env).returncode, 0)
        self.assertEqual([(m["what"], m["pr"]) for m in mistakes(path)],
                         [(w, "https://github.com/o/r/pull/7") for w in ("앞\u2028뒤", "가\u2029나\x85다", "셋째")])
        r = job(self.cwd, "mark", "3", "x", env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual([m["handled"] for m in mistakes(path)], ["", "", "x"])

    def pr_recorded(self, env):
        r = job(self.cwd, "pr", "https://github.com/o/r/pull/7", env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("PR 을 기록했다", r.stdout)
        self.assertIn("https://github.com/o/r/pull/7", job(self.cwd, "show", env=env).stdout)
        return r

    def test_실수_기록에_객체가_아닌_줄이나_글자가_아닌_time_이_있어도_PR_을_남긴다(self):
        path, env = self.own_log()
        job(self.cwd, "slip", "review", "이번", env=env)
        with open(path, "a", encoding="utf-8") as f:
            f.write("[1, 2]\n" + json.dumps({"time": 5, "repo": "/x", "branch": "feat/x", "pr": ""}) + "\n")
        self.pr_recorded(env)
        self.assertEqual(mistakes(path)[0]["pr"], "https://github.com/o/r/pull/7")

    def test_실수_기록_폴더에_쓸_수_없어도_PR_을_남기고_그_사실을_알린다(self):
        path, env = self.own_log()
        job(self.cwd, "slip", "review", "이번", env=env)
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            self.skipTest("root 는 쓸 수 없는 폴더에도 쓴다")
        os.remove(path + ".lock")
        os.chmod(os.path.dirname(path), 0o500)
        self.addCleanup(os.chmod, os.path.dirname(path), 0o700)
        r = self.pr_recorded(env)
        self.assertIn("실수 기록", r.stdout)


class LockTest(Base):
    """실수 기록은 여러 세션이 함께 쓴다. 다시 쓰는 명령(pr, mark)은 붙이는 쪽과 같은 잠금을 잡아 그 사이 붙은 줄을 잃지 않는다."""

    def test_pr_은_잠금을_기다리고_그_사이_붙은_줄을_지킨다(self):
        path, env = self.own_log()
        job(self.cwd, "slip", "review", "이번", env=env)
        with open(path + ".lock", "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            p = spied_job(self, self.cwd, "pr", "https://github.com/o/r/pull/7", env=env)
            self.assertEqual(flock_on(self, p, path + ".lock"), fcntl.LOCK_EX)  # LOCK_NB 없이 잡으려 한다
            self.assertIsNone(p.poll())
            self.assertEqual([m["pr"] for m in mistakes(path)], [""])  # 잠금을 잡기 전에는 고쳐 쓰지 않는다
            with open(path, "a", encoding="utf-8") as f:  # 잠금을 잡은 다른 세션이 붙인 줄
                f.write(json.dumps({"time": "2999-01-01T00:00:00+0000", "repo": "/elsewhere", "branch": "b", "pr": "",
                                    "source": "ci", "what": "다른 세션", "handled": ""}) + "\n")
        _, err = p.communicate(timeout=30)
        self.assertEqual(p.returncode, 0, err)
        self.assertEqual([(m["what"], m["pr"]) for m in mistakes(path)],
                         [("이번", "https://github.com/o/r/pull/7"), ("다른 세션", "")])


class AppendLockTest(Base):
    """붙이는 쪽(slip, 훅)도 다시 쓰는 쪽과 같은 잠금을 잡는다. 잡지 않으면 다시 쓰는 사이 붙인 줄이 사라진다."""

    def test_slip_은_잠금을_기다린다(self):
        path, env = self.own_log()
        job(self.cwd, "slip", "review", "먼저", env=env)
        with open(path + ".lock", "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            p = spied_job(self, self.cwd, "slip", "ci", "나중", env=env)
            self.assertEqual(flock_on(self, p, path + ".lock"), fcntl.LOCK_EX)  # LOCK_NB 없이 잡으려 한다
            self.assertIsNone(p.poll())
            self.assertEqual([m["what"] for m in mistakes(path)], ["먼저"])  # 잠금을 잡기 전에는 붙이지 않는다
        _, err = p.communicate(timeout=30)
        self.assertEqual(p.returncode, 0, err)
        self.assertEqual([m["what"] for m in mistakes(path)], ["먼저", "나중"])


class TempFileTest(Base):
    """세션 임시 폴더의 화면·출력 파일은 지워질 수 있다. 레포 밖 임시 폴더의 파일은 증거로 받지 않는다."""

    def test_레포_밖_임시_폴더의_파일은_받지_않는다(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        path = os.path.join(d.name, "shot.png")
        open(path, "w").close()
        for args in (("tried", "써 봄", path), ("evidence", "기준", path)):
            r = job(self.cwd, *args)
            self.assertNotEqual(r.returncode, 0, args)
            self.assertIn(job(self.cwd, "folder", "try").stdout.strip(), r.stderr)

    def test_써_보기_폴더의_파일은_받는다(self):
        self.assertEqual(job(self.cwd, "tried", "써 봄", try_file(self.cwd)).returncode, 0)
        self.assertEqual(job(self.cwd, "evidence", "기준", try_file(self.cwd, "b.txt")).returncode, 0)


class ReportOrderTest(Base):
    """보고 첫 줄은 기록이 남은 곳의 주소다. 답 없는 질문은 그다음이다."""

    def test_답_없는_질문의_안내는_기록_주소_다음이라고_말한다(self):
        job(self.cwd, "ask", "배포도 할까")
        show = job(self.cwd, "show").stdout.splitlines()
        self.assertEqual(show[1], "답을 받지 못한 질문 (보고의 첫 줄인 기록 주소 다음에 번호째 다시 적는다):")
        said = job(self.cwd, "no-test", "이유").stdout
        self.assertIn("보고의 첫 줄인 기록 주소 다음에", said)
        self.assertNotIn("맨 위", said)


class SaidTest(Base):
    """기록 명령이 찍는 확인 줄은 사용자가 넣은 글(기준 이름, 명령, 제목, 이유, 요약)의 토큰과 홈 경로를 tried 처럼 가린다.
    fade 가 만든 경로(log 의 로그 파일 경로)는 절대 경로 그대로 둔다. 확인 줄은 세션 화면과 세션 기록 파일에 남는다."""

    def setUp(self):
        super().setUp()
        # 홈을 레포의 부모 폴더로 둔다. 그래야 홈 아래에 있는 로그 파일 경로가 줄여지지 않는지도 본다
        self.folder = job(self.cwd, "folder").stdout.strip()
        self.home_path = os.path.dirname(self.folder.split(os.sep + ".git" + os.sep)[0])
        self.env = dict(os.environ, HOME=self.home_path)
        # 홈 경로는 앞에 두어 줄이기 전에 들게 하고, 토큰은 80자 근처에 오게 채운다. 줄인 뒤에 가리면 잘린 토큰의 앞부분이 남는다
        self.secret = "%s/a.txt %s Bearer %s" % (self.home_path, "x" * max(1, 55 - len(self.home_path)), OPAQUE)

    def said(self, *args):
        r = job(self.cwd, *args, env=self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        for leak in (OPAQUE[:7], self.home_path + "/a"):
            self.assertNotIn(leak, r.stdout, args)
        self.assertIn("~/a.txt", r.stdout, args)  # 홈 경로가 잘려 나간 것이 아니라 줄여져 남았다
        return r.stdout

    def test_evidence_와_log_의_확인_줄은_기준_이름을_가리고_로그_경로는_그대로_둔다(self):
        self.said("evidence", self.secret, try_file(self.cwd))
        out = self.said("log", self.secret, "echo Bearer %s" % OPAQUE)
        self.assertIn(os.path.join(self.folder, "logs", "01.log"), out)  # fade 가 만든 경로는 절대 경로 그대로다
        out = self.said("log", "기준 %s/a.txt Bearer %s" % (self.home_path, OPAQUE), "true")
        self.assertIn("기준 ~/a.txt Bearer " + HIDDEN, out)

    def test_사용자_글을_찍는_다른_확인_줄도_가린다(self):
        self.said("evidence", self.secret, try_file(self.cwd))
        for args in (("no-test", self.secret), ("drop", self.secret), ("try-na", self.secret),
                     ("slip", "user", self.secret), ("merged", self.secret, self.secret)):
            self.said(*args)

    def test_start_의_확인_줄도_제목을_가린다(self):
        repo = git_repo()
        self.addCleanup(repo.cleanup)
        commit_and_switch(repo.name, "feat/y")
        r = job(repo.name, "start", "--base=main", "%s/a.txt Bearer %s 를 고친다" % (self.home_path, OPAQUE), env=self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn(OPAQUE, r.stdout)
        self.assertNotIn(self.home_path + "/a", r.stdout)
        self.assertIn("~/a.txt Bearer " + HIDDEN, r.stdout)

    def test_pr_의_확인_줄도_주소를_가린다(self):
        self.said("pr", self.secret)


if __name__ == "__main__":
    unittest.main()
