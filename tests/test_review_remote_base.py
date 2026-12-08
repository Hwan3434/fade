"""review-files 에 로컬 브랜치 이름으로 base 를 주면, 원격 origin 이 있는 레포에서는 origin/<base> 를 받아 와 그것과 견준다.
워커는 워크트리에서 돌고 메인 체크아웃의 로컬 base 브랜치는 거의 갱신되지 않아, 로컬 base 와 견주면 원격 base 에 이미 든
다른 PR 의 파일까지 리뷰 대상에 섞인다."""
import os
import subprocess
import tempfile
import unittest

from helpers import job

USER = ["-c", "user.name=fade-test", "-c", "user.email=fade-test@example.invalid"]


def git(cwd, *args):
    r = subprocess.run(["git", *USER, *args], cwd=cwd, capture_output=True, text=True)
    if r.returncode != 0:
        raise AssertionError("git %s: %s" % (" ".join(args), r.stderr))
    return r.stdout.strip()


def write(cwd, name, text):
    with open(os.path.join(cwd, name), "w", encoding="utf-8") as f:
        f.write(text)


def commit(cwd, name, text, message):
    write(cwd, name, text)
    git(cwd, "add", name)
    git(cwd, "commit", "-q", "-m", message)


class RemoteBaseTest(unittest.TestCase):
    """bare origin 의 main 에 a.txt 가 있고, 작업 clone 의 로컬 main 은 그 커밋에 머문다. 다른 clone 이 b.txt 를 main 에
    올린 뒤 작업 clone 이 fetch 해 새 origin/main 에서 워크트리(feat/x)를 따고 x.txt 를 커밋한다."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        t = self.tmp.name
        self.origin = os.path.join(t, "origin.git")
        seed, self.main, self.other = (os.path.join(t, n) for n in ("seed", "main", "other"))
        git(t, "init", "-q", "--bare", "-b", "main", self.origin)
        git(t, "init", "-q", "-b", "main", seed)
        commit(seed, "a.txt", "a\n", "처음")
        git(seed, "remote", "add", "origin", self.origin)
        git(seed, "push", "-q", "origin", "main")
        git(t, "clone", "-q", self.origin, self.main)
        git(t, "clone", "-q", self.origin, self.other)
        self.old_main = git(self.main, "rev-parse", "main")
        self.cwd = os.path.join(t, "wt")

    def push_other(self, name):
        git(self.other, "pull", "-q", "origin", "main")
        commit(self.other, name, name + "\n", name + " 올림")
        git(self.other, "push", "-q", "origin", "main")

    def branch(self, start="origin/main"):
        git(self.main, "fetch", "-q", "origin", "main")
        git(self.main, "worktree", "add", "-q", "--no-track", "-b", "feat/x", self.cwd, start)
        commit(self.cwd, "x.txt", "x\n", "작업")
        r = job(self.cwd, "start", "--base=main", "작업")
        self.assertEqual(r.returncode, 0, r.stderr)

    def review_files(self, base="main"):
        r = job(self.cwd, "review-files", base)
        self.assertEqual(r.returncode, 0, r.stderr)
        out = r.stdout
        patches = []
        for name in ("diff.patch", "bug.patch"):
            with open(os.path.join(self.cwd, ".fade-review", name), encoding="utf-8") as f:
                patches.append(f.read())
        files = [line.split("\t")[-1] for line in out.splitlines()[2:] if line.count("\t") == 2]
        return out, files, patches

    def only_mine(self, base="main"):
        out, files, patches = self.review_files(base)
        self.assertEqual(files, ["x.txt"], out)
        self.assertIn("파일 1개", out.splitlines()[0])
        for text in patches:
            self.assertIn("b/x.txt", text)
            self.assertNotIn("b.txt", text)
        return out

    def test_낡은_로컬_main_대신_받아_온_origin_main_과_견준다(self):
        self.push_other("b.txt")
        self.branch()
        self.assertEqual(git(self.main, "rev-parse", "main"), self.old_main)  # 로컬 main 은 낡은 채다
        self.push_other("c.txt")  # 작업 clone 이 아직 모르는 커밋
        out = self.only_mine()
        self.assertIn("origin/main 과 견줌", out.splitlines()[0])
        self.assertEqual(git(self.cwd, "rev-parse", "refs/remotes/origin/main"),
                         git(self.other, "rev-parse", "HEAD"))  # review-files 가 받아 왔다
        self.assertNotIn("받아 오지 못했다", out)
        self.assertNotIn("c.txt", out)

    def test_origin_main_을_merge_한_작업도_이_작업의_파일만_든다(self):
        self.branch(start=self.old_main)  # 낡은 main 에서 땄다
        self.push_other("b.txt")
        git(self.cwd, "fetch", "-q", "origin", "main")
        git(self.cwd, "merge", "-q", "--no-edit", "origin/main")
        out = self.only_mine()
        self.assertIn("origin/main 과 견줌", out.splitlines()[0])

    def test_받아_오지_못하면_이미_있는_origin_main_과_견주고_알린다(self):
        self.push_other("b.txt")
        self.branch()
        git(self.cwd, "remote", "set-url", "origin", os.path.join(self.tmp.name, "없는 원격.git"))
        out = self.only_mine()
        self.assertIn("origin/main 과 견줌", out.splitlines()[0])
        notes = [line for line in out.splitlines() if "받아 오지 못했다" in line]
        self.assertEqual(len(notes), 1, out)
        self.assertIn("origin/main", notes[0])
        self.assertIn("이미 있는 origin/main 과 견준다", notes[0])

    def test_origin_main_이_없으면_로컬_main_과_견준다(self):
        self.push_other("b.txt")
        self.branch()
        git(self.cwd, "remote", "set-url", "origin", os.path.join(self.tmp.name, "없는 원격.git"))
        git(self.cwd, "update-ref", "-d", "refs/remotes/origin/main")
        out, files, _ = self.review_files()
        self.assertEqual(files, ["b.txt", "x.txt"], out)  # 로컬 main 이 낡아 b.txt 가 든다. 지금까지와 같은 결과다
        self.assertNotIn("견줌", out.splitlines()[0])
        self.assertTrue(any("받아 오지 못했다" in line and "로컬 main 과 견준다" in line for line in out.splitlines()), out)

    def test_원격_origin_이_없으면_받지_않고_로컬_main_과_견준다(self):
        self.push_other("b.txt")
        self.branch()
        git(self.cwd, "remote", "remove", "origin")
        out, files, _ = self.review_files()
        self.assertEqual(files, ["b.txt", "x.txt"], out)
        self.assertNotIn("견줌", out.splitlines()[0])
        self.assertNotIn("받아 오지 못했다", out)

    def test_원격에_없는_로컬_브랜치는_로컬로_견주고_받아_오지_못했다고_알린다(self):
        self.push_other("b.txt")
        self.branch()
        git(self.main, "branch", "dev", self.old_main)
        out, files, _ = self.review_files("dev")
        self.assertEqual(files, ["b.txt", "x.txt"], out)
        self.assertNotIn("견줌", out.splitlines()[0])
        self.assertTrue(any("origin/dev" in line and "받아 오지 못했다" in line and "로컬 dev 과 견준다" in line
                            for line in out.splitlines()), out)

    def test_원격_추적_이름은_받지_않고_그대로_견준다(self):
        self.push_other("b.txt")
        self.branch()
        out = self.only_mine("origin/main")
        self.assertNotIn("견줌", out.splitlines()[0])
        self.assertNotIn("받아 오지 못했다", out)
        git(self.cwd, "remote", "add", "upstream", self.origin)
        git(self.cwd, "fetch", "-q", "upstream", "main")
        git(self.cwd, "remote", "set-url", "upstream", os.path.join(self.tmp.name, "없는 원격.git"))
        git(self.cwd, "remote", "set-url", "origin", os.path.join(self.tmp.name, "없는 원격.git"))
        out = self.only_mine("upstream/main")
        self.assertNotIn("견줌", out.splitlines()[0])
        self.assertNotIn("받아 오지 못했다", out)  # 받으려 하지 않았다

    def test_refs_heads_로_주면_로컬_브랜치_그대로_견준다(self):
        self.push_other("b.txt")
        self.branch()
        out, files, _ = self.review_files("refs/heads/main")
        self.assertEqual(files, ["b.txt", "x.txt"], out)
        self.assertNotIn("견줌", out.splitlines()[0])
        self.assertNotIn("받아 오지 못했다", out)


    def test_브랜치_이름에_붙인_리비전_식은_받은_그대로_견준다(self):
        self.push_other("b.txt")
        self.branch()
        commit(self.cwd, "y.txt", "y\n", "작업 둘")
        out, files, _ = self.review_files("feat/x~1")  # 이 브랜치의 첫 커밋 뒤 y.txt 만
        self.assertEqual(files, ["y.txt"], out)
        self.assertNotIn("견줌", out.splitlines()[0])
        self.assertNotIn("받아 오지 못했다", out)


if __name__ == "__main__":
    unittest.main()
