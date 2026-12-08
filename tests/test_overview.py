"""README 의 한눈에 보기 그림과 docs/overview.html 이 지켜야 하는 것."""
import glob
import json
import os
import re
import subprocess
import unittest

from helpers import ROOT

# 절 제목: (README, 앞 절, 그림 절)
SECTIONS = (("README.md", "어디서 쓰나", "한눈에 보기"), ("README.en.md", "Where it is used", "Overview"))
MERMAID = re.compile(r"^```mermaid\n(.*?)^```$", re.M | re.S)
# GitHub 은 라이트와 다크 테마에서 같은 mermaid 를 그린다. 색을 박으면 한쪽 테마에서 글자가 묻힌다
# 그림 맨 앞의 YAML 머리말(--- config: ... ---)로도 테마를 박을 수 있다
COLOR = re.compile(r"^\s*(style|classDef|linkStyle|class)\s|:::|%%\{\s*init|\A\s*---\s*$", re.M)


def read(rel):
    with open(os.path.join(ROOT, rel), encoding="utf-8") as f:
        return f.read()


def headings(text):
    return re.findall(r"^## (.+)$", text, re.M)


def body(text, title):
    m = re.search(r"^## %s\n(.*?)(?=^## |\Z)" % re.escape(title), text, re.M | re.S)
    if not m:
        raise AssertionError("절이 없다: " + title)
    return m.group(1)


def colors(mermaid):
    return COLOR.findall(mermaid)


class OverviewSectionTest(unittest.TestCase):
    def test_그림_절은_어디서_쓰나_바로_다음에_있다(self):
        for name, before, title in SECTIONS:
            h = headings(read(name))
            self.assertIn(title, h, name)
            self.assertEqual(h.index(title), h.index(before) + 1, name)

    def test_그림_절은_mermaid_하나와_overview_html_을_가리키는_줄을_담는다(self):
        for name, _, title in SECTIONS:
            text = body(read(name), title)
            self.assertEqual(len(MERMAID.findall(text)), 1, name)
            self.assertIn("docs/overview.html", text, name)

    def test_그림_절에는_그림과_설명_두세_줄만_있다(self):
        # job 단계나 멈추는 때 목록은 정본이 skills/job/SKILL.md 다. 여기에 옮겨 적으면 둘이 어긋난다
        for name, _, title in SECTIONS:
            prose = [l for l in MERMAID.sub("", body(read(name), title)).splitlines() if l.strip()]
            self.assertLessEqual(len(prose), 3, name)
            self.assertFalse([l for l in prose if re.match(r"\s*([-*]|\d+\.)\s", l)], name)

    def test_그림은_세로로_흐르고_워커는_상자_하나다(self):
        # 가로 한 줄은 GitHub 본문 폭에 맞춰 줄어 글자를 읽을 수 없었다. 세로로 두되 워커를 둘로 그리면
        # 화살표가 여덟 개로 엉켜 길어진다. 워커는 양옆에 세로줄을 더한 상자([[...]]) 하나에 레포마다 하나라고 적는다
        for name, _, title in SECTIONS:
            text = body(read(name), title)
            graph = MERMAID.findall(text)[0]
            self.assertRegex(graph, r"\A\s*(flowchart|graph) (TD|TB)[ \t]*\n", name)
            self.assertEqual(len(re.findall(r"\[\[", graph)), 1, name)
            prose = MERMAID.sub("", text)
            self.assertRegex(prose, r"(?i)위 묶음|upper group", name)
            self.assertRegex(prose, r"(?i)아래 묶음|lower group", name)
            self.assertNotRegex(prose, r"(?i)왼쪽 묶음|오른쪽 묶음|left group|right group", name)

    def test_그림은_글과_구조를_묶음으로_가른다(self):
        for name, _, title in SECTIONS:
            graph = MERMAID.findall(body(read(name), title))[0]
            self.assertGreaterEqual(len(re.findall(r"^\s*subgraph\s", graph, re.M)), 2, name)

    def test_그림에_색을_박지_않는다(self):
        for name, _, title in SECTIONS:
            graph = MERMAID.findall(body(read(name), title))[0]
            self.assertEqual(colors(graph), [], name)

    def test_색_검사가_색_지정을_잡는다(self):
        for line in ("style A fill:#f00", "  classDef skill fill:#eee", "linkStyle 0 stroke:red",
                     "class A skill", "A:::skill --> B", "%%{init: {'theme': 'dark'}}%%", "%%{ init: {} }%%",
                     "---\nconfig:\n  theme: dark\n---\nflowchart TD"):
            self.assertTrue(colors(line), line)
        for line in ("subgraph 글", "A --> B", "lead[리드 세션 take]", "%% 주석"):
            self.assertFalse(colors(line), line)


class OverviewPageTest(unittest.TestCase):
    """글꼴 파일을 레포에 두면 플러그인을 깔 때마다 함께 받고 라이선스 파일도 둬야 한다."""

    def test_설명_페이지가_있고_글꼴을_싣지_않는다(self):
        page = read("docs/overview.html")
        self.assertTrue(page.lower().startswith("<!doctype html>"))
        self.assertNotIn("@font-face", page)

    def test_레포에_woff2_가_없다(self):
        # -z 가 아니면 한글 경로가 따옴표로 감싸여 나와 확장자 비교를 빠져나간다
        tracked = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, text=True,
                                 check=True).stdout.split("\0")
        self.assertEqual([p for p in tracked if p.lower().endswith(".woff2")], [])


# 페이지 글의 우리말 수 낱말
NUMBER_WORDS = {"하나": 1, "둘": 2, "셋": 3, "넷": 4, "다섯": 5, "여섯": 6, "일곱": 7, "여덟": 8, "아홉": 9, "열": 10}


def section(page, sid):
    m = re.search(r'<section aria-labelledby="%s">(.*?)</section>' % re.escape(sid), page, re.S)
    if not m:
        raise AssertionError("절이 없다: " + sid)
    return m.group(1)


def groups(sec):
    """절 안의 묶음마다 (이름표, 줄 이름 목록)."""
    parts = re.split(r'<div class="hook-group">', sec)[1:]
    return [(re.search(r'<span class="label">(.*?)</span>', g).group(1),
             re.findall(r'<span class="name">(.*?)</span>', g)) for g in parts]


def counts(page):
    """머리 구성 칸마다 이름표: (숫자, 칸 안의 code 이름 목록)."""
    box = re.search(r'<div class="counts"[^>]*>(.*?)</div>', page, re.S).group(1)
    out = {}
    for n, rest in re.findall(r'<span class="count"><b>(\d+)</b>(.*?)</span>', box, re.S):
        label = re.split(r"<", rest, 1)[0].strip()
        out[label] = (int(n), re.findall(r"<code>(.*?)</code>", rest))
    return out


def actual_skills():
    return sorted(os.path.basename(os.path.dirname(p)) for p in glob.glob(os.path.join(ROOT, "skills", "*", "SKILL.md")))


def actual_agents():
    return sorted(os.path.splitext(os.path.basename(p))[0] for p in glob.glob(os.path.join(ROOT, "agents", "*.md")))


def actual_hooks():
    data = json.loads(read("hooks/hooks.json"))
    cmds = [h["command"] for entries in data["hooks"].values() for e in entries for h in e["hooks"]]
    return sorted(re.search(r"hooks/(\w+)\.py", c).group(1) for c in cmds)


def actual_scripts():
    # 추적하는 파일만 센다. .DS_Store 나 __pycache__ 가 생겨도 입구가 늘지 않는다
    out = subprocess.run(["git", "ls-files", "-z", "bin"], cwd=ROOT, capture_output=True, text=True,
                         check=True).stdout
    return sorted(os.path.basename(p) for p in out.split("\0") if p)


class OverviewCountsTest(unittest.TestCase):
    """머리의 구성 숫자와 목록을 실제 구성에서 세어 견준다. 구성이 바뀌면 페이지를 함께 고쳐야 통과한다."""

    def setUp(self):
        self.page = read("docs/overview.html")
        self.counts = counts(self.page)

    def test_머리_칸은_스킬_에이전트_훅_스크립트_넷이다(self):
        self.assertEqual(sorted(self.counts), sorted(["스킬", "에이전트", "훅", "스크립트"]))

    def test_스킬_숫자가_skills_의_스킬_폴더_수와_같다(self):
        self.assertEqual(self.counts["스킬"][0], len(actual_skills()))

    def test_에이전트_숫자가_agents_의_md_수와_같다(self):
        self.assertEqual(self.counts["에이전트"][0], len(actual_agents()))

    def test_훅_숫자가_hooks_json_에_등록된_훅_수와_같다(self):
        self.assertEqual(self.counts["훅"][0], len(actual_hooks()))

    def test_스크립트_칸의_숫자와_이름이_bin_의_입구와_같다(self):
        n, names = self.counts["스크립트"]
        self.assertEqual(n, len(actual_scripts()))
        self.assertEqual(sorted(names), actual_scripts())

    def test_훅_절의_두_묶음_수가_글과_같고_합치면_등록된_훅과_같다(self):
        sec = section(self.page, "s-hooks")
        lead = re.search(r'<div class="sec-head">.*?<p>(.*?)</p>', sec, re.S).group(1)
        # 낱말 첫머리의 수 낱말만 잡는다(「배열은」의 「열」은 아니다). 받침이 없는 「하나」 뒤에는 「는」이 붙는다
        said = [NUMBER_WORDS[w] for w in re.findall(r"(?<!\w)(%s)[은는]" % "|".join(NUMBER_WORDS), lead)]
        rows = [names for _, names in groups(sec)]
        self.assertEqual(said, [len(r) for r in rows])
        self.assertEqual(sorted(n for r in rows for n in r), actual_hooks())

    def test_스킬_목록이_실제_스킬과_같다(self):
        ref = dict(groups(section(self.page, "s-ref")))
        self.assertEqual(sorted(ref["스킬"]), actual_skills())

    def test_에이전트_목록이_실제_에이전트와_같다(self):
        ref = dict(groups(section(self.page, "s-ref")))
        agents = [names for label, names in ref.items() if label.startswith("에이전트")]
        self.assertEqual(len(agents), 1)
        self.assertEqual(sorted(agents[0]), actual_agents())


if __name__ == "__main__":
    unittest.main()
