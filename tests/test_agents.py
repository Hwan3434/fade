"""플러그인 에이전트 정의와 훅 등록을 본다. 에이전트의 도구 목록이 「읽기만」「고치지 않음」을 강제하는 장치다."""
import glob
import json
import os
import re
import sys
import unittest

from helpers import AGENTS, ROOT


def frontmatter(path):
    """맨 앞 --- 사이의 `키: 값` 줄. CI 에는 yaml 이 없어 직접 읽는다."""
    with open(path, encoding="utf-8") as f:
        text = f.read()
    m = re.match(r"---\n(.*?)\n---\n", text, re.S)
    if not m:
        raise AssertionError("frontmatter 가 없다: " + path)
    out = {}
    for line in m.group(1).splitlines():
        key, _, value = line.partition(":")
        out[key.strip()] = value.strip().strip('"')
    return out, text[m.end():]


def tool_set(value):
    return {t.strip() for t in value.split(",") if t.strip()}


class AgentsTest(unittest.TestCase):
    def agent(self, name):
        meta, body = frontmatter(os.path.join(AGENTS, name + ".md"))
        self.assertEqual(meta.get("name"), name)
        self.assertTrue(meta.get("description"), name)
        self.assertTrue(body.strip(), name)
        return meta, body

    def test_모델을_정한_에이전트가_없다(self):
        # 모델은 쓰는 사람이 고른다. 에이전트가 정하면 본체 모델을 무시한다
        models = {os.path.basename(p): frontmatter(p)[0].get("model") for p in glob.glob(os.path.join(AGENTS, "*.md"))}
        self.assertEqual({name: model for name, model in models.items() if model}, {})

    def test_reviewer_는_읽기_도구만_가진다(self):
        meta, _ = self.agent("reviewer")
        self.assertEqual(tool_set(meta["tools"]), {"Read", "Grep", "Glob"})

    def test_bug_reviewer_는_읽기_도구만_가진다(self):
        meta, _ = self.agent("bug-reviewer")
        self.assertEqual(tool_set(meta["tools"]), {"Read", "Grep", "Glob"})

    def test_tester_는_편집_도구가_없다(self):
        meta, _ = self.agent("tester")
        self.assertNotIn("tools", meta)  # 브라우저·시뮬레이터 도구를 물려받아야 써 볼 수 있다
        self.assertTrue({"Edit", "Write", "NotebookEdit"} <= tool_set(meta["disallowedTools"]))

    def test_에이전트는_사람마다_다른_값을_담지_않는다(self):
        for path in glob.glob(os.path.join(AGENTS, "*.md")):
            text = open(path, encoding="utf-8").read()
            for word in ("--squash", "--rebase", "squash", "feat/", "fix/", "/Users/"):
                self.assertNotIn(word, text, path)

    def test_에이전트가_가리키는_플러그인_파일이_있다(self):
        for path in glob.glob(os.path.join(AGENTS, "*.md")):
            for rel in re.findall(r"\$\{CLAUDE_PLUGIN_ROOT\}/([\w./-]+)", open(path, encoding="utf-8").read()):
                self.assertTrue(os.path.isfile(os.path.join(ROOT, rel)), path + " → " + rel)


class HooksTest(unittest.TestCase):
    def test_남는_훅_넷이_제_사건과_도구에_등록되어_있다(self):
        with open(os.path.join(ROOT, "hooks", "hooks.json"), encoding="utf-8") as f:
            hooks = json.load(f)["hooks"]
        found = {event: [(entry.get("matcher"), [h["command"] for h in entry["hooks"] if h["type"] == "command"])
                         for entry in entries] for event, entries in hooks.items()}
        run = 'python3 -I "${CLAUDE_PLUGIN_ROOT}/hooks/%s.py"'
        self.assertEqual(found, {
            "PreToolUse": [("Bash", [run % "merge_gate", run % "destructive_gate"])],
            "PostToolUse": [("Agent|SubagentHandback", [run % "agent_report"])],
            "PermissionRequest": [(None, [run % "permission_gate"])],  # matcher 가 없어 모든 도구의 승인 창에 걸린다
        })
        # .DS_Store 나 편집기의 임시 파일은 세지 않는다
        self.assertEqual(sorted(n for n in os.listdir(os.path.join(ROOT, "hooks")) if n.endswith((".py", ".json"))),
                         ["agent_report.py", "destructive_gate.py", "hooks.json", "merge_gate.py", "permission_gate.py"])
        gone = ("review_gate", "ask_gate", "stash_gate", "stdin_gate")
        self.assertEqual([n for n in os.listdir(os.path.join(ROOT, "tests")) if any(g in n for g in gone)], [])

if __name__ == "__main__":
    unittest.main()
