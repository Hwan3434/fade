"""기록이 공개 PR 에 사용자명과 토큰을 올리지 않고, main_checkout 이 메인 체크아웃을 찾는다."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

from helpers import ROOT, commit_and_switch, copied, git_repo, job, must, saved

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


GIT = ["git", "-c", "user.name=fade-test", "-c", "user.email=fade-test@example.invalid"]


def git(cwd, *args):
    subprocess.run(GIT + list(args), cwd=cwd, check=True, capture_output=True)


class SubmoduleTest(unittest.TestCase):
    """진짜 git 서브모듈 안의 작업. 서브모듈의 git 폴더는 <바깥>/.git/modules/<이름> 이지만 main_checkout 은
    서브모듈의 작업 폴더(<바깥>/<이름>)를 돌려준다."""

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = d.name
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
                     ("merged", self.secret, self.secret)):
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
