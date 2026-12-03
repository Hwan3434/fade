"""README 의 한눈에 보기 그림과 docs/overview.html 이 지켜야 하는 것."""
import os
import re
import subprocess
import unittest

from helpers import ROOT

# 절 제목: (README, 앞 절, 그림 절)
SECTIONS = (("README.md", "어디서 쓰나", "한눈에 보기"), ("README.en.md", "Where it is used", "Overview"))
MERMAID = re.compile(r"^```mermaid\n(.*?)^```$", re.M | re.S)
# GitHub 은 라이트와 다크 테마에서 같은 mermaid 를 그린다. 색을 박으면 한쪽 테마에서 글자가 묻힌다
COLOR = re.compile(r"^\s*(style|classDef|linkStyle|class)\s|:::|%%\{\s*init", re.M)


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
                     "class A skill", "A:::skill --> B", "%%{init: {'theme': 'dark'}}%%", "%%{ init: {} }%%"):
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
        tracked = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True,
                                 check=True).stdout.split("\n")
        self.assertEqual([p for p in tracked if p.endswith(".woff2")], [])


if __name__ == "__main__":
    unittest.main()
