"""리뷰 뒤 base 를 작업 브랜치에 merge 하고 다시 리뷰하면, 리뷰 입력(diff.patch, bug.patch)은 「앞서 본 커밋에 merge 가 들인
base 쪽 부모를 합친 트리」와 HEAD 의 차이다. base 쪽 다른 PR 의 변경은 들지 않고, 이 작업이 고친 것과 충돌을 푼 줄만 든다."""
import json
import os
import shutil
import subprocess
import tempfile
import time
import unittest

from helpers import ROOT, commit_file, git_repo, hook, job, must
from test_review_runs import REVIEW_GATE, Transcript

T_TEST = "import sys\n%s\n# 2\n# 3\n# 4\n%s\n"
USER = ["-c", "user.name=fade-test", "-c", "user.email=fade-test@example.invalid"]


def git(cwd, *args):
    return must(subprocess.run(["git", *USER, *args], cwd=cwd, capture_output=True, text=True))


def read(cwd, name):
    with open(os.path.join(cwd, ".fade-review", name), encoding="utf-8") as f:
        return f.read()


def state(cwd):
    with open(os.path.join(cwd, ".git", "fade-job.json"), encoding="utf-8") as f:
        return json.load(f)


class Base:
    """upstream(main) 을 클론한 작업 레포. 작업 브랜치 feat/x 에서 job 을 시작하고 첫 리뷰를 남긴다.
    base 쪽 변경은 upstream 의 main 에 커밋하고, 작업 레포는 fetch 한 origin/main 을 merge 한다(로컬 main 은 낡은 채 둔다)."""
    where = None  # 리뷰 훅 테스트는 판정을 받으려고 이 체크아웃의 git 폴더 아래에 둔다

    def setUp(self):
        self.up_dir = tempfile.TemporaryDirectory(dir=self.where)
        self.addCleanup(self.up_dir.cleanup)
        self.up = os.path.join(self.up_dir.name, "up")
        subprocess.run(["git", "init", "-q", "-b", "main", self.up], check=True)
        commit_file(self.up, "a.py", "".join("a%d = %d\n" % (i, i) for i in range(10)), "처음")
        commit_file(self.up, "t_test.py", T_TEST % ("# 1", "sys.exit(0)"), "테스트 자리")
        self.cwd = os.path.join(self.up_dir.name, "work")
        git(self.up_dir.name, "clone", "-q", self.up, self.cwd)
        git(self.cwd, "switch", "-q", "-c", "feat/x")
        must(job(self.cwd, "start", "--base=main", "작업"))
        commit_file(self.cwd, "a.py", self.a(0, "a0 = '작업'"), "구현")

    def a(self, *pairs):
        """a.py 의 내용. pairs 는 (줄 번호, 새 줄) 을 잇달아 준 것이다."""
        lines = ["a%d = %d" % (i, i) for i in range(10)]
        for n, text in zip(pairs[0::2], pairs[1::2]):
            lines[n] = text
        return "".join(line + "\n" for line in lines)

    def review(self, *args):
        must(job(self.cwd, "review-files", "origin/main"))
        r = job(self.cwd, "review", *args)
        self.assertEqual(r.returncode, 0, r.stderr)

    def upstream(self, name, text, message="다른 PR"):
        commit_file(self.up, name, text, message)

    def merge(self, conflict=False):
        git(self.cwd, "fetch", "-q", "origin")
        r = subprocess.run(["git", *USER, "merge", "-q", "--no-edit", "origin/main"], cwd=self.cwd, capture_output=True,
                           text=True)
        self.assertEqual(r.returncode != 0, conflict, r.stdout + r.stderr)

    def resolve(self, name, text):
        with open(os.path.join(self.cwd, name), "w", encoding="utf-8") as f:
            f.write(text)
        git(self.cwd, "add", name)
        git(self.cwd, "commit", "-q", "--no-edit")

    def review_files(self, base="origin/main", env=None):
        r = job(self.cwd, "review-files", base, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout, read(self.cwd, "diff.patch"), read(self.cwd, "bug.patch")


class MergeInputTest(Base, unittest.TestCase):
    def test_merge_뒤의_입력에는_base_쪽_변경이_없고_앞_리뷰_뒤에_고친_것만_있다(self):
        self.review("1", "막는 지적 하나", "--spec")
        self.upstream("other.py", "다른_PR = 1\n")
        self.merge()
        commit_file(self.cwd, "fix.py", "고친 줄 = 1\n", "막는 지적 고침")
        out, diff, bug = self.review_files()
        for text, name in ((diff, "diff.patch"), (bug, "bug.patch")):
            self.assertIn("+고친 줄 = 1", text, name)
            self.assertNotIn("other.py", text, name)
            self.assertNotIn("a.py", text, name)  # 앞 리뷰가 본 구현도 다시 들지 않는다
        self.assertIn("고친 부분", out.splitlines()[1])

    def test_낡은_로컬_base_를_주어도_merge_가_들인_origin_쪽_부모로_합친다(self):
        self.review("1", "막는 지적 하나", "--spec")
        self.upstream("other.py", "다른_PR = 1\n")
        self.merge()
        commit_file(self.cwd, "fix.py", "고친 줄 = 1\n", "막는 지적 고침")
        _, diff, bug = self.review_files(base="main")  # 로컬 main 은 클론한 때 그대로다
        self.assertNotIn("other.py", bug)
        self.assertNotIn("other.py", diff)
        self.assertIn("+고친 줄 = 1", bug)

    def test_merge_뒤에_base_가_더_나아가도_그_변경이_지운_줄로_들지_않는다(self):
        self.review("1", "막는 지적 하나", "--spec")
        self.upstream("other.py", "다른_PR = 1\n")
        self.merge()
        commit_file(self.cwd, "fix.py", "고친 줄 = 1\n", "막는 지적 고침")
        self.upstream("later.py", "뒤에_들어온_PR = 1\n")
        git(self.cwd, "fetch", "-q", "origin")
        _, diff, bug = self.review_files()
        self.assertNotIn("later.py", bug)
        self.assertNotIn("later.py", diff)

    def test_충돌을_풀며_손으로_고친_줄은_입력에_든다(self):
        self.review("1", "막는 지적 하나", "--spec")
        self.upstream("a.py", self.a(0, "a0 = '다른 PR'", 5, "a5 = '다른 줄'"))
        self.upstream("other.py", "다른_PR = 1\n", "다른 PR 둘")
        self.merge(conflict=True)
        self.resolve("a.py", self.a(0, "a0 = '둘을 합침'", 5, "a5 = '다른 줄'"))
        out, diff, bug = self.review_files()
        for text, name in ((diff, "diff.patch"), (bug, "bug.patch")):
            self.assertIn("+a0 = '둘을 합침'", text, name)
            self.assertIn("-<<<<<<< ", text, name)  # merge-tree 가 쓴 충돌 표시는 지운 줄로 나온다
            self.assertNotIn("a5 = '다른 줄'", text, name)  # 충돌 없이 들어온 base 쪽 줄은 들지 않는다
            self.assertNotIn("other.py", text, name)

    def test_충돌_표시_없는_충돌을_base_판으로_풀어도_입력에_든다(self):
        # 이 작업이 지운 파일을 base 가 고쳤다(modify/delete). merge-tree 는 고친 판을 표시 없이 트리에 남기니, base 판을
        # 살려 풀면 합친 트리와 HEAD 가 같다. 앞 리뷰가 본 삭제를 되돌린 것이 입력에서 사라지면 안 된다
        commit_file(self.cwd, "t_test.py", "", "지울 준비")
        git(self.cwd, "rm", "-q", "t_test.py")
        git(self.cwd, "commit", "-q", "-m", "테스트 자리 지움")
        self.review("0", "버그 축만 볼 크기", "--spec")
        self.upstream("t_test.py", "import sys\nsys.exit(0)  # 다른 PR\n")
        self.merge(conflict=True)
        git(self.cwd, "add", "t_test.py")
        git(self.cwd, "commit", "-q", "--no-edit")
        out, diff, bug = self.review_files()
        for text, name in ((diff, "diff.patch"), (bug, "bug.patch")):
            self.assertIn("b/t_test.py", text, name)
            self.assertIn("+sys.exit(0)  # 다른 PR", text, name)
        self.assertNotIn("merge 만 했고", out)
        self.assertFalse(state(self.cwd)["review_files"]["merged_only"])

    def test_base_가_지운_파일을_이_작업의_판으로_남긴_풀이는_base_쪽과의_차이로_든다(self):
        # 이 작업이 고친 파일을 base 가 지웠다(modify/delete). 트리에는 이 작업의 판이 남아 그대로 풀면 합친 트리와도 앞서 본
        # 커밋과도 같다. base 의 삭제를 버린 풀이이니 base 쪽 부모와의 차이로 보인다
        self.review("0", "버그 축만 볼 크기", "--spec")
        git(self.up, "rm", "-q", "a.py")
        git(self.up, "commit", "-q", "-m", "다른 PR 이 지움")
        self.merge(conflict=True)
        git(self.cwd, "add", "a.py")
        git(self.cwd, "commit", "-q", "--no-edit")
        out, diff, bug = self.review_files()
        for text, name in ((diff, "diff.patch"), (bug, "bug.patch")):
            self.assertIn("new file mode", text, name)
            self.assertIn("+a0 = '작업'", text, name)
        self.assertIn("base 의 변경을 버린 풀이다", out)
        self.assertNotIn("merge 만 했고", out)

    def test_바이너리_충돌을_앞서_본_판_그대로_풀었으면_base_쪽과의_차이로_든다(self):
        with open(os.path.join(self.cwd, "img.bin"), "wb") as f:
            f.write(b"\0ours")
        git(self.cwd, "add", "img.bin")
        git(self.cwd, "commit", "-q", "-m", "그림")
        self.review("0", "버그 축만 볼 크기", "--spec")
        with open(os.path.join(self.up, "img.bin"), "wb") as f:
            f.write(b"\0theirs")
        git(self.up, "add", "img.bin")
        git(self.up, "commit", "-q", "-m", "다른 PR 의 그림")
        self.merge(conflict=True)
        git(self.cwd, "checkout", "-q", "--ours", "img.bin")
        git(self.cwd, "add", "img.bin")
        git(self.cwd, "commit", "-q", "--no-edit")
        out, _, bug = self.review_files()
        self.assertIn("b/img.bin", bug)
        self.assertNotIn("merge 만 했고", out)

    def test_diff3_설정이어도_충돌_표시는_merge_방식이다(self):
        git(self.cwd, "config", "merge.conflictStyle", "diff3")
        self.review("1", "막는 지적 하나", "--spec")
        self.upstream("a.py", self.a(0, "a0 = '다른 PR'"))
        self.merge(conflict=True)
        self.resolve("a.py", self.a(0, "a0 = '둘을 합침'"))
        _, _, bug = self.review_files()
        self.assertIn("-<<<<<<< ", bug)
        self.assertNotIn("|||||||", bug)

    def test_merge_만_했으면_입력이_비었다고_알리고_기록에_표시한다(self):
        self.review("0", "버그 축만 볼 크기", "--spec")
        self.upstream("other.py", "다른_PR = 1\n")
        self.merge()
        out, diff, bug = self.review_files()
        self.assertEqual(bug, "")
        self.assertEqual(diff, "")
        self.assertIn("merge 만 했고 입력이 비었다", out)
        self.assertTrue(state(self.cwd)["review_files"]["merged_only"])

    def test_merge_와_함께_고친_것이_있으면_비었다고_하지_않는다(self):
        self.review("0", "버그 축만 볼 크기", "--spec")
        self.upstream("other.py", "다른_PR = 1\n")
        self.merge()
        commit_file(self.cwd, "fix.py", "고친 줄 = 1\n", "더 고침")
        out, _, _ = self.review_files()
        self.assertNotIn("merge 만 했고", out)
        self.assertFalse(state(self.cwd)["review_files"]["merged_only"])

    def test_명세_축과_버그_축은_각자_앞서_본_커밋에서_합친다(self):
        self.review("2", "막는 지적 둘", "--spec")
        commit_file(self.cwd, "fix1.py", "첫_고침 = 1\n", "첫 고침")
        must(job(self.cwd, "slip", "review", "첫 지적"))
        self.review("1", "한 줄 고침이라 버그 축만")  # 명세 리뷰어는 이 커밋을 보지 않았다
        self.upstream("other.py", "다른_PR = 1\n")
        self.merge()
        commit_file(self.cwd, "fix2.py", "둘째_고침 = 1\n", "둘째 고침")
        _, diff, bug = self.review_files()
        self.assertIn("+첫_고침 = 1", diff)
        self.assertIn("+둘째_고침 = 1", diff)
        self.assertNotIn("첫_고침", bug)
        self.assertIn("+둘째_고침 = 1", bug)
        for text in (diff, bug):
            self.assertNotIn("other.py", text)

    def test_base_가_아닌_브랜치를_merge_한_것은_base_쪽으로_치지_않는다(self):
        self.review("1", "막는 지적 하나", "--spec")
        git(self.cwd, "switch", "-q", "-c", "side", "origin/main")
        commit_file(self.cwd, "side.py", "옆_브랜치 = 1\n", "옆")
        git(self.cwd, "switch", "-q", "feat/x")
        git(self.cwd, "merge", "-q", "--no-edit", "side")
        _, diff, bug = self.review_files()
        self.assertIn("+옆_브랜치 = 1", bug)
        self.assertIn("+옆_브랜치 = 1", diff)

    def test_merge_가_없으면_앞_리뷰_뒤의_커밋_범위_그대로다(self):
        self.review("1", "막는 지적 하나", "--spec")
        commit_file(self.cwd, "fix.py", "고친 줄 = 1\n", "막는 지적 고침")
        out, diff, bug = self.review_files()
        self.assertIn("앞 리뷰가 본", out)
        self.assertIn("+고친 줄 = 1", bug)
        self.assertNotIn("a.py", bug)

    def test_옛_git_이면_base_와의_전체를_담고_알린다(self):
        self.review("1", "막는 지적 하나", "--spec")
        self.upstream("other.py", "다른_PR = 1\n")
        self.merge()
        commit_file(self.cwd, "fix.py", "고친 줄 = 1\n", "막는 지적 고침")
        fake = tempfile.TemporaryDirectory()
        self.addCleanup(fake.cleanup)
        real = shutil.which("git")
        with open(os.path.join(fake.name, "git"), "w", encoding="utf-8") as f:
            # git 2.38 전의 merge-tree 는 --write-tree 를 몰라 사용법을 내고 129 로 끝난다
            f.write('#!/bin/sh\nfor a in "$@"; do\n  if [ "$a" = merge-tree ]; then\n'
                    '    echo "usage: git merge-tree <base-tree> <branch1> <branch2>" >&2; exit 129\n  fi\ndone\n'
                    'exec %s "$@"\n' % real)
        os.chmod(os.path.join(fake.name, "git"), 0o755)
        env = dict(os.environ, PATH=fake.name + os.pathsep + os.environ["PATH"])
        out, diff, bug = self.review_files(env=env)
        self.assertIn("merge-tree --write-tree", out)
        for text in (diff, bug):
            self.assertIn("+a0 = '작업'", text)  # base 와의 전체
            self.assertIn("+고친 줄 = 1", text)
            self.assertNotIn("other.py", text)  # base...HEAD 라 base 쪽 변경은 들지 않는다


class MergeTestsChangedTest(Base, unittest.TestCase):
    """job.py review 의 테스트 파일 바뀜 검사도 앞 리뷰 커밋에 base 를 합친 트리와 견준다."""

    def setUp(self):
        super().setUp()
        with open(os.path.join(self.cwd, "t_test.py"), "w", encoding="utf-8") as f:
            f.write(T_TEST % ("# 1", "sys.exit(1)"))
        r = job(self.cwd, "red", "python3 t_test.py")
        self.assertEqual(r.returncode, 0, r.stderr)
        git(self.cwd, "add", "t_test.py")
        git(self.cwd, "commit", "-q", "-m", "테스트")
        self.review("1", "막는 지적 하나", "--spec")

    def test_base_쪽_PR_이_테스트_파일을_바꿔도_merge_만으로는_새_red_를_요구하지_않는다(self):
        self.upstream("t_test.py", T_TEST % ("# 1 다른 PR 이 고친 줄", "sys.exit(0)"))
        self.upstream("other.py", "다른_PR = 1\n")
        self.merge()
        commit_file(self.cwd, "fix.py", "고친 줄 = 1\n", "막는 지적 고침")
        must(job(self.cwd, "slip", "review", "지적 고침"))
        must(job(self.cwd, "review-files", "origin/main"))
        r = job(self.cwd, "review", "0", "고친 부분이 작아 버그 축만")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_merge_뒤에_테스트_파일을_직접_바꾸고_새_red_가_없으면_받지_않는다(self):
        self.upstream("other.py", "다른_PR = 1\n")
        self.merge()
        commit_file(self.cwd, "t_test.py", T_TEST % ("# 1", "sys.exit(2)  # 지적대로 바꿈"), "테스트 바꿈")
        must(job(self.cwd, "slip", "review", "지적 고침"))
        must(job(self.cwd, "review-files", "origin/main"))
        r = job(self.cwd, "review", "0", "고친 부분이 작아 버그 축만")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("t_test.py", r.stderr)


class MergeOnlyGateTest(Base, unittest.TestCase):
    """리뷰 훅은 OS 임시 폴더의 레포를 판정하지 않으니 이 체크아웃의 git 폴더 아래에 둔다."""
    where = subprocess.run(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"], cwd=ROOT,
                           capture_output=True, text=True).stdout.strip()

    def gate(self):
        logs = tempfile.TemporaryDirectory()
        self.addCleanup(logs.cleanup)
        t = Transcript(logs.name)
        time.sleep(0.01)
        payload = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "cwd": self.cwd, "transcript_path": t.path,
                   "tool_input": {"command": "job.py review 0 \"merge 만 해서 입력이 비었다\""}}
        r = hook(REVIEW_GATE, json.dumps(payload))
        return json.loads(r.stdout)["hookSpecificOutput"] if r.stdout.strip() else None

    def test_merge_만_해서_입력이_비면_리뷰어_없이_받는다(self):
        self.review("0", "버그 축만 볼 크기", "--spec")
        self.upstream("other.py", "다른_PR = 1\n")
        self.merge()
        self.review_files()
        self.assertIsNone(self.gate())

    def test_merge_와_함께_고친_것이_있으면_리뷰어_없이는_막는다(self):
        self.review("0", "버그 축만 볼 크기", "--spec")
        self.upstream("other.py", "다른_PR = 1\n")
        self.merge()
        commit_file(self.cwd, "fix.py", "고친 줄 = 1\n", "더 고침")
        self.review_files()
        out = self.gate()
        self.assertIsNotNone(out)
        self.assertEqual(out["permissionDecision"], "deny")


if __name__ == "__main__":
    unittest.main()
