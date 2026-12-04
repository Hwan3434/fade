#!/usr/bin/env python3
"""fade 의 리뷰어와 테스터가 끝나며 낸 보고 글을 job 의 git 폴더에 남긴다. 토큰으로 보이는 꼴만 가리고 나머지는 그대로다.

남기는 것은 fade:reviewer, fade:bug-reviewer, fade:tester 의 마지막 보고다. 뒤의 에이전트가 리뷰어와 테스터가
실제로 한 말을 읽게 하려는 것이다. 보고는 두 길로 온다. 에이전트가 SubagentHandback 으로 넘긴 글(tool_input.message),
그리고 Agent 도구가 끝나며 돌려준 글(tool_response.status 가 completed 일 때의 content 의 text 조각들).
세션 폴더(cwd)의 워크트리에 지금 브랜치의 job 기록(병합이 기록된 작업도)이 있을 때만
`<git 폴더>/fade-agent-reports/<두 자리 순번>-<에이전트 이름>-<에이전트 id>.md` 로 쓴다. 파일에는 보고 글만 담는다.
조용히 넘기는 것: 다른 에이전트, 아직 끝나지 않은 Agent 호출(async_launched), job 기록이 없는 폴더, 비었거나 글이 아닌 보고,
파일 이름으로 쓸 수 없는 에이전트 id, 같은 에이전트 id 의 보고가 이미 있는 Agent 완료(넘긴 글을 이미 남겼다).
막지 않는다. 판정도 내지 않고 stdout 에 아무것도 쓰지 않는다. 이 훅이 오류로 죽어도 도구 호출은 그대로 간다.
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "skills", "job"))
import job  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import merge_gate  # noqa: E402

AGENTS = ("fade:reviewer", "fade:bug-reviewer", "fade:tester")


def report(data):
    """훅 입력에서 (에이전트 종류, 에이전트 id, 보고 글, Agent 완료인가). 보고가 아니면 None."""
    tool_input = data.get("tool_input") or {}
    if data.get("tool_name") == "SubagentHandback":
        return data.get("agent_type"), data.get("agent_id"), tool_input.get("message"), False
    response = data.get("tool_response") or {}
    if data.get("tool_name") == "Agent" and response.get("status") == "completed":
        # 맨 위의 agent_type 은 Agent 를 부른 쪽이다. 띄운 에이전트는 tool_input 에 있다
        text = "\n\n".join(b["text"] for b in response.get("content") or [] if b.get("type") == "text")
        return tool_input.get("subagent_type"), response.get("agentId"), text, True
    return None


def main():
    data = json.load(sys.stdin.buffer)
    found = report(data)
    if not found:
        return
    agent, agent_id, text, completed = found
    if agent not in AGENTS or not isinstance(text, str) or not text or not re.fullmatch(r"[A-Za-z0-9_-]+", agent_id or ""):
        return
    at = merge_gate.job_at(data.get("cwd") or os.getcwd(), merged_too=True)
    if not at:
        return
    folder = os.path.join(job.git_dir(at[1]), "fade-agent-reports")
    saved = os.listdir(folder) if os.path.isdir(folder) else []
    if completed and any(name.endswith("-%s.md" % agent_id) for name in saved):
        return
    os.makedirs(folder, exist_ok=True)
    name = "%02d-%s-%s.md" % (len(saved) + 1, agent.split(":", 1)[1], agent_id)
    with open(os.path.join(folder, name), "w", encoding="utf-8", newline="") as f:
        f.write(job.redact(text))


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # 훅이 죽어도 막지 않는다
        print("fade agent_report: %s" % e, file=sys.stderr)
