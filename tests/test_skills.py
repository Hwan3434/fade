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

    def test_job_의_버그_축은_bug_reviewer_를_띄운다(self):
        review = read("skills/job/stages/review.md")
        self.assertIn("`fade:bug-reviewer`", review)


class TakeQuestionTest(unittest.TestCase):
    def setUp(self):
        self.text = read("skills/take/SKILL.md")

    def test_도는_워커에_기준을_더하는_메시지를_보내지_않는다(self):
        self.assertIn("도는 중인 워커에 기준을 더하는 메시지를 보내지 않는다", self.text)
        self.assertIn("턴을 끝낸 뒤", self.text)

    def test_도는_워커에_말을_걸었으면_직전_보고_전문을_옮긴다(self):
        self.assertIn("직전 보고 전문", self.text)


class JobQuestionTextTest(unittest.TestCase):
    def test_보고_단계가_답_없는_질문을_맨_위에_다시_적게_한다(self):
        text = read("skills/job/SKILL.md")
        self.assertIn("job.py ask", text)
        self.assertIn("답을 받지 못한 질문", text)


def step(text, title):
    """`8. **보고**` 처럼 번호 붙은 단계 한 줄."""
    m = re.search(r"^\d+\. \*\*%s\*\*.*$" % re.escape(title), text, re.M)
    if not m:
        raise AssertionError("단계가 없다: " + title)
    return m.group(0)


class ShortCallTextTest(unittest.TestCase):
    """`job.py` 는 bin/ 을 거쳐 PATH 의 명령으로 부른다. 긴 경로를 줄이려 지어낸 셸 변수가 zsh 에서 깨졌다."""

    def test_job_스킬은_PATH_의_job_py_를_부르고_못_찾을_때의_한_가지_모양을_둔다(self):
        text = read("skills/job/SKILL.md")
        self.assertIn("`bin/`", text)
        self.assertIn("PATH", text)
        self.assertIn('python3 "${CLAUDE_SKILL_DIR}/job.py"', text)
        self.assertIn("변수", text)  # 변수에 담지 않는다

    def test_스킬과_에이전트의_글은_스크립트를_스킬_폴더_경로로_부르지_않는다(self):
        found = []
        for rel in plugin_files():
            if not rel.endswith(".md"):
                continue
            for word in ("skills/job/job.py", "이 스킬 폴더의 `job.py`"):
                if word in read(rel):
                    found.append("%s: %s" % (rel, word))
        self.assertEqual(found, [])


class ReportTextTest(unittest.TestCase):
    """보고에 기록 전문을 다시 쓰지 않는다. PR 이 있으면 PR 에, 없으면 파일에 두고 가리킨다."""

    def test_보고는_전문을_다시_쓰지_않고_PR_의_기록이나_기록_파일을_가리킨다(self):
        report = step(read("skills/job/SKILL.md"), "보고")
        self.assertNotIn("출력을 그대로 붙이", report)
        self.assertIn("job.py show --full | gh pr comment", report)  # PR 을 연 뒤 바뀐 기록까지 담은 지금 기록
        self.assertIn("job.py show --save", report)
        self.assertIn("절대 경로", report)
        self.assertIn("한 줄", report)  # 기준마다 한 줄 요약

    def test_병합_단계는_check_와_CI_뒤_병합_명령_직전에_PR_이_열려_있을_때_기록_댓글을_단다(self):
        # 병합 뒤에 달면 이미 닫힌 PR 에 댓글이 붙는다. 리뷰 댓글처럼 PR 이 열려 있을 때 단다.
        merge = read("skills/job/stages/merge.md")
        steps = re.findall(r"^\d+\. .*$", merge, re.M)
        comment = [i for i, s in enumerate(steps) if "job.py show --full | gh pr comment" in s]
        merging = [i for i, s in enumerate(steps) if s.startswith("%d. 병합한다." % (i + 1))]
        checked = [i for i, s in enumerate(steps) if "`job.py check`" in s]
        merged = [i for i, s in enumerate(steps) if "job.py merged" in s]
        self.assertEqual(len(comment), 1, steps)
        self.assertEqual(len(merging), 1, steps)
        self.assertTrue(checked and merged, steps)
        self.assertLess(checked[0], comment[0])
        self.assertEqual(comment[0] + 1, merging[0])  # 병합 명령 바로 앞
        self.assertLess(merging[0], merged[0])
        self.assertIn("CI", steps[comment[0]])
        # 실패: 파일로 남기고 병합은 막지 않는다
        self.assertIn("job.py show --save", steps[comment[0]])
        self.assertIn("병합은 막지 않는다", steps[comment[0]])
        # 경계: 막혀 고친 뒤 다시 병합하기 직전에 최신 기록으로 한 번 더 단다
        self.assertIn("한 번 더 단다", steps[merging[0]])
        # 병합 뒤에는 PR 에 댓글을 달지 않는다
        self.assertNotIn("보고 단계에서 기록 전문으로 단다", merge)
        self.assertIn("댓글을 달지 않는다", steps[merged[0]])

    def test_보고_단계는_병합한_작업의_PR_에_댓글을_달지_않고_PR_까지만이면_단다(self):
        report = step(read("skills/job/SKILL.md"), "보고")
        self.assertIn("PR 까지만인 작업", report)
        self.assertIn("병합 전에 멈춘 작업", report)  # 병합 단계 3번에 닿지 않아 댓글이 없으니 보고 때 단다
        self.assertIn("병합한 작업은", report)
        self.assertIn("PR 에 댓글을 더 달지 않는다", report)
        self.assertIn("병합 커밋과 base 브랜치의 CI 결과", report)  # 댓글에 빠진 것은 보고에 담는다
        self.assertNotIn("병합 기록까지 이 댓글에 든다", report)

    def test_기록_댓글의_때를_말하는_다른_글도_병합_직전으로_맞춘다(self):
        for rel in ("skills/job/stages/pr.md", "skills/job/stages/evidence.md"):
            self.assertNotIn("보고 단계에서 다는 PR 의 기록 댓글", read(rel), rel)
            self.assertNotIn("보고 단계에서 PR 의 기록 댓글로 달 때만", read(rel), rel)
            self.assertIn("병합 직전", read(rel), rel)

    def test_증거_단계는_log_가_출력_끝을_늘_보인다고_하지_않는다(self):
        evidence = read("skills/job/stages/evidence.md")
        self.assertNotIn("끝 40줄만 보인다", evidence)
        self.assertIn("종료 코드가 0 이 아니면", evidence)

    def test_hardener_는_PR_이나_기록_파일에서_기록을_읽는다(self):
        hardener = read("agents/hardener.md")
        self.assertNotIn("`job.py show` 출력.", hardener)
        self.assertIn("기록 파일", hardener)


BODY_WORD = re.compile(r"본문|PR (body|description)", re.I)


def sentences(text):
    """글을 문장으로 나눈다. 줄바꿈과 문장 끝 마침표(., 。)에서 끊는다."""
    return [s for s in re.split(r"(?<=\.)\s+|(?<=。)|\n", text) if s.strip()]


def pastes_full_into_body(text):
    """PR 본문을 말하는 문장이 기록 전문(`show --full`)도 말하면 그 문장들. 전문을 본문에 붙이게 하는 글이다."""
    return [s for s in sentences(text) if BODY_WORD.search(s) and "--full" in s]


class PrBodyTextTest(unittest.TestCase):
    """PR 본문은 사람이 읽는 요약이다. 기록 전문을 붙였더니 본문이 13만 자가 되어 GitHub 한도(65,536자)에 걸렸다."""

    def setUp(self):
        self.pr = read("skills/job/stages/pr.md")
        self.body = re.search(r"^2\. .*?(?=^3\. )", self.pr, re.M | re.S).group(0)  # 본문을 정하는 2번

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

    def test_PR_단계는_명령_출력을_본문에_붙이지_않고_전문은_댓글로_돌린다(self):
        self.assertNotIn("show --full", self.pr)
        self.assertNotIn("내용째 붙인다", self.pr)
        self.assertIn("요약", self.body)
        self.assertIn("기록 댓글", self.body)

    def test_PR_본문에는_중요한_것만_요약해_둔다(self):
        for word in ("- 결과:", "중요한 것", "- 되돌릴 수 있는가:", "- AI 권장으로 정한 것:", "- 고치지 못한 것:", "- 완료 기준:",
                     "한 줄"):
            self.assertIn(word, self.body)

    def test_hardener_는_기록_파일을_받고_보고는_댓글이_실패하면_기록_파일을_가리킨다(self):
        # hardener 는 병합 뒤에 돌므로, 병합 기록까지 담은 `show --save` 의 파일을 받는다
        self.assertIn("기록 파일(`job.py show --save` 가 쓴 기록 전문)의 경로", read("agents/hardener.md"))
        self.assertIn("`job.py show --save` 로 기록 전문을 파일에 쓰고, `fade:hardener`", step(read("skills/job/SKILL.md"), "병합 뒤"))
        report = step(read("skills/job/SKILL.md"), "보고")
        self.assertNotIn("(PR 이 없으면 `show --save`", report)
        self.assertIn("댓글이 실패했으면 `show --save`", report)


class CommitTextTest(unittest.TestCase):
    """커밋은 끝에 한 번이 아니라 뜻이 갈리는 단계마다 나눈다. 세부는 커밋이 맡고 PR 본문은 요약한다."""

    def setUp(self):
        self.commit = section(read("skills/job/SKILL.md"), "커밋")

    def test_job_은_뜻이_갈리는_단계마다_커밋하고_메시지에_무엇을_왜를_쓴다(self):
        for word in ("실패하는 테스트", "구현", "막는 지적", "사소한 지적", "무엇을 왜"):
            self.assertIn(word, self.commit)

    def test_리뷰_뒤에는_고칠_때만_커밋하고_사소한_지적은_한_커밋으로_모은다(self):
        self.assertIn("고칠 것이 있을 때만 커밋", self.commit)
        self.assertIn("한 커밋", self.commit)  # review --minor 는 앞 리뷰 뒤의 커밋이 하나일 때만 받는다
        self.assertIn("review.md", self.commit)  # --minor 조건은 review.md 에만 둔다
        self.assertNotIn("--minor", self.commit)

    def test_병합_방식과_메시지_형식은_레포_규칙에_맡긴다(self):
        self.assertIn("레포의 규칙", self.commit)

    def test_테스트_먼저_단계는_실패하는_테스트만_따로_커밋한다(self):
        text = read("skills/job/stages/test-first.md")
        self.assertIn("테스트만 담아 커밋", text)
        self.assertIn("구현 커밋에 함께 담는다", text)  # 커밋 검사가 실패하는 테스트를 받지 않는 레포
        # 실패 이유를 읽은 뒤에 커밋한다. 문법 오류로 실패한 테스트를 커밋하지 않게
        self.assertLess(text.index("실패 출력의 끝을 읽는다"), text.index("테스트만 담아 커밋"))
        self.assertIn("사소한 지적", text)  # 사소한 지적의 테스트는 따로 커밋하지 않는다

    def test_리뷰_단계는_막는_지적마다_커밋을_나눈다(self):
        self.assertIn("지적마다 커밋", step(read("skills/job/stages/review.md"), "막는 지적만 고친다."))

    def test_PR_단계에서_몰아_커밋하지_않는다(self):
        self.assertNotIn("커밋하고 push", read("skills/job/stages/pr.md"))


class TakeConditionsTest(unittest.TestCase):
    """take 는 워커를 띄우는 방법을 정하지 않는다. 지금 환경이 주는 방법 가운데 조건을 모두 채우는 것으로 띄운다."""

    METHOD_WORDS = ("claude -p", "start_session", "세션 도구", "데스크톱 앱", "Remote Control", "보관 도구", "--permission-mode",
                    "use_worktree", "wake_when_done", ".claude/worktrees", "CLI (")
    CONDITIONS = ("자기 워크트리", "같은 환경", "사람 없이 끝까지", "끝을 안다", "말을 건다", "넘겨받는다")

    def setUp(self):
        self.text = read("skills/take/SKILL.md")

    def test_take_글에_특정_방법의_이름이_없다(self):
        for word in self.METHOD_WORDS:
            self.assertNotIn(word, self.text, word)

    def test_조건_표가_남아_있다(self):
        table = section(self.text, "워커 띄우기")
        for word in self.CONDITIONS:
            self.assertIn("| %s |" % word, table)

    def test_방법과_무관하게_지킬_것이_있다(self):
        body = section(self.text, "워커 띄우기")
        for word in ("환경이 주는 방법", "이미 떠 있는지", "실제로 무엇이 생겼는지", "등록부터 하고", "권한 검사를 끄는",
                     "스스로 깨어날 수 없으면", "한 대화를 두 곳에서", "도는 중인 워커에 기준을 더하는 메시지를 보내지 않는다"):
            self.assertIn(word, body, word)

    def test_조건을_못_채우는_방법을_대신_권하지_않는다(self):
        # 조건을 채울 방법이 없는 환경에서 리드가 「넘겨받는다」를 못 채우는 방법을 권하고 질문으로 끝냈다(PR 32 써 보기)
        self.assertIn("조건을 못 채우는 방법을 대신 권하지 않는다", section(self.text, "워커 띄우기"))

class EnvironmentWordsTest(unittest.TestCase):
    """job 의 글은 take 와 같은 원칙으로 특정 앱을 이름으로 부르지 않는다. 원격이 없는 레포의 갈래는 take 와 job 이 같다."""

    def test_job_의_PR_단계와_SKILL_에_특정_앱의_이름이_없다(self):
        for name in ("skills/job/SKILL.md", "skills/job/stages/pr.md"):
            for word in ("데스크톱 앱", "CLI 든", "앱이 답을", "(데스크톱"):
                self.assertNotIn(word, read(name), (name, word))

    def test_원격이_없는_레포는_워크트리에서_하고_PR_없이_base_에_반영한다(self):
        take, pr = read("skills/take/SKILL.md"), read("skills/job/stages/pr.md")
        self.assertNotIn("GitHub 원격이 없는 폴더면 그 폴더에서", take)
        self.assertIn("git 레포가 아닌 폴더", take)
        self.assertIn("원격이 없", pr)

    def test_tester_는_띄운_세션에_써_볼_레포를_알린다(self):
        self.assertIn("FADE_TRY_REPO=", read("agents/tester.md"))

    def test_README_는_지원하는_운영체제를_적는다(self):
        for name in READMES:
            self.assertIn("Windows", read(name), name)



class RepoWayTest(unittest.TestCase):
    """레포만의 방식이 있으면 워커가 판단해 따른다. 강제하는 검사나 찾아 읽는 단계는 두지 않는다."""

    def setUp(self):
        self.text = read("skills/job/SKILL.md")

    def test_레포의_방식을_따르되_기록은_job_py_로_남긴다(self):
        self.assertIn("레포만의 방식", self.text)
        self.assertIn("레포의 방식을 따른다", self.text)
        self.assertIn("기록은 `job.py` 로 남긴다", self.text)

    def test_레포의_설정과_규칙이_AI_권장보다_앞선다(self):
        self.assertIn("레포의 설정과 규칙(지침 파일, 훅, 권한, 승인 규칙)이 늘 AI 권장보다 앞선다", self.text)


def bullets(text, lead):
    """lead 가 든 줄 바로 아래의 `- ` 목록."""
    lines = text.splitlines()
    start = next(i for i, l in enumerate(lines) if lead in l)
    out = []
    for line in lines[start + 1:]:
        if not line.startswith("- "):
            break
        out.append(line)
    return out


class StopTextTest(unittest.TestCase):
    """job 이 멈추는 때는 정해진 것뿐이고, 멈춤과 재개는 질문 하나로 한다. 그 밖의 결정은 권장안으로 진행하고 기록한다."""

    def setUp(self):
        self.text = read("skills/job/SKILL.md")
        self.stop = section(self.text, "결정과 멈춤")

    def test_멈추는_때는_일곱_가지뿐이다(self):
        cases = bullets(self.stop, "멈추는 때는 아래뿐이다")
        for word in ("보안 문제", "권장안을 가를 수 없는", "되돌릴 수 없다", "권한", "써 볼 수 없", "레포 규칙", "두 번 고쳐도"):
            self.assertTrue(any(word in c for c in cases), (word, cases))
        self.assertEqual(len(cases), 7, cases)

    def test_멈출_때는_질문으로_남기고_답을_받으면_같은_세션이_이어_간다(self):
        for word in ("job.py ask --stop", "job.py answered", "답대로 이어 간다"):
            self.assertIn(word, self.stop, word)

    def test_권장안으로_진행하고_PR_본문에_기록한다(self):
        self.assertIn("권장안", self.stop)
        self.assertIn("PR 본문", self.stop)

    def test_거절하는_답이면_병합하지_않는다(self):
        self.assertIn("병합하지 않는다", self.stop)

    def test_레포가_병합에_사람_승인을_요구하면_답으로_채워지지_않는다(self):
        self.assertIn("answered 로는 채워지지 않", self.text)

    def test_병합_뒤_hardener_를_돌리고_이슈를_남기되_워크트리는_지우지_않는다(self):
        after = step(self.text, "병합 뒤")
        for word in ("`fade:hardener`", "이슈", "댓글", "새 이슈", "지우지 않는다"):
            self.assertIn(word, after, word)

    def test_써_볼_수_없으면_사람에게_묻고_답을_써_보기로_남긴다(self):
        for name in ("skills/job/SKILL.md", "skills/try/SKILL.md"):
            self.assertIn("--from=", read(name), name)


class DecisionRecordTest(unittest.TestCase):
    """결정 기록의 정본은 PR 본문이다. PR 뒤의 결정도 댓글이 아니라 본문을 고친다."""

    def test_PR_본문_틀에_AI_권장으로_정한_것이_있고_뒤의_결정은_본문을_고친다(self):
        pr = read("skills/job/stages/pr.md")
        self.assertIn("- AI 권장으로 정한 것:", pr)
        self.assertNotIn("고른 것과 이유", pr)
        self.assertIn("gh pr edit", pr)
        self.assertIn("댓글이 아니라 본문", pr)

    def test_job_밖에서도_쓰는_스킬은_PR_이_없으면_보고에_기록한다(self):
        for name in ("debug", "harden", "try"):
            text = read("skills/%s/SKILL.md" % name)
            self.assertIn("권장안", text, name)
            self.assertIn("PR 이 없으면 보고에", text, name)


class GrillTextTest(unittest.TestCase):
    """grill 은 권장 답을 보여 주되 채택하지 않고 끝까지 묻는다. 묻기를 마치기 전에 놓친 결정을 다시 훑는다."""

    def setUp(self):
        self.text = read("skills/grill/SKILL.md")

    def test_권장_답을_바로_채택하지_않고_모든_항목을_묻는다(self):
        self.assertIn("권장 답", self.text)
        self.assertIn("바로 채택하지 않는다", self.text)
        self.assertNotIn("응\" 한마디로 권장 답이 채택되게", self.text)

    def test_마치기_전에_놓친_결정을_다시_훑는다(self):
        self.assertIn("**다시 훑는다.**", self.text)


class TakeLaunchTest(unittest.TestCase):
    """take 는 계획서를 워커에 넘겨 띄운다. 띄운 뒤의 일(써 보기, 병합, hardener, 대조, 정리)은 job 이 한다."""

    def setUp(self):
        self.text = read("skills/take/SKILL.md")

    def first_directive(self):
        body = section(self.text, "워커 띄우기")
        m = re.search(r"첫 지시문은 아래뿐이다.*?```markdown\n(.*?)```", body, re.S)
        self.assertIsNotNone(m)
        return m.group(1)

    def test_첫_지시문에_사용자_칸이_없다(self):
        first = self.first_directive()
        self.assertTrue(first.startswith("fade:job 스킬로 아래 계획서를 수행한다\n"), first)
        self.assertNotIn("사용자:", first)

    def test_띄우기_전에_확인_요구_검사를_돌리고_걸리면_알리고_답을_받는다(self):
        check = section(self.text, "띄우기 전 확인 요구 검사")
        self.assertIn("job.py hooks <레포> <경로>", check)
        for word in ("승인 창", "거부", "띄우기 전에", "범위를 바꿀지"):
            self.assertIn(word, check, word)

    def test_사용자_결정이_필요한_빈칸은_grill_로_묻는다(self):
        self.assertIn("grill", section(self.text, "계획서 빈칸 검사"))

    def test_띄운_뒤의_일은_job_이_한다(self):
        for word in ("완료 판단", "### 정리", "fade:hardener", "git worktree remove", "job.py tried", "job.py scope"):
            self.assertNotIn(word, self.text, word)
        self.assertIn("take 없이도", self.text)


def fenced(text, lead):
    """lead 가 든 줄 아래 첫 코드 블록(``` 또는 ````)의 안."""
    m = re.search(re.escape(lead) + r".*?\n(`{3,})\w*\n(.*?)\n\1\n", text, re.S)
    if not m:
        raise AssertionError("블록이 없다: " + lead)
    return m.group(2)


PLAN_FIRST_LINE = "fade:job 스킬로 아래 계획서를 수행한다"


class TakeIntakeTest(unittest.TestCase):
    """take 의 접수: 입력을 끝까지 읽고 영향 레포마다 이슈를 하나씩 만든다. 없는 사실은 지어내지 않고 열린 질문에 적는다."""

    def setUp(self):
        self.text = read("skills/take/SKILL.md")
        self.intake = section(self.text, "1. 접수")

    def test_이슈_본문_모양에_다음_단계가_찾는_제목이_모두_있다(self):
        body = fenced(self.text, "### 이슈 본문 모양")  # 블록 안의 ## 제목이 section() 을 끊는다
        lines = body.splitlines()
        self.assertTrue(lines[0].startswith("원본: "), lines[0])
        self.assertTrue(lines[1].startswith("연결: ") and "(앵커: " in lines[1], lines[1])
        heads = [l for l in lines if l.startswith("## ")]
        self.assertEqual(heads, ["## 사용자 시나리오", "## 의도", "## 완료 기준 초안", "## 재현 방법과 영향", "## 열린 질문"])
        self.assertIn("정상 / 경계 / 실패 / 빈 값", body)
        self.assertIn("권장 답", body)

    def test_정상_레포마다_이슈를_하나씩_만들고_하나면_그것이_앵커다(self):
        for word in ("끝까지 읽", "영향 레포마다 이슈를 하나씩", "gh issue create", "하나면 그 이슈가 앵커"):
            self.assertIn(word, self.intake, word)

    def test_경계_같은_일의_열린_이슈는_새로_만들지_않고_둘_이상이면_서로_링크하고_앵커를_정한다(self):
        for word in ("같은 일을 다루는 열린 이슈", "그 이슈를 쓴다", "서로 링크", "변경을 일으키는 레포의 이슈", "덮어쓰지 않는다"):
            self.assertIn(word, self.intake, word)

    def test_실패_열지_못한_링크와_불확실한_레포는_지어내지_않고_열린_질문에_적는다(self):
        for word in ("열지 못한 링크", "지어내지 않", "영향 레포가 불확실", "열린 질문에 적는다"):
            self.assertIn(word, self.intake, word)

    def test_빈_값_입력이_비었거나_바꿀_것이_없으면_이슈를_만들지_않는다(self):
        self.assertIn("입력이 비었거나 바꿀 것이 없으면 이슈를 만들지 않", self.intake)


class TakePlanTest(unittest.TestCase):
    """take 의 갈림: 코드는 읽기만 하고 레포별 목표, 순서, 완료 기준을 정한다. 물을 것이 남으면 대화와 앵커 이슈 양쪽에 남기고 멈춘다."""

    def setUp(self):
        self.text = read("skills/take/SKILL.md")
        self.plan = section(self.text, "2. 갈림")

    def test_정상_코드는_읽기만_하고_레포마다_PR_하나의_목표와_순서와_완료_기준을_정한다(self):
        for word in ("읽기만", "PR 하나", "순서", "완료 기준", "바로 계획서를 쓴다"):
            self.assertIn(word, self.plan, word)

    def test_결정이_필요하면_grill_로_묻고_남으면_앵커_이슈_댓글에도_남기고_턴을_끝낸다(self):
        for word in ("grill", "앵커 이슈 댓글", "턴을 끝낸다", "이슈 댓글로 오든"):
            self.assertIn(word, self.plan, word)

    def test_경계_계획서가_그대로_들어오면_접수와_갈림을_건너뛴다(self):
        self.assertIn("첫 줄이 「%s」" % PLAN_FIRST_LINE, self.text)
        self.assertIn("접수와 갈림을 건너뛰고", self.text)

    def test_빈_값_정할_것이_없으면_계획서를_쓰지_않고_근거를_남긴다(self):
        self.assertIn("정할 것이 없으면", self.plan)

    def test_실행_계획_댓글에_레포마다_계획서가_있고_이슈가_실행_계획보다_앞이다(self):
        comment = fenced(self.text, "### 실행 계획 댓글 모양")
        self.assertTrue(comment.startswith("# 실행 계획: "), comment[:40])
        self.assertIn("| 순서 | 레포 | 이슈 | 기대는 것 |", comment)
        self.assertIn("## 레포: ", comment)
        plan = fenced(comment + "\n", "## 레포: ")  # 안쪽 블록이 바깥 블록의 끝에 붙어 있다
        self.assertTrue(plan.startswith(PLAN_FIRST_LINE + "\n"), plan[:40])
        special = next(l for l in plan.splitlines() if l.startswith("- 특이사항:"))
        self.assertLess(special.index("이슈: "), special.index("실행 계획: "))

    def test_계획서_첫_줄은_job_이_받는_문장과_같다(self):
        self.assertIn(PLAN_FIRST_LINE, read("skills/job/SKILL.md"))


class TakeOrderTest(unittest.TestCase):
    def test_다른_레포의_병합에_기대는_레포는_그_병합_뒤에_띄우고_보고를_옮긴다(self):
        text = read("skills/take/SKILL.md")
        self.assertIn("기대는 레포는 그 병합 뒤에 띄운다", section(text, "3. 띄우기"))
        self.assertIn("보고 전문을 읽고", text)


class CrossCheckTest(unittest.TestCase):
    """여러 레포 작업의 대조는 마지막으로 병합한 job 이 앵커 이슈에 단다."""

    def setUp(self):
        self.job = read("skills/job/SKILL.md")
        self.text = read("skills/job/stages/crosscheck.md")

    def test_job_의_단계가_가리키는_단계_문서가_모두_있다(self):
        for rel in re.findall(r"`(stages/[\w-]+\.md)`", self.job):
            self.assertTrue(os.path.isfile(os.path.join(ROOT, "skills", "job", rel)), rel)
        self.assertIn("`stages/crosscheck.md`", step(self.job, "대조"))
        self.assertLess(self.job.index("**병합 뒤**"), self.job.index("**대조**"))
        self.assertLess(self.job.index("**대조**"), self.job.index("**보고**"))

    def test_take_는_실행_계획_댓글_주소를_계획서에_채우고_계획서를_고치면_새_댓글을_단다(self):
        take = read("skills/take/SKILL.md")
        self.assertIn("찍힌 댓글 주소를 계획서들의 「실행 계획:」에 채워", take)
        self.assertIn("계획서를 고쳤으면 2. 갈림의 6번대로 새 실행 계획 댓글", section(take, "계획서 빈칸 검사"))

    def test_take_가_쓰는_제목을_그대로_찾는다(self):
        self.assertIn("# 실행 계획:", self.text)
        self.assertIn("# 대조:", self.text)
        self.assertIn("# 대조:", read("skills/take/SKILL.md"))

    def test_정상_마지막_병합이면_레포마다_판정해_앵커에_댓글을_단다(self):
        for word in ("모두 병합", "레포마다", "충족", "앵커 이슈", "근거"):
            self.assertIn(word, self.text, word)

    def test_경계_아직_병합되지_않은_레포가_있으면_아무것도_하지_않는다(self):
        self.assertIn("아무것도 하지 않는다", self.text)

    def test_실패_미달이어도_되돌리지_않고_댓글과_보고에_적는다(self):
        self.assertIn("미달", self.text)
        self.assertIn("되돌리지 않", self.text)
        self.assertIn("보고에", self.text)

    def test_빈_값_레포가_하나면_대조하지_않는다(self):
        self.assertIn("레포가 하나", self.text)

    def test_PR_본문이_그_레포_이슈를_가리켜_대조가_PR_을_찾는다(self):
        self.assertIn("- 이슈:", read("skills/job/stages/pr.md"))
        self.assertIn("gh pr list", self.text)


class TesterEnvTest(unittest.TestCase):
    def test_tester_는_운영에_붙지_않고_테스트_계정만_쓴다(self):
        text = read("agents/tester.md")
        for word in ("운영 환경", "운영 DB", "테스트 계정", "못 한 것"):
            self.assertIn(word, text, word)
        self.assertIn("시드", text)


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
