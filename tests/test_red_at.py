"""red --at: 구현이 이미 있어도(커밋 전이든, 커밋했든, 테스트와 한 커밋이든) 구현이 없는 커밋에 지금 테스트 파일을 얹어
red 를 찍는다. 끝나면 원래 브랜치와 HEAD, 깨끗한 작업 트리로 돌아오고 stash 나 커밋 같은 흔적이 남지 않는다."""
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest

from helpers import JOB, commit_and_switch, commit_file, git_repo, job, must

GIT = ["git", "-c", "user.name=fade-test", "-c", "user.email=fade-test@example.invalid"]
TEST = "sh t.sh"  # t.sh 는 impl.py 에 x = 1 이 있는지 본다


class Base(unittest.TestCase):
    def setUp(self):
        self.repo = git_repo()
        self.addCleanup(self.repo.cleanup)
        self.cwd = self.repo.name
        commit_and_switch(self.cwd, "feat/x")
        # base 에는 구현이 없고, 옛 테스트(t.sh)는 이번 구현을 판정하지 못해 base 에서도 통과한다
        commit_file(self.cwd, "impl.py", "x = 0\n", "base")
        commit_file(self.cwd, "t.sh", "true\n", "옛 테스트")
        self.base = self.git("rev-parse", "HEAD")
        must(job(self.cwd, "start", "--base=main", "작업"))

    def git(self, *args):
        return subprocess.run(GIT + list(args), cwd=self.cwd, capture_output=True, text=True, check=True).stdout.strip()

    def snapshot(self):
        """원래 자리와 흔적을 볼 것: 브랜치, HEAD, 작업 트리(추적하지 않는 파일까지), stash, 모든 ref 의 커밋."""
        return {"branch": self.git("branch", "--show-current"), "head": self.git("rev-parse", "HEAD"),
                "status": self.git("status", "--porcelain", "--untracked-files=all"),
                "stash": self.git("stash", "list"), "commits": self.git("log", "--all", "--format=%H")}

    def implement_and_test(self, one_commit=False):
        """구현과 이번 테스트를 모두 커밋한다. one_commit 이면 한 커밋에 담는다."""
        if one_commit:
            with open(os.path.join(self.cwd, "impl.py"), "w") as f:
                f.write("x = 1\n")
            with open(os.path.join(self.cwd, "t.sh"), "w") as f:
                f.write("grep -q 'x = 1' impl.py\n")
            self.git("commit", "-qam", "테스트와 구현")
        else:
            commit_file(self.cwd, "impl.py", "x = 1\n", "구현")
            commit_file(self.cwd, "t.sh", "grep -q 'x = 1' impl.py\n", "테스트")

    def state(self):
        with open(os.path.join(self.cwd, ".git", "fade-job.json"), encoding="utf-8") as f:
            return json.load(f)


class RedAtTest(Base):
    def test_구현과_테스트를_모두_커밋해도_구현_없는_커밋에_얹어_red_를_찍고_원래_자리로_돌아온다(self):
        self.implement_and_test()
        before = self.snapshot()
        r = job(self.cwd, "red", TEST, "--at=" + self.base, "--paths", "t.sh")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.snapshot(), before)  # 브랜치, HEAD, 작업 트리, stash, 커밋 이력이 그대로다
        red = self.state()["red"]
        self.assertEqual(red["head"], self.base)
        self.assertEqual(list(red["pending"]), ["t.sh"])
        self.assertEqual(red["pending"]["t.sh"], self.git("rev-parse", "HEAD:t.sh"))  # 얹은 것은 지금 테스트다
        r = job(self.cwd, "green")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_구현_없는_커밋에_없던_새_테스트_파일도_얹는다(self):
        commit_file(self.cwd, "impl.py", "x = 1\n", "구현")
        commit_file(self.cwd, "tests/new.sh", "grep -q 'x = 1' impl.py\n", "새 테스트")
        before = self.snapshot()
        r = job(self.cwd, "red", "sh tests/new.sh", "--at=" + self.base, "--paths", "tests/new.sh")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(job(self.cwd, "green").returncode, 0)

    def test_구현과_테스트가_한_커밋이어도_이력을_다시_쓰지_않고_찍는다(self):
        self.implement_and_test(one_commit=True)
        before = self.snapshot()
        r = job(self.cwd, "red", TEST, "--at=" + self.base, "--paths", "t.sh")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(job(self.cwd, "green").returncode, 0)

    def test_show_는_얹어_찍은_red_를_알린다(self):
        self.implement_and_test()
        must(job(self.cwd, "red", TEST, "--at=" + self.base, "--paths", "t.sh"))
        out = job(self.cwd, "show").stdout
        self.assertIn("%s 에 %s 의 테스트를 얹어" % (self.base[:7], self.git("rev-parse", "--short=7", "HEAD")), out)

    def test_추적하는_파일에_커밋_전_변경이_있으면_거부한다(self):
        self.implement_and_test()
        with open(os.path.join(self.cwd, "impl.py"), "a") as f:
            f.write("y = 2\n")
        before = self.snapshot()
        r = job(self.cwd, "red", TEST, "--at=" + self.base, "--paths", "t.sh")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("커밋 전 변경", r.stderr)
        self.assertEqual(self.snapshot(), before)
        self.assertIsNone(self.state()["red"])

    def test_커밋_전_변경의_이름이_UTF8_이_아니어도_죽지_않고_거부한다(self):
        # 인덱스에만 올린 깨진 이름(\xec\x9a). 그런 이름을 받지 않는 파일 시스템에서도 만들 수 있다
        self.implement_and_test()
        blob = self.git("hash-object", "-w", "impl.py")
        subprocess.run([b"git", b"update-index", b"--add", b"--cacheinfo", b"100644," + blob.encode() + b",a\xec\x9a"],
                       cwd=self.cwd, check=True)
        before = self.snapshot()
        r = job(self.cwd, "red", TEST, "--at=" + self.base, "--paths", "t.sh")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("커밋 전 변경", r.stderr)
        self.assertNotIn("Traceback", r.stderr)
        self.assertEqual(self.snapshot(), before)
        self.assertIsNone(self.state()["red"])

    def test_없는_커밋과_조상이_아닌_커밋과_빈_테스트_목록을_거부한다(self):
        self.implement_and_test()
        other = self.git("commit-tree", "-m", "옆", self.git("rev-parse", "HEAD^{tree}"))  # HEAD 의 조상이 아닌 커밋
        before = self.snapshot()
        for args, said in ((["--at=0000000", "--paths", "t.sh"], "없는 커밋"),
                           (["--at=" + other, "--paths", "t.sh"], "조상이 아니"),
                           (["--at=" + self.base], "--paths"),
                           (["--at=" + self.base, "--paths", "없는.sh"], "없는.sh"),
                           (["--at=", "--paths", "t.sh"], "--at=<커밋>"),
                           (["--paths", "t.sh"], "--at=<커밋>")):
            r = job(self.cwd, "red", TEST, *args)
            self.assertNotEqual(r.returncode, 0, args)
            self.assertIn(said, r.stderr, args)
            self.assertNotIn("Traceback", r.stderr, args)
        self.assertEqual(self.snapshot(), before)
        self.assertIsNone(self.state()["red"])

    def test_하위_폴더에서도_그_폴더_기준_경로로_얹는다(self):
        commit_file(self.cwd, "tests/old.sh", "true\n", "구현 없는 커밋에도 있는 폴더")
        self.base = self.git("rev-parse", "HEAD")
        commit_file(self.cwd, "impl.py", "x = 1\n", "구현")
        commit_file(self.cwd, "tests/new.sh", "grep -q 'x = 1' ../impl.py\n", "새 테스트")
        before = self.snapshot()
        r = job(os.path.join(self.cwd, "tests"), "red", "sh new.sh", "--at=" + self.base, "--paths", "new.sh")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(list(self.state()["red"]["pending"]), ["tests/new.sh"])
        self.assertEqual(self.snapshot(), before)

    def test_구현_없는_커밋에_없는_폴더에서_부르면_까닭을_알리고_돌아온다(self):
        commit_file(self.cwd, "app/main.py", "x = 1\n", "구현이 새 폴더를 만든다")
        commit_file(self.cwd, "t.sh", "grep -q 'x = 1' app/main.py\n", "테스트")
        before = self.snapshot()
        r = job(os.path.join(self.cwd, "app"), "red", TEST, "--at=" + self.base, "--paths", "../t.sh")
        self.assertNotEqual(r.returncode, 0)
        self.assertNotIn("Traceback", r.stderr)
        self.assertIn("app", r.stderr)
        self.assertEqual(self.snapshot(), before)
        self.assertIsNone(self.state()["red"])

    def test_얹는_테스트만_만드는_폴더에서_부르면_그_폴더를_지우지_않고_까닭을_알린다(self):
        # 그 폴더를 옮기며 지웠다 다시 만들면, 부른 셸이 사라진 폴더에 남아 다음 job.py 가 죽는다
        commit_file(self.cwd, "app/main.py", "x = 1\n", "구현이 새 폴더를 만든다")
        commit_file(self.cwd, "app/t.sh", "grep -q 'x = 1' main.py\n", "테스트")
        app = os.path.join(self.cwd, "app")
        inode = os.stat(app).st_ino
        r = job(app, "red", "sh t.sh", "--at=" + self.base, "--paths", "t.sh")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("「app」", r.stderr)
        self.assertEqual(os.stat(app).st_ino, inode)
        self.assertIsNone(self.state()["red"])

    def test_폴더와_레포_밖_경로는_테스트_파일로_받지_않는다(self):
        commit_file(self.cwd, "tests/new.sh", "true\n", "새 테스트")
        for path in ("tests", ".", "../밖.sh"):
            r = job(self.cwd, "red", TEST, "--at=" + self.base, "--paths", path)
            self.assertNotEqual(r.returncode, 0, path)
            self.assertIn("「%s」" % path, r.stderr, path)
            self.assertIn("파일이 아니다", r.stderr, path)
        self.assertIsNone(self.state()["red"])

    def test_얹어도_통과하면_기록하지_않고_원래_자리로_돌아온다(self):
        self.implement_and_test()
        before = self.snapshot()
        r = job(self.cwd, "red", "true", "--at=" + self.base, "--paths", "t.sh")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("실패하지 않는다", r.stderr)
        self.assertIn("구현이 없는 더 앞의 커밋", r.stderr)  # 고른 커밋에 구현이 이미 있을 때 할 일
        self.assertEqual(self.snapshot(), before)
        self.assertIsNone(self.state()["red"])

    def test_테스트_명령이_출력을_다른_곳으로_돌려도_끝날_때까지_기다린다(self):
        # 출력이 일찍 닫혀도 셸이 끝나기 전에 그룹째 죽이면, 통과할 테스트가 죽어 실패로(거짓 red) 기록된다
        self.implement_and_test()
        before = self.snapshot()
        r = job(self.cwd, "red", "exec >/dev/null 2>&1; sleep 1; true", "--at=" + self.base, "--paths", "t.sh")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("실패하지 않는다", r.stderr)
        self.assertIsNone(self.state()["red"])
        self.assertEqual(self.snapshot(), before)

    def test_셸이_출력보다_먼저_끝나_거두지_않은_채_기다려도_멈추지_않고_red_를_찍는다(self):
        # 셸은 곧 끝나고 백그라운드 sleep 이 출력을 1초 쥔다. 출력이 끝났을 때 셸은 이미 거두지 않은 채 끝나 있다.
        # os.waitid 가 없는 Python(macOS 의 3.13 미만)과 있는 Python 이 모두 이 상태에서 기다리기를 시작한다
        self.implement_and_test()
        before = self.snapshot()
        r = job(self.cwd, "red", "sleep 1 & " + TEST, "--at=" + self.base, "--paths", "t.sh")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.state()["red"]["head"], self.base)

    def test_명령이_깨진_UTF8_을_내도_red_를_찍고_돌아온다(self):
        self.implement_and_test()
        before = self.snapshot()
        r = job(self.cwd, "red", "printf 'a\\354\\232 b\\n'; " + TEST, "--at=" + self.base, "--paths", "t.sh")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.state()["red"]["head"], self.base)
        self.assertIn("a\ufffd b", r.stdout)  # 실패 출력의 끝을 찍는다

    def test_테스트_명령이_추적_파일을_고쳐도_버리고_돌아온다(self):
        self.implement_and_test()
        before = self.snapshot()
        r = job(self.cwd, "red", "echo z > impl.py; echo z > t.sh; exit 1", "--at=" + self.base, "--paths", "t.sh")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.snapshot(), before)

    def test_무시되는_로컬_파일을_덮거나_지우지_않는다(self):
        # 구현 없는 커밋에서는 추적했지만 지금은 .gitignore 로 빼고 로컬 본만 둔 비밀 파일(.env)
        commit_file(self.cwd, ".env", "옛 값\n", "env 추적")
        at = self.git("rev-parse", "HEAD")
        self.git("rm", "-q", "--cached", ".env")
        commit_file(self.cwd, ".gitignore", ".env\n", "env 를 뺀다")
        with open(os.path.join(self.cwd, ".env"), "w") as f:
            f.write("비밀\n")
        self.implement_and_test()
        before = self.snapshot()
        r = job(self.cwd, "red", TEST, "--at=" + at, "--paths", "t.sh")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn(".env", r.stderr)
        self.assertIn("지우지 말고", r.stderr)  # git 의 「move or remove」대로 지우면 비밀 값을 잃는다
        self.assertNotIn("돌아왔다", r.stderr)  # 옮기기 전에 거부했으니 돌아올 일이 없었다
        self.assertIn("옮기지 않았다", r.stderr)
        with open(os.path.join(self.cwd, ".env")) as f:
            self.assertEqual(f.read(), "비밀\n")
        self.assertEqual(self.snapshot(), before)
        self.assertIsNone(self.state()["red"])

    def test_옮긴_뒤_테스트_파일을_얹지_못하면_옮겼다가_돌아왔다고_알린다(self):
        # post-checkout 훅의 종료 코드가 checkout 의 종료 코드가 된다. 파일 체크아웃(셋째 인자 0)일 때만 실패시켜,
        # 커밋으로 옮기기(첫 단계)와 돌아가기는 되고 테스트 파일 얹기(둘째 단계)만 실패하게 한다
        hook = os.path.join(self.cwd, ".git", "hooks", "post-checkout")
        with open(hook, "w") as f:
            f.write('#!/bin/sh\n[ "$3" = 0 ] && { echo 얹기 실패 >&2; exit 1; }\nexit 0\n')
        os.chmod(hook, 0o755)
        self.git("config", "core.hooksPath", ".git/hooks")  # 전역 core.hooksPath 가 있어도 이 훅을 쓴다
        self.implement_and_test()
        before = self.snapshot()
        r = job(self.cwd, "red", TEST, "--at=" + self.base, "--paths", "t.sh")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("얹기 실패", r.stderr)
        self.assertNotIn("옮기지 않았다", r.stderr)  # 실제로는 옮겼다
        self.assertIn("돌아왔다", r.stderr)
        self.assertIn("브랜치 feat/x", r.stderr)
        self.assertEqual(self.snapshot(), before)  # 정말 돌아와 있다
        self.assertIsNone(self.state()["red"])


class InterruptTest(Base):
    """job.py 가 신호로 끝나도 원래 브랜치로 돌아온다. 정리할 틈 없이 죽으면(SIGKILL) 다음 job.py 가 알아챈다."""

    def launch(self, command="touch %s; sleep 30; exit 1"):
        """command 의 %s 자리에 시작 표시 파일 경로를 넣는다. 그 파일이 생길 때까지 기다린다."""
        self.implement_and_test()
        self.before = self.snapshot()
        outside = tempfile.TemporaryDirectory()  # 명령이 돌기 시작했다는 표시를 레포 밖에 둔다
        self.addCleanup(outside.cleanup)
        started = os.path.join(outside.name, "started")
        p = subprocess.Popen([sys.executable, JOB, "red", command % started, "--at=" + self.base,
                              "--paths", "t.sh"], cwd=self.cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             text=True, start_new_session=True)
        self.addCleanup(self.kill_group, p)
        deadline = time.time() + 20
        # 구현 없는 커밋에 얹고 테스트 명령을 띄워, 그 그룹 번호를 적을 때까지 기다린다
        while not (os.path.exists(started) and "group" in self.mark()):
            self.assertLess(time.time(), deadline, "red --at 이 테스트 명령을 띄우지 않았다")
            time.sleep(0.05)
        return p

    def mark(self):
        try:
            with open(os.path.join(self.cwd, ".git", "fade-red-at.json"), encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}

    def kill_group(self, p):
        """job.py 가 끝났어도 그 그룹에 남은 프로세스(sleep 등)까지 정리한다."""
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        p.communicate()

    def interrupted(self, sig):
        p = self.launch()
        p.send_signal(sig)
        err = p.communicate(timeout=20)[1]
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("원래 자리(브랜치 feat/x)로 돌아왔다", err)  # 신호로 끝나도 어디로 돌아왔는지 알린다
        self.assertEqual(self.snapshot(), self.before)
        self.assertIsNone(self.state()["red"])
        self.assertEqual(job(self.cwd, "show").stderr, "")  # 남은 흔적이 없어 다음 job.py 가 되돌릴 것도 없다

    def test_SIGTERM_으로_끝나도_원래_브랜치로_돌아온다(self):
        self.interrupted(signal.SIGTERM)

    def test_SIGINT_로_끝나도_원래_브랜치로_돌아온다(self):
        self.interrupted(signal.SIGINT)

    def test_신호로_끝나면_테스트_명령이_띄운_프로세스도_멈춰_돌아온_브랜치를_고치지_않는다(self):
        # job.py 에만 SIGTERM 을 보낸다(다른 터미널의 kill). 셸이 띄운 손자가 남으면 돌아온 브랜치의 impl.py 를 고친다
        p = self.launch("sh -c 'touch %s; sleep 2; echo 늦게 >> impl.py'; exit 1")  # 손자가 뜬 뒤에 신호를 보낸다
        p.send_signal(signal.SIGTERM)
        p.communicate(timeout=20)
        time.sleep(3)
        self.assertEqual(self.snapshot(), self.before)

    def test_도는_동안_show_는_기다리지_않고_도는_중이라고_알린다(self):
        p = self.launch()
        r = job(self.cwd, "show")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("red --at 이 도는 중", r.stderr)
        os.killpg(p.pid, signal.SIGTERM)
        p.communicate(timeout=20)

    def test_SIGKILL_로_죽으면_다음_job_py_가_원래_브랜치로_되돌린다(self):
        p = self.launch()
        os.killpg(p.pid, signal.SIGKILL)
        p.communicate(timeout=20)
        self.assertEqual(self.git("branch", "--show-current"), "")  # 정리할 틈이 없었다
        r = job(self.cwd, "show")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("되돌렸다", r.stderr)
        self.assertEqual(self.snapshot(), self.before)
        self.assertEqual(job(self.cwd, "show").stderr, "")  # 한 번 되돌리면 흔적이 없다

    def test_SIGKILL_로_죽어도_남은_테스트_명령이_되돌린_브랜치를_고치지_않는다(self):
        p = self.launch("touch %s; sleep 2; echo 늦게 >> impl.py; exit 1")
        os.killpg(p.pid, signal.SIGKILL)  # job.py 의 그룹만 죽는다. 테스트 명령은 제 그룹에서 계속 돈다
        p.communicate(timeout=20)
        r = job(self.cwd, "show")
        self.assertEqual(r.returncode, 0, r.stderr)
        time.sleep(3)
        self.assertEqual(self.snapshot(), self.before)

    def test_SIGKILL_뒤_적어_둔_그룹_번호를_다른_프로세스가_이어받았으면_죽이지_않는다(self):
        p = self.launch()
        os.killpg(p.pid, signal.SIGKILL)
        p.communicate(timeout=20)
        os.killpg(self.mark()["group"], signal.SIGKILL)  # 테스트 명령의 그룹도 끝났다
        # 그 번호를 무관한 프로세스 그룹이 이어받은 것처럼, 적어 둔 그룹 번호를 나중에 뜬 다른 그룹으로 바꾼다.
        # ps 가 내는 뜬 시각은 초 단위라 같은 초에 뜬 프로세스는 가르지 못한다. 번호를 이어받는 것은 그보다 뒤다
        time.sleep(1.1)
        other = subprocess.Popen(["sleep", "30"], start_new_session=True)
        self.addCleanup(lambda: (other.kill(), other.wait()))
        mark = dict(self.mark(), group=other.pid)
        with open(os.path.join(self.cwd, ".git", "fade-red-at.json"), "w", encoding="utf-8") as f:
            json.dump(mark, f)
        r = job(self.cwd, "show")
        self.assertEqual(r.returncode, 0, r.stderr)
        time.sleep(0.2)
        self.assertIsNone(other.poll())  # 살아 있다
        self.assertEqual(self.snapshot(), self.before)

    def test_SIGKILL_뒤에_다른_파일을_고쳤으면_되돌리지_않고_되돌리는_법을_알린다(self):
        p = self.launch()
        os.killpg(p.pid, signal.SIGKILL)
        p.communicate(timeout=20)
        with open(os.path.join(self.cwd, "impl.py"), "w") as f:
            f.write("사람이 고친 것\n")
        r = job(self.cwd, "show")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("feat/x", r.stderr)
        self.assertIn("git checkout", r.stderr)
        with open(os.path.join(self.cwd, "impl.py")) as f:
            self.assertEqual(f.read(), "사람이 고친 것\n")  # 고친 것을 지우지 않았다

    def test_SIGKILL_뒤_사람이_이미_원래_브랜치로_돌아왔으면_흔적만_지운다(self):
        p = self.launch()
        os.killpg(p.pid, signal.SIGKILL)
        p.communicate(timeout=20)
        self.git("checkout", "-q", "-f", "feat/x")
        self.git("commit", "-q", "--allow-empty", "-m", "돌아온 뒤 더한 커밋")
        with open(os.path.join(self.cwd, "impl.py"), "w") as f:
            f.write("돌아온 뒤 고친 것\n")
        r = job(self.cwd, "show")
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(os.path.join(self.cwd, "impl.py")) as f:
            self.assertEqual(f.read(), "돌아온 뒤 고친 것\n")
        self.assertEqual(job(self.cwd, "show").stderr, "")


class ReviewTest(unittest.TestCase):
    """리뷰 뒤 테스트를 바꾸고 red --at 으로 찍은 red 를 review 가 앞 리뷰 뒤의 새 red 로 받고,
    그 red 가 적은 테스트 파일로 「테스트가 바뀌었는데 새 red 가 없다」 검사가 계속 돈다."""

    def setUp(self):
        self.repo = git_repo()
        self.addCleanup(self.repo.cleanup)
        self.cwd = self.repo.name
        self.env = dict(os.environ, FADE_MISTAKES=os.path.join(self.cwd, ".git", "mistakes.jsonl"))
        commit_and_switch(self.cwd, "feat/x")
        must(job(self.cwd, "start", "--base=main", "작업"))
        with open(os.path.join(self.cwd, "t.sh"), "w") as f:
            f.write("grep -q 'x = 1' impl.py\n")
        must(job(self.cwd, "red", "sh t.sh"))
        commit_file(self.cwd, "t.sh", "grep -q 'x = 1' impl.py\n", "테스트")
        commit_file(self.cwd, "impl.py", "x = 1\n", "구현")
        must(job(self.cwd, "green"))
        must(job(self.cwd, "review", "2", "막는 지적 둘", env=self.env))
        self.reviewed = subprocess.run(["git", "rev-parse", "HEAD"], cwd=self.cwd, capture_output=True,
                                       text=True).stdout.strip()
        time.sleep(0.01)

    def test_red_at_은_앞_리뷰_뒤의_새_red_이고_그_테스트_파일을_계속_본다(self):
        # 지적을 고치며 새 테스트(u.sh)와 고친 구현을 한 커밋에 담았다. 앞 리뷰의 커밋에는 고친 구현이 없다
        with open(os.path.join(self.cwd, "impl.py"), "w") as f:
            f.write("x = 1\ny = 1\n")
        with open(os.path.join(self.cwd, "u.sh"), "w") as f:
            f.write("grep -q 'y = 1' impl.py\n")
        subprocess.run(GIT + ["add", "impl.py", "u.sh"], cwd=self.cwd, check=True)
        subprocess.run(GIT + ["commit", "-qm", "고침"], cwd=self.cwd, check=True)
        r = job(self.cwd, "red", "sh u.sh", "--at=" + self.reviewed, "--paths", "u.sh")
        self.assertEqual(r.returncode, 0, r.stderr)
        must(job(self.cwd, "green"))
        r = job(self.cwd, "review", "1", "하나 고쳤다", env=self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        # 그 뒤 새 red 없이 u.sh 를 또 바꾸면, red --at 이 적은 u.sh 로 검사가 막는다
        time.sleep(0.01)
        commit_file(self.cwd, "u.sh", "grep -q 'y = ' impl.py\n", "테스트를 바꿈")
        must(job(self.cwd, "slip", "review", "고침", env=self.env))
        r = job(self.cwd, "review", "0", "다 고쳤다", env=self.env)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("u.sh", r.stderr)


if __name__ == "__main__":
    unittest.main()
