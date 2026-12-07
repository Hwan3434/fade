import glob
import json
import os
import unittest

from helpers import ROOT, commit_and_switch, git_repo, hook, job

AGENT_REPORT = os.path.join(ROOT, "hooks", "agent_report.py")
REPORT = "판정: 막는 지적 1건\n\n- hooks/x.py:12 빈 입력에서 죽는다\n  끝 줄에 줄바꿈 없음"


class AgentReportTest(unittest.TestCase):
    def setUp(self):
        self.repo = git_repo()
        self.addCleanup(self.repo.cleanup)
        self.cwd = self.repo.name

    def send(self, payload, crash=False):
        """훅을 부른다. 어느 경우에도 stdout 은 비어 있어야 한다. 한글이 \\u 꼴이 아닌 글자 그대로 들어가게 보낸다."""
        r = hook(AGENT_REPORT, payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False),
                 crash=crash)
        self.assertEqual(r.stdout, "")
        return r

    # 실제로 본 꼴(Claude Code 2.1.332): 에이전트가 SubagentHandback 으로 보고를 넘길 때의 PostToolUse.
    # cwd 는 에이전트를 띄운 세션의 폴더다
    def handback(self, agent="fade:reviewer", agent_id="a1b2c3", text=REPORT):
        payload = {"hook_event_name": "PostToolUse", "tool_name": "SubagentHandback", "cwd": self.cwd,
                   "agent_id": agent_id, "tool_input": {"message": text},
                   "tool_response": {"success": True, "message": "Report delivered to your caller."},
                   "tool_use_id": "toolu_01"}
        if agent is not None:
            payload["agent_type"] = agent
        return self.send(payload)

    # 문서에만 있고 실제로 보지는 못한 꼴: 앞에서 돈 에이전트가 끝나 Agent 도구가 보고를 돌려줄 때의 PostToolUse
    def completed(self, agent="fade:tester", agent_id="d4e5f6", texts=(REPORT,), caller=None):
        payload = {"hook_event_name": "PostToolUse", "tool_name": "Agent", "cwd": self.cwd,
                   "tool_input": {"description": "써 보기", "prompt": "써 본다", "subagent_type": agent},
                   "tool_response": {"status": "completed", "agentId": agent_id,
                                     "content": [{"type": "text", "text": t} for t in texts]},
                   "tool_use_id": "toolu_02"}
        if caller:
            payload["agent_type"] = caller
        return self.send(payload)

    def saved(self):
        """작업 폴더들에 남은 보고 파일들의 {이름: 내용}. 보고 폴더가 하나도 없으면 None."""
        folders = glob.glob(os.path.join(self.cwd, ".git", "fade-jobs", "*", "agent-reports"))
        if not folders:
            return None
        found = {}
        for folder in folders:
            for name in os.listdir(folder):
                with open(os.path.join(folder, name), encoding="utf-8", newline="") as f:
                    found[name] = f.read()
        return found

    def test_넘긴_보고를_글자_그대로_남긴다(self):
        job(self.cwd, "start", "--base=main", "작업")
        self.handback()
        self.assertEqual(self.saved(), {"01-reviewer-a1b2c3.md": REPORT})

    def test_보고에_든_토큰은_가리고_나머지는_글자_그대로_남긴다(self):
        job(self.cwd, "start", "--base=main", "작업")
        seen = "\n응답 헤더: Authorization: Bearer %s\ntoken=%s"
        self.handback(text=REPORT + seen % ("abcDEF0123456789ghij", "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJ4In0.c2ln"))
        self.assertEqual(self.saved(), {"01-reviewer-a1b2c3.md": REPORT + seen % ("[토큰 가림]", "[토큰 가림]")})

    def test_Agent_완료는_text_조각을_이어_남긴다(self):
        job(self.cwd, "start", "--base=main", "작업")
        texts = ("시나리오 1: 통과", "시나리오 2: 실패\n기대값 3, 실제값 4")
        self.completed(texts=texts)
        self.assertEqual(self.saved(), {"01-tester-d4e5f6.md": "\n\n".join(texts)})

    def test_Agent_완료의_text_가_아닌_조각은_담지_않는다(self):
        job(self.cwd, "start", "--base=main", "작업")
        self.send({"hook_event_name": "PostToolUse", "tool_name": "Agent", "cwd": self.cwd,
                   "tool_input": {"subagent_type": "fade:bug-reviewer"},
                   "tool_response": {"status": "completed", "agentId": "b9",
                                     "content": [{"type": "image", "source": {}}, {"type": "text", "text": "버그 없음"}]}})
        self.assertEqual(self.saved(), {"01-bug-reviewer-b9.md": "버그 없음"})

    def test_아직_끝나지_않은_Agent_호출은_남기지_않는다(self):
        job(self.cwd, "start", "--base=main", "작업")
        # 실제로 본 꼴(Claude Code 2.1.332): 뒤에서 도는 에이전트를 띄운 직후의 PostToolUse
        self.send({"hook_event_name": "PostToolUse", "tool_name": "Agent", "cwd": self.cwd,
                   "tool_input": {"description": "리뷰", "prompt": "본다", "subagent_type": "fade:reviewer"},
                   "tool_response": {"isAsync": True, "status": "async_launched", "agentId": "a1b2c3",
                                     "description": "리뷰", "prompt": "본다",
                                     "content": [{"type": "text", "text": "띄웠다"}]}, "tool_use_id": "toolu_03"})
        self.assertIsNone(self.saved())

    def test_다른_에이전트의_보고는_남기지_않는다(self):
        job(self.cwd, "start", "--base=main", "작업")
        for agent in ("fade:hardener", "Explore", "reviewer", "fade:reviewer2", None):
            self.handback(agent=agent)
            self.completed(agent=agent)
        self.assertIsNone(self.saved())

    def test_테스터가_띄운_다른_에이전트의_완료를_테스터의_보고로_남기지_않는다(self):
        job(self.cwd, "start", "--base=main", "작업")
        self.completed(agent="Explore", caller="fade:tester")
        self.assertIsNone(self.saved())

    def test_job_기록이_없으면_남기지_않는다(self):
        self.handback()
        self.completed()
        self.assertIsNone(self.saved())

    def test_병합이_기록되지_않은_작업은_다른_브랜치로_옮겨도_남긴다(self):
        job(self.cwd, "start", "--base=main", "작업")
        commit_and_switch(self.cwd, "other")
        self.handback()
        self.assertEqual(self.saved(), {"01-reviewer-a1b2c3.md": REPORT})

    def test_병합이_기록된_작업은_다른_브랜치에서_남기지_않는다(self):
        job(self.cwd, "start", "--base=main", "작업")
        job(self.cwd, "merged", "abc1234")
        commit_and_switch(self.cwd, "other")
        self.handback()
        self.assertIsNone(self.saved())

    def test_넘긴_보고를_남긴_에이전트의_Agent_완료는_또_남기지_않는다(self):
        job(self.cwd, "start", "--base=main", "작업")
        self.handback(agent="fade:tester", agent_id="d4e5f6")
        self.completed(agent="fade:tester", agent_id="d4e5f6", texts=("보고를 넘겼다.",))
        self.assertEqual(self.saved(), {"01-tester-d4e5f6.md": REPORT})

    def test_다른_에이전트의_보고는_다음_순번으로_남긴다(self):
        job(self.cwd, "start", "--base=main", "작업")
        self.handback()
        self.handback(agent="fade:bug-reviewer", agent_id="b7", text="버그 없음")
        self.completed()
        self.assertEqual(self.saved(), {"01-reviewer-a1b2c3.md": REPORT, "02-bug-reviewer-b7.md": "버그 없음",
                                        "03-tester-d4e5f6.md": REPORT})

    def test_비었거나_글이_아닌_보고와_파일_이름으로_못_쓰는_에이전트_id_는_남기지_않는다(self):
        job(self.cwd, "start", "--base=main", "작업")
        for text in ("", None, ["글"], {"text": "글"}):
            self.handback(text=text)
        self.completed(texts=())
        for agent_id in ("../x", "a/b", "", None):
            self.handback(agent_id=agent_id)
        self.assertIsNone(self.saved())
        self.assertEqual(glob.glob(os.path.join(self.cwd, ".git", "**", "x.md"), recursive=True), [])

    def test_꼴이_다른_입력에서는_죽은_줄만_stderr_에_남기고_막지_않는다(self):
        job(self.cwd, "start", "--base=main", "작업")
        for payload in ({"hook_event_name": "PostToolUse", "tool_name": "SubagentHandback", "cwd": self.cwd,
                         "agent_type": "fade:reviewer", "agent_id": "a1", "tool_input": "글"}, "{깨진"):
            r = self.send(payload, crash=True)
            self.assertEqual(r.returncode, 0)
            self.assertEqual(len(r.stderr.splitlines()), 1, r.stderr)
            self.assertTrue(r.stderr.startswith("fade agent_report: "), r.stderr)
        self.assertIsNone(self.saved())


if __name__ == "__main__":
    unittest.main()
