"""검사를 지키는 검사: 훅이 죽으면 테스트가 실패하는가, 테스트가 훅을 helpers.hook 밖에서 부르지 않는가, 시간 초과를 성공으로 치는 테스트가 없는가, 감싸는 명령의 표가 하나인가, 줄 나누기, 특정 앱 이름, README 언어."""
import ast
import glob
import json
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "hooks"))

import merge_gate  # noqa: E402
from helpers import GATE, READMES, ROOT, hook  # noqa: E402

job = merge_gate.job
APP_NAMES = ("데스크톱", "desktop", "code 탭", "claude cli", "cowork", "claude.ai")


def is_python(node):
    """sys.executable, 또는 python 으로 시작하는 글자."""
    if isinstance(node, ast.Attribute):
        return node.attr == "executable" and isinstance(node.value, ast.Name) and node.value.id == "sys"
    return isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value.startswith("python")


def is_job_py(node):
    """훅이 아닌, 파이썬으로 불러도 되는 스크립트의 경로: helpers 의 JOB(job.py), HOOKLOG(hooklog.py 입구)와 RUN(tests/run.py), 또는 끝이
    "job.py" 인 os.path.join(...)."""
    if isinstance(node, ast.Name):
        return node.id in ("JOB", "HOOKLOG", "RUN")
    return (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "join"
            and bool(node.args) and isinstance(node.args[-1], ast.Constant) and node.args[-1].value == "job.py")


def direct_python_calls(source):
    """파이썬을 부르는 인자 목록([sys.executable, <경로>, ...])에서 옵션(-I 따위) 다음 경로가 job.py 가 아닌 줄 번호들.
    목록은 호출 인자든 변수에 담은 것이든 다 보고, 튜플은 호출의 인자로 바로 넘긴 것만 본다. 글자를 짜는 % 의 튜플이나
    글자 비교는 부르는 것이 아니라 보지 않는다. `-m unittest` 는 훅이 아니라 테스트 러너를 부르는 것이라 보지 않는다(tests/run.py)."""
    tree = ast.parse(source)
    seqs = [n for n in ast.walk(tree) if isinstance(n, ast.List)]
    seqs += [a for n in ast.walk(tree) if isinstance(n, ast.Call) for a in n.args if isinstance(a, ast.Tuple)]
    found = []
    for seq in seqs:
        if not seq.elts or not is_python(seq.elts[0]):
            continue
        words = [e.value if isinstance(e, ast.Constant) else None for e in seq.elts[1:3]]
        if words == ["-m", "unittest"]:
            continue
        rest = [e for e in seq.elts[1:] if not (isinstance(e, ast.Constant) and str(e.value).startswith("-"))]
        if not (rest and is_job_py(rest[0])):
            found.append(seq.lineno)
    return sorted(found)


def timeout_passes(source):
    """시간 초과를 성공으로 치는 꼴의 줄 번호들. 둘만 잡는다.
    (가) try 본문에서 timeout= 을 준 wait/communicate 를 부른 뒤 같은 try 본문에서 self.fail 을 부르는 try.
    (나) 본문이 pass 나 continue 뿐인 `except TimeoutExpired`(또는 `subprocess.TimeoutExpired`)."""
    found = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Try):
            calls = [n for stmt in node.body for n in ast.walk(stmt) if isinstance(n, ast.Call)
                     and isinstance(n.func, ast.Attribute)]
            waits = [(n.lineno, n.col_offset) for n in calls if n.func.attr in ("wait", "communicate")
                     and any(k.arg == "timeout" for k in n.keywords)]
            fails = [(n.lineno, n.col_offset) for n in calls if n.func.attr == "fail"
                     and isinstance(n.func.value, ast.Name) and n.func.value.id == "self"]
            if waits and any(f > min(waits) for f in fails):
                found.append(node.lineno)
        elif isinstance(node, ast.ExceptHandler):
            t = node.type
            timeout = (isinstance(t, ast.Name) and t.id == "TimeoutExpired") or (
                isinstance(t, ast.Attribute) and t.attr == "TimeoutExpired"
                and isinstance(t.value, ast.Name) and t.value.id == "subprocess")
            if timeout and all(isinstance(s, (ast.Pass, ast.Continue)) for s in node.body):
                found.append(node.lineno)
    return sorted(found)


def read(rel):
    with open(os.path.join(ROOT, rel), encoding="utf-8") as f:
        return f.read()


class HookHelperTest(unittest.TestCase):
    def test_훅이_죽으면_실패하고_일부러_죽인_테스트만_연다(self):
        with self.assertRaises(AssertionError):
            hook(GATE, "{깨진")
        self.assertEqual(hook(GATE, "{깨진", crash=True).stdout.strip(), "")


class DirectHookCallTest(unittest.TestCase):
    """훅은 죽어도 종료 코드 0 으로 끝나니, 훅을 직접 부르는 테스트는 훅이 죽어도 통과할 수 있다. helpers.hook 만 그 죽음을
    잡는다. 훅을 부르는 테스트를 상수 이름으로만 찾다가 경로를 인자로 받는 도우미를 놓친 일이 있어, 상수가 아니라
    파이썬을 부르는 목록 전부를 본다. helpers.py 밖에서 파이썬으로 부를 수 있는 것은 job.py, hooklog.py, 테스트 실행기
    tests/run.py, 그것이 모듈마다 부르는 `-m unittest` 뿐이다."""

    BAD = ("import subprocess, sys\n"
           "from helpers import GATE\n"
           "def call(path, payload):\n"
           "    return subprocess.run([sys.executable, path], input=payload, capture_output=True, text=True)\n"
           "def gate():\n"
           "    argv = [sys.executable, GATE]\n"
           "    return subprocess.run(argv)\n"
           "def shell():\n"
           "    return subprocess.run(['python3', os.path.join(ROOT, 'hooks', 'merge_gate.py')])\n"
           "def tup(path):\n"
           "    return subprocess.run((sys.executable, path))\n"
           "def module():\n"
           "    return subprocess.run([sys.executable, '-m', 'merge_gate'])\n")
    GOOD = ("import subprocess, sys\n"
            "from helpers import JOB, ROOT\n"
            "def a():\n"
            "    return subprocess.run([sys.executable, JOB, 'show'])\n"
            "def b():\n"
            "    return subprocess.run([sys.executable, os.path.join(ROOT, 'skills', 'job', 'job.py'), 'mark'])\n"
            "def d():\n"
            "    return subprocess.run([sys.executable, '-I', JOB, 'show'])\n"
            "def e(folder):\n"
            "    return subprocess.run([sys.executable, '-m', 'unittest', 'discover', '-s', folder])\n"
            "def f():\n"
            "    return subprocess.run([sys.executable, RUN, '-j', '1'])\n"
            "def c(hooks):\n"
            "    assert 'python3 -I \"${CLAUDE_PLUGIN_ROOT}/hooks/merge_gate.py\"' in hooks\n"
            "    return '\"%s\" \"%s\"' % (sys.executable, 'hook.py')\n")

    def test_파이썬을_job_py_가_아닌_것에_부르는_곳을_모두_찾는다(self):
        self.assertEqual(direct_python_calls(self.BAD), [4, 6, 9, 11, 13])

    def test_job_py_를_부르는_곳과_글자로만_다루는_곳은_걸리지_않는다(self):
        self.assertEqual(direct_python_calls(self.GOOD), [])

    def test_helpers_py_밖의_테스트는_파이썬으로_job_py_만_부른다(self):
        found = []
        for path in sorted(glob.glob(os.path.join(ROOT, "tests", "*.py"))):
            if os.path.basename(path) == "helpers.py":
                continue
            with open(path, encoding="utf-8") as f:
                found += ["%s:%d" % (os.path.relpath(path, ROOT), n) for n in direct_python_calls(f.read())]
        self.assertEqual(found, [], "훅은 helpers.hook 으로 부른다. 훅이 죽으면 테스트가 실패하게 한다")


class TimeoutPassTest(unittest.TestCase):
    """시간 초과를 성공으로 치는 테스트는 지키려는 코드가 망가져도, 자식이 늦게 뜨기만 하면 통과한다. 잠금을 기다리는지
    보던 테스트가 이 꼴이라, 잠금을 뺀 job.py 도 기동이 2초 늦으면 통과했다. 기다림은 시간이 아니라 자식이 닿은 자리로 판정한다."""

    BAD = ("import subprocess\n"
           "from subprocess import TimeoutExpired\n"
           "class T:\n"
           "    def a(self, p):\n"
           "        try:\n"
           "            p.wait(timeout=1.5)\n"
           "            self.fail('기다리지 않았다')\n"
           "        except subprocess.TimeoutExpired:\n"
           "            p.kill()\n"
           "    def b(self, p):\n"
           "        try:\n"
           "            p.communicate(timeout=1)\n"
           "        except subprocess.TimeoutExpired:\n"
           "            pass\n"
           "    def c(self, ps):\n"
           "        for p in ps:\n"
           "            try:\n"
           "                p.wait(timeout=1)\n"
           "            except TimeoutExpired:\n"
           "                continue\n")
    GOOD = ("import subprocess\n"
            "class T:\n"
            "    def a(self, p):\n"
            "        out, err = p.communicate(timeout=60)\n"
            "        self.assertEqual(p.returncode, 0, err)\n"
            "    def b(self, p):\n"
            "        try:\n"
            "            self.fail('먼저')\n"
            "            p.wait(timeout=1)\n"
            "        except subprocess.TimeoutExpired:\n"
            "            p.kill()\n"
            "            raise\n"
            "    def c(self, p):\n"
            "        try:\n"
            "            p.wait()\n"
            "            self.fail('끝났다')\n"
            "        except ValueError:\n"
            "            pass\n")

    def test_시간_초과를_성공으로_치는_두_꼴을_찾는다(self):
        self.assertEqual(timeout_passes(self.BAD), [5, 13, 19])

    def test_시간_제한을_두고_기다린_뒤_단언하는_보통_꼴은_걸리지_않는다(self):
        self.assertEqual(timeout_passes(self.GOOD), [])

    def test_tests_에_시간_초과를_성공으로_치는_꼴이_없다(self):
        found = []
        for path in sorted(glob.glob(os.path.join(ROOT, "tests", "*.py"))):
            with open(path, encoding="utf-8") as f:
                found += ["%s:%d" % (os.path.relpath(path, ROOT), n) for n in timeout_passes(f.read())]
        self.assertEqual(found, [], "자식을 기다리는 테스트는 시간 초과가 아니라 자식이 닿은 자리로 판정한다(helpers.spied_job)")


class WrapperTableTest(unittest.TestCase):
    """병합 훅과 job.py 가 감싸는 명령의 옵션 표를 한 곳에서 읽는다. 둘이 따로 있을 때 이미 어긋나 있었다."""

    def test_job_py_도_감싸는_명령의_긴_옵션의_값을_명령으로_보지_않는다(self):
        self.assertEqual(job.command_words("env --chdir /tmp python3 x.py")[0], ["env", "python3", "x.py"])
        self.assertEqual(job.command_words("sudo --user root python3 x.py")[0], ["sudo", "python3", "x.py"])

    def test_병합_훅도_job_py_가_감싸는_명령으로_보는_xargs_를_뗀다(self):
        self.assertEqual(merge_gate.unwrapped(["xargs", "-n", "1", "git", "push"]), ["git", "push"])


class SplitlinesTest(unittest.TestCase):
    """splitlines() 는 \\x0c, U+2028 같은 글자에서도 줄을 자른다. git 과 Read 는 \\n 으로만 줄을 센다."""

    def test_훅과_스크립트에_splitlines_가_없다(self):
        found = []
        for folder in ("hooks", "skills", "bin"):
            for path in glob.glob(os.path.join(ROOT, folder, "**", "*.py"), recursive=True):
                with open(path, encoding="utf-8") as f:
                    found += ["%s:%d" % (os.path.relpath(path, ROOT), n) for n, line in enumerate(f, 1)
                              if ".splitlines(" in line]
        self.assertEqual(found, [])


class AppNamesTest(unittest.TestCase):
    """fade 는 Claude Code 전용이지만 특정 앱에 묶이지 않는다. 훅과 job.py 주석의 동작 차이 설명은 사실이라 보지 않는다."""

    def test_스킬과_에이전트의_글과_두_설명에_특정_앱_이름이_없다(self):
        texts = {rel: read(rel) for rel in [os.path.relpath(p, ROOT) for folder in ("skills", "agents")
                                            for p in glob.glob(os.path.join(ROOT, folder, "**", "*.md"), recursive=True)]}
        texts["plugin.json"] = json.loads(read(".claude-plugin/plugin.json"))["description"]
        market = json.loads(read(".claude-plugin/marketplace.json"))
        texts["marketplace.json"] = " ".join([market["description"]] + [p["description"] for p in market["plugins"]])
        found = [(rel, word) for rel, text in texts.items() for word in APP_NAMES if word in text.lower()]
        self.assertEqual(found, [])


class ReadmeTest(unittest.TestCase):
    def test_README_는_한국어와_영어_둘이고_서로를_가리킨다(self):
        self.assertEqual(sorted(os.path.basename(p) for p in glob.glob(os.path.join(ROOT, "README*.md"))), sorted(READMES))
        for name in READMES:
            links = re.findall(r"\]\((README[^)]*\.md)\)", "\n".join(read(name).split("\n")[:5]))
            self.assertEqual(links, [n for n in READMES if n != name], name)

    def test_README_는_레포에_스킬_사본을_넣는_길을_안내하지_않는다(self):
        for name in READMES:
            self.assertFalse(".claude/skills/" in read(name), name)


if __name__ == "__main__":
    unittest.main()
