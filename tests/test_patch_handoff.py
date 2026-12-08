"""레포 가드가 사람 확인을 요구하는 경로(보호 경로)의 변경은 워커가 패치로 넘기고, 사람이 적용해야 이어 간다.

워커는 보호 경로 밖에 둔 초안으로 `job.py ask --stop "<요약>" --patch <레포 경로> <초안>...` 을 돌린다. job.py 가 패치를
작업 폴더에 쓰고 멈추는 질문을 남긴다. 그 질문의 답은 패치가 워크트리에 적용됐을 때만 받는다(적용하지 않기로 했으면 --declined).
"""
import json
import os
import shlex
import stat
import subprocess
import tempfile
import unittest

from helpers import PERMISSION, commit_and_switch, commit_file, git_repo, hook, job, mistakes, must

GIT = ["git", "-c", "user.name=fade-test", "-c", "user.email=fade-test@example.invalid"]
GUARD = ".claude/hooks/guard.py"


def git(cwd, *args):
    return subprocess.run(GIT + list(args), cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


class Base(unittest.TestCase):
    def setUp(self):
        self.repo = git_repo()
        self.addCleanup(self.repo.cleanup)
        self.cwd = self.repo.name
        commit_and_switch(self.cwd, "trunk")
        commit_file(self.cwd, GUARD, "print('guard')\n")
        os.chmod(os.path.join(self.cwd, GUARD), 0o755)
        git(self.cwd, "add", GUARD)
        git(self.cwd, "commit", "-q", "-m", "실행 비트")
        git(self.cwd, "switch", "-q", "-c", "feat/x")
        must(job(self.cwd, "start", "--base=trunk", "작업"))
        self.drafts = tempfile.TemporaryDirectory()  # 보호 경로 밖에 둔 초안
        self.addCleanup(self.drafts.cleanup)

    def draft(self, text, name="draft.py", mode=0o644):
        path = os.path.join(self.drafts.name, name)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        os.chmod(path, mode)
        return path

    def state(self, cwd=None):
        d = git(cwd or self.cwd, "rev-parse", "--absolute-git-dir")
        with open(os.path.join(d, "fade-job.json"), encoding="utf-8") as f:
            return json.load(f)

    def hand(self, *pairs, cwd=None, summary="가드에 검사 하나를 더한다"):
        r = job(cwd or self.cwd, "ask", "--stop", summary, "--patch", *pairs)
        self.assertEqual(r.returncode, 0, r.stderr)
        q = self.state(cwd)["questions"][-1]
        return q, q["patch"]

    def apply(self, patch, cwd=None):
        """사람이 터미널에서 직접 적용한다(훅을 거치지 않는다)."""
        subprocess.run(["git", "-C", cwd or self.cwd, "apply", patch], check=True)


class HandoffTest(Base):
    def test_패치를_작업_폴더에_쓰고_질문에_경로_요약_명령을_담아_멈춘다(self):
        q, patch = self.hand(GUARD, self.draft("print('guard')\nprint('검사 하나 더')\n"))
        folder = must(job(self.cwd, "folder")).stdout.strip()
        self.assertTrue(os.path.realpath(patch).startswith(os.path.realpath(folder) + os.sep), patch)
        self.assertTrue(os.path.isfile(patch))
        self.assertTrue(q["stop"])
        self.assertIsNone(q["answer"])
        self.assertIn(patch, q["question"])
        self.assertIn("가드에 검사 하나를 더한다", q["question"])
        self.assertIn(GUARD, q["question"])  # 바뀌는 파일
        self.assertIn("! git -C %s apply %s" % (shlex.quote(os.path.realpath(self.cwd)), shlex.quote(patch)), q["question"])
        show = must(job(self.cwd, "show")).stdout
        self.assertTrue(show.startswith("상태: 멈춤"), show)
        # 워크트리는 그대로다. 워커가 보호 경로에 쓰지 않는다
        self.assertEqual(read(os.path.join(self.cwd, GUARD)), "print('guard')\n")
        self.assertEqual(git(self.cwd, "status", "--porcelain"), "")

    def test_사람이_적용하고_답하면_답을_적는다(self):
        q, patch = self.hand(GUARD, self.draft("print('guard')\nprint('검사 하나 더')\n"))
        self.apply(patch)
        self.assertEqual(read(os.path.join(self.cwd, GUARD)), "print('guard')\nprint('검사 하나 더')\n")
        self.assertTrue(os.stat(os.path.join(self.cwd, GUARD)).st_mode & stat.S_IXUSR)  # 실행 비트를 지킨다
        r = job(self.cwd, "answered", str(q["id"]), "적용했다")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.state()["questions"][-1]["answer"], "적용했다")
        self.assertNotIn("답을 받지 못한 질문", must(job(self.cwd, "show")).stdout)

    def test_적용하지_않은_채_답만_오면_받지_않는다(self):
        q, _ = self.hand(GUARD, self.draft("print('guard')\nprint('검사 하나 더')\n"))
        r = job(self.cwd, "answered", str(q["id"]), "적용했다")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("적용되지 않았다", r.stderr)
        self.assertIsNone(self.state()["questions"][-1]["answer"])

    def test_다르게_고친_채_답하면_받지_않는다(self):
        q, _ = self.hand(GUARD, self.draft("print('guard')\nprint('검사 하나 더')\n"))
        with open(os.path.join(self.cwd, GUARD), "w", encoding="utf-8") as f:
            f.write("print('다른 것')\n")
        self.assertNotEqual(job(self.cwd, "answered", str(q["id"]), "적용했다").returncode, 0)
        self.assertIsNone(self.state()["questions"][-1]["answer"])

    def test_적용하지_않기로_한_답은_declined_로_적는다(self):
        q, _ = self.hand(GUARD, self.draft("print('guard')\nprint('검사 하나 더')\n"))
        r = job(self.cwd, "answered", str(q["id"]), "적용하지 않는다. 범위에서 뺀다", "--declined")
        self.assertEqual(r.returncode, 0, r.stderr)
        q = self.state()["questions"][-1]
        self.assertEqual(q["answer"], "적용하지 않는다. 범위에서 뺀다")
        self.assertTrue(q["declined"])
        self.assertIn("적용하지 않음", must(job(self.cwd, "show")).stdout)

    def test_적용된_채로는_declined_를_받지_않는다(self):
        q, patch = self.hand(GUARD, self.draft("print('guard')\nprint('검사 하나 더')\n"))
        self.apply(patch)
        self.assertNotEqual(job(self.cwd, "answered", str(q["id"]), "안 한다", "--declined").returncode, 0)
        self.assertIsNone(self.state()["questions"][-1]["answer"])

    def test_답을_다시_적으면_앞_판정이_남지_않는다(self):
        q, patch = self.hand(GUARD, self.draft("print('guard')\nprint('검사 하나 더')\n"))
        self.apply(patch)
        must(job(self.cwd, "answered", str(q["id"]), "적용했다"))
        subprocess.run(["git", "-C", self.cwd, "apply", "-R", patch], check=True)
        must(job(self.cwd, "answered", str(q["id"]), "되돌렸다. 적용하지 않는다", "--declined"))
        q = self.state()["questions"][-1]
        self.assertNotIn("applied", q)
        self.assertIn("적용하지 않음", must(job(self.cwd, "show")).stdout)

    def test_일부만_적용된_채로는_declined_를_받지_않는다(self):
        q, _ = self.hand(GUARD, self.draft("print('guard')\nprint('2')\n"),
                         ".claude/settings.json", self.draft("{}\n", "settings.json"))
        with open(os.path.join(self.cwd, ".claude/settings.json"), "w", encoding="utf-8") as f:
            f.write("{}\n")  # 한 파일만 손으로 옮겼다
        self.assertNotEqual(job(self.cwd, "answered", str(q["id"]), "안 한다", "--declined").returncode, 0)
        self.assertIsNone(self.state()["questions"][-1]["answer"])

    def test_링크_파일은_원인을_알리고_거부한다(self):
        os.symlink("hooks/guard.py", os.path.join(self.cwd, ".claude/link.py"))
        r = job(self.cwd, "ask", "--stop", "요약", "--patch", ".claude/link.py", self.draft("x\n", "link.py"))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("링크", r.stderr)
        self.assertEqual(self.state()["questions"], [])

    def test_패치_질문은_실수_기록에_남기지_않는다(self):
        before = len(mistakes())
        self.hand(GUARD, self.draft("print('guard')\nprint('검사 하나 더')\n"))
        self.assertEqual(len(mistakes()), before)

    def test_링크를_거친_절대_경로도_레포_안으로_읽는다(self):
        link = os.path.join(self.drafts.name, "link")
        os.symlink(self.cwd, link)
        q, patch = self.hand(os.path.join(link, GUARD), self.draft("print('guard')\nprint('더')\n"))
        self.assertIn(GUARD, q["question"])
        self.apply(patch)
        self.assertEqual(read(os.path.join(self.cwd, GUARD)), "print('guard')\nprint('더')\n")

    def test_패치가_없는_질문에는_declined_를_받지_않는다(self):
        must(job(self.cwd, "ask", "배포도 할까"))
        r = job(self.cwd, "answered", "1", "아니", "--declined")
        self.assertNotEqual(r.returncode, 0)
        self.assertIsNone(self.state()["questions"][0]["answer"])

    def test_새_파일도_실행_비트째_넘긴다(self):
        q, patch = self.hand(".claude/hooks/new_guard.py", self.draft("print('new')\n", "new.py", 0o755))
        self.apply(patch)
        path = os.path.join(self.cwd, ".claude/hooks/new_guard.py")
        self.assertEqual(read(path), "print('new')\n")
        self.assertTrue(os.stat(path).st_mode & stat.S_IXUSR)
        self.assertEqual(job(self.cwd, "answered", str(q["id"]), "적용했다").returncode, 0)

    def test_여러_파일을_한_패치로_넘긴다(self):
        q, patch = self.hand(GUARD, self.draft("print('guard')\nprint('2')\n"),
                             ".claude/settings.json", self.draft("{}\n", "settings.json"))
        self.assertIn(".claude/settings.json", q["question"])
        self.apply(patch)
        self.assertEqual(read(os.path.join(self.cwd, ".claude/settings.json")), "{}\n")
        self.assertEqual(job(self.cwd, "answered", str(q["id"]), "적용했다").returncode, 0)

    def test_리뷰_지적으로_다시_고치면_적용된_상태_위에_새_패치를_만든다(self):
        q1, p1 = self.hand(GUARD, self.draft("print('guard')\nprint('1')\n"))
        self.apply(p1)
        must(job(self.cwd, "answered", str(q1["id"]), "적용했다"))
        git(self.cwd, "add", GUARD)
        git(self.cwd, "commit", "-q", "-m", "가드")
        q2, p2 = self.hand(GUARD, self.draft("print('guard')\nprint('1')\nprint('2')\n"), summary="리뷰 지적을 고친다")
        self.assertNotEqual(p1, p2)
        self.assertTrue(os.path.isfile(p1))  # 앞 패치를 덮지 않는다
        self.assertNotEqual(job(self.cwd, "answered", str(q2["id"]), "적용했다").returncode, 0)
        self.apply(p2)
        self.assertEqual(job(self.cwd, "answered", str(q2["id"]), "적용했다").returncode, 0)
        self.assertEqual(read(os.path.join(self.cwd, GUARD)), "print('guard')\nprint('1')\nprint('2')\n")

    def test_잘못된_입력은_질문을_남기지_않는다(self):
        same = self.draft("print('guard')\n")
        cases = [
            ("--stop", "요약", "--patch", GUARD, same),  # 바뀌는 것이 없다
            ("--stop", "요약", "--patch", GUARD),  # 초안이 없다
            ("--stop", "요약", "--patch"),  # 경로가 없다
            ("--stop", "요약", "--patch", GUARD, os.path.join(self.drafts.name, "없는 초안")),
            ("--stop", "요약", "--patch", "../밖.py", self.draft("x\n", "out.py")),  # 레포 밖
            ("--stop", "요약", "--patch", ".claude", self.draft("x\n", "dir.py")),  # 폴더
            ("요약", "--patch", GUARD, self.draft("print('x')\n", "nostop.py")),  # 멈추지 않는 질문
            ("--stop", "  ", "--patch", GUARD, self.draft("print('y')\n", "empty.py")),  # 요약이 비었다
            ("--stop", "요약", "--patch", GUARD, self.draft("print('1')\n", "d1.py"), GUARD,
             self.draft("print('2')\n", "d2.py")),  # 같은 경로를 두 번
            ("--stop", "요약", "--patch", GUARD, self.draft("print('3')\n", "d3.py"), GUARD + "/x",
             self.draft("x\n", "d4.py")),  # 한 경로가 다른 경로의 아래
        ]
        for args in cases:
            r = job(self.cwd, "ask", *args)
            self.assertNotEqual(r.returncode, 0, args)
            self.assertNotIn("Traceback", r.stderr, args)
        self.assertEqual(self.state()["questions"], [])
        self.assertEqual(git(self.cwd, "status", "--porcelain"), "")

    def test_커밋_전_변경이_있는_보호_경로도_지금_내용_위에_패치를_만든다(self):
        with open(os.path.join(self.cwd, GUARD), "w", encoding="utf-8") as f:
            f.write("print('guard')\nprint('사람이 고친 것')\n")
        q, patch = self.hand(GUARD, self.draft("print('guard')\nprint('사람이 고친 것')\nprint('더')\n"))
        self.apply(patch)
        self.assertEqual(job(self.cwd, "answered", str(q["id"]), "적용했다").returncode, 0)


LONG = ".claude/hooks/long.py"
LINES = ["line%d\n" % i for i in range(1, 21)]  # 패치는 10행을 바꾼다. 문맥은 7-9, 11-13행이다


def commands(text):
    """안내가 알리는 명령들(백틱으로 감싼 git 명령)을 사람이 터미널에서 돌리듯 낱말로 나눠 돌려준다."""
    out = []
    for part in text.split("`")[1::2]:
        if part.startswith("git -C "):
            out.append(shlex.split(part))
    return out


class BaseMergeTest(Base):
    """패치를 넘긴 뒤 base 를 병합해 같은 보호 경로가 바뀐 경우."""

    def setUp(self):
        super().setUp()
        self.base_commit(LINES)
        git(self.cwd, "merge", "-q", "--no-edit", "trunk")

    def base_commit(self, lines):
        git(self.cwd, "switch", "-q", "trunk")
        commit_file(self.cwd, LONG, "".join(lines))
        git(self.cwd, "switch", "-q", "feat/x")

    def merge_base_change(self, change):
        lines = list(LINES)
        change(lines)
        self.base_commit(lines)
        git(self.cwd, "merge", "-q", "--no-edit", "trunk")
        return lines

    def hand_long(self):
        lines = list(LINES)
        lines[9] = "line10 고침\n"
        return self.hand(LONG, self.draft("".join(lines), "long.py"))

    def test_패치_밖의_줄만_바뀌면_적용하고_답할_수_있다(self):
        changes = {"아래 줄": lambda l: l.__setitem__(17, "line18 base\n"),
                   "위에 줄을 끼움": lambda l: l.__setitem__(slice(0, 0), ["top1\n", "top2\n", "top3\n"])}
        for name, change in changes.items():
            with self.subTest(name):
                self.setUp()
                q, patch = self.hand_long()
                self.merge_base_change(change)
                self.apply(patch)
                r = job(self.cwd, "answered", str(q["id"]), "적용했다")
                self.assertEqual(r.returncode, 0, r.stderr)

    def test_패치_밖의_줄만_바뀌고_적용하지_않으면_declined_를_받는다(self):
        q, _ = self.hand_long()
        self.merge_base_change(lambda l: l.__setitem__(17, "line18 base\n"))
        r = job(self.cwd, "answered", str(q["id"]), "적용하지 않는다", "--declined")
        self.assertEqual(r.returncode, 0, r.stderr)

    def assert_mismatch_refused(self, q):
        """패치가 지금 내용과 맞지 않으면 answered 도 --declined 도 받지 않고, 다시 묻는 길을 알린다."""
        for extra in ((), ("--declined",)):
            r = job(self.cwd, "answered", str(q["id"]), "답", *extra)
            self.assertNotEqual(r.returncode, 0, extra)
            self.assertIn("ask --stop", r.stderr, extra)
            self.assertIn("--patch", r.stderr, extra)
            self.assertEqual(commands(r.stderr), [], (extra, r.stderr))  # 이 상태에서 통하지 않는 git apply 를 알리지 않는다
        self.assertIsNone(self.state()["questions"][q["id"] - 1]["answer"])

    def test_바뀐_줄이나_문맥이_겹치면_새_패치로_다시_물어_앞_질문을_닫는다(self):
        changes = {"바뀐 줄": lambda l: l.__setitem__(9, "line10 base\n"),
                   "문맥 줄": lambda l: l.__setitem__(11, "line12 base\n")}
        for name, change in changes.items():
            with self.subTest(name):
                self.setUp()
                q1, _ = self.hand_long()
                now = self.merge_base_change(change)
                self.assert_mismatch_refused(q1)
                # 초안은 base 를 병합한 뒤의 워크트리 내용에서 새로 딴다
                draft = list(now)
                draft[9] = draft[9].rstrip("\n") + " 고침\n"
                q2, p2 = self.hand(LONG, self.draft("".join(draft), "long2.py"), summary="병합 뒤 내용에 맞춰 다시 넘긴다")
                old = self.state()["questions"][q1["id"] - 1]
                self.assertIsNone(old["answer"])
                self.assertIn("새 질문", old["closed"])
                self.assertIn(str(q2["id"]), old["closed"])
                self.assertIn(LONG, old["closed"])  # 맞지 않던 파일을 남긴다
                show = must(job(self.cwd, "show")).stdout
                self.assertIn("닫은 질문: %d." % q1["id"], show)
                self.assertNotEqual(job(self.cwd, "answered", str(q1["id"]), "적용했다").returncode, 0)
                # 새 질문은 지금처럼 적용을 확인해야 닫힌다
                self.assertNotEqual(job(self.cwd, "answered", str(q2["id"]), "적용했다").returncode, 0)
                self.apply(p2)
                r = job(self.cwd, "answered", str(q2["id"]), "적용했다")
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual(read(os.path.join(self.cwd, LONG)), "".join(draft))

    def test_show_는_지금_내용과_맞지_않으면_돌릴_명령_없이_다시_묻는_길을_보인다(self):
        self.hand_long()
        self.merge_base_change(lambda l: l.__setitem__(9, "line10 base\n"))
        c = job(self.cwd, "check")
        for name, text in (("show", must(job(self.cwd, "show")).stdout), ("check", c.stdout + c.stderr)):
            self.assertEqual(run_lines(text), [], (name, text))
            self.assertIn("패치 전도 패치 뒤도 아닌 파일: %s). 돌릴 명령이 없다. 워커가" % LONG, text, name)
            self.assertNotIn("job.py answered", text, name)  # 이 상태에서 answered 는 거부된다

    def test_show_는_다시_물은_뒤_닫은_질문의_옛_명령을_보이지_않는다(self):
        q1, _ = self.hand_long()
        now = self.merge_base_change(lambda l: l.__setitem__(9, "line10 base\n"))
        draft = list(now)
        draft[9] = "line10 base 고침\n"
        q2, p2 = self.hand(LONG, self.draft("".join(draft), "long2.py"))
        self.assertIn("닫은 질문: %d." % q1["id"], must(job(self.cwd, "show")).stdout)
        self.assertEqual(run_lines(must(job(self.cwd, "show")).stdout),
                         [["git", "-C", os.path.realpath(self.cwd), "apply", p2]])

    def test_적용_판정이_서는_앞_질문은_새_패치로_닫지_않는다(self):
        q1, _ = self.hand_long()  # 패치 전 그대로라 정방향이 걸린다
        lines = list(LINES)
        lines[9] = "line10 다르게\n"
        q2, _ = self.hand(LONG, self.draft("".join(lines), "long2.py"))
        self.assertNotIn("closed", self.state()["questions"][q1["id"] - 1])

    def test_다른_파일만_바꾸는_새_패치로는_앞_질문을_닫지_않는다(self):
        q1, _ = self.hand_long()
        self.merge_base_change(lambda l: l.__setitem__(9, "line10 base\n"))
        self.hand(GUARD, self.draft("print('guard')\nprint('다른 파일')\n"))
        self.assertNotIn("closed", self.state()["questions"][q1["id"] - 1])
        self.assert_mismatch_refused(q1)

    def test_패치가_아닌_새_질문으로는_앞_질문을_닫지_않는다(self):
        q1, _ = self.hand_long()
        self.merge_base_change(lambda l: l.__setitem__(9, "line10 base\n"))
        must(job(self.cwd, "ask", "--stop", "패치 없이 묻는다"))
        self.assertNotIn("closed", self.state()["questions"][q1["id"] - 1])

    def test_일부만_적용된_앞_질문은_새_패치로_닫지_않는다(self):
        lines = list(LINES)
        lines[9] = "line10 고침\n"
        q1, p1 = self.hand(LONG, self.draft("".join(lines), "long.py"),
                           GUARD, self.draft("print('guard')\nprint('2')\n"))
        subprocess.run(["git", "-C", self.cwd, "apply", "--include=" + GUARD, p1], check=True)
        lines[9] = "line10 또 다르게\n"
        self.hand(LONG, self.draft("".join(lines), "long2.py"))
        self.assertNotIn("closed", self.state()["questions"][q1["id"] - 1])


class PartialTest(Base):
    """사람이 패치를 일부만 적용한 상태. 안내가 그 상태에서 통하는 명령을 알린다."""

    def hand_three(self):
        return self.hand(GUARD, self.draft("print('guard')\nprint('2')\n"),
                         ".claude/settings.json", self.draft("{}\n", "settings.json"),
                         ".claude/hooks/x[1].py", self.draft("print('x')\n", "x1.py", 0o755))

    def run_commands(self, stderr):
        cmds = commands(stderr)
        self.assertTrue(cmds, stderr)
        for cmd in cmds:
            subprocess.run(cmd, check=True)

    def test_일부_적용이면_남은_파일만_적용하는_명령을_알린다(self):
        q, patch = self.hand_three()
        subprocess.run(["git", "-C", self.cwd, "apply", "--include=" + GUARD, patch], check=True)
        r = job(self.cwd, "answered", str(q["id"]), "적용했다")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("일부", r.stderr)
        for cmd in commands(r.stderr):
            self.assertTrue(any(a.startswith("--include=") for a in cmd), cmd)  # 패치 전체를 다시 적용하라고 하지 않는다
        self.run_commands(r.stderr)
        r = job(self.cwd, "answered", str(q["id"]), "적용했다")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(read(os.path.join(self.cwd, ".claude/hooks/x[1].py")), "print('x')\n")

    def test_일부_적용이면_declined_는_적용된_파일만_되돌리는_명령을_알린다(self):
        q, patch = self.hand_three()
        subprocess.run(["git", "-C", self.cwd, "apply", "--include=" + GUARD, "--include=.claude/settings.json", patch],
                       check=True)
        r = job(self.cwd, "answered", str(q["id"]), "안 한다", "--declined")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("일부", r.stderr)
        for cmd in commands(r.stderr):
            self.assertTrue(any(a.startswith("--include=") for a in cmd), cmd)
        self.run_commands(r.stderr)
        r = job(self.cwd, "answered", str(q["id"]), "안 한다", "--declined")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(git(self.cwd, "status", "--porcelain"), "")

    def test_다_적용됐으면_declined_는_패치째_되돌리는_명령을_알린다(self):
        q, patch = self.hand_three()
        self.apply(patch)
        r = job(self.cwd, "answered", str(q["id"]), "안 한다", "--declined")
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse([c for c in commands(r.stderr) if any(a.startswith("--include=") for a in c)], r.stderr)
        self.run_commands(r.stderr)
        self.assertEqual(job(self.cwd, "answered", str(q["id"]), "안 한다", "--declined").returncode, 0)

    def test_적용하지_않았으면_패치째_적용하는_명령을_알린다(self):
        q, patch = self.hand_three()
        r = job(self.cwd, "answered", str(q["id"]), "적용했다")
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse([c for c in commands(r.stderr) if any(a.startswith("--include=") for a in c)], r.stderr)
        self.run_commands(r.stderr)
        self.assertEqual(job(self.cwd, "answered", str(q["id"]), "적용했다").returncode, 0)


def run_lines(text):
    """show 와 check 가 열린 패치 질문에 보이는 「돌릴 명령: ! <명령>」 줄들을 사람이 터미널에서 돌리듯 낱말로 나눈다."""
    return [shlex.split(line.split("돌릴 명령: ! ", 1)[1]) for line in text.splitlines() if "돌릴 명령: ! " in line]


class ShowNowTest(Base):
    """show 와 check 는 열린 패치 질문의 「돌릴 명령」을 처음 물을 때의 것이 아니라 지금 상태에서 통하는 것으로 보인다."""

    def views(self):
        """사람이 질문을 읽는 두 곳: show 와 check(병합을 막는 빠진 것)."""
        c = job(self.cwd, "check")
        return {"show": must(job(self.cwd, "show")).stdout, "check": c.stdout + c.stderr}

    def test_적용_전이면_처음_명령을_그대로_보인다(self):
        q, patch = self.hand(GUARD, self.draft("print('guard')\nprint('2')\n"))
        for name, text in self.views().items():
            self.assertEqual(run_lines(text), [["git", "-C", os.path.realpath(self.cwd), "apply", patch]], name)
        subprocess.run(run_lines(self.views()["show"])[0], check=True)
        self.assertEqual(job(self.cwd, "answered", str(q["id"]), "적용했다").returncode, 0)

    def test_일부_적용이면_남은_파일만_적용하는_명령을_보인다(self):
        q, patch = self.hand(GUARD, self.draft("print('guard')\nprint('2')\n"),
                             ".claude/settings.json", self.draft("{}\n", "settings.json"))
        subprocess.run(["git", "-C", self.cwd, "apply", "--include=" + GUARD, patch], check=True)
        for name, text in self.views().items():
            cmds = run_lines(text)
            self.assertEqual(len(cmds), 1, (name, text))
            self.assertIn("--include=.claude/settings.json", cmds[0], name)
            self.assertNotIn("--include=" + GUARD, cmds[0], name)
        subprocess.run(run_lines(self.views()["show"])[0], check=True)
        self.assertEqual(job(self.cwd, "answered", str(q["id"]), "적용했다").returncode, 0)

    def test_다_적용됐으면_돌릴_명령_대신_답을_적으라고_보인다(self):
        q, patch = self.hand(GUARD, self.draft("print('guard')\nprint('2')\n"))
        self.apply(patch)
        for name, text in self.views().items():
            self.assertEqual(run_lines(text), [], name)
            self.assertIn("지금 상태: 패치가 적용돼 있다. 돌릴 명령이 없다. job.py answered %d" % q["id"], text, name)
            self.assertEqual(text.count("job.py answered %d" % q["id"]), 1, (name, text))  # 같은 안내를 두 번 붙이지 않는다

    def test_답을_받은_질문의_이력에는_옛_명령을_보이지_않는다(self):
        q, patch = self.hand(GUARD, self.draft("print('guard')\nprint('2')\n"))
        self.apply(patch)
        must(job(self.cwd, "answered", str(q["id"]), "적용했다"))
        show = must(job(self.cwd, "show")).stdout
        self.assertIn("물은 것: %d." % q["id"], show)
        self.assertEqual(run_lines(show), [], show)
        self.assertIn(patch, show)  # 패치 경로는 이력에 남는다

    def test_패치를_읽지_못하면_돌릴_명령과_answered_안내를_보이지_않는다(self):
        q, patch = self.hand(GUARD, self.draft("print('guard')\nprint('2')\n"))
        os.remove(patch)
        for name, text in self.views().items():
            self.assertEqual(run_lines(text), [], name)
            self.assertIn("지금 상태: 패치를 읽지 못했다", text, name)
            self.assertNotIn("job.py answered", text, name)  # 이 상태에서 answered 는 거부된다

    def test_질문_원문은_바꾸지_않는다(self):
        q, patch = self.hand(GUARD, self.draft("print('guard')\nprint('2')\n"))
        self.apply(patch)
        must(job(self.cwd, "show"))
        self.assertEqual(self.state()["questions"][0]["question"], q["question"])


class DurableTest(unittest.TestCase):
    def test_워크트리를_지워도_패치가_남는다(self):
        repo = git_repo()
        self.addCleanup(repo.cleanup)
        main = repo.name
        commit_and_switch(main, "base")
        commit_file(main, GUARD, "print('guard')\n")
        wt = os.path.join(main, "wt")
        git(main, "worktree", "add", "-q", "-b", "feat/x", wt)
        must(job(wt, "start", "--base=base", "작업"))
        with tempfile.TemporaryDirectory() as d:
            draft = os.path.join(d, "draft.py")
            with open(draft, "w", encoding="utf-8") as f:
                f.write("print('guard')\nprint('더')\n")
            must(job(wt, "ask", "--stop", "가드를 고친다", "--patch", GUARD, draft))
        gd = git(wt, "rev-parse", "--absolute-git-dir")
        with open(os.path.join(gd, "fade-job.json"), encoding="utf-8") as f:
            patch = json.load(f)["questions"][-1]["patch"]
        git(main, "worktree", "remove", "--force", wt)
        self.assertFalse(os.path.exists(wt))
        self.assertTrue(os.path.isfile(patch), patch)
        self.assertIn("print('더')", read(patch))


class PermissionHintTest(Base):
    def test_파일_편집이_거부되면_패치로_넘기는_길을_알린다(self):
        payload = {"hook_event_name": "PermissionRequest", "tool_name": "Edit", "cwd": self.cwd,
                   "tool_input": {"file_path": os.path.join(self.cwd, GUARD), "old_string": "a", "new_string": "b"}}
        r = hook(PERMISSION, json.dumps(payload))
        self.assertEqual(r.returncode, 0, r.stderr)
        message = json.loads(r.stdout)["hookSpecificOutput"]["decision"]["message"]
        self.assertIn("--patch", message)
        payload = {"hook_event_name": "PermissionRequest", "tool_name": "Bash", "cwd": self.cwd,
                   "tool_input": {"command": "git rebase origin/main"}}
        message = json.loads(hook(PERMISSION, json.dumps(payload)).stdout)["hookSpecificOutput"]["decision"]["message"]
        self.assertNotIn("--patch", message)  # 파일 편집이 아닌 거부에는 붙이지 않는다


if __name__ == "__main__":
    unittest.main()
