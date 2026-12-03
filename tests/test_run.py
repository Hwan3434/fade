"""tests/run.py: 테스트 모듈마다 따로 프로세스를 띄워 나눠 돌린다. 하나라도 실패하면 0 이 아닌 코드로 끝나고 실패 출력을 그대로 보인다."""
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest

from helpers import RUN

PASS = """
import unittest

class T(unittest.TestCase):
    def test_a(self):
        pass

    def test_b(self):
        pass
"""

FAIL = """
import unittest

class T(unittest.TestCase):
    def test_ok(self):
        pass

    def test_깨지는_테스트(self):
        print("실패 직전 출력")
        self.assertEqual(1, 2, "일부러 실패")
"""

# 같은 프로세스에서 돌면 뒤에 도는 모듈이 앞 모듈이 바꾼 환경 변수, 현재 폴더, 실수 기록 경로를 본다
ISOLATED = """
import os
import tempfile
import unittest

from helpers import MISTAKES

class T(unittest.TestCase):
    def test_공유_자원이_섞이지_않는다(self):
        self.assertNotIn("FADE_RUN_SEEN", os.environ)
        self.assertEqual(os.getcwd(), os.environ["START_CWD"])
        with open(os.path.join(os.environ["START_CWD"], "seen.txt"), "a") as f:
            f.write(MISTAKES + "\\n")
        os.environ["FADE_RUN_SEEN"] = "1"
        os.chdir(tempfile.gettempdir())
"""

HELPERS = """
import os
import tempfile

_D = tempfile.TemporaryDirectory()
MISTAKES = os.path.join(_D.name, "mistakes.jsonl")
"""


class RunTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.top = os.path.realpath(d.name)
        self.dir = os.path.join(self.top, "tests")
        os.mkdir(self.dir)

    def module(self, name, text):
        with open(os.path.join(self.dir, name + ".py"), "w", encoding="utf-8") as f:
            f.write(textwrap.dedent(text))

    def run_tests(self, *args):
        env = dict(os.environ, START_CWD=self.top)
        env.pop("FADE_RUN_SEEN", None)
        return subprocess.run([sys.executable, RUN, "--dir", self.dir, *args], cwd=self.top, capture_output=True,
                              text=True, env=env)

    def test_전부_통과하면_0_으로_끝나고_테스트_수를_센다(self):
        self.module("test_one", PASS)
        self.module("test_two", PASS)
        r = self.run_tests("-j", "8")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("Ran 4 tests", r.stdout)
        self.assertIn("프로세스 2개", r.stdout)  # 모듈 수보다 많이 띄우지 않는다
        self.assertIn("OK", r.stdout)

    def test_하나라도_실패하면_0_이_아니고_실패한_테스트_이름과_출력이_보인다(self):
        self.module("test_one", PASS)
        self.module("test_broken", FAIL)
        r = self.run_tests()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("test_깨지는_테스트", r.stdout)
        self.assertIn("일부러 실패", r.stdout)
        self.assertIn("실패 직전 출력", r.stdout)  # 테스트가 찍은 출력도 그대로 보인다
        self.assertIn("test_broken", r.stdout)
        self.assertIn("Ran 4 tests", r.stdout)
        self.assertIn("FAILED", r.stdout)

    def test_import_오류가_난_모듈이_있으면_0_이_아니다(self):
        self.module("test_one", PASS)
        self.module("test_import", "import 없는_모듈\n")
        r = self.run_tests()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("test_import", r.stdout)
        self.assertIn("없는_모듈", r.stdout)

    def test_모듈마다_프로세스가_달라_공유_자원이_섞이지_않는다(self):
        self.module("helpers", HELPERS)
        for name in ("test_a", "test_b", "test_c"):
            self.module(name, ISOLATED)
        r = self.run_tests("-j", "1")  # 한 줄로 차례로 돌아도 섞이지 않아야 한다
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        with open(os.path.join(self.top, "seen.txt")) as f:
            seen = f.read().split()
        self.assertEqual(len(seen), 3)
        self.assertEqual(len(set(seen)), 3, seen)  # 실수 기록 경로도 모듈마다 다르다

    def test_테스트_출력_안의_Ran_줄에_속지_않고_unittest_의_마지막_줄을_센다(self):
        # run.py 는 unittest 가 결과를 쓰는 stderr 에서 센다. 가짜 줄도 stderr 에, 진짜 Ran 줄보다 먼저 내보낸다
        self.module("test_one", 'import sys\nimport unittest\n\nclass T(unittest.TestCase):\n'
                                '    def test_a(self):\n'
                                '        print("Ran 99 tests in 0.1s", file=sys.stderr, flush=True)\n')
        r = self.run_tests()
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("Ran 1 tests in", r.stdout)

    def test_v_는_통과한_모듈의_출력도_보인다(self):
        self.module("test_one", PASS)
        self.assertNotIn("test_a", self.run_tests().stdout)
        self.assertIn("test_a", self.run_tests("-v").stdout)

    def test_테스트_모듈이_없으면_0_이_아니다(self):
        r = self.run_tests()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("테스트 모듈이 없다", r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
