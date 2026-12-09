"""job.py review 의 기록: 막는 지적 수가 줄면 그 사이 고친 흔적이 있어야 하고, 리뷰 입력 파일(review-files)을 만든다."""
import os
import re
import subprocess
import tempfile
import time
import unittest

from helpers import ROOT, commit_and_switch, commit_file, copied, job, must


class DropTest(unittest.TestCase):
    """남은 막는 지적 수가 앞 리뷰보다 줄었는데 앞 리뷰 커밋 뒤에 새 커밋(base 를 merge 만 한 커밋은 빼고)이 없으면
    받지 않는다. 같은 커밋에서 수만 줄면 코드로 고친 것이 없다. 오탐이나 결정과 어긋나 빼는 수는 --dropped=<수> 로 따로 받는다."""

    @classmethod
    def setUpClass(cls):
        # 레포와 「막는 지적 둘」 리뷰까지 남긴 기록을 한 번 만들고 테스트마다 복사해 쓴다
        origin = tempfile.TemporaryDirectory()
        cls.addClassCleanup(origin.cleanup)
        cls.origin = origin.name
        subprocess.run(["git", "init", "-q", "-b", "main", cls.origin], check=True)
        commit_and_switch(cls.origin, "feat/x")
        must(job(cls.origin, "start", "--base=main", "작업"))
        must(job(cls.origin, "review", "2", "막는 지적 둘"))

    def setUp(self):
        d = copied(self.origin)
        self.addCleanup(d.cleanup)
        self.cwd = d.name
        time.sleep(0.01)

    def review(self, *args):
        return job(self.cwd, "review", *args)

    def test_같은_커밋에서_수만_줄면_받지_않는다(self):
        r = self.review("0", "다 고쳤다")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("새 커밋", r.stderr)
        self.assertIn("--dropped", r.stderr)
        self.assertNotIn("slip", r.stderr)

    def test_앞_리뷰_뒤의_새_커밋이_있으면_받는다(self):
        commit_file(self.cwd, "impl.py", "고침\n", "막는 지적 고침")
        r = self.review("0", "다 고쳤다")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_새_red_만_있고_새_커밋이_없으면_받지_않는다(self):
        self.assertEqual(job(self.cwd, "red", "false").returncode, 0)
        r = self.review("1", "하나 고쳤다")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("새 커밋", r.stderr)

    def test_base_를_merge_만_한_커밋은_고친_흔적이_아니다(self):
        git = ["git", "-c", "user.name=fade-test", "-c", "user.email=fade-test@example.invalid"]
        subprocess.run(["git", "switch", "-q", "main"], cwd=self.cwd, check=True)
        commit_file(self.cwd, "base.py", "base\n", "base 의 다른 PR")
        subprocess.run(["git", "switch", "-q", "feat/x"], cwd=self.cwd, check=True)
        # --no-ff 로 merge 커밋을 만든다. merge 커밋도 merge 가 들인 base 쪽 커밋도 고친 흔적이 아니다
        subprocess.run(git + ["merge", "-q", "--no-ff", "--no-edit", "main"], cwd=self.cwd, check=True, capture_output=True)
        r = self.review("0", "다 고쳤다")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("새 커밋", r.stderr)

    def test_뺀_수는_인자로_받고_고친_것이_없으면_흔적이_없어도_된다(self):
        r = self.review("0", "둘 다 계획서의 결정과 어긋남", "--dropped=2")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("뺀 막는 지적 2개", job(self.cwd, "show").stdout)

    def test_뺀_수보다_더_줄면_흔적이_있어야_한다(self):
        self.assertNotEqual(self.review("0", "하나는 오탐", "--dropped=1").returncode, 0)

    def test_새_지적이_나와_수가_늘거나_같으면_흔적이_없어도_된다(self):
        self.assertEqual(self.review("3", "새 지적이 하나 더").returncode, 0)
        self.assertEqual(self.review("3", "그대로").returncode, 0)

    def test_앞_리뷰_전의_red_는_고친_흔적이_아니다(self):
        self.assertEqual(job(self.cwd, "red", "false").returncode, 0)
        time.sleep(0.01)
        self.assertEqual(self.review("2", "그대로").returncode, 0)
        time.sleep(0.01)
        r = self.review("0", "다 고쳤다")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("새 커밋", r.stderr)

    def test_값을_받는_옵션만_이름_등호_값_꼴을_받는다(self):
        r = job(self.cwd, "review", "2", "x", "--spec=1")
        self.assertIn("모르는 옵션: --spec=1", r.stderr)

    def test_dropped_는_0_이상의_정수다(self):
        for bad in ("--dropped=x", "--dropped=-1", "--dropped"):
            r = self.review("2", "x", bad)
            self.assertNotEqual(r.returncode, 0, bad)
            self.assertIn("--dropped=<수> 는 0 이상의 정수다", r.stderr, bad)
            self.assertNotIn("Traceback", r.stderr, bad)


class TestChangeTest(unittest.TestCase):
    """막는 지적을 고치며(남은 수가 줄며) 앞 리뷰의 커밋 뒤로 테스트 파일이 바뀌었으면, 앞 리뷰 뒤에 찍은 새 red 가
    있어야 받는다. 테스트 파일은 이 job 의 red 들이 pending 에 적은 파일이다.
    PR 44 에서 리뷰 지적을 고치며 더한 테스트가 고치기 전 코드에서도 통과했는데 red 없이 리뷰를 통과했다."""

    @classmethod
    def setUpClass(cls):
        # 테스트 파일(t.py)을 커밋 전 상태로 두고 red 를 찍어 pending 에 적힌 뒤, 테스트와 구현을 커밋하고
        # 「막는 지적 둘」 리뷰까지 남긴 레포를 한 번 만들어 테스트마다 복사해 쓴다
        origin = tempfile.TemporaryDirectory()
        cls.addClassCleanup(origin.cleanup)
        cls.origin = origin.name
        subprocess.run(["git", "init", "-q", "-b", "main", cls.origin], check=True)
        commit_and_switch(cls.origin, "feat/x")
        must(job(cls.origin, "start", "--base=main", "작업"))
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
        time.sleep(0.01)

    def review(self, *args):
        return job(self.cwd, "review", *args)

    def git(self, *args):
        subprocess.run(["git", "-c", "user.name=fade-test", "-c", "user.email=fade-test@example.invalid", *args],
                       cwd=self.cwd, check=True, capture_output=True)

    def test_테스트를_바꾸고_새_red_가_없으면_받지_않고_파일과_할_일을_알린다(self):
        commit_file(self.cwd, "t.py", "테스트 2\n", "지적을 고치며 테스트를 바꿈")
        commit_file(self.cwd, "impl.py", "구현 2\n", "고침")
        r = self.review("0", "다 고쳤다")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("t.py", r.stderr)
        self.assertIn("구현을 뺀 채 바꾼 테스트로 red 를 다시 찍는다", r.stderr)

    def test_추적하지_않는_새_테스트_파일의_변경도_바뀐_것이다(self):
        # 커밋 전 변경은 review 가 먼저 거부하니, 커밋되지 않고 남는 변경은 추적하지 않는 새 파일뿐이다
        with open(os.path.join(self.cwd, "t2.py"), "w", encoding="utf-8") as f:
            f.write("새 테스트 1\n")
        must(job(self.cwd, "red", "false"))
        must(self.review("2", "막는 지적 둘"))
        with open(os.path.join(self.cwd, "t2.py"), "w", encoding="utf-8") as f:
            f.write("새 테스트 2\n")
        r = self.review("0", "다 고쳤다")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("t2.py", r.stderr)

    def test_red_없이_테스트만_바꿔도_파일을_알린다(self):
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

    def test_테스트를_안_바꾸고_고친_커밋이_있으면_받는다(self):
        commit_file(self.cwd, "impl.py", "구현 2\n", "구현만 고침")
        r = self.review("0", "다 고쳤다")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_줄어든_수가_모두_뺀_수면_테스트를_바꿨어도_받는다(self):
        commit_file(self.cwd, "t.py", "테스트 2\n", "테스트를 바꿈")
        r = self.review("0", "둘 다 오탐", "--dropped=2")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_앞_리뷰가_없으면_검사하지_않는다(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        subprocess.run(["git", "init", "-q", "-b", "main", d.name], check=True)
        commit_and_switch(d.name, "feat/x")
        must(job(d.name, "start", "--base=main", "작업"))
        with open(os.path.join(d.name, "t.py"), "w", encoding="utf-8") as f:
            f.write("테스트 1\n")
        must(job(d.name, "red", "false"))
        commit_file(d.name, "t.py", "테스트 2\n", "테스트를 바꿈")
        r = job(d.name, "review", "0", "첫 리뷰")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_amend_로_앞_리뷰_커밋이_조상이_아니어도_객체가_있으면_견준다(self):
        with open(os.path.join(self.cwd, "t.py"), "w", encoding="utf-8") as f:
            f.write("테스트 2\n")
        self.git("commit", "-q", "--amend", "-am", "구현과 테스트를 다시 씀")
        r = self.review("0", "다 고쳤다")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("t.py", r.stderr)

    def test_앞_리뷰_커밋의_객체가_없으면_검사하지_않는다(self):
        with open(os.path.join(self.cwd, "t.py"), "w", encoding="utf-8") as f:
            f.write("테스트 2\n")
        self.git("commit", "-q", "--amend", "-am", "구현과 테스트를 다시 씀")
        self.git("reflog", "expire", "--expire=now", "--all")
        self.git("gc", "-q", "--prune=now")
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
        must(job(cls.origin, "start", "--base=main", "작업"))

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

    def test_같은_커밋에서_다시_만든_bug_patch_는_앞_리뷰가_본_범위라_비지_않는다(self):
        _, before, _ = self.files(None, b_py="b = 1\n")
        self.assertEqual(job(self.cwd, "review", "0", "버그 축만").returncode, 0)
        must(job(self.cwd, "review-files", "main"))
        with open(os.path.join(self.cwd, ".fade-review", "bug.patch"), encoding="utf-8") as f:
            self.assertEqual(f.read(), before)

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

    def test_보고는_SKILL_md_의_보고_단계_번호로_적는다(self):
        review = self.read("skills", "job", "stages", "review.md")
        skill = self.read("skills", "job", "SKILL.md")
        n = re.search(r"^(\d+)\. \*\*보고\*\*", skill, re.M).group(1)
        self.assertIn("SKILL.md 의 %s번 보고" % n, review)
        self.assertEqual(re.findall(r"(\d+)번 보고", review), [n])

    def test_파이썬_파일이_문법_경고를_내지_않는다(self):
        # "\$" 같은 잘못된 이스케이프는 Python 3.12 부터 SyntaxWarning 이다
        import glob
        import warnings
        for path in glob.glob(os.path.join(ROOT, "**", "*.py"), recursive=True):
            with open(path, encoding="utf-8") as f, warnings.catch_warnings():
                warnings.simplefilter("error")
                compile(f.read(), path, "exec")


if __name__ == "__main__":
    unittest.main()
