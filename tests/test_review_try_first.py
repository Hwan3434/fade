"""review-files 는 직접 써 보기 기록(tried, try-na)이 없으면 한 줄 알린다. 명세 리뷰어는 show.txt 로 완료 기준을
대조하니, 써 보기를 남기기 전에 띄우면 「직접 써 보기 미충족」을 막는 지적으로 내고 리뷰를 한 번 더 돌게 된다.
알리기만 하고 거부하지 않는다(버그 축 리뷰어는 써 보기 기록 없이도 돌 수 있다)."""
import json
import os
import subprocess
import unittest

from helpers import commit_and_switch, commit_file, git_repo, job, must

NOTICE = "직접 써 보기 기록이 없다"


class ReviewTryFirstTest(unittest.TestCase):
    def setUp(self):
        repo = git_repo()
        self.addCleanup(repo.cleanup)
        self.cwd = repo.name
        commit_and_switch(self.cwd, "feat/x")
        must(job(self.cwd, "start", "--base=main", "작업"))
        commit_file(self.cwd, "src/a.py", "a = 1\n")

    def review_files(self):
        r = job(self.cwd, "review-files", "main")
        self.assertEqual(r.returncode, 0, r.stderr)
        for name in ("bug.patch", "show.txt", "diff.patch"):
            self.assertTrue(os.path.isfile(os.path.join(self.cwd, ".fade-review", name)), name)
        return r.stdout

    def notices(self, out):
        return [line for line in out.splitlines() if line.startswith(NOTICE)]

    def test_기록이_없으면_알린다(self):
        self.assertEqual(len(self.notices(self.review_files())), 1)

    def test_빈_이유의_try_na_는_기록이_없는_것으로_보고_알린다(self):
        # try-na 는 이제 빈 이유를 받지 않으니, 받던 때 저장된 옛 기록을 기록 파일에 직접 만든다
        git_dir = subprocess.run(["git", "rev-parse", "--absolute-git-dir"], cwd=self.cwd, capture_output=True,
                                 text=True, check=True).stdout.strip()
        path = os.path.join(git_dir, "fade-job.json")
        with open(path, encoding="utf-8") as f:
            state = json.load(f)
        state["try_na"] = ""
        with open(path, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False)
        self.assertEqual(len(self.notices(self.review_files())), 1)

    def test_tried_가_있으면_알리지_않는다(self):
        folder = must(job(self.cwd, "folder", "try")).stdout.strip()
        os.makedirs(folder, exist_ok=True)
        shot = os.path.join(folder, "out.txt")
        open(shot, "w").close()
        must(job(self.cwd, "tried", "명령으로 써 봄", shot))
        self.assertEqual(self.notices(self.review_files()), [])

    def test_tried_없이_try_na_만_있으면_알리지_않는다(self):
        must(job(self.cwd, "try-na", "써 볼 화면도 명령도 없다"))
        self.assertEqual(self.notices(self.review_files()), [])


if __name__ == "__main__":
    unittest.main()
