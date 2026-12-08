"""try-na 와 no-test 는 빈 이유(strip 한 결과가 빈 글)를 받지 않는다. 받으면 「기록했다」고 알리면서 check 와
review-files 는 기록이 없는 것으로 봐 말이 어긋난다. 받는 이유는 앞뒤 공백째 그대로 저장한다."""
import json
import os
import subprocess
import unittest

from helpers import commit_and_switch, git_repo, job, must

BLANKS = ("", "  ", "\t", "\n", " \t\n ")


class EmptyReasonTest(unittest.TestCase):
    def setUp(self):
        repo = git_repo()
        self.addCleanup(repo.cleanup)
        self.cwd = repo.name
        commit_and_switch(self.cwd, "feat/x")
        must(job(self.cwd, "start", "--base=main", "작업"))
        git_dir = subprocess.run(["git", "rev-parse", "--absolute-git-dir"], cwd=self.cwd, capture_output=True,
                                 text=True, check=True).stdout.strip()
        self.state_path = os.path.join(git_dir, "fade-job.json")

    def raw(self):
        with open(self.state_path, encoding="utf-8") as f:
            return f.read()

    def state(self):
        return json.loads(self.raw())

    def refused(self, cmd, reason):
        before = self.raw()
        r = job(self.cwd, cmd, reason)
        self.assertNotEqual(r.returncode, 0, (cmd, repr(reason), r.stdout))
        self.assertIn("이유를 적", r.stderr, (cmd, repr(reason)))
        self.assertEqual(self.raw(), before, (cmd, repr(reason)))  # 기록을 바꾸지 않는다

    def test_try_na_는_빈_이유와_공백만_든_이유를_거부한다(self):
        for reason in BLANKS:
            self.refused("try-na", reason)
        self.assertIsNone(self.state()["try_na"])

    def test_no_test_는_빈_이유와_공백만_든_이유를_거부한다(self):
        for reason in BLANKS:
            self.refused("no-test", reason)
        self.assertIsNone(self.state()["no_test"])

    def test_try_na_는_이유가_있으면_앞뒤_공백째_기록하고_알린다(self):
        r = must(job(self.cwd, "try-na", "  써 볼 화면이 없다 "))
        self.assertIn("써 보기 해당 없음을 기록했다: ", r.stdout)
        self.assertIn("써 볼 화면이 없다", r.stdout)
        self.assertEqual(self.state()["try_na"], "  써 볼 화면이 없다 ")

    def test_no_test_는_이유가_있으면_앞뒤_공백째_기록한다(self):
        r = must(job(self.cwd, "no-test", " 장치 없음\t"))
        self.assertIn("테스트 없음을 기록했다", r.stdout)
        self.assertEqual(self.state()["no_test"], " 장치 없음\t")

    def test_앞서_남긴_이유는_빈_이유로_덮이지_않는다(self):
        must(job(self.cwd, "try-na", "써 볼 것 없음"))
        must(job(self.cwd, "no-test", "장치 없음"))
        for reason in BLANKS:
            self.refused("try-na", reason)
            self.refused("no-test", reason)
        self.assertEqual(self.state()["try_na"], "써 볼 것 없음")
        self.assertEqual(self.state()["no_test"], "장치 없음")

    def test_빈_이유로_저장된_옛_try_na_는_check_가_기록이_없는_것으로_본다(self):
        state = self.state()
        state["try_na"] = ""
        with open(self.state_path, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False)
        r = job(self.cwd, "check")
        self.assertNotIn("Traceback", r.stderr)
        self.assertIn("직접 써 보기: 기록이 없다", r.stdout)
        self.assertNotIn("Traceback", must(job(self.cwd, "show")).stderr)


if __name__ == "__main__":
    unittest.main()
