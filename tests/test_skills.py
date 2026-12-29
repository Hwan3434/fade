"""스킬, 에이전트, 훅의 글이 지켜야 하는 것을 소스에서 본다."""
import os
import re
import subprocess
import unittest

from helpers import READMES, ROOT

# 모델은 사람마다 고르는 값이다. fade 의 어디에 박혀도 쓰는 사람의 선택을 덮는다
# 한글은 단어 글자라 「Sonnet으로」에서 \b 가 갈리지 않는다. 앞뒤가 영문자가 아닌지만 본다
MODEL_NAME = re.compile(r"(?<![a-z])(opus|sonnet|haiku|fable)(?![a-z])|claude-[a-z]+-\d", re.I)
MODEL_KEY = re.compile(r"^\s*\"?model\"?\s*:")  # frontmatter 의 model: 과 JSON 의 "model":


def names_model(line):
    return bool(MODEL_KEY.search(line) or MODEL_NAME.search(line))


def read(rel):
    with open(os.path.join(ROOT, rel), encoding="utf-8") as f:
        return f.read()


def read_bytes(rel):
    with open(os.path.join(ROOT, rel), "rb") as f:
        return f.read()


def plugin_files():
    tracked = subprocess.run(["git", "ls-files", "agents", "skills", "hooks"], cwd=ROOT, capture_output=True,
                             text=True, check=True).stdout.split()
    return [p for p in tracked if os.path.isfile(os.path.join(ROOT, p))]


def section(text, title):
    """`### 정리` 같은 제목 줄부터, 같은 깊이 이하의 다음 제목 전까지."""
    m = re.search(r"^(#+) %s$" % re.escape(title), text, re.M)
    if not m:
        raise AssertionError("절이 없다: " + title)
    end = re.compile(r"^#{1,%d} " % len(m.group(1)), re.M).search(text, m.end())
    return text[m.end():end.start() if end else len(text)]


class ModelNameTest(unittest.TestCase):
    def test_플러그인_파일에_모델_이름이_없다(self):
        found = []
        for rel in plugin_files():
            for n, line in enumerate(read(rel).splitlines(), 1):
                if names_model(line):
                    found.append("%s:%d: %s" % (rel, n, line))
        self.assertEqual(found, [])

    def test_검사가_모델_이름을_잡는다(self):
        for line in ("model: opus", "  model: x", '"model": "x"', "Sonnet 으로 돈다", "Sonnet으로 돈다", "opus를 쓴다",
                     "--model claude-opus-5-5"):
            self.assertTrue(names_model(line), line)
        for line in ("--model <워커 모델>", "disable-model-invocation: true", "모델은 쓰는 사람이 고른다"):
            self.assertFalse(names_model(line), line)


class BugReviewTest(unittest.TestCase):
    def test_플러그인이_code_review_스킬에_기대지_않는다(self):
        # 버그 축 리뷰의 지시문과 실행 방식은 fade 가 소유한다. 바깥 스킬의 글이 바뀌면 리뷰가 조용히 달라진다
        found = ["%s:%d" % (rel, n) for rel in plugin_files() for n, line in enumerate(read(rel).splitlines(), 1)
                 if "code-review" in line or "code_review" in line]
        self.assertEqual(found, [])


class ShortCallTextTest(unittest.TestCase):
    """`job.py` 는 bin/ 을 거쳐 PATH 의 명령으로 부른다. 긴 경로를 줄이려 지어낸 셸 변수가 zsh 에서 깨졌다."""

    def test_스킬과_에이전트의_글은_스크립트를_스킬_폴더_경로로_부르지_않는다(self):
        found = []
        for rel in plugin_files():
            if not rel.endswith(".md"):
                continue
            for word in ("skills/job/job.py", "이 스킬 폴더의 `job.py`"):
                if word in read(rel):
                    found.append("%s: %s" % (rel, word))
        self.assertEqual(found, [])


class FullRecordTextTest(unittest.TestCase):
    """PR 에는 사람이 읽는 요약만 간다. 기록 전문을 PR 본문에 붙였더니 13만 자가 되어 GitHub 한도에 걸렸고,
    PR 댓글에 붙였더니 77만 자가 되어 댓글이 실패했다. 전문을 내던 `show --full` 은 지웠다."""

    def test_어느_글도_지운_show_full_을_부르지_않는다(self):
        found = []
        for rel in plugin_files() + list(READMES) + ["docs/overview.html"]:
            found += ["%s:%d: %s" % (rel, i, line.strip()) for i, line in enumerate(read(rel).splitlines(), 1)
                      if re.search(r"show\b[^\n]*--full|--full\b[^\n]*show", line)]
        self.assertEqual(found, [])


class TakeConditionsTest(unittest.TestCase):
    """take 는 워커를 띄우는 방법을 정하지 않는다. 지금 환경이 주는 방법 가운데 조건을 모두 채우는 것으로 띄운다."""

    METHOD_WORDS = ("claude -p", "start_session", "세션 도구", "데스크톱 앱", "Remote Control", "보관 도구", "--permission-mode",
                    "use_worktree", "wake_when_done", ".claude/worktrees", "CLI (")

    def setUp(self):
        self.text = read("skills/take/SKILL.md")

    def test_take_글에_특정_방법의_이름이_없다(self):
        for word in self.METHOD_WORDS:
            self.assertNotIn(word, self.text, word)


class EnvironmentWordsTest(unittest.TestCase):
    """job 의 글은 take 와 같은 원칙으로 특정 앱을 이름으로 부르지 않는다."""

    def test_job_의_PR_단계와_SKILL_에_특정_앱의_이름이_없다(self):
        for name in ("skills/job/SKILL.md", "skills/job/stages/pr.md"):
            for word in ("데스크톱 앱", "CLI 든", "앱이 답을", "(데스크톱"):
                self.assertNotIn(word, read(name), (name, word))

    def test_tester_는_job_py_가_읽는_환경_변수로_써_볼_레포를_알린다(self):
        self.assertIn('os.environ.get("FADE_TRY_REPO")', read("skills/job/job.py"))
        self.assertIn("FADE_TRY_REPO=", read("agents/tester.md"))


class TakeLaunchTest(unittest.TestCase):
    """take 는 계획서를 워커에 넘겨 띄운다. 띄운 뒤의 일(써 보기, 병합, 대조, 정리)은 job 이 한다."""

    def setUp(self):
        self.text = read("skills/take/SKILL.md")

    def directives(self):
        """첫 지시문 절의 코드 블록 둘: 실행 계획 댓글이 있을 때, 없을 때."""
        blocks = re.findall(r"^```markdown\n(.*?)^```$", section(self.text, "첫 지시문"), re.S | re.M)
        self.assertEqual(len(blocks), 2)
        return blocks

    def test_실행_계획_댓글이_있으면_전문_없이_댓글_주소만_넘긴다(self):
        first = self.directives()[0]
        self.assertEqual(first, ADDRESS_FIRST_LINE + "\n\n실행 계획: <댓글 주소>\n")

    def test_댓글이_없으면_계획서_전문을_넘긴다(self):
        first = self.directives()[1]
        self.assertEqual(first, PLAN_FIRST_LINE + "\n\n<계획서>\n")

    def test_띄운_뒤의_일은_job_이_한다(self):
        for word in ("완료 판단", "### 정리", "git worktree remove", "job.py tried", "job.py scope"):
            self.assertNotIn(word, self.text, word)


def fenced(text, lead):
    """lead 가 든 줄 아래 첫 코드 블록(``` 또는 ````)의 안."""
    m = re.search(re.escape(lead) + r".*?\n(`{3,})\w*\n(.*?)\n\1\n", text, re.S)
    if not m:
        raise AssertionError("블록이 없다: " + lead)
    return m.group(2)


PLAN_FIRST_LINE = "fade:job 스킬로 아래 계획서를 수행한다"
ADDRESS_FIRST_LINE = "fade:job 스킬로 아래 실행 계획의 <owner/repo> 계획서를 수행한다"


class TakeIntakeTest(unittest.TestCase):
    """take 의 접수가 만드는 이슈 본문. 갈림과 대조가 이 머리 줄과 제목으로 찾아 읽는다."""

    def test_이슈_본문_모양에_다음_단계가_찾는_제목이_모두_있다(self):
        body = fenced(read("skills/take/SKILL.md"), "### 이슈 본문 모양")
        lines = body.splitlines()
        self.assertTrue(lines[0].startswith("원본: "), lines[0])
        self.assertTrue(lines[1].startswith("연결: ") and "(앵커: " in lines[1], lines[1])
        heads = [l for l in lines if l.startswith("## ")]
        self.assertEqual(heads, ["## 사용자 시나리오", "## 의도", "## 완료 기준 초안", "## 재현 방법과 영향", "## 열린 질문"])


class TakePlanTest(unittest.TestCase):
    """take 의 갈림이 쓰는 실행 계획 댓글과 계획서. job 과 대조가 이 모양으로 받아 읽는다."""

    def setUp(self):
        self.text = read("skills/take/SKILL.md")

    def test_실행_계획_댓글에_레포마다_계획서가_있고_이슈가_실행_계획보다_앞이다(self):
        comment = fenced(self.text, "### 실행 계획 댓글 모양")
        self.assertTrue(comment.startswith("# 실행 계획: "), comment[:40])
        self.assertIn("| 순서 | 레포 | 이슈 | 기대는 것 |", comment)
        self.assertIn("## 레포: ", comment)
        plan = fenced(comment + "\n", "## 레포: ")  # 안쪽 블록이 바깥 블록의 끝에 붙어 있다
        self.assertTrue(plan.startswith(PLAN_FIRST_LINE + "\n"), plan[:40])
        special = next(l for l in plan.splitlines() if l.startswith("- 특이사항:"))
        self.assertLess(special.index("이슈: "), special.index("실행 계획: "))

    def test_계획서_첫_줄은_job_과_take_가_받는_문장과_같다(self):
        self.assertIn(PLAN_FIRST_LINE, read("skills/job/SKILL.md"))
        self.assertIn("첫 줄이 「%s」" % PLAN_FIRST_LINE, self.text)  # 계획서가 그대로 들어오면 take 가 알아본다

    def test_주소를_넘기는_첫_줄도_job_과_take_가_받는_문장과_같다(self):
        head, body = read("skills/job/SKILL.md").split("\n---\n", 1)
        for text in (head, body, section(body, "실행 계획의 주소로 받을 때")):
            self.assertIn(ADDRESS_FIRST_LINE, text)
        self.assertIn("첫 줄이 「%s」" % ADDRESS_FIRST_LINE, self.text)

    def test_job_이_댓글에서_찾는_제목은_take_가_쓰는_제목이다(self):
        comment = fenced(self.text, "### 실행 계획 댓글 모양")
        given = section(read("skills/job/SKILL.md"), "실행 계획의 주소로 받을 때")
        for title in ("# 실행 계획:", "## 레포: <owner/repo>"):
            self.assertRegex(comment, r"(?m)^" + re.escape(title))
            self.assertIn("`%s" % title, given)


class CrossCheckTest(unittest.TestCase):
    """글이 다른 글을 파일 이름과 제목으로 가리킨다. 가리키는 쪽과 가리켜지는 쪽이 어긋나지 않는다."""

    def test_job_의_단계가_가리키는_단계_문서가_모두_있다(self):
        stages = re.findall(r"`(stages/[\w-]+\.md)`", read("skills/job/SKILL.md"))
        self.assertTrue(stages)
        for rel in stages:
            self.assertTrue(os.path.isfile(os.path.join(ROOT, "skills", "job", rel)), rel)

    def test_대조는_take_가_쓰는_제목을_그대로_찾는다(self):
        cross = read("skills/job/stages/crosscheck.md")
        self.assertIn("# 실행 계획:", cross)
        self.assertIn("# 대조:", cross)
        self.assertIn("# 대조:", read("skills/take/SKILL.md"))

    def test_대조가_계획서를_찾는_줄을_PR_본문에_쓴다(self):
        self.assertRegex(read("skills/job/stages/pr.md"), r"(?m)^   - 실행 계획: ")
        self.assertIn("PR 본문의 「실행 계획:」 줄", read("skills/job/stages/crosscheck.md"))


GONE_WORDS = ("lead" "_gate", "DISP" "ATCHED", "started" "_here", "human-done", "contrasted", "hardened", "attended",
              "job.py resume", "job.py stop", "job.py human", "사람이 볼 것", "사용자: <", "사용자 있음", "사용자 없음",
              "사람 없는", "사람 없음", "리드만", "리드의 대조",
              "hardener", "job.py proposed", "job.py slip", "job.py mark", "mistakes.jsonl", "FADE_MISTAKES", "실수 기록")


class GoneTraceTest(unittest.TestCase):
    """지운 개념(세션 역할, 사람 확인 기록, 병합 앞 검사 제안과 실수 기록)의 흔적이 플러그인 글과 코드, README, 소개 페이지에
    남지 않는다."""

    def test_플러그인과_README_에_지운_개념이_없다(self):
        found = []
        bins = subprocess.run(["git", "ls-files", "bin"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.split()
        for rel in plugin_files() + list(READMES) + bins + ["docs/overview.html", ".claude-plugin/plugin.json",
                                                            ".claude-plugin/marketplace.json"]:
            for n, line in enumerate(read(rel).splitlines(), 1):
                found += ["%s:%d: %s" % (rel, n, w) for w in GONE_WORDS if w in line]
        self.assertEqual(found, [])

    def test_레포_전체에서_지운_스킬의_이름이_없다(self):
        old = "disp" "atch"  # 이 파일이 자기 자신에 걸리지 않게 나눠 쓴다
        tracked = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.split()
        found = [rel for rel in tracked if old in rel.lower() or (os.path.isfile(os.path.join(ROOT, rel))
                 and old.encode() in read_bytes(rel).lower())]
        self.assertEqual(found, [])

    def test_레포_전체에서_역할_판정의_이름이_없다(self):
        tracked = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.split()
        found = [rel for rel in tracked if os.path.isfile(os.path.join(ROOT, rel))
                 and any(w.encode() in read_bytes(rel) for w in GONE_WORDS[:3])]
        self.assertEqual(found, [])


if __name__ == "__main__":
    unittest.main()
