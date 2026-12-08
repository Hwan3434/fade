"""리뷰 기록은 리뷰어가 본 내용과 커밋될 내용이 같을 때만 남는다. review-files 는 추적하는 파일에 커밋 전 변경(워크트리,
인덱스, 서브모듈이 가리키는 커밋, 서브모듈 안의 추적 파일)이 있으면 거부하고, review 도 지금 커밋 전 변경이 있으면 거부한다.
리뷰 입력이 커밋 하나로 고정된다. 추적하지 않는 새 파일은 커밋되지 않으니 막지 않는다."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

from helpers import ROOT, commit_and_switch, commit_file, copied, git_repo, job, must

sys.path.insert(0, os.path.join(ROOT, "skills", "job"))
import job as job_py  # noqa: E402  contents, tests_changed 를 직접 부른다

GIT = ["git", "-c", "user.name=fade-test", "-c", "user.email=fade-test@example.invalid"]


def git(cwd, *args):
    return subprocess.run(GIT + list(args), cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


class Base(unittest.TestCase):
    """base 는 src/a.py 를 더한 커밋이고, 그 뒤 src/big.py 를 더한 커밋이 이 작업의 변경이다."""

    @classmethod
    def setUpClass(cls):
        origin = git_repo()
        cls.addClassCleanup(origin.cleanup)
        cls.origin = origin.name
        commit_and_switch(cls.origin, "feat/x")
        commit_file(cls.origin, "src/a.py", "a = 1\n")
        must(job(cls.origin, "start", "--base=main", "작업"))
        cls.base = git(cls.origin, "rev-parse", "HEAD")
        commit_file(cls.origin, "src/big.py", "big = 1\n")

    def setUp(self):
        d = copied(self.origin)
        self.addCleanup(d.cleanup)
        self.cwd = d.name

    def path(self, rel):
        return os.path.join(self.cwd, rel)

    def state_path(self):
        return os.path.join(self.cwd, ".git", "fade-job.json")

    def state_bytes(self):
        with open(self.state_path(), "rb") as f:
            return f.read()

    def edit_state(self, change):
        with open(self.state_path(), encoding="utf-8") as f:
            state = json.load(f)
        change(state)
        with open(self.state_path(), "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False)

    def review_files(self):
        return job(self.cwd, "review-files", self.base)

    def index_only(self, rel, staged, back):
        """rel 에 staged 를 git add 한 뒤 워크트리 파일만 back 으로 되돌린다. 인덱스에만 변경이 든다."""
        write(self.path(rel), staged)
        git(self.cwd, "add", rel)
        write(self.path(rel), back)


class ReviewFilesRefusesTest(Base):
    def assertRefused(self, r, *names):
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertNotIn("Traceback", r.stderr)
        for name in names:
            self.assertIn(name, r.stderr)
        self.assertIn("커밋할 것은 커밋하고 남기지 않을 것은 되돌린 뒤", r.stderr)

    def test_워크트리의_커밋_전_변경이_있으면_거부하고_리뷰_폴더도_기록도_건드리지_않는다(self):
        write(self.path("src/a.py"), "a = 2\n")
        before = self.state_bytes()
        r = self.review_files()
        self.assertRefused(r, "src/a.py")
        self.assertFalse(os.path.exists(self.path(".fade-review")))
        self.assertEqual(self.state_bytes(), before)

    def test_인덱스에만_든_변경도_거부한다(self):
        self.index_only("src/a.py", "a = 2\n", "a = 1\n")
        self.assertRefused(self.review_files(), "src/a.py")
        self.assertFalse(os.path.exists(self.path(".fade-review")))

    def test_경로는_앞_10개까지_알리고_나머지는_수로_알린다(self):
        names = ["src/파일%02d.py" % i for i in range(11)]
        for name in names:
            commit_file(self.cwd, name, "x = 1\n")
        for name in names:
            write(self.path(name), "x = 2\n")
        r = self.review_files()
        self.assertRefused(r, *names[:10])
        self.assertNotIn(names[10], r.stderr)
        self.assertIn("외 1개", r.stderr)

    def test_이름을_바꾼_파일은_새_이름으로_알린다(self):
        git(self.cwd, "mv", "src/a.py", "src/c.py")
        r = self.review_files()
        self.assertRefused(r, "src/c.py")

    def test_추적하지_않는_새_파일만_있으면_지금처럼_돈다(self):
        write(self.path("src/new.py"), "n = 1\n")
        r = self.review_files()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(os.path.isfile(self.path(".fade-review/bug.patch")))


class ReviewRefusesTest(Base):
    def test_review_files_뒤에_인덱스에만_든_변경이_있으면_받지_않는다(self):
        # 이슈의 재현: 다른 내용을 git add 한 뒤 워크트리 파일만 원래 내용으로 되돌린다. 그대로 커밋하면 리뷰가 보지 않은
        # 내용이 들어간다
        self.assertEqual(self.review_files().returncode, 0)
        self.index_only("src/a.py", "a = 2\n", "a = 1\n")
        r = job(self.cwd, "review", "0", "버그 축만")
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn("src/a.py", r.stderr)

    def test_review_files_없이_불러도_커밋_전_변경이_있으면_받지_않는다(self):
        write(self.path("src/a.py"), "a = 2\n")
        before = self.state_bytes()
        r = job(self.cwd, "review", "0", "버그 축만")
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn("src/a.py", r.stderr)
        self.assertEqual(self.state_bytes(), before)

    def test_다른_커밋에서_만든_리뷰_입력이_있어도_커밋_전_변경이_있으면_받지_않는다(self):
        self.assertEqual(self.review_files().returncode, 0)
        commit_file(self.cwd, "src/big.py", "big = 2\n")
        self.index_only("src/a.py", "a = 2\n", "a = 1\n")
        r = job(self.cwd, "review", "0", "버그 축만")
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn("src/a.py", r.stderr)


class OldRecordTest(Base):
    """옛 기록(리뷰 기록이나 리뷰 입력 기록에 dirty: true)을 읽어도 죽지 않고, 그 리뷰를 병합 조건으로 치지 않는다."""

    def reviewed(self):
        self.assertEqual(self.review_files().returncode, 0)
        r = job(self.cwd, "review", "0", "명세까지", "--spec")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_옛_리뷰_기록에_dirty_가_있으면_병합_조건으로_치지_않는다(self):
        self.reviewed()
        self.edit_state(lambda s: s["review"].update(dirty=True))
        r = job(self.cwd, "check")
        self.assertNotIn("Traceback", r.stderr)
        self.assertIn("리뷰: 마지막 커밋", r.stdout)
        self.assertIn("커밋 전 변경 있음", job(self.cwd, "show").stdout)

    def test_옛_리뷰_기록에_dirty_가_있으면_minor_를_받지_않는다(self):
        self.reviewed()
        self.edit_state(lambda s: s["review"].update(dirty=True))
        commit_file(self.cwd, "src/big.py", "big = 2\n", "사소한 지적")
        r = job(self.cwd, "review", "0", "사소한 지적 고침", "--minor")
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertNotIn("Traceback", r.stderr)
        self.assertIn("--minor", r.stderr)

    def test_옛_리뷰_입력_기록에_dirty_가_있으면_spec_을_받지_않는다(self):
        self.assertEqual(self.review_files().returncode, 0)
        self.edit_state(lambda s: s["review_files"].update(dirty=True))
        r = job(self.cwd, "review", "0", "명세까지", "--spec")
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertNotIn("Traceback", r.stderr)
        self.assertIn("review-files 부터", r.stderr)


class SubmoduleTest(unittest.TestCase):
    """바깥 레포의 lib 가 서브모듈이다. 그 원본(src)에 커밋을 더하고 서브모듈에서 pull 하면 가리키는 커밋이 옮겨진다."""

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = d.name
        self.src, self.outer = os.path.join(self.root, "src"), os.path.join(self.root, "outer")
        self.lib = os.path.join(self.outer, "lib")
        git(self.root, "init", "-q", self.src)
        write(os.path.join(self.src, "t.txt"), "t\n")
        git(self.src, "add", "t.txt")
        git(self.src, "commit", "-q", "-m", "처음")
        git(self.root, "init", "-q", "-b", "main", self.outer)
        git(self.outer, "commit", "-q", "--allow-empty", "-m", "처음")
        git(self.outer, "-c", "protocol.file.allow=always", "submodule", "add", "-q", self.src, "lib")
        git(self.outer, "commit", "-q", "-m", "서브모듈")
        git(self.outer, "switch", "-q", "-c", "feat/x")
        must(job(self.outer, "start", "--base=main", "작업"))
        self.base = git(self.outer, "rev-parse", "HEAD")
        commit_file(self.outer, "a.py", "a = 1\n")

    def assertRefused(self, r, *words):
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertNotIn("Traceback", r.stderr)
        for word in words:
            self.assertIn(word, r.stderr)

    def move_lib(self):
        """원본에 커밋을 하나 더 만들고 서브모듈이 그것을 가리키게 한다(바깥 레포에는 커밋하지 않는다). 새 커밋을 돌려준다."""
        git(self.src, "commit", "-q", "--allow-empty", "-m", "다음")
        git(self.lib, "pull", "-q")
        return git(self.lib, "rev-parse", "HEAD")

    def test_review_files_뒤에_서브모듈이_가리키는_커밋이_바뀌면_review_를_받지_않는다(self):
        self.assertEqual(job(self.outer, "review-files", self.base).returncode, 0)
        self.move_lib()
        self.assertRefused(job(self.outer, "review", "0", "버그 축만"), "lib")

    def test_다른_커밋에서_만든_리뷰_입력이_있어도_서브모듈이_가리키는_커밋이_바뀌어_있으면_review_를_받지_않는다(self):
        # review-files 뒤 내용 비교는 같은 커밋에서만 하니, 이 거부는 커밋 전 변경을 보는 검사만 판정한다
        self.assertEqual(job(self.outer, "review-files", self.base).returncode, 0)
        commit_file(self.outer, "a.py", "a = 2\n")
        self.move_lib()
        self.assertRefused(job(self.outer, "review", "0", "버그 축만"), "커밋 전 변경(워크트리, 인덱스, 서브모듈)이 있다: lib.")

    def test_서브모듈_폴더를_지우면_거부한다(self):
        # 지운 서브모듈은 새 커밋도 안의 변경도 없어 상태 칸이 S... 다. 안에 추적하지 않는 파일만 있는 것(S..U)과 다르다
        shutil.rmtree(self.lib)
        self.assertRefused(job(self.outer, "review-files", self.base), "있다: lib.")

    def test_서브모듈을_가리라는_설정이_있어도_가리키는_커밋이_바뀌면_거부한다(self):
        git(self.outer, "config", "submodule.lib.ignore", "all")
        self.move_lib()
        self.assertRefused(job(self.outer, "review-files", self.base), "있다: lib.")

    def test_서브모듈이_가리키는_커밋이_바뀌어_있으면_review_files_가_거부한다(self):
        self.move_lib()
        self.assertRefused(job(self.outer, "review-files", self.base), "있다: lib.")
        self.assertFalse(os.path.exists(os.path.join(self.outer, ".fade-review")))

    def test_서브모듈_안의_추적_파일만_고쳐도_거부하고_서브모듈에서_커밋하거나_되돌리라고_한다(self):
        write(os.path.join(self.lib, "t.txt"), "바뀜\n")
        self.assertRefused(job(self.outer, "review-files", self.base), "있다: lib.",
                           "서브모듈(lib) 안의 변경은 서브모듈에서 커밋하거나 되돌린다")

    def test_서브모듈_안에_추적하지_않는_파일만_있으면_review_files_가_돈다(self):
        write(os.path.join(self.lib, "new.txt"), "새 파일\n")
        r = job(self.outer, "review-files", self.base)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_contents_는_서브모듈_경로를_가리키는_커밋으로_적는다(self):
        self.assertEqual(job_py.contents(self.outer, ["lib"]), {"lib": git(self.src, "rev-parse", "HEAD")})
        self.move_lib()
        self.assertEqual(job_py.contents(self.outer, ["lib"]), {"lib": git(self.src, "rev-parse", "HEAD")})

    def test_서브모듈_폴더가_비어_있으면_빈_글로_적는다(self):
        # git worktree add 로 만든 워크트리는 서브모듈 폴더가 비어 있다. 거기서 git 을 부르면 바깥 레포의 HEAD 가 나온다
        wt = os.path.join(self.root, "wt")
        git(self.outer, "worktree", "add", "-q", "-b", "feat/wt", wt)
        self.assertTrue(os.path.isdir(os.path.join(wt, "lib")))
        self.assertEqual(job_py.contents(wt, ["lib"]), {"lib": ""})

    def test_red_때_바뀌어_있던_서브모듈이_또_바뀌면_green_이_바뀐_것으로_잡는다(self):
        want = os.path.join(self.outer, ".git", "fade-want")  # 레포 밖 임시 폴더의 파일은 red 명령에 쓰지 못한다
        write(want, "아직\n")
        self.move_lib()
        cmd = 'test "$(git -C lib rev-parse HEAD)" = "$(cat .git/fade-want)"'
        r = job(self.outer, "red", cmd)
        self.assertEqual(r.returncode, 0, r.stderr)
        write(want, self.move_lib() + "\n")
        r = job(self.outer, "green")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_tests_changed_는_안_바뀐_서브모듈을_바뀐_것으로_보지_않고_옮기면_잡는다(self):
        refs = job_py.base_refs(self.outer, None, "main")
        commit = git(self.outer, "rev-parse", "HEAD")
        self.assertEqual(job_py.tests_changed(self.outer, commit, ["lib"], refs), [])
        self.move_lib()
        self.assertEqual(job_py.tests_changed(self.outer, commit, ["lib"], refs), ["lib"])


if __name__ == "__main__":
    unittest.main()
