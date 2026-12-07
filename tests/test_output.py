"""기록 명령은 무엇을 기록했는지 한두 줄만 찍는다. 기록 전체는 show, 빠진 것은 check 에서만 나온다.
`job.py` 는 플러그인의 bin/ 을 거쳐 경로 없이 부른다."""
import os
import subprocess
import sys
import tempfile
import unittest

from helpers import ROOT, commit_and_switch, git_repo, job

BIN = os.path.join(ROOT, "bin")
WHOLE = ("## 작업 기록", "병합 전에 빠진 것", "상태:")  # show 의 머리, 빠진 것 목록, 상태 줄


class RecordOutputTest(unittest.TestCase):
    def setUp(self):
        self.repo = git_repo()
        self.addCleanup(self.repo.cleanup)
        self.cwd = self.repo.name
        commit_and_switch(self.cwd, "feat/x")

    def shot(self, name="shot.png"):
        # 증거 파일은 tester 가 남기는 자리(git 폴더 안 fade-try/)에 둔다. 레포 밖 임시 폴더의 파일은 받지 않는다
        folder = os.path.join(subprocess.run(["git", "rev-parse", "--absolute-git-dir"], cwd=self.cwd,
                                             capture_output=True, text=True).stdout.strip(), "fade-try")
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, name)
        open(path, "w").close()
        return path

    def short(self, *args):
        """기록 명령을 돌려 성공했는지, 두 줄 이하인지, 기록 전체와 빠진 것을 찍지 않았는지 보고 출력을 돌려준다."""
        r = job(self.cwd, *args)
        self.assertEqual(r.returncode, 0, (args, r.stderr))
        lines = r.stdout.splitlines()
        self.assertTrue(1 <= len(lines) <= 2, (args, r.stdout))
        for word in WHOLE:
            self.assertNotIn(word, r.stdout, args)
        return r.stdout

    def test_기록_명령은_무엇을_기록했는지_두_줄_이하로만_찍는다(self):
        self.assertIn("job 의 출력을 줄인다", self.short("start", "--base=main", "job 의 출력을 줄인다"))
        self.short("scope", "pr")
        self.short("scope", "merge")
        self.assertIn("test -f done.txt", self.short("red", "test -f done.txt"))
        open(os.path.join(self.cwd, "done.txt"), "w").close()
        self.short("green")
        self.short("no-test", "장치 없음")
        self.assertIn("기준 1", self.short("evidence", "기준 1", self.shot()))
        self.assertIn("기준 2", self.short("log", "기준 2", "echo 실제=3"))
        self.short("tried", "명령으로 써 봄", self.shot("try.png"))
        self.short("drop", "기준 1")
        self.short("drop", "--tried")
        self.short("try-na", "써 볼 화면도 명령도 없다")
        self.short("ask", "A 와 B 중 무엇으로 할까")
        self.assertIn("0", self.short("review", "0", "작은 변경이라 버그 축만"))
        self.assertIn("양쪽 문", self.short("door", "two-way", "revert 하면 돌아간다"))
        self.short("pr", "https://github.com/o/r/pull/7")
        self.short("slip", "user", "PR 본문에 번호를 썼다")
        self.short("ask", "--stop", "같은 실패를 두 번 고쳐도 남는다. 어떻게 할까")
        self.assertIn("abc1234", self.short("merged", "abc1234", "base CI 통과"))

    def test_start_는_범위를_한_줄에_알린다(self):
        out = self.short("start", "--base=main", "제목", "--pr-only")
        self.assertIn("PR 까지", out)

    def test_log_는_성공하면_명령_출력을_찍지_않고_종료_코드와_로그_경로만_알린다(self):
        self.short("start", "--base=main", "작업")
        out = self.short("log", "기준", "for i in $(seq 1 60); do echo 줄=$i; done")
        self.assertNotIn("줄=60", out)  # 명령 글이 아니라 출력에만 나오는 글자
        self.assertIn("종료 코드 0", out)
        self.assertIn("01.log", out)

    def test_log_는_명령이_실패하면_원인을_알_만큼_출력_끝을_찍는다(self):
        self.short("start", "--base=main", "작업")
        r = job(self.cwd, "log", "기준", "seq 1 100; echo 원인=$((40+2)); exit 3")
        self.assertEqual(r.returncode, 0, r.stderr)  # 실패한 명령도 증거로 기록한다
        self.assertIn("종료 코드 3", r.stdout)
        self.assertIn("원인=42", r.stdout)  # 명령 글이 아니라 출력에만 나오는 글자
        self.assertNotIn("\n1\n", r.stdout)  # 출력 전체가 아니라 끝만 찍는다
        for word in WHOLE:
            self.assertNotIn(word, r.stdout)

    def test_log_가_실패했는데_출력이_없으면_그렇다고_알린다(self):
        self.short("start", "--base=main", "작업")
        self.assertIn("아무것도 찍지 않았다", self.short("log", "기준", "exit 2"))

    def test_log_가_실패하면_stderr_뒤에_찍힌_stdout_의_원인도_보인다(self):
        self.short("start", "--base=main", "작업")
        r = job(self.cwd, "log", "기준", "for i in $(seq 1 50); do echo 경고$i >&2; done; echo 원인=끝줄; exit 1")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines()[-1], "원인=끝줄")  # 터미널에 찍힌 순서 그대로 끝을 보인다

    def test_답_없는_질문이_있으면_기록_명령_뒤에_그_사실을_한_줄_남긴다(self):
        self.short("start", "--base=main", "작업")
        r = job(self.cwd, "ask", "A 와 B 중 무엇으로 할까")
        self.assertEqual(r.returncode, 0, r.stderr)
        job(self.cwd, "ask", "배포도 할까")
        r = job(self.cwd, "evidence", "기준", self.shot())
        self.assertEqual(r.returncode, 0, r.stderr)
        lines = r.stdout.splitlines()
        notice = [line for line in lines if "답을 받지 못한 질문" in line]
        self.assertEqual(len(notice), 1, r.stdout)
        self.assertIn("2개", notice[0])
        self.assertLessEqual(len(lines), 3, r.stdout)
        self.assertIn("답을 받지 못한 질문 1개", self.short("answered", "1", "A"))
        self.short("answered", "2", "하지 않는다")
        self.assertNotIn("답을 받지 못한 질문", self.short("door", "two-way", "revert 하면 돌아간다"))


class ShowCheckTest(unittest.TestCase):
    def setUp(self):
        self.repo = git_repo()
        self.addCleanup(self.repo.cleanup)
        self.cwd = self.repo.name
        commit_and_switch(self.cwd, "base")

    def test_show_는_빠진_것을_찍지_않고_check_만_찍는다(self):
        commit_and_switch(self.cwd, "feat/x")
        job(self.cwd, "start", "--base=main", "작업")
        show = job(self.cwd, "show").stdout + job(self.cwd, "show", "--full").stdout
        self.assertNotIn("병합 전에 빠진 것", show)
        self.assertNotIn("증거: 완료 기준에 붙인 로그나 스크린샷이 없다", show)
        check = job(self.cwd, "check")
        self.assertEqual(check.returncode, 1)
        self.assertIn("증거: 완료 기준에 붙인 로그나 스크린샷이 없다", check.stdout)

    def test_show_save_는_전문을_워크트리가_지워져도_남는_파일에_쓰고_절대_경로를_찍는다(self):
        wt = os.path.join(self.cwd, "wt")
        subprocess.run(["git", "worktree", "add", "-q", "-b", "feat/x", wt], cwd=self.cwd, check=True)
        job(wt, "start", "--base=main", "작업")
        job(wt, "log", "기준", "echo 실제=3")
        full = job(wt, "show", "--full").stdout
        r = job(wt, "show", "--save")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(len(r.stdout.splitlines()), 1, r.stdout)
        path = r.stdout.strip().split()[-1]
        self.assertTrue(os.path.isabs(path), path)
        with open(path, encoding="utf-8") as f:
            self.assertEqual(f.read(), full)
        subprocess.run(["git", "worktree", "remove", "--force", wt], cwd=self.cwd, check=True)
        self.assertTrue(os.path.isfile(path), path)
        common = os.path.realpath(os.path.join(self.cwd, ".git"))
        self.assertTrue(os.path.realpath(path).startswith(common + os.sep), path)


class BinTest(unittest.TestCase):
    """bin/ 은 플러그인이 켜져 있으면 Claude Code 가 Bash 도구의 PATH 에 두는 폴더다."""

    def run_bin(self, cwd, *args, env=None):
        env = dict(env or os.environ)
        env["PATH"] = BIN + os.pathsep + env["PATH"]
        return subprocess.run(list(args), cwd=cwd, capture_output=True, text=True, env=env)

    def test_bin_의_입구는_git_이_실행_파일로_담는다(self):
        for name in ("job.py",):
            mode = subprocess.run(["git", "ls-files", "-s", "bin/" + name], cwd=ROOT, capture_output=True,
                                  text=True).stdout.split()
            self.assertEqual(mode[:1], ["100755"], name)
            self.assertTrue(os.access(os.path.join(BIN, name), os.X_OK), name)

    def test_경로_없이_부른_job_py_가_본체와_같은_기록을_쓴다(self):
        repo = git_repo()
        self.addCleanup(repo.cleanup)
        commit_and_switch(repo.name, "feat/x")
        r = self.run_bin(repo.name, "job.py", "start", "--base=main", "경로 없이 시작")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("- 작업: 경로 없이 시작", job(repo.name, "show").stdout)
        r = self.run_bin(repo.name, "job.py", "show", "--bogus")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("job.py show", r.stderr)  # 본체의 사용법이 나온다



if __name__ == "__main__":
    unittest.main()
