"""받을 수 있는 수보다 많은 값 인자는 말없이 버리지 않고 거부한다(따옴표 없는 zsh 변수로 뭉친 `--paths a b` 등)."""
import json
import os
import re
import subprocess
import unittest

from helpers import commit_and_switch, commit_file, copied, git_repo, job, must

# 명령마다 상한까지 꽉 채운 값 인자. 하나를 더하면 넘친다
FULL = {"start": ["제목"], "scope": ["merge"], "red": ["false"], "green": [], "no-test": ["이유"], "log": ["기준", "true"],
        "try-na": ["이유"], "review": ["0", "요약"], "review-files": ["main"], "door": ["two-way", "이유"],
        "ask": ["질문"], "answered": ["1", "답"], "slip": ["user", "실수"], "mark": ["1", "처리"], "pr": ["주소"],
        "proposed": ["0", "요약"], "merged": ["abc", "CI 통과"], "show": [], "check": [], "drop": ["기준"]}


class ExtraArgsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        origin = git_repo()
        cls.addClassCleanup(origin.cleanup)
        cls.origin = origin.name
        commit_and_switch(cls.origin, "feat/x")
        commit_file(cls.origin, "src/a.py", "a = 1\n")
        commit_file(cls.origin, "src/b.py", "b = 1\n")
        must(job(cls.origin, "start", "--base=main", "작업"))

    def setUp(self):
        self.repo = copied(self.origin)
        self.addCleanup(self.repo.cleanup)
        self.cwd = self.repo.name
        self.git_dir = subprocess.run(["git", "rev-parse", "--absolute-git-dir"], cwd=self.cwd, capture_output=True,
                                      text=True).stdout.strip()

    def state_bytes(self):
        with open(os.path.join(self.git_dir, "fade-job.json"), "rb") as f:
            return f.read()

    def state(self):
        return json.loads(self.state_bytes())

    def shot(self, name):
        folder = os.path.join(self.git_dir, "fade-try")
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, name)
        open(path, "w").close()
        return path

    def test_zsh_가_뭉쳐_넘긴_paths_는_거부하고_배열로_넘기는_법을_알린다(self):
        # zsh 는 따옴표 없는 $P 를 낱말로 나누지 않는다. zsh 를 부르지 않고 그때 들어오는 인자 모양을 그대로 준다
        before = self.state_bytes()
        r = job(self.cwd, "log", "기준", "echo 돌았다 > ran.txt", "--paths src/a.py src/b.py")
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn("--paths src/a.py src/b.py", r.stderr)
        self.assertIn('P=(--paths a b); job.py log "x" "y" "${P[@]}"', r.stderr)
        self.assertEqual(self.state_bytes(), before)
        self.assertFalse(os.path.exists(os.path.join(self.cwd, "ran.txt")))  # 명령을 돌리지 않았다
        self.assertFalse(os.path.exists(os.path.join(self.git_dir, "fade-job-logs")))

    def test_상한이_있는_명령은_값_인자가_하나_넘치면_거부한다(self):
        before = self.state_bytes()
        for cmd, args in FULL.items():
            r = job(self.cwd, cmd, *args, "남는값")
            self.assertNotEqual(r.returncode, 0, (cmd, r.stdout))
            self.assertIn("남는 인자: 남는값", r.stderr, cmd)
            self.assertIn("따옴표", r.stderr, cmd)
            self.assertIn("job.py " + cmd + " ", r.stderr + " ", cmd)  # 그 명령의 사용법
            self.assertNotIn("배열", r.stderr, cmd)  # 뭉친 옵션 꼴이 아니면 zsh 안내를 붙이지 않는다
        self.assertEqual(self.state_bytes(), before)

    def test_모든_명령이_상한을_갖거나_여러_파일을_받는_명령이다(self):
        # 새 명령이 상한 없이 남아 넘친 인자를 다시 말없이 버리지 않게 한다
        commands = set(re.findall(r"^  job\.py (\S+)", job(self.cwd).stderr, re.M))
        self.assertEqual(commands - set(FULL), {"evidence", "tried", "hooks"})

    def test_review_는_셋째_인자를_버리지_않고_거부한다(self):
        r = job(self.cwd, "review", "0", "요약", "요약의 뒷말")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("남는 인자: 요약의 뒷말", r.stderr)
        self.assertIsNone(self.state().get("review"))

    def test_낱말로_나눠_준_paths_는_그대로_기록한다(self):
        # 배열("${P[@]}")로 넘긴 것도 job.py 에는 같은 낱말들로 들어온다
        r = job(self.cwd, "log", "기준", "echo 실제=1", "--paths", "src/a.py", "src/b.py")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.state()["evidence"][0]["paths"], ["src/a.py", "src/b.py"])

    def test_evidence_와_tried_는_파일을_여러_개_받는다(self):
        files = [self.shot("1.png"), self.shot("2.png"), self.shot("3.png")]
        self.assertEqual(job(self.cwd, "evidence", "기준", *files).returncode, 0)
        self.assertEqual(job(self.cwd, "tried", "써 봄", *files, "--paths", "src/a.py").returncode, 0)
        state = self.state()
        self.assertEqual(len(state["evidence"][0]["files"]), 3)
        self.assertEqual(len(state["tried"][0]["files"]), 3)
        self.assertEqual(state["tried"][0]["paths"], ["src/a.py"])

    def test_대시_두_개_뒤의_값도_상한_안에서는_받고_넘치면_거부한다(self):
        r = job(self.cwd, "review", "0", "--", "--bogus")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.state()["review"]["note"], "--bogus")
        r = job(self.cwd, "ask", "--stop", "--", "--x")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.state()["questions"][0]["question"], "--x")
        before = self.state_bytes()
        r = job(self.cwd, "review", "0", "--", "--a", "--b")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("남는 인자: --b", r.stderr)
        self.assertEqual(self.state_bytes(), before)


if __name__ == "__main__":
    unittest.main()
