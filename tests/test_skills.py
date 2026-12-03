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
                if names_model(line) and (rel, line) != ("agents/hardener.md", "model: opus"):  # test_agents 가 본다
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
        # 버그 축 리뷰의 지시문과 실행 방식은 fade 가 소유한다. 바깥 스킬의 글이 바뀌면 리뷰 훅이 꺼진다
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


BODY_WORD = re.compile(r"본문|PR (body|description)", re.I)


def sentences(text):
    """글을 문장으로 나눈다. 줄바꿈과 문장 끝 마침표(., 。)에서 끊는다."""
    return [s for s in re.split(r"(?<=\.)\s+|(?<=。)|\n", text) if s.strip()]


def pastes_full_into_body(text):
    """PR 본문을 말하는 문장이 기록 전문(`show --full`)도 말하면 그 문장들. 전문을 본문에 붙이게 하는 글이다."""
    return [s for s in sentences(text) if BODY_WORD.search(s) and "--full" in s]


class PrBodyTextTest(unittest.TestCase):
    """PR 본문은 사람이 읽는 요약이다. 기록 전문을 붙였더니 본문이 13만 자가 되어 GitHub 한도(65,536자)에 걸렸다."""

    def test_어느_글도_PR_본문에_기록_전문을_붙이게_하지_않는다(self):
        found = []
        for rel in plugin_files() + list(READMES):
            found += ["%s: %s" % (rel, s) for s in pastes_full_into_body(read(rel))]
        self.assertEqual(found, [])

    def test_검사가_전문을_본문에_붙이는_옛_문장을_잡는다(self):
        for old in ("2. 커밋하고 push 하고, 브랜치에 PR 이 없으면 연다. 본문 맨 앞에 결과를 쓰고, 그 아래에 "
                    "`job.py show --full` 의 출력을 붙인다(로그 파일은 이 맥에만 있어서 내용째 붙인다).",
                    "- 기록을 볼 때는 `job.py show` 를 쓴다. `job.py show --full` 은 PR 본문과 PR 댓글에 붙일 때만 돌린다.",
                    "--full 이면 명령 전문도 붙인다. PR 본문에는 --full 을 붙인다.",
                    "Paste the `job.py show --full` output into the PR body.",
                    "Put `job.py show --full` in the PR description."):
            self.assertTrue(pastes_full_into_body(old), old)
        for new in ("본문은 사람이 읽는 요약이다. 기록 전문은 보고 단계에서 PR 댓글로 단다.",
                    "PR 이 있으면 `job.py show --full | gh pr comment <PR 번호> --body-file -` 로 단다."):
            self.assertFalse(pastes_full_into_body(new), new)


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
    """take 는 계획서를 워커에 넘겨 띄운다. 띄운 뒤의 일(써 보기, 병합, hardener, 대조, 정리)은 job 이 한다."""

    def setUp(self):
        self.text = read("skills/take/SKILL.md")

    def first_directive(self):
        body = section(self.text, "워커 띄우기")
        m = re.search(r"첫 지시문은 아래뿐이다.*?```markdown\n(.*?)```", body, re.S)
        self.assertIsNotNone(m)
        return m.group(1)

    def test_첫_지시문은_job_이_받는_첫_줄로_시작한다(self):
        first = self.first_directive()
        self.assertTrue(first.startswith(PLAN_FIRST_LINE + "\n"), first)

    def test_띄운_뒤의_일은_job_이_한다(self):
        for word in ("완료 판단", "### 정리", "fade:hardener", "git worktree remove", "job.py tried", "job.py scope"):
            self.assertNotIn(word, self.text, word)


def fenced(text, lead):
    """lead 가 든 줄 아래 첫 코드 블록(``` 또는 ````)의 안."""
    m = re.search(re.escape(lead) + r".*?\n(`{3,})\w*\n(.*?)\n\1\n", text, re.S)
    if not m:
        raise AssertionError("블록이 없다: " + lead)
    return m.group(2)


PLAN_FIRST_LINE = "fade:job 스킬로 아래 계획서를 수행한다"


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


GONE_WORDS = ("lead" "_gate", "DISP" "ATCHED", "started" "_here", "human-done", "contrasted", "hardened", "attended",
              "job.py resume", "job.py stop", "job.py human", "사람이 볼 것", "사용자: <", "사용자 있음", "사용자 없음",
              "사람 없는", "사람 없음", "리드만", "리드의 대조")


class GoneTraceTest(unittest.TestCase):
    """지운 개념(세션 역할, 사람 확인 기록)의 흔적이 플러그인 글과 코드, README 에 남지 않는다."""

    def test_플러그인과_README_에_지운_개념이_없다(self):
        found = []
        for rel in plugin_files() + list(READMES) + [".claude-plugin/plugin.json", ".claude-plugin/marketplace.json"]:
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
