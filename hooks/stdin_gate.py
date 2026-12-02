#!/usr/bin/env python3
"""표준 입력만 읽는 입력 없는 cat 을 모든 세션에서 막는다.

fade 를 깐 모든 세션의 Bash 호출에 걸린다. job 기록과 상관없다. 막기만 하고 허용은 하지 않는다.
Bash 도구에서는 명령에 입력을 줄 수 없다. 입력 없는 `cat > 파일` 은 표준 입력이 열려 있으면 시간 초과까지 멈추고,
/dev/null 이면 빈 파일만 남겨 그 뒤의 `--body-file 파일` 이 빈 글을 보낸다.
막는 것: 감싸는 명령(timeout, env 등)을 뗀 단순 명령이 cat 이고, 읽을 파일 인자가 없고(옵션과 `-` 는 파일이 아니다.
`--` 뒤의 인자는 파일이다), 입력 리다이렉트(<, <<, <<<)가 없고, 파이프(| 나 |&)의 받는 쪽이 아닌 것.
넘기는 것: 괄호, 중괄호, 반복문, if, case 안의 cat. 묶음 바깥의 리다이렉트나 파이프로 입력이 들어올 수 있어서다.
표준 입력을 읽지 않는 `command -v cat`, `cat --help`, `cat --version`.
못 막는 것: 명령 치환 안의 cat(`x=$(cat)`), 따옴표에 든 명령(`sh -c 'cat > f'`), `>|` 로 쓰는 cat(`>|` 를 파일 인자로 읽는다),
따옴표 없는 명령 치환이 든 cat(`cat > $(mktemp)`. 해석기가 `$(` 에서 조각을 끊어 그 뒤의 리다이렉트를 다 볼 수 없어 넘긴다).
명령 해석은 병합 훅과 같다. 인용된 글자와 heredoc 본문, 주석은 명령으로 치지 않는다.
이 훅이 오류로 죽거나 명령을 해석하지 못하면 판정하지 않고 평소 권한 흐름으로 넘긴다. 실수를 막는 난간이지 보안 경계가 아니다.
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import merge_gate  # noqa: E402

# 묶음을 여는 말과 그것을 닫는 말. 조각의 첫머리(명령 자리)에 올 때만 친다. 괄호는 잇는 글자에서 따로 센다
OPENERS = {"{": "}", "if": "fi", "case": "esac", "while": "done", "until": "done", "for": "done"}
PIPE = re.compile(r"(?<!\|)\|(?!\|)")  # | 와 |& 는 파이프, || 는 아니다


def waiting_cat(command):
    """표준 입력을 기다릴 cat 조각의 글. 없으면 None. 해석하지 못하면 ValueError.
    줄 전체의 묶음 깊이를 따라가 조각이 시작할 때 묶음 안인지 본다. 닫는 말은 그것을 연 묶음이 맨 위일 때만 닫는다
    (case 의 `a)` 처럼 짝 없는 `)` 에 깊이가 흔들리지 않게)."""
    links, closers = [], []
    for (seg, end), (before, redirects) in zip(merge_gate.joined(command, links=links), links):
        for c in before:
            if c == "(":
                closers.append(")")
            elif c == ")" and closers[-1:] == [")"]:
                closers.pop()
        if before and set(before) == {")"}:
            continue  # ) 바로 뒤의 낱말은 앞 낱말에 이어진 것(`$(pwd)/cat`)이지 새 명령이 아니다
        words = list(seg)
        while words and (words[0] in OPENERS or words[0] in merge_gate.RESERVED or words[0] in closers[-1:]):
            word = words.pop(0)
            if word in OPENERS:
                closers.append(OPENERS[word])
            elif word in closers[-1:]:
                closers.pop()
        inside = bool(closers)
        closers += [")" for w in words if w in ("<(", ">(")]  # 프로세스 치환은 조각 안 낱말로 열고 잇는 글자 ) 로 닫는다
        name = merge_gate.unwrapped(words)
        if inside or not name or os.path.basename(name[0]) != "cat":
            continue
        if PIPE.search(before) or any("<" in r for r in redirects) or end.startswith("("):
            continue  # ( 로 끝난 조각은 $( 에서 끊겨 그 뒤의 인자와 리다이렉트를 다 볼 수 없다
        files, options, reads = [], True, True
        for a in name[1:]:
            if options and a == "--":
                options = False
            elif options and a in ("--help", "--version"):
                reads = False  # 도움말이나 판만 찍고 끝난다
            elif a != "-" and not (options and a.startswith("-")):
                files.append(a)
        if reads and not files:
            return " ".join(seg)
    return None


def main():
    data = json.load(sys.stdin)
    if data.get("tool_name") != "Bash":
        return
    command = (data.get("tool_input") or {}).get("command")
    if not command:
        return
    found = waiting_cat(command)
    if not found:
        return
    reason = ("fade 가 입력 없는 cat 을 막았다(`%s`). 읽을 파일도, 입력 리다이렉트(<, <<, <<<)도, 앞에서 들어오는 파이프도 "
              "없어 표준 입력만 읽는다. Bash 도구에서는 그 입력을 줄 수 없어, 입력을 기다리며 시간 초과까지 멈추거나 빈 파일만 "
              "남긴다. 파일에 글을 쓰려면 heredoc(`cat <<'EOF' > 파일` 다음 줄부터 본문, 마지막 줄에 EOF)이나 Write 도구로 "
              "쓴다." % found)
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                             "permissionDecisionReason": reason}}, ensure_ascii=False))


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # 훅이 죽으면 막지도 허용하지도 않는다
        print("fade stdin_gate: %s" % e, file=sys.stderr)
