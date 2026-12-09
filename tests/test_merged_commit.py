"""`job.py merged` 는 병합 커밋 하나만 받는다. 워커는 병합 뒤 base 의 CI 를 기다리지 않으니 CI 결과를 적을 자리가 없다.
기록 모양({"commit", "ci"})은 그대로라, 옛 기록의 ci 값과 「PR 까지만」 병합을 훅이 적을 때 넣는 LANDED 글은 show 가 함께 보인다."""
import json
import os
import subprocess
import sys
import unittest

from helpers import JOB, commit_and_switch, git_repo, job, must

BLANKS = ("", "  ", "\t", " \t\n ")


class MergedCommitTest(unittest.TestCase):
    def setUp(self):
        repo = git_repo()
        self.addCleanup(repo.cleanup)
        self.cwd = os.path.realpath(repo.name)
        commit_and_switch(self.cwd, "feat/x")
        must(job(self.cwd, "start", "--base=main", "작업"))
        git_dir = subprocess.run(["git", "rev-parse", "--absolute-git-dir"], cwd=self.cwd, capture_output=True,
                                 text=True, check=True).stdout.strip()
        self.state_path = os.path.join(git_dir, "fade-job.json")

    def raw(self):
        with open(self.state_path, encoding="utf-8") as f:
            return f.read()

    def merge_line(self):
        lines = [l for l in job(self.cwd, "show").stdout.splitlines() if l.startswith("- 병합: ")]
        self.assertEqual(len(lines), 1, lines)
        return lines[0]

    def test_병합_커밋_하나를_적고_show_의_병합_줄에_커밋만_나온다(self):
        r = job(self.cwd, "merged", "abc1234")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(self.raw())["merged"], {"commit": "abc1234", "ci": ""})
        self.assertEqual(self.merge_line(), "- 병합: abc1234")

    def test_인자가_없으면_거부하고_기록을_바꾸지_않는다(self):
        before = self.raw()
        r = job(self.cwd, "merged")
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn("job.py merged ", r.stderr)  # 사용법
        self.assertEqual(self.raw(), before)

    def test_빈_커밋과_공백뿐인_커밋은_거부하고_기록을_바꾸지_않는다(self):
        before = self.raw()
        for commit in BLANKS:
            r = job(self.cwd, "merged", commit)
            self.assertNotEqual(r.returncode, 0, (repr(commit), r.stdout))
            self.assertIn("병합 커밋을 적", r.stderr, repr(commit))
            self.assertEqual(self.raw(), before, repr(commit))

    def write_merged(self, merged):
        """훅이 적는 길(job.note_merged)로 병합을 적는다."""
        sys.path.insert(0, os.path.dirname(JOB))
        self.addCleanup(sys.path.remove, os.path.dirname(JOB))
        import job as jobpy
        state = json.loads(self.raw())
        jobpy.note_merged(self.cwd, state.get("id") or jobpy.job_id(state["started"]), merged)
        return jobpy

    def test_옛_기록의_ci_값은_show_가_커밋과_함께_보인다(self):
        self.write_merged({"commit": "abc1234", "ci": "CI 통과"})
        self.assertEqual(self.merge_line(), "- 병합: abc1234 · CI 통과")

    def test_PR_까지만_병합을_훅이_적은_LANDED_글도_show_가_함께_보인다(self):
        jobpy = self.write_merged({"commit": "abc1234", "ci": "GitHub 에서 병합됨, gh 로 확인"})
        self.assertEqual(jobpy.LANDED, "GitHub 에서 병합됨, gh 로 확인")
        self.assertEqual(self.merge_line(), "- 병합: abc1234 · GitHub 에서 병합됨, gh 로 확인")


if __name__ == "__main__":
    unittest.main()
