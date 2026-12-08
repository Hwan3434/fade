import json
import os
import re
import subprocess
import sys
import tempfile
import unittest

from helpers import JOB, ROOT, commit_and_switch, git_repo, job, mistakes, saved


class JobTest(unittest.TestCase):
    def setUp(self):
        self.repo = git_repo()
        self.addCleanup(self.repo.cleanup)
        self.cwd = self.repo.name

    def start(self, *extra):
        r = job(self.cwd, "start", "--base=main", "작업", *extra)
        self.assertEqual(r.returncode, 0, r.stderr)

    def shot(self, name="shot.png"):
        path = os.path.join(self.cwd, name)
        with open(path, "wb") as f:
            f.write(b"png")
        return path

    def complete(self, door=True):
        """병합 조건을 모두 채운다: red, green, 증거, 써 보기, 리뷰, 검사 제안, 되돌릴 수 있는가."""
        self.assertEqual(job(self.cwd, "red", "test -f done.txt").returncode, 0)
        open(os.path.join(self.cwd, "done.txt"), "w").close()
        self.assertEqual(job(self.cwd, "green").returncode, 0)
        self.assertEqual(job(self.cwd, "evidence", "기준 1", self.shot()).returncode, 0)
        self.assertEqual(job(self.cwd, "tried", "화면에서 눌러 봄", self.shot("try.png")).returncode, 0)
        self.assertEqual(job(self.cwd, "review", "0", "작은 변경이라 버그 축만").returncode, 0)
        self.assertEqual(job(self.cwd, "proposed", "0", "늦게 잡힌 것이 없다").returncode, 0)
        if door:
            self.assertEqual(job(self.cwd, "door", "two-way", "스크립트 변경, revert 하면 돌아간다").returncode, 0)

    def commit(self):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q",
                        "--allow-empty", "-m", "수정"], cwd=self.cwd, check=True)

    def test_오래_도는_명령_동안_다른_job_py_가_남긴_기록을_덮어쓰지_않는다(self):
        # log 와 red 는 명령을 돌린 뒤 저장한다. 그 사이 다른 job.py 가 남긴 증거가 사라지면 안 된다(PR 31 에서 두 번 사라짐)
        self.start()
        inner = '"%s" "%s" evidence "%s" "%s"' % (sys.executable, JOB, "도는 동안 남긴 증거", self.shot())
        self.assertEqual(job(self.cwd, "log", "기준", inner).returncode, 0)
        self.assertEqual(job(self.cwd, "red", inner.replace("도는 동안", "red 가 도는 동안") + " && false").returncode, 0)
        criteria = [l.split(" — ")[0] for l in job(self.cwd, "show").stdout.splitlines() if l.startswith("  - ")]
        self.assertEqual(sorted(criteria), sorted(["  - 기준", "  - 도는 동안 남긴 증거", "  - red 가 도는 동안 남긴 증거"]))

    def test_여럿을_함께_돌려도_기록이_사라지지_않는다(self):
        # 다시 읽기, 고치기, 저장 사이를 잠근다. 잠그지 않으면 10개 가운데 1개만 남았다(.tmp 이름 충돌 포함)
        self.start()
        ps = [subprocess.Popen([sys.executable, JOB, "ask", "물을 것 %d" % i], cwd=self.cwd, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, text=True) for i in range(10)]
        ps += [subprocess.Popen([sys.executable, JOB, "log", "기준 %d" % i, "sleep 0.3"], cwd=self.cwd,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for i in range(2)]
        for p in ps:
            out, err = p.communicate(timeout=60)
            self.assertEqual(p.returncode, 0, err)
        show = job(self.cwd, "show").stdout
        self.assertEqual(len({l for l in show.splitlines() if re.match(r"^\d+\. 물을 것 \d$", l)}), 10)
        self.assertIn("기준 0", show)
        self.assertIn("기준 1", show)

    def test_log_와_red_는_파이프로_종료_코드를_가리는_명령을_받지_않는다(self):
        self.start()
        for args in (("log", "기준", "true | tail -1"), ("log", "기준", "false |& cat"), ("red", "false | tail -1")):
            r = job(self.cwd, *args)
            self.assertNotEqual(r.returncode, 0, args)
            self.assertIn("파이프", r.stderr)
        self.assertEqual(job(self.cwd, "log", "기준", "false || true").returncode, 0)
        self.assertEqual(job(self.cwd, "log", "기준", "echo 'a|b' \"c|d\" e\\|f").returncode, 0)

    def test_log_와_red_는_파이프_검사를_명령_치환_안과_따옴표_안에서는_하지_않는다(self):
        self.start()
        for command in ('x=$(git log --oneline | head -1); test -n "$x"', 'grep -c "job.py human-done" README.md || true',
                        "echo `echo a | tr a b`"):
            r = job(self.cwd, "log", "기준", command)
            self.assertNotIn("파이프", r.stderr, command)
            self.assertIn("증거를 기록했다", r.stdout, command)
        for command in ("x # $(\na | b", "a ;# $(\nb | c"):  # 주석 안의 $( 는 치환이 아니다
            self.assertIn("파이프", job(self.cwd, "log", "기준", command).stderr, command)

    def test_log_와_red_는_레포_밖_임시_폴더의_스크립트를_받지_않는다(self):
        # 레포 자신이 임시 폴더 아래면 받는다(테스트, 써 보기). 그래서 이 레포는 임시 폴더 밖에 만든다
        common = subprocess.run(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"], cwd=ROOT,
                                capture_output=True, text=True).stdout.strip()
        repo = tempfile.TemporaryDirectory(dir=common)
        self.addCleanup(repo.cleanup)
        subprocess.run(["git", "init", "-q", "-b", "main", repo.name], check=True)
        commit_and_switch(repo.name, "feat/x")
        self.assertEqual(job(repo.name, "start", "--base=main", "작업").returncode, 0)
        script = tempfile.NamedTemporaryFile("w", suffix=".sh", delete=False)
        script.write("exit 0\n")
        script.close()
        self.addCleanup(os.remove, script.name)
        for command in ("sh " + script.name, "sh -e " + script.name, "timeout 60 sh " + script.name,
                        "env FOO=1 sh " + script.name, "python3 -u " + script.name, script.name,
                        "sudo -u root " + script.name, "python3 -W ignore " + script.name, "sh -o pipefail " + script.name,
                        "timeout -s KILL 5 sh " + script.name, "env -u FOO " + script.name, "timeout 0.5 sh " + script.name):
            r = job(repo.name, "log", "기준", command)
            self.assertNotEqual(r.returncode, 0, command)
            self.assertIn("임시 폴더", r.stderr, command)
        # 명령 자리가 아닌 임시 폴더의 데이터 파일(비교할 기대값)은 받는다
        self.assertNotIn("임시 폴더", job(repo.name, "log", "기준", "diff -u %s %s || true" % (script.name, script.name)).stderr)
        self.assertEqual(job(self.cwd, "start", "--base=main", "작업").returncode, 0)
        self.assertEqual(job(self.cwd, "log", "기준", "sh " + script.name).returncode, 0)  # 임시 폴더 아래 레포

    def test_써_보기_레포의_하위_폴더는_되고_이름_앞부분만_같은_옆_폴더는_안_된다(self):
        self.start()
        os.makedirs(os.path.join(self.cwd, "sub"))
        env = dict(os.environ, FADE_TRY_REPO=self.cwd)
        self.assertEqual(subprocess.run([sys.executable, JOB, "show"], cwd=os.path.join(self.cwd, "sub"), env=env,
                                        capture_output=True, text=True).returncode, 0)
        # FADE_TRY_REPO 가 이 레포 경로의 앞부분일 뿐이면(/tmp/abc 와 /tmp/abcdef) 그 레포가 아니다
        r = job(self.cwd, "show", env=dict(os.environ, FADE_TRY_REPO=os.path.realpath(self.cwd)[:-2]))
        self.assertNotEqual(r.returncode, 0)
        r = job(self.cwd, "mark", "1", "처리됨", env={k: v for k, v in env.items() if k != "FADE_MISTAKES"})
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("써 보기", r.stderr)

    def test_green_이_도는_동안_red_가_바뀌면_받지_않는다(self):
        self.start()
        # red 의 명령이 돌면서 다른 red 를 남긴다. green 은 돌린 red 가 아닌 것으로 통과를 남기면 안 된다
        inner = '"%s" "%s" red "test -f nope.txt"' % (sys.executable, JOB)
        self.assertEqual(job(self.cwd, "red", inner + " ; test -f done.txt").returncode, 0)
        open(os.path.join(self.cwd, "done.txt"), "w").close()
        r = job(self.cwd, "green")
        self.assertNotEqual(r.returncode, 0)
        self.assertNotIn("green 을 기록했다", r.stdout)

    def test_써_보기_세션은_써_볼_레포_밖의_작업_기록을_건드리지_않는다(self):
        self.start()
        other = tempfile.TemporaryDirectory()
        self.addCleanup(other.cleanup)
        env = dict(os.environ, FADE_TRY_REPO=other.name)
        for args in (("ask", "x"), ("review-files", "main"), ("show",)):
            r = job(self.cwd, *args, env=env)
            self.assertNotEqual(r.returncode, 0, args)
            self.assertIn("써 보기", r.stderr)
        self.assertEqual(job(self.cwd, "show", env=dict(os.environ, FADE_TRY_REPO=self.cwd)).returncode, 0)

    def test_시작하지_않으면_다른_명령을_받지_않는다(self):
        r = job(self.cwd, "red", "false")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("start", r.stderr)

    def test_같은_작업을_두_번_시작하지_않는다(self):
        self.start()
        r = job(self.cwd, "start", "--base=main", "또")
        self.assertNotEqual(r.returncode, 0)

    def test_병합이_끝나면_새_작업을_시작하고_끝나지_않았으면_브랜치를_바꿔도_시작하지_않는다(self):
        self.start()
        job(self.cwd, "merged", "abc1234")
        self.assertEqual(job(self.cwd, "start", "--base=main", "다음 작업").returncode, 0)
        commit_and_switch(self.cwd, "other")
        r = job(self.cwd, "start", "--base=main", "다른 브랜치 작업")
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("이 워크트리에는 이미 시작한 작업이 있다", r.stderr)

    def test_red_는_실패하는_명령만_기록한다(self):
        self.start()
        r = job(self.cwd, "red", "true")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("실패하지 않는다", r.stderr)
        self.assertEqual(job(self.cwd, "red", "false").returncode, 0)

    def test_green_은_red_명령이_통과해야_기록한다(self):
        self.start()
        self.assertNotEqual(job(self.cwd, "green").returncode, 0)  # red 전
        job(self.cwd, "red", "test -f done.txt")
        r = job(self.cwd, "green")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("통과하지 않는다", r.stderr)
        open(os.path.join(self.cwd, "done.txt"), "w").close()
        self.assertEqual(job(self.cwd, "green").returncode, 0)

    def test_증거와_써_보기_파일은_있어야_한다(self):
        self.start()
        self.assertNotEqual(job(self.cwd, "evidence", "기준", "/없는/파일.png").returncode, 0)
        self.assertNotEqual(job(self.cwd, "tried", "써 봄").returncode, 0)  # 파일 없음

    def test_log_는_명령_출력을_파일로_남긴다(self):
        self.start()
        r = job(self.cwd, "log", "기준 1", "echo 기대=3 실제=$((1+2))")
        self.assertEqual(r.returncode, 0, r.stderr)
        show = saved(self.cwd)
        self.assertIn("기준 1", show)
        [log] = [line.strip()[2:] for line in show.splitlines() if line.strip().endswith(".log")]
        with open(log, encoding="utf-8") as f:
            self.assertIn("실제=3", f.read())  # 명령 글이 아니라 출력에만 나오는 글자

    def test_log_는_명령이_깨진_UTF8_을_내도_종료_코드와_나머지_출력을_남긴다(self):
        self.start()
        r = job(self.cwd, "log", "기준 1", "printf 'a\\354\\232 b\\n'; echo 끝; exit 3")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("종료 코드 3", r.stdout)
        [log] = [line.strip()[2:] for line in saved(self.cwd).splitlines() if line.strip().endswith(".log")]
        with open(log, encoding="utf-8") as f:
            text = f.read()
        self.assertIn("a\ufffd b\n끝\n(종료 코드 3)", text)  # 깨진 바이트는 U+FFFD 로 남는다

    def test_check_는_빠진_것을_모두_알린다(self):
        self.start()
        r = job(self.cwd, "check")
        self.assertNotEqual(r.returncode, 0)
        for word in ("테스트", "증거", "써 보기"):
            self.assertIn(word, r.stdout)

    def test_다_채우면_check_가_통과한다(self):
        self.start()
        self.complete()
        r = job(self.cwd, "check")
        self.assertEqual(r.returncode, 0, r.stdout)

    def test_테스트_장치가_없으면_이유로_대신한다(self):
        self.start()
        self.assertEqual(job(self.cwd, "no-test", "이 레포에는 테스트 실행 장치가 없다").returncode, 0)
        job(self.cwd, "evidence", "기준", self.shot())
        job(self.cwd, "try-na", "화면도 명령도 없는 문서 변경")
        job(self.cwd, "review", "0", "작은 변경이라 버그 축만")
        job(self.cwd, "door", "two-way", "문서만 바뀐다")
        job(self.cwd, "proposed", "0", "늦게 잡힌 것이 없다")
        self.assertEqual(job(self.cwd, "check").returncode, 0)

    def test_PR_까지만이면_병합_조건을_채워도_막는다(self):
        self.start("--pr-only")
        self.complete()
        r = job(self.cwd, "check")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("PR 까지만", r.stdout)

    def test_리뷰_지적이_남으면_막는다(self):
        self.start()
        self.complete()
        job(self.cwd, "review", "2", "널 처리 두 군데")
        out = job(self.cwd, "check").stdout
        self.assertIn("리뷰", out)
        self.assertIn("2", out)

    def test_리뷰가_없으면_막는다(self):
        self.start()
        job(self.cwd, "no-test", "장치 없음")
        job(self.cwd, "evidence", "기준", self.shot())
        job(self.cwd, "try-na", "써 볼 것 없음")
        self.assertIn("리뷰", job(self.cwd, "check").stdout)

    def test_고친_커밋이_생기면_앞_기록을_다시_해야_한다(self):
        self.start()
        self.complete()
        self.assertEqual(job(self.cwd, "check").returncode, 0)
        self.commit()
        out = job(self.cwd, "check").stdout
        for word in ("green", "기준 1", "써 보기", "리뷰"):
            self.assertIn(word, out)

    def test_마지막_커밋에서_다시_하면_통과한다(self):
        self.start()
        self.complete()
        self.commit()
        self.assertEqual(job(self.cwd, "green").returncode, 0)
        job(self.cwd, "evidence", "기준 1", self.shot())
        job(self.cwd, "tried", "화면에서 눌러 봄", self.shot("try.png"))
        job(self.cwd, "review", "0", "작은 변경이라 버그 축만")
        r = job(self.cwd, "check")
        self.assertEqual(r.returncode, 0, r.stdout)

    def test_기준마다_마지막_커밋의_증거가_있어야_한다(self):
        self.start()
        self.complete()
        job(self.cwd, "evidence", "기준 2", self.shot("b.png"))
        self.commit()
        job(self.cwd, "green")
        job(self.cwd, "evidence", "기준 1", self.shot())
        job(self.cwd, "tried", "화면에서 눌러 봄", self.shot("try.png"))
        job(self.cwd, "review", "0", "작은 변경이라 버그 축만")
        out = job(self.cwd, "check").stdout
        self.assertIn("기준 2", out)
        self.assertNotIn("기준 1", out)

    def test_멈춤_질문은_멈춘_이유를_남기고_병합을_막는다(self):
        self.start()
        self.complete()
        self.assertEqual(job(self.cwd, "ask", "--stop", "요청대로는 API 가 없어 만들 수 없다. 범위를 줄일까").returncode, 0)
        r = job(self.cwd, "check")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("API 가 없어", r.stdout)
        self.assertIn("API 가 없어", job(self.cwd, "show").stdout)

    def test_scope_로_범위를_바꾼다(self):
        self.start("--pr-only")
        self.complete()
        self.assertIn("PR 까지만", job(self.cwd, "check").stdout)
        self.assertEqual(job(self.cwd, "scope", "merge").returncode, 0)
        self.assertEqual(job(self.cwd, "check").returncode, 0)
        self.assertNotEqual(job(self.cwd, "scope", "deploy").returncode, 0)

    def started(self, *args):
        """start 를 돌려 (작업 줄의 제목, PR 까지인가)를 돌려준다."""
        r = job(self.cwd, "start", "--base=main", *args)
        self.assertEqual(r.returncode, 0, r.stderr)
        out = job(self.cwd, "show").stdout
        return ([line[len("- 작업: "):] for line in out.splitlines() if line.startswith("- 작업: ")][0],
                "- 범위: PR 까지" in out)

    def test_start_옵션을_제목_뒤에_써도_읽는다(self):
        self.assertEqual(self.started("제목", "--pr-only"), ("제목", True))

    def test_start_옵션을_제목_앞에_써도_읽는다(self):
        self.assertEqual(self.started("--pr-only", "제목"), ("제목", True))

    def test_start_옵션이_없으면_병합까지다(self):
        self.assertEqual(self.started("제목"), ("제목", False))

    def test_start_는_자기_옵션_이름으로_시작하는_띄어쓰기_든_글을_받지_않는다(self):
        r = job(self.cwd, "start", "--base=main", "--pr-only 를 앞에서도 읽는다")
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn("-- 뒤에", r.stderr)
        self.assertIn("작업 기록이 없다", job(self.cwd, "show").stderr)  # 시작되지 않았다

    def test_start_는_대시_두_개_뒤의_옵션_이름으로_시작하는_글을_제목으로_받는다(self):
        self.assertEqual(self.started("--", "--pr-only 를 고친다"), ("--pr-only 를 고친다", False))

    def test_start_는_받지_않는_옵션_이름으로_시작하는_글을_제목으로_받는다(self):
        self.assertEqual(self.started("--verbose 를 더한다", "--pr-only"), ("--verbose 를 더한다", True))

    def test_start_는_모르는_옵션을_제목으로_삼지_않고_사용법을_낸다(self):
        for args in (("--unatended", "제목"), ("제목", "--unatended"), ("--unatended",)):
            r = job(self.cwd, "start", "--base=main", *args)
            self.assertNotEqual(r.returncode, 0, args)
            self.assertIn("모르는 옵션: --unatended", r.stderr)
            self.assertIn("job.py start <제목> --base=<브랜치> [--pr-only]", r.stderr)
            self.assertIn("작업 기록이 없다", job(self.cwd, "show").stderr)  # 시작되지 않았다

    def test_start_는_대문자나_밑줄이_든_모르는_옵션도_제목으로_삼지_않는다(self):
        for option in ("--Pr-only", "--pr_only", "--pr-only=1"):
            r = job(self.cwd, "start", "--base=main", option)
            self.assertNotEqual(r.returncode, 0, option)
            self.assertIn("모르는 옵션: " + option, r.stderr)
            self.assertIn("작업 기록이 없다", job(self.cwd, "show").stderr)

    def test_증거와_써_보기는_paths_가_아닌_옵션을_받지_않는다(self):
        self.start()
        for args in (("log", "기준", "true", "--path", "x"), ("evidence", "기준", self.shot(), "--path", "x"),
                     ("tried", "써 봄", self.shot(), "--path", "x")):
            r = job(self.cwd, *args)
            self.assertNotEqual(r.returncode, 0, args)
            self.assertIn("모르는 옵션: --path", r.stderr)
        out = job(self.cwd, "check").stdout
        self.assertIn("증거: 완료 기준에 붙인 로그나 스크린샷이 없다", out)
        self.assertIn("직접 써 보기: 기록이 없다", out)

    def test_drop_은_기준과_tried_를_함께_받지_않는다(self):
        self.start()
        job(self.cwd, "evidence", "기준", self.shot())
        r = job(self.cwd, "drop", "기준", "--tried")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("job.py drop", r.stderr)
        self.assertIn("- 증거:", job(self.cwd, "show").stdout)  # 지워지지 않았다

    def test_start_는_제목이_없거나_둘이면_사용법을_낸다(self):
        for args in ((), ("--pr-only",), ("제목", "하나 더"), ("",)):
            r = job(self.cwd, "start", "--base=main", *args)
            self.assertNotEqual(r.returncode, 0, args)
            self.assertIn("job.py start <제목> --base=<브랜치> [--pr-only]", r.stderr)
            self.assertIn("작업 기록이 없다", job(self.cwd, "show").stderr)

    def test_show_와_review_도_모르는_옵션을_받지_않는다(self):
        self.start()
        r = job(self.cwd, "show", "--ful")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("모르는 옵션: --ful", r.stderr)
        self.assertEqual(job(self.cwd, "show", "--save").returncode, 0)
        r = job(self.cwd, "review", "0", "--mino")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("모르는 옵션: --mino", r.stderr)
        self.assertNotIn("- 리뷰(", job(self.cwd, "show").stdout)  # 기록되지 않았다

    def test_모든_명령이_모르는_옵션을_앞뒤_어디서든_받지_않고_아무것도_하지_않는다(self):
        doc = job(self.cwd).stderr  # 인자 없이 돌리면 사용법 전체를 낸다
        commands = list(dict.fromkeys(re.findall(r"^  job\.py (\S+)", doc, re.M)))
        self.assertGreaterEqual(len(commands), 20, doc)
        for name in ("merged", "green", "ask", "mark", "review-files", "check", "door", "pr"):
            self.assertIn(name, commands)
        self.start()
        runs = os.path.join(self.cwd, "runs.txt")
        self.assertEqual(job(self.cwd, "red", "echo 돌았다 >> runs.txt; exit 1").returncode, 0)
        before, state = len(mistakes()), self.state_bytes()
        for cmd in commands:
            for args in ((cmd, "1", "key", "값", "--bogus"), (cmd, "--bogus", "1", "key", "값")):
                r = job(self.cwd, *args)
                self.assertNotEqual(r.returncode, 0, args)
                self.assertIn("모르는 옵션: --bogus", r.stderr, args)
                self.assertIn("job.py " + cmd + " ", r.stderr + " ", args)  # 그 명령의 사용법
        self.assertEqual(self.state_bytes(), state)  # merged, ask, review 같은 기록이 바뀌지 않았다
        self.assertEqual(len(mistakes()), before)  # ask --stop 이 실수 기록에 줄을 붙이지 않았다
        with open(runs, encoding="utf-8") as f:
            self.assertEqual(len(f.read().splitlines()), 1)  # green 과 log 가 명령을 돌리지 않았다

    def test_대시_두_개_뒤의_인자는_옵션이_아니라_값이다(self):
        r = job(self.cwd, "start", "--base=main", "--", "--pr-only")
        self.assertEqual(r.returncode, 0, r.stderr)
        out = job(self.cwd, "show").stdout
        self.assertIn("- 작업: --pr-only", out)
        self.assertIn("- 범위: 병합까지", out)  # 값으로 받은 --pr-only 는 범위를 바꾸지 않는다
        r = job(self.cwd, "review", "0", "--", "--bogus")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("남은 막는 지적 0개 — --bogus", job(self.cwd, "show").stdout)
        before = len(mistakes())
        r = job(self.cwd, "ask", "--stop", "--", "--x")
        self.assertEqual(r.returncode, 0, r.stderr)  # -- 앞의 옵션은 그대로 읽는다
        self.assertIn("1. --x", job(self.cwd, "show").stdout.splitlines())
        self.assertEqual(mistakes()[before]["what"], "--x")

    def state_bytes(self):
        git_dir = subprocess.run(["git", "rev-parse", "--absolute-git-dir"], cwd=self.cwd, capture_output=True,
                                 text=True).stdout.strip()
        with open(os.path.join(git_dir, "fade-job.json"), "rb") as f:
            return f.read()

    def test_red_를_다시_돌려도_앞_기록이_남는다(self):
        self.start()
        job(self.cwd, "red", "test -f a.txt")
        job(self.cwd, "red", "test -f b.txt")
        out = job(self.cwd, "show").stdout
        self.assertIn("test -f a.txt", out)
        self.assertIn("test -f b.txt", out)

    def tracked_change(self):
        path = os.path.join(self.cwd, "app.txt")
        with open(path, "w") as f:
            f.write("v1")
        subprocess.run(["git", "add", "app.txt"], cwd=self.cwd, check=True)
        self.commit()
        with open(path, "w") as f:
            f.write("v2")

    def test_커밋_전_변경이_있으면_표시한다(self):
        self.start()
        self.tracked_change()
        job(self.cwd, "red", "test -f done.txt")
        self.assertIn("커밋 전 변경", job(self.cwd, "show").stdout)

    def test_추적하지_않는_파일만_있으면_커밋_전_변경으로_치지_않는다(self):
        self.start()
        open(os.path.join(self.cwd, "screenshot.png"), "w").close()
        job(self.cwd, "red", "test -f done.txt")
        self.assertNotIn("커밋 전 변경", job(self.cwd, "show").stdout)

    def test_커밋_전_변경으로_찍은_green_은_병합에_치지_않고_리뷰는_받지_않는다(self):
        self.start()
        self.tracked_change()
        self.assertEqual(job(self.cwd, "red", "test -f done.txt").returncode, 0)
        open(os.path.join(self.cwd, "done.txt"), "w").close()
        self.assertEqual(job(self.cwd, "green").returncode, 0)
        r = job(self.cwd, "review", "0", "작은 변경이라 버그 축만")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("app.txt", r.stderr)
        out = job(self.cwd, "check").stdout
        self.assertIn("green", out)
        self.assertIn("리뷰: 기록이 없다", out)

    def test_기록은_전체_SHA_로_비교하고_짧게_보여_준다(self):
        self.start()
        self.commit()
        self.complete()
        self.assertEqual(job(self.cwd, "check").returncode, 0)
        full = subprocess.run(["git", "rev-parse", "HEAD"], cwd=self.cwd, capture_output=True, text=True).stdout.strip()
        out = job(self.cwd, "show").stdout
        self.assertIn(full[:7], out)
        self.assertNotIn(full, out)
        # 앞 7자만 같은 다른 커밋에서 찍은 green 은 지금 커밋의 것이 아니다
        path = os.path.join(self.cwd, ".git", "fade-job.json")
        with open(path, encoding="utf-8") as f:
            state = json.load(f)
        self.assertEqual(state["green"]["head"], full)
        state["green"]["head"] = full[:7] + full[:6:-1]
        self.assertNotEqual(state["green"]["head"], full)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(state, f)
        r = job(self.cwd, "check")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("green", r.stdout)

    def test_drop_은_그_기준의_증거를_지운다(self):
        self.start()
        job(self.cwd, "evidence", "기준 A", self.shot("a.png"))
        job(self.cwd, "evidence", "기준 B", self.shot("b.png"))
        self.assertEqual(job(self.cwd, "drop", "기준 A").returncode, 0)
        out = job(self.cwd, "show").stdout
        self.assertNotIn("기준 A", out)
        self.assertIn("기준 B", out)

    def test_log_는_출력을_자르지_않고_따로_번호를_매긴다(self):
        self.start()
        job(self.cwd, "evidence", "기준 A", self.shot())
        job(self.cwd, "log", "기준 B", "seq 1 60")
        path = [line.strip()[2:] for line in saved(self.cwd).splitlines()
                if line.strip().endswith(".log")][0]
        self.assertTrue(path.endswith("01.log"), path)
        text = open(path, encoding="utf-8").read()
        self.assertIn("\n1\n", text)
        self.assertIn("\n60\n", text)

    def test_show_는_홈_경로를_물결표로_줄인다(self):
        self.start()
        shot = os.path.join(job(self.cwd, "folder").stdout.strip(), "s.png")
        open(shot, "w").close()
        job(self.cwd, "evidence", "기준", shot)
        home = os.path.realpath(self.cwd)
        out = saved(self.cwd, env=dict(os.environ, HOME=home))
        self.assertIn("~/.git/fade-jobs/", out)
        self.assertIn("/s.png", out)
        self.assertNotIn(home, out)

    def test_증거마다_찍은_커밋을_적는다(self):
        self.start()
        heads = []
        for criterion in ("기준 A", "기준 B"):
            self.commit()
            heads.append(subprocess.run(["git", "rev-parse", "HEAD"], cwd=self.cwd, capture_output=True,
                                        text=True).stdout.strip())
            job(self.cwd, "evidence", criterion, self.shot(criterion + ".png"))
        out = job(self.cwd, "show").stdout.splitlines()
        self.assertIn("  - 기준 A — `기준 A.png` (증거 1개, 커밋 %s)" % heads[0][:7], out)
        self.assertIn("  - 기준 B — `기준 B.png` (증거 1개, 커밋 %s)" % heads[1][:7], out)

    def test_show_save_는_로그_내용을_붙인다(self):
        self.start()
        job(self.cwd, "log", "기준", "echo 실제=$((1+2))")
        self.assertNotIn("실제=3", job(self.cwd, "show").stdout)
        self.assertIn("실제=3", saved(self.cwd))

    def test_show_는_PR_기록_댓글에_달_기록을_낸다(self):
        self.start()
        self.complete()
        job(self.cwd, "pr", "https://github.com/o/r/pull/7")
        job(self.cwd, "merged", "abc1234", "base CI 통과")
        out = job(self.cwd, "show").stdout
        for word in ("test -f done.txt", "기준 1", "화면에서 눌러 봄", "pull/7", "abc1234"):
            self.assertIn(word, out)

    # 리뷰 입력 파일

    def test_review_files_는_워크트리_안의_무시되는_폴더에_show_와_diff_를_쓴다(self):
        commit_and_switch(self.cwd, "feat/x")
        path = os.path.join(self.cwd, "app.txt")
        with open(path, "w") as f:
            f.write("새 줄\n")
        subprocess.run(["git", "add", "app.txt"], cwd=self.cwd, check=True)
        self.commit()
        self.start()
        r = job(self.cwd, "review-files", "HEAD~1")
        self.assertEqual(r.returncode, 0, r.stderr)
        folder = os.path.join(self.cwd, ".fade-review")
        self.assertIn(folder, r.stdout)
        with open(os.path.join(folder, "show.txt"), encoding="utf-8") as f:
            self.assertEqual(f.readline().strip(), "상태: 진행 중")
        with open(os.path.join(folder, "diff.patch"), encoding="utf-8") as f:
            self.assertIn("+새 줄", f.read())
        with open(os.path.join(folder, "plan.md"), "w", encoding="utf-8") as f:  # 부르는 쪽이 파일 도구로 쓴다
            f.write("계획서")
        status = subprocess.run(["git", "status", "--porcelain"], cwd=self.cwd, capture_output=True, text=True)
        added = subprocess.run(["git", "add", "-A", "-n"], cwd=self.cwd, capture_output=True, text=True)
        self.assertEqual((status.stdout, added.stdout), ("", ""))

    def test_review_files_는_없는_base_를_거부한다(self):
        commit_and_switch(self.cwd, "feat/x")
        self.start()
        self.assertNotEqual(job(self.cwd, "review-files", "없는-브랜치").returncode, 0)
        self.assertNotEqual(job(self.cwd, "review-files").returncode, 0)

    # 되돌릴 수 있는가 (door)

    def test_되돌릴_수_있는가가_없으면_막는다(self):
        self.start()
        self.complete(door=False)
        r = job(self.cwd, "check")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("되돌릴 수 있는가", r.stdout)

    def test_한쪽_문이면_병합해도_되는가를_묻고_막는다(self):
        self.start()
        self.complete()
        self.assertEqual(job(self.cwd, "door", "one-way", "users 표의 열을 지우는 마이그레이션").returncode, 0)
        r = job(self.cwd, "check")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("병합해도 되는가", r.stdout)
        self.assertIn("users 표의 열을 지우는 마이그레이션", r.stdout)

    def test_양쪽_문이면_door_는_막지_않는다(self):
        self.start()
        self.complete()
        self.assertEqual(job(self.cwd, "check").returncode, 0)
        show = job(self.cwd, "show").stdout
        self.assertIn("되돌릴 수 있는가: 양쪽 문", show)
        self.assertIn("revert 하면 돌아간다", show)

    def test_door_는_종류와_이유가_있어야_한다(self):
        self.start()
        self.assertNotEqual(job(self.cwd, "door", "maybe", "이유").returncode, 0)
        self.assertNotEqual(job(self.cwd, "door", "two-way").returncode, 0)
        self.assertNotEqual(job(self.cwd, "door", "two-way", "  ").returncode, 0)

    # show 첫 줄의 상태

    def first_line(self):
        return job(self.cwd, "show").stdout.splitlines()[0]

    def test_show_첫_줄은_진행_중_상태다(self):
        self.start()
        self.assertEqual(self.first_line(), "상태: 진행 중")

    def test_show_첫_줄은_멈춤_질문이_있으면_멈춤과_그_질문_번호다(self):
        self.start()
        job(self.cwd, "ask", "--stop", "권한 설정이 push 를 막았다. 허용해 줄 수 있나")
        self.assertEqual(self.first_line(), "상태: 멈춤(답을 기다리는 질문 1번)")

    def test_show_첫_줄은_PR_까지인_작업의_PR_이_열리면_PR_까지다(self):
        self.start("--pr-only")
        self.assertEqual(self.first_line(), "상태: 진행 중")
        job(self.cwd, "pr", "https://github.com/o/r/pull/7")
        self.assertEqual(self.first_line(), "상태: PR 까지")

    def test_show_첫_줄은_병합되면_병합됨이다(self):
        self.start()
        job(self.cwd, "ask", "--stop", "보안 문제를 찾았다. 고칠까")
        job(self.cwd, "merged", "abc1234")
        self.assertEqual(self.first_line(), "상태: 병합됨")

    def test_병합_조건을_채워도_병합_전이면_진행_중이다(self):
        self.start()
        self.complete()
        job(self.cwd, "pr", "https://github.com/o/r/pull/7")
        self.assertEqual(self.first_line(), "상태: 진행 중")

    # 실수 기록

    def own_log(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        path = os.path.join(d.name, "없는 폴더", "mistakes.jsonl")
        return path, dict(os.environ, FADE_MISTAKES=path)

    def test_멈춤_질문은_실수_기록에_한_줄_남긴다(self):
        path, env = self.own_log()
        commit_and_switch(self.cwd, "feat/x")
        self.start()
        job(self.cwd, "pr", "https://github.com/o/r/pull/7")
        self.assertEqual(job(self.cwd, "ask", "같은 실패를 두 번 고쳐도 남는다", "--stop", env=env).returncode, 0)
        rows = mistakes(path)
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["source"], "stop")
        self.assertEqual(row["what"], "같은 실패를 두 번 고쳐도 남는다")
        self.assertEqual(row["pr"], "https://github.com/o/r/pull/7")
        self.assertEqual(row["branch"], "feat/x")
        self.assertEqual(os.path.realpath(row["repo"]), os.path.realpath(self.cwd))
        self.assertEqual(row["handled"], "")
        self.assertRegex(row["time"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d")
        self.assertIn("멈춤", job(self.cwd, "show").stdout)  # 기록과 함께 상태도 남는다

    def test_slip_은_리뷰_CI_사용자_지적을_남긴다(self):
        path, env = self.own_log()
        self.start()
        for source, what in (("review", "빈 목록에서 첫 원소를 읽었다"), ("ci", "3.12 에 없는 문법을 썼다"),
                             ("user", "PR 본문에 #3 을 썼다")):
            r = job(self.cwd, "slip", source, what, env=env)
            self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual([(m["source"], m["what"]) for m in mistakes(path)],
                         [("review", "빈 목록에서 첫 원소를 읽었다"), ("ci", "3.12 에 없는 문법을 썼다"),
                          ("user", "PR 본문에 #3 을 썼다")])

    def test_slip_은_훅이_직접_쓰는_출처와_빈_내용을_받지_않는다(self):
        path, env = self.own_log()
        self.start()
        for args in (("gate", "x"), ("permission", "x"), ("stop", "x"), ("deploy", "x"), ("review",),
                     ("review", " "), ("review", "옛-key", "x")):
            self.assertNotEqual(job(self.cwd, "slip", *args, env=env).returncode, 0, args)
        self.assertEqual(mistakes(path), [])

    def test_실수_기록의_레포는_워크트리가_아니라_메인_체크아웃이다(self):
        path, env = self.own_log()
        commit_and_switch(self.cwd, "base")
        wt = os.path.join(self.cwd, "wt")
        subprocess.run(["git", "worktree", "add", "-q", "-b", "feat/x", wt], cwd=self.cwd, check=True)
        self.assertEqual(job(wt, "start", "--base=main", "작업").returncode, 0)
        self.assertEqual(job(wt, "slip", "user", "지적", env=env).returncode, 0)
        row = mistakes(path)[0]
        self.assertEqual(os.path.realpath(row["repo"]), os.path.realpath(self.cwd))
        self.assertEqual(row["branch"], "feat/x")

    def test_mark_는_그_줄의_처리만_바꾼다(self):
        path, env = self.own_log()
        self.start()
        job(self.cwd, "slip", "ci", "CI 가 끝나기 전에 병합했다", env=env)
        job(self.cwd, "slip", "user", "브랜치 이름 규칙을 어겼다", env=env)
        outside = tempfile.TemporaryDirectory()  # git 레포가 아닌 곳(리드의 상위 폴더)에서도 돈다
        self.addCleanup(outside.cleanup)
        r = job(outside.name, "mark", "2", "처리됨(사용자 settings 의 브랜치 이름 훅)", env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        first, second = mistakes(path)
        self.assertEqual((first["what"], first["handled"]), ("CI 가 끝나기 전에 병합했다", ""))
        self.assertEqual(second["handled"], "처리됨(사용자 settings 의 브랜치 이름 훅)")
        self.assertEqual(second["what"], "브랜치 이름 규칙을 어겼다")

    def test_mark_는_없는_줄과_빈_처리와_옛_모양을_거부한다(self):
        path, env = self.own_log()
        self.start()
        job(self.cwd, "slip", "user", "지적", env=env)
        for args in (("3", "x"), ("0", "x"), ("일", "x"), ("1", " "), ("1",), ("1", "handled", "x")):
            self.assertNotEqual(job(self.cwd, "mark", *args, env=env).returncode, 0, args)
        self.assertEqual((mistakes(path)[0]["what"], mistakes(path)[0]["handled"]), ("지적", ""))


if __name__ == "__main__":
    unittest.main()
