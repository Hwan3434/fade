#!/usr/bin/env python3
"""세션 기록 파일에서 fade 훅이 막거나(거부, 확인, 승인 거부) 죽은 일을 뽑는다. hooklog 스킬이 부른다.

  hooklog.py canary     이번 실행의 표지를 단 카나리아 명령(`FADE_HOOKLOG_CANARY=<시각> cat`)을 낸다
  hooklog.py <표지>      표시 뒤의 일을 한 줄에 하나씩 JSON 으로 내고, 끝에 표시를 옮길 명령을 알린다
  hooklog.py mark <시각> 표시를 그 시각(UTC, 줄의 timestamp 꼴)으로 옮긴다

카나리아는 stdin_gate 가 늘 막는 명령이다. 스킬이 훑기 전에 Bash 로 한 번 돌린다. 훑기는 그 표지를 단 카나리아가
막힌 일을 표시 뒤의 세션 기록에서 일과 같은 길로 찾는다. 못 찾거나, 표시 뒤에 모르는 훅 attachment 종류가 있으면
세션 기록 모양이 바뀐 것으로 보고 「없다」도 표시 명령도 내지 않고 1 로 끝난다. 못 읽은 채 「없다」를 내면 스킬이
표시를 옮겨 그 기간의 일이 다시 나오지 않는다. 표지를 단 카나리아는 어느 실행의 것이든 일로 내지 않는다.

읽는 곳: $CLAUDE_CONFIG_DIR(없으면 ~/.claude)/projects 의 <프로젝트>/<세션>.jsonl 과 <프로젝트>/<세션>/subagents/*.jsonl.
표시 파일: $FADE_HOOKLOG_MARK(없으면 ~/.claude/fade/hooklog-mark). 내는 글의 홈 경로는 ~ 로, 토큰 꼴은 가린다.

fade 것으로 치는 것은 지금 hooks/*.py 의 거부와 확인 글 머리(HEADS), stderr 의 `fade <지금 훅 이름>:`,
review_gate 의 「판정하지 못했다」 알림뿐이다. 옛 문구는 이미 고쳐진 일이라 내지 않는다."""
import datetime
import glob
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "job"))
import job  # noqa: E402  홈 경로와 토큰 가림(mask, redact)을 job.py 와 같게 쓴다

HOOKS = sorted(os.path.basename(p)[:-3] for p in glob.glob(os.path.join(HERE, "..", "..", "hooks", "*.py")))

# (훅, 종류, 머리 조각). 조각은 그 훅 소스에 글자 그대로 있다(테스트가 묶는다). 조각을 이어 붙이고 %s·%d 자리는 아무 글로 본다
HEADS = (
    ("destructive_gate", "거부", ("fade 가 되돌릴 수 없는 명령을 막았다: ",)),
    ("stdin_gate", "거부", ("fade 가 입력 없는 cat 을 막았다(`",)),
    ("stash_gate", "거부", ("fade job 이 도는 워크트리라 stash 를 새로 만드는 명령을 막았다(`",)),
    ("ask_gate", "거부", ("fade job 이라 확인을 기다리지 않고 거부했다: ",)),
    ("ask_gate", "거부", ("`%s` 는 %s 의 permissions.%s `%s` 에 걸린다. git 의 전역 옵션이나 옵션 순서를 바꿔도 같은 명령이다.",)),
    ("ask_gate", "확인", ("`%s` 는 %s 의 permissions.%s `%s` 에 걸린다. git 의 전역 옵션이나 옵션 순서를 바꿔도 같은 명령이다.",)),
    ("merge_gate", "거부", ("fade job 의 병합 조건이 채워지지 않았다.",)),
    ("merge_gate", "거부", ("fade 병합 훅이 이 명령 줄을 해석하지 못했다.",)),
    ("merge_gate", "거부", ("fade job: ", "이 작업의 HEAD 가 origin/%s 와 충돌한다(")),
    ("review_gate", "거부", ("bug.patch 가 이 커밋(%s)에서 만든 것이 아니다. `job.py review-files <base>` 로 다시 만들고, `%s` 가 ",)),
    ("review_gate", "거부", ("%s 뒤에 `%s` 를 부른 흔적(오류 아닌 Agent 호출 %d개)은 있는데 그 리뷰어 기록을 못 찾았다.",)),
    ("review_gate", "거부", ("%s 뒤의 세션 기록에 버그 축 리뷰어 `%s` 를 부른 흔적이 없다.",)),
    ("review_gate", "거부", ("버그 축 리뷰가 bug.patch(%d줄)를 다 읽지 않았다.",)),
    ("review_gate", "죽음", ("fade 리뷰 훅이 판정하지 못했다. 막지 않는다: ",)),
    ("permission_gate", "승인 거부", ("fade job 이라 승인을 기다리지 않고 거부했다: ",)),
)
PATTERNS = [(hook, kind, re.compile(".+?".join(re.escape(piece) for piece in re.split(r"%[sd]", "".join(parts))), re.S))
            for hook, kind, parts in HEADS]
CRASH = re.compile(r"fade (%s): " % "|".join(map(re.escape, HOOKS)))
DEAD_FILE = re.compile(r"[^\s\"']*fade[^\s\"']*/hooks/(%s)\.py\b" % "|".join(map(re.escape, HOOKS)))
DENIED = re.compile(r"PreToolUse:\S+ hook error: ")
STAMP = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z")  # 줄의 timestamp 와 같은 꼴이어야 글자로 견줄 수 있다
CANARY = re.compile(r"FADE_HOOKLOG_CANARY=(%s) cat\b" % STAMP.pattern)
# 이 PC 의 세션 기록에 나온 훅 attachment 종류. 이 밖의 것은 모양이 바뀐 것으로 보고 멈춘다. 해롭지 않은 새 종류면 더한다
KNOWN = {"hook_success", "hook_additional_context", "hook_system_message", "hook_permission_decision",
         "hook_non_blocking_error"}
CUT = {"reason": 800, "command": 400, "before": 200, "after": 300}


def which(text, kind):
    """text 머리에 맞는 fade 훅 이름. 없으면 None."""
    for hook, k, pattern in PATTERNS:
        if k == kind and pattern.match(text):
            return hook
    return None


def mark_path():
    return os.environ.get("FADE_HOOKLOG_MARK") or os.path.expanduser("~/.claude/fade/hooklog-mark")


def read_mark():
    try:
        with open(mark_path(), encoding="utf-8") as f:
            return f.read().strip()
    except FileNotFoundError:
        return ""


def text_of(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(c.get("text", "") for c in content if isinstance(c, dict) and isinstance(c.get("text"), str))
    return ""


def parts(entry):
    message = entry.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    return [c for c in content if isinstance(c, dict)] if isinstance(content, list) else []


def load(path):
    rows = []
    with open(path, encoding="utf-8", errors="replace") as f:
        for n, line in enumerate(f, 1):
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if isinstance(entry, dict):
                rows.append((n, entry))
    return rows


def command_of(tool_input):
    if isinstance(tool_input, dict) and isinstance(tool_input.get("command"), str):
        return tool_input["command"]
    return json.dumps(tool_input, ensure_ascii=False)


def scan(path, since, until):
    """한 파일의 since 뒤, until 까지. (일 목록, 막힌 카나리아의 표지 집합, 모르는 훅 attachment 종류 집합).
    일은 (키, 일) 이고 키는 (종류, 훅, toolUseID) 다. until 뒤의 일은 이번에 알린 표시 시각 뒤라 다음 훑기에 나온다."""
    rows = load(path)
    uses, results, found, canaries, unknown = {}, {}, [], set(), set()
    for i, (n, entry) in enumerate(rows):
        for part in parts(entry):
            if part.get("type") == "tool_use" and part.get("id"):
                uses[part["id"]] = (i, command_of(part.get("input")))
            elif part.get("type") == "tool_result" and part.get("tool_use_id") and part.get("is_error"):
                results.setdefault(part["tool_use_id"], text_of(part.get("content")))

    for i, (n, entry) in enumerate(rows):
        if "timestamp" not in entry:  # api-request-blob 은 같은 일이 시각 있는 줄로도 남는다
            continue
        inside = since < entry["timestamp"] <= until
        hits = []
        for part in parts(entry):
            if part.get("type") != "tool_result" or not part.get("is_error"):
                continue
            text = text_of(part.get("content"))
            head = DENIED.match(text)
            hook = head and which(text[head.end():], "거부")
            canary = hook == "stdin_gate" and CANARY.search(text[head.end():])
            if canary:
                if inside:
                    canaries.add(canary.group(1))
            elif hook:
                hits.append(("거부", hook, part.get("tool_use_id"), text[head.end():]))
        a = entry.get("attachment")
        if isinstance(a, dict):
            tid, kind = a.get("toolUseID"), a.get("type")
            if inside and isinstance(kind, str) and "hook" in kind and kind not in KNOWN:
                unknown.add(kind)
            if kind == "hook_success":
                crash = CRASH.match(a.get("stderr") or "")
                if crash:
                    hits.append(("죽음", crash.group(1), tid, a["stderr"]))
                try:
                    out = json.loads(a.get("stdout") or "{}").get("hookSpecificOutput") or {}
                except (ValueError, AttributeError):
                    out = {}
                if isinstance(out, dict) and out.get("permissionDecision") == "ask":
                    reason = str(out.get("permissionDecisionReason") or "")
                    hook = which(reason, "확인")
                    if hook:
                        hits.append(("확인", hook, tid, reason))
            elif kind == "hook_permission_decision" and a.get("decision") == "deny":
                reason = results.get(tid, "")
                hook = which(reason, "승인 거부")
                if hook:
                    hits.append(("승인 거부", hook, tid, reason))
            elif kind == "hook_system_message":
                text = text_of(a.get("content"))
                hook = which(text, "죽음")
                if hook:
                    hits.append(("죽음", hook, tid, text))
            elif kind == "hook_non_blocking_error":
                dead = DEAD_FILE.search(a.get("stderr") or "")
                if dead:
                    hits.append(("죽음", dead.group(1), tid, a["stderr"]))
        if not hits or not inside:
            continue
        for kind, hook, tid, reason in hits:
            at = uses.get(tid)
            before = [c for j, c in uses.values() if at and j < at[0]]
            found.append(((kind, hook, tid or "%s:%d" % (path, n)), {
                "time": entry["timestamp"], "version": entry.get("version", ""), "kind": kind, "hook": hook,
                "reason": reason.strip(), "command": at[1] if at else "", "before": before[-1] if before else "",
                "after": after_text(rows, i), "file": path, "line": n}))
    return found, canaries, unknown


def after_text(rows, i):
    """그 뒤 세션이 처음 한 말."""
    for _, entry in rows[i + 1:]:
        if entry.get("type") == "assistant":
            said = " ".join(p.get("text", "") for p in parts(entry) if p.get("type") == "text").strip()
            if said:
                return said
    return ""


def clean(value, size=None):
    text = job.redact(job.mask(str(value)))
    return text if size is None or len(text) <= size else text[:size] + " …"


def openable(path):
    """세션 기록 파일 경로는 앞의 홈만 ~ 로 줄인다. 프로젝트 폴더 이름 속 홈(-Users-<이름>-)까지 가리면 열 수 없다.
    이 경로는 스킬이 문맥을 더 읽을 때만 쓰고 이슈에는 쓰지 않는다(SKILL.md)."""
    home = os.path.expanduser("~").rstrip("/")
    return "~" + path[len(home):] if home and path.startswith(home + "/") else path


def now_stamp():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def stop(why):
    print("세션 기록 모양을 알아보지 못했다. 표시를 옮기지 않는다: " + why, file=sys.stderr)
    return 1


def main(argv):
    if argv == ["canary"]:
        print("FADE_HOOKLOG_CANARY=%s cat" % now_stamp())
        return 0
    if argv[:1] == ["mark"]:
        if len(argv) != 2 or not STAMP.fullmatch(argv[1]):
            print("쓰는 법: hooklog.py mark <훑기가 알린 시각, 예: 2026-12-07T10:00:00.000Z>", file=sys.stderr)
            return 2
        os.makedirs(os.path.dirname(mark_path()), exist_ok=True)
        with open(mark_path(), "w", encoding="utf-8") as f:
            f.write(argv[1] + "\n")
        print("표시를 옮겼다: " + argv[1])
        return 0
    if not argv:
        return stop("이번 실행의 표지 없이 불렀다. `hooklog.py canary` 가 낸 명령을 Bash 로 돌린 뒤 `hooklog.py <표지>` 로 훑는다.")
    if len(argv) != 1 or not STAMP.fullmatch(argv[0]):
        print(__doc__, file=sys.stderr)
        return 2

    canary = argv[0]
    now = now_stamp()
    since = read_mark()
    root = os.path.join(os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude"), "projects")
    paths = glob.glob(os.path.join(root, "*", "*.jsonl")) + glob.glob(os.path.join(root, "*", "*", "subagents", "*.jsonl"))
    events, canaries, unknown = {}, set(), set()
    for path in paths:
        try:
            if since and datetime.datetime.fromtimestamp(os.path.getmtime(path), datetime.timezone.utc) \
                    .strftime("%Y-%m-%dT%H:%M:%S.999Z") <= since:
                continue  # 표시 뒤에 바뀌지 않은 파일
            found, seen, kinds = scan(path, since, now)
        except OSError:
            continue
        for key, event in found:
            events.setdefault(key, event)
        canaries |= seen
        unknown |= kinds
    if unknown:
        return stop("표시 뒤의 세션 기록에 모르는 훅 attachment 종류가 있다: %s. 그 종류가 무엇을 뜻하는지 보고 "
                    "hooklog.py 의 KNOWN 과 가려내는 길을 고친다." % ", ".join(sorted(unknown)))
    if canary not in canaries:
        return stop("이번 실행의 카나리아(`FADE_HOOKLOG_CANARY=%s cat`)가 막힌 기록을 %s 뒤의 세션 기록에서 찾지 못했다. "
                    "카나리아를 돌리지 않았거나, 거부 글 머리(`PreToolUse:Bash hook error: `)나 stdin_gate 의 거부 글, "
                    "세션 기록 파일의 자리나 꼴이 바뀌었다." % (canary, since or "처음"))
    for event in sorted(events.values(), key=lambda e: (e["time"], e["file"], e["line"])):
        out = {k: clean(v, CUT.get(k)) if isinstance(v, str) else v for k, v in event.items()}
        out["file"] = openable(event["file"])
        print(json.dumps(out, ensure_ascii=False))
    print("%s 뒤에 fade 훅이 막거나 죽은 일: %s" % (since or "처음", "%d개" % len(events) if events else "없다"))
    print("여기까지 봤다. 표시를 옮기려면: hooklog.py mark " + now)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
