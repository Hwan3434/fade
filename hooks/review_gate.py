#!/usr/bin/env python3
"""`job.py review` 직전에 버그 축 리뷰어(fade:bug-reviewer)가 실제로 diff 를 읽었는지 세션 기록에서 본다.

리뷰어의 지시문과 실행 방식은 fade 가 소유한다(agents/bug-reviewer.md). 리뷰어 기록은 하위 에이전트 기록
(`<세션>/subagents/agent-*.jsonl`)에서 찾는다. 앱과 CLI 가 같은 자리에 같은 꼴로 남긴다. 그 파일의 prompt_snapshot 줄
(systemPrompt 에 에이전트 본문이 든다)에 리뷰어 본문의 표식(MARKER)이 있거나, 옆 `.meta.json` 의 agentType 이
fade:bug-reviewer 면 리뷰어 기록이다. 일반 에이전트에 역할 글을 붙여 띄운 것은 역할 글이 사용자 글로 들어가니 치지 않는다.
리뷰어의 자기 보고는 믿지 않는다. 「읽었다」는 내용으로 판정한다. 받은 앞 리뷰(없으면 작업 시작) 뒤의 리뷰어 기록들이 받은
도구 출력을 모두 합쳐 `job.py review-files` 가 쓴 `.fade-review/bug.patch` 의 줄이 다 들어 있어야 한다. 시각은 줄마다
거른다(리뷰어를 이어 부르면 한 기록에 앞뒤 리뷰가 다 든다). 출력마다 bug.patch 와 줄 순서째 맞춰 맞은 자리만 쳐, 같은
앞부분을 두 번 읽거나 끝 줄이 앞줄과 같은 글자여도 그 자리를 읽지 않았으면 덮인 것이 아니다.
같은 커밋에서 리뷰를 다시 남기면(--dropped 를 빠뜨려 다시 적는 경우) 앞 리뷰가 본 범위로 판정한다. 큰 diff 는 리뷰어를
여러 번(파일 단위 조각마다) 띄우니 그 합을 본다. cat, Read, git diff, 나눠 읽기 어느 것이든 같고, 종료 코드가 0 이 아닌
출력도 모델에 보였으니 친다. Read 의 줄 번호 머리는 떼고 견준다. 잘린 출력(토큰 한도, head)은 앞부분 줄만 들어 있어
나머지를 읽은 것으로 치지 않는다. 본체 기록과 다른 하위 에이전트(명세 리뷰어 등) 기록은 리뷰어 출력처럼 보여도 치지 않는다.
막는 때: 다 읽지 않음(보이지 않은 줄 범위와 그 파일, 원인으로 보이는 것을 알린다), 리뷰어를 부르지 않음, 부른 흔적(본체의
오류 아닌 Agent 호출)은 있는데 리뷰어 기록을 못 찾음(본 파일과 찾은 표식을 알린다). 막으면 실수 기록에 한 줄 남긴다.
`review-files` 가 레포의 .gitattributes 표시로 파일을 빼서 bug.patch 가 비었거나, 앞 리뷰 뒤로 base 를 merge 만 해서
bug.patch 가 비었으면(기록의 merged_only) 읽을 것이 없으니 받는다.
판정할 수 없으면(세션 기록이 없거나 못 읽음, bug.patch 가 없음, OS 임시 폴더 레포, `job.py review` 명령을 해석하지 못함,
훅이 죽음) 막지 않되, 그 사실과 이유를 에이전트(additionalContext)와 사용자(systemMessage)에게 알린다. `job.py review`
와 `job.py proposed` 가 아닌 명령에는 아무것도 내지 않는다. 실수를 막는 난간이지 보안 경계가 아니다.

`job.py proposed` 직전에는 작업을 시작한 뒤 본체가 `fade:hardener` 를 띄웠는지(오류 아닌 Agent 호출)만 본다. 없으면 막고,
세션 기록이 없거나 OS 임시 폴더 레포면 위와 같이 막지 않고 알린다. hardener 가 무엇을 읽었는지는 보지 않는다.
"""
import difflib
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import merge_gate  # noqa: E402
from merge_gate import job  # noqa: E402

HARDENER = "fade:hardener"
REVIEWER = "fade:bug-reviewer"  # Agent 도구의 subagent_type 이자 하위 기록 meta.json 의 agentType
MARKER = "# bug-reviewer — 버그 축 리뷰"  # agents/bug-reviewer.md 본문의 머리. 하위 기록의 prompt_snapshot 에 든다
READ_PREFIX = re.compile(r"^ *\d+\t")  # Read 결과 줄의 번호 머리(cat -n 꼴)
BINARY = re.compile(r"^Binary files .* differ$")  # git 이 본문을 내지 않는 파일. 읽을 줄이 아니다
# 해석하지 못한 명령이 job.py review 를 부르는 것으로 보이는가: 명령 자리(줄 첫머리나 ; & | ( 뒤, python 뒤)의 job.py review.
# grep "job.py review 같은 다른 명령의 인자는 치지 않는다
REVIEW_WORDS = re.compile(r"(?:^|[;&|(\n])\s*(?:\S*python\S*\s+(?:-\S+\s+)*)?\S*job\.py[\"']?\s+[\"']?review(?![-\w])")


def rows(path, since):
    """기록 파일에서 since 뒤의 (종류, 내용) 들. 종류는 text, tool_use, tool_result, snapshot(prompt_snapshot 줄의
    systemPrompt 를 이은 글)."""
    out = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if not isinstance(row, dict):
                continue
            at = merge_gate.seconds(row.get("timestamp"))
            if at is None or at <= since:
                continue
            attachment = row.get("attachment") if row.get("type") == "attachment" else None
            if isinstance(attachment, dict) and attachment.get("type") == "prompt_snapshot":
                prompt = attachment.get("systemPrompt")
                text = "\n".join(p for p in prompt if isinstance(p, str)) if isinstance(prompt, list) else str(prompt or "")
                out.append({"type": "snapshot", "text": text})
                continue
            content = (row.get("message") or {}).get("content")
            if not content:
                continue
            for part in [{"type": "text", "text": content}] if isinstance(content, str) else content:
                if isinstance(part, dict) and part.get("type") in ("text", "tool_use", "tool_result"):
                    out.append(part)
    return out


def result_text(part):
    content = part.get("content")
    if isinstance(content, list):
        return "\n".join(c.get("text", "") for c in content if isinstance(c, dict))
    return str(content or "")


def lines_of(text):
    """줄바꿈(\n)으로만 나눈 줄들. 끝의 빈 줄 하나는 뺀다."""
    lines = text.split("\n")
    return lines[:-1] if lines and lines[-1] == "" else lines


def outputs_of(part):
    """도구 출력 하나를 견줄 꼴들. Read 결과처럼 모든 줄에 번호 머리(「12\t」)가 있으면 (번호, 줄) 목록 하나로, 아니면 줄
    목록 하나로 낸다. 번호가 있으면 그 번호로 자리를 잡는다(짧은 출력이 같은 글자의 다른 자리에 맞지 않게)."""
    # Read 는 \n 으로만 줄을 센다. splitlines 는 \x0c, U+2028 에서도 잘라 자리가 어긋난다
    # 번호 머리는 줄 끝 공백을 지우기 전에 찾는다. 빈 문맥 줄 「7\t 」을 먼저 지우면 「7」만 남아 번호 없는 줄로 잡힌다
    whole = lines_of(result_text(part))
    raw = [line.rstrip() for line in whole]
    marks = [READ_PREFIX.match(line) for line in whole]
    # 줄 안의 \x0c 같은 글자로 줄이 쪼개지면 번호 없는 줄이 섞인다. 대부분 번호가 있으면 Read 결과로 본다
    if raw and sum(1 for m in marks if m) >= 0.9 * len(raw):
        return [[(int(m.group(0).strip()), line[m.end():].rstrip()) for m, line in zip(marks, whole) if m]]
    return [raw]


def agent_calls(path, since, agent):
    """본체 기록에서 since 뒤에 그 에이전트를 띄운 Agent 호출 수. 오류로 끝난 호출(에이전트 없음, 승인 거부)은
    부른 것으로 치지 않는다. 앱은 바로 「띄웠다」를, CLI 는 리뷰어가 끝난 뒤 보고 안내를 돌려주는데 둘 다 오류가 아니다."""
    calls, failed = set(), set()
    for part in rows(path, since):
        if part["type"] == "tool_use" and part.get("name") in ("Agent", "Task") \
                and (part.get("input") or {}).get("subagent_type") == agent:
            calls.add(part.get("id"))
        elif part["type"] == "tool_result" and part.get("is_error"):
            failed.add(part.get("tool_use_id"))
    return len(calls - failed)


def agent_type(path):
    """하위 기록 옆 .meta.json 의 agentType. 없거나 읽지 못하면 None."""
    try:
        with open(path[:-len(".jsonl")] + ".meta.json", encoding="utf-8") as f:
            meta = json.load(f)
    except (OSError, ValueError):
        return None
    return meta.get("agentType") if isinstance(meta, dict) else None


def reviewer_outputs(path, since):
    """하위 기록이 since 뒤에 돈 리뷰어 기록이면 그 도구 출력들(줄 목록들), 아니면 None. since 뒤의 줄이 하나도 없으면
    앞 리뷰의 리뷰어라 이번 리뷰어가 아니다."""
    parts = rows(path, since)
    marked = any(p["type"] == "snapshot" and MARKER in p["text"] for p in parts)
    if not parts or not (marked or agent_type(path) == REVIEWER):
        return None
    outputs = []
    for part in parts:
        if part["type"] == "tool_result":
            outputs += outputs_of(part)
    return outputs


def placed(patch, numbered):
    """번호가 붙은 출력(Read)이 덮은 bug.patch 의 줄 번호들. 조각 파일을 읽으면 번호가 조각 안의 번호라, 번호와 bug.patch
    의 줄이 가장 많이 맞는 어긋남(0 이 먼저)을 고른다. 어긋남 후보는 bug.patch 에 있는 첫 줄로 잡는다(앞에 다른 출력이 붙은
    파일, 예: `wc -l` 과 cat 을 함께 돌린 출력을 Read 로 읽으면 1번 줄이 bug.patch 에 없다)."""
    known = set(patch)
    anchor = next(((n, text) for n, text in numbered if text in known), None)
    shifts = [0] + ([i - (anchor[0] - 1) for i, t in enumerate(patch) if t == anchor[1]] if anchor else [])
    best = set()
    for d in shifts:
        hit = {n + d for n, text in numbered if 0 <= n - 1 + d < len(patch) and patch[n - 1 + d] == text}
        if len(hit) > len(best):
            best = hit
            if len(best) == len(numbered):
                break
    return best


def covered(lines, outputs):
    """출력들이 덮은 bug.patch 의 줄 번호들. 번호가 붙은 출력은 그 번호로, 아니면 bug.patch 와 줄 순서째 맞춰 맞은 자리만
    친다. 그래서 같은 앞부분을 두 번 읽거나, 끝 줄이 앞줄과 같은 글자여도 그 자리를 읽지 않았으면 덮인 것이 아니다."""
    patch, got = [line.rstrip() for line in lines], set()
    numbered = [out for out in outputs if out and isinstance(out[0], tuple)]
    for out in numbered:
        got |= placed(patch, out)
    # 번호 없는 출력은 긴 것부터 맞추고, 맞은 덩어리가 이미 덮인 자리면 같은 글자의 덮이지 않은 다른 자리로 옮긴다
    # (앞 14줄과 끝 2줄을 따로 읽었는데 끝 2줄이 앞쪽의 같은 줄에 맞는 일)
    for out in sorted((o for o in outputs if not (o and isinstance(o[0], tuple))), key=len, reverse=True):
        for a, b, size in difflib.SequenceMatcher(None, patch, out, autojunk=False).get_matching_blocks():
            if not size:
                continue
            spot = range(a + 1, a + size + 1)
            if set(spot) <= got:
                block = out[b:b + size]
                other = next((k for k in range(len(patch) - size + 1) if patch[k:k + size] == block
                              and not set(range(k + 1, k + size + 1)) <= got), None)
                spot = range(other + 1, other + size + 1) if other is not None else spot
            got.update(spot)
    return got


def spans(numbers):
    """줄 번호들을 「a-b」 범위 글로 묶는다."""
    out, start, prev = [], None, None
    for n in numbers:
        if start is None:
            start = prev = n
        elif n == prev + 1:
            prev = n
        else:
            out.append((start, prev))
            start = prev = n
    if start is not None:
        out.append((start, prev))
    return ", ".join("%d" % a if a == b else "%d-%d" % (a, b) for a, b in out)


class Unjudged(Exception):
    """판정할 수 없다. 막지 않고 이유를 알린다."""


def readable(transcript):
    if not transcript:
        raise Unjudged("세션 기록 경로를 받지 못했다(세션 기록을 남기지 않는 실행)")
    if not os.path.isfile(transcript):
        raise Unjudged("세션 기록 파일이 없다: " + transcript)


def proposed_problem(state, wt, transcript):
    """작업을 시작한 뒤 hardener 를 띄운 흔적이 없으면 막는 이유, 있으면 None. 판정할 수 없으면 Unjudged."""
    readable(transcript)
    if agent_calls(transcript, state.get("started") or 0, HARDENER):
        return None
    return ("작업 시작 뒤의 세션 기록에 `%s` 를 부른 흔적(오류 아닌 Agent 호출)이 없다. Agent 도구로 `%s` 를 띄워 검사 제안을 "
            "받은 뒤 남긴다. 띄울 수 없으면 `job.py ask --stop` 으로 묻는다" % (HARDENER, HARDENER))


def review_problem(state, wt, transcript):
    """버그 축이 diff 를 다 읽지 않았으면 막는 이유, 다 읽었으면 None. 판정할 수 없으면 Unjudged."""
    readable(transcript)
    made = state.get("review_files") or {}
    if made.get("head") != job.head(wt):
        return ("bug.patch 가 이 커밋(%s)에서 만든 것이 아니다. `job.py review-files <base>` 로 다시 만들고, `%s` 가 "
                "`.fade-review/bug.patch` 를 끝까지 읽은 뒤 남긴다" % (job.short(job.head(wt)), REVIEWER))
    patch = os.path.join(job.top_dir(wt), ".fade-review", "bug.patch")
    if not os.path.isfile(patch):
        raise Unjudged("bug.patch 가 없다. review-files 를 돌린 job.py 가 이 훅과 다른 판일 수 있다(PATH 의 job.py)")
    with open(patch, encoding="utf-8", errors="replace", newline="") as f:
        lines = lines_of(f.read())
    wanted = {i + 1: line.rstrip() for i, line in enumerate(lines) if len(line.strip()) >= 2 and not BINARY.match(line)}
    if not wanted and (made.get("emptied") or made.get("merged_only")):
        # 바뀐 파일이 모두 레포가 읽을 대상이 아니라고 표시했거나, 앞 리뷰 뒤로 base 를 merge 만 해서 읽을 줄이 없다
        return None
    previous = state.get("review") or {}
    since = previous.get("at") or state.get("started") or 0
    if previous.get("head") == job.head(wt) and "after" in previous:
        since = previous["after"] or state.get("started") or 0  # 같은 커밋에서 다시 남긴다: 앞 리뷰가 본 범위로 판정한다
    outputs, found = [], False
    subs = merge_gate.transcript_files(transcript)[1:]  # 본체 기록은 리뷰어 출력처럼 보여도 증거로 치지 않는다
    for f in subs:
        got = reviewer_outputs(f, since)
        if got is not None:
            found = True
            outputs += got
    after = "앞 리뷰" if previous else "작업 시작"
    called = agent_calls(transcript, since, REVIEWER)
    if not found and called:
        return ("%s 뒤에 `%s` 를 부른 흔적(오류 아닌 Agent 호출 %d개)은 있는데 그 리뷰어 기록을 못 찾았다. 본 파일: %s (%d개). "
                "찾은 표식: 옆 .meta.json 의 agentType == \"%s\", 또는 type: attachment 이고 attachment.type 이 "
                "prompt_snapshot 인 줄의 systemPrompt 안 「%s」. 일반 에이전트에 역할 글을 붙여 띄운 것은 리뷰어로 치지 않는다. "
                "`%s` 로 다시 띄워라" % (after, REVIEWER, called,
                                    os.path.join(transcript[:-len(".jsonl")], "subagents", "agent-*.jsonl"), len(subs),
                                    REVIEWER, MARKER, REVIEWER))
    if not found:
        return ("%s 뒤의 세션 기록에 버그 축 리뷰어 `%s` 를 부른 흔적이 없다. Agent 도구로 `%s` 를 띄워 "
                "`.fade-review/bug.patch` 경로를 주고, 리뷰어가 그 파일을 끝까지 읽은 뒤 남긴다" % (after, REVIEWER, REVIEWER))
    seen = covered(lines, outputs)
    missing = [n for n in wanted if n not in seen]
    if not missing:
        return None
    return unread(lines, wanted, seen, missing, made.get("parts") or [], job.top_dir(wt))


def file_of(lines):
    """bug.patch 의 줄 번호마다 그 줄이 든 파일(diff --git 머리의 b/ 쪽 경로). 조각을 쓰는 job.py 와 같은 해석을 쓴다."""
    out, name = {}, ""
    for i, line in enumerate(lines, 1):
        if line.startswith("diff --git "):
            name = job.patch_file(line)
        out[i] = name
    return out


def unread(lines, wanted, seen, missing, parts, top):
    """다 읽지 않았을 때 막는 이유: 보이지 않은 줄 범위와 그 파일, 원인으로 보이는 것, 마저 읽을 대상."""
    where = file_of(lines)
    by_file = {}
    for n in missing:
        by_file.setdefault(where[n], []).append(n)
    ranges = "; ".join("%s: %s" % (name or "(파일 머리 앞)", spans(ns)) for name, ns in by_file.items())
    # 파일 머리는 보였는데 그 파일의 index 줄이나 hunk 머리가 그보다 뒤에 읽은 줄 앞에서 빠졌으면 다른 범위로 만든 diff 를
    # 읽은 것이다. 빠진 것이 그 파일의 읽은 줄 뒤쪽뿐이면 잘린 출력이다
    headed = {where[n] for n, text in wanted.items() if text.startswith("diff --git ") and n in seen}
    last = {}
    for n in seen:
        last[where.get(n)] = max(last.get(where.get(n), 0), n)
    other = any(where[n] in headed and wanted[n].startswith(("index ", "@@")) and n < last.get(where[n], 0)
                for n in missing)
    targets = [p for p in parts if set(p.get("files") or []) & set(by_file)]
    # 조각의 파일 머리가 하나도 보이지 않았으면 그 조각을 부르지 않은 것이다
    skipped = [p["path"] for p in targets if not set(p.get("files") or []) & headed]
    cause = ("조각 %s 의 파일 머리가 한 번도 보이지 않았다. 그 조각으로 리뷰어를 띄우지 않은 것으로 보인다"
             % ", ".join(skipped) if skipped else
             "읽은 diff 가 bug.patch 와 범위가 다른 diff 로 보인다(파일 머리는 보였는데 index 줄이나 hunk 머리가 다르다). "
             "git diff 를 따로 만들지 말고 bug.patch 를 읽는다" if other else
             "잘린 출력(토큰 한도, head)은 앞부분만 읽은 것이다")
    target = ("조각 " + ", ".join("`%s`" % os.path.join(top, p["path"]) for p in targets) if targets else
              "`%s` 의 그 줄 범위" % os.path.join(top, ".fade-review", "bug.patch"))
    return ("버그 축 리뷰가 bug.patch(%d줄)를 다 읽지 않았다. `%s` 기록들이 받은 출력에 보이지 않은 줄(bug.patch 의 줄 "
            "번호): %s. %s. 그 범위를 `%s` 로 마저 읽는다(%s). 나눠 띄운 리뷰어들의 출력은 합쳐 보지만, "
            "본체나 명세 리뷰어가 리뷰어 밖에서 읽은 것은 치지 않는다" % (len(lines), REVIEWER, ranges, cause, REVIEWER, target))


def note(reason):
    """막지 않되 판정하지 못한 사실과 이유를 에이전트와 사용자에게 알린다."""
    text = "fade 리뷰 훅이 판정하지 못했다. 막지 않는다: " + reason
    print(json.dumps({"systemMessage": text, "hookSpecificOutput": {"hookEventName": "PreToolUse",
                                                                    "additionalContext": text}}, ensure_ascii=False))


def main(data):
    if data.get("tool_name") != "Bash":
        return
    cwd = data.get("cwd") or os.getcwd()
    command = (data.get("tool_input") or {}).get("command") or ""
    try:
        pieces = list(merge_gate.located(command, cwd))
    except Exception as e:  # 해석하지 못한 명령. job.py review 를 부르는 것으로 보일 때만 알린다
        if REVIEW_WORDS.search(command):
            note("명령을 해석하지 못했다(%s: %s)" % (type(e).__name__, e))
        return
    for here, seg in pieces:
        cmd = merge_gate.job_command(seg)
        if cmd not in ("review", "proposed"):
            continue
        # 폴더를 알 수 없으면(셸 변수, 없는 폴더) 세션 폴더의 기록으로 판정한다
        found = merge_gate.job_at(here) if here is not None else merge_gate.job_at(cwd)
        if not found:
            continue
        state, wt = found
        if job.under_temp(job.main_checkout(wt)):
            note("레포가 OS 임시 폴더 아래라(써 보기, 테스트) 판정하지 않는다")
            return
        try:
            problem = (review_problem if cmd == "review" else proposed_problem)(state, wt, data.get("transcript_path"))
        except Unjudged as e:
            note(str(e))
            return
        if not problem:
            continue
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                                 "permissionDecisionReason": problem}}, ensure_ascii=False), flush=True)
        try:  # 판정을 먼저 내보냈으니 기록이 실패해도 막는다. 다른 JSON 을 더 찍지 않는다
            job.add_mistake(wt, state, "gate", "%s 남기려 했으나 막힘: %s" % ("리뷰를" if cmd == "review" else "검사 제안을", problem))
        except Exception as e:
            print("fade review_gate: 실수 기록에 쓰지 못했다: %s" % e, file=sys.stderr)
        return


if __name__ == "__main__":
    payload = {}
    try:
        payload = json.load(sys.stdin)
        main(payload)
    except Exception as e:  # 훅이 죽으면 막지 않되, job.py review 를 판정하던 중이면 판정하지 못했다고 알린다
        print("fade review_gate: %s" % e, file=sys.stderr)  # 다른 훅과 같은 표시. 테스트가 죽음을 잡는다
        if REVIEW_WORDS.search(str(((payload if isinstance(payload, dict) else {}).get("tool_input") or {}).get("command"))):
            note("훅이 오류로 끝났다(%s: %s)" % (type(e).__name__, e))
