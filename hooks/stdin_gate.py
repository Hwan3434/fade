#!/usr/bin/env python3
"""표준 입력만 읽는 입력 없는 cat 을 모든 세션에서 막는다.

fade 를 깐 모든 세션의 Bash 호출에 걸린다. job 기록과 상관없다. 막기만 하고 허용은 하지 않는다.
Bash 도구에서는 명령에 입력을 줄 수 없다. 입력 없는 `cat > 파일` 은 표준 입력이 열려 있으면 시간 초과까지 멈추고,
/dev/null 이면 빈 파일만 남겨 그 뒤의 `--body-file 파일` 이 빈 글을 보낸다.
막는 것: 감싸는 명령(timeout, env 등)을 뗀 단순 명령이 cat 이고, 읽을 파일 인자가 없고(옵션과 `-` 는 파일이 아니다.
`--` 뒤의 인자는 파일이다), 입력 리다이렉트(<, <<, <<<)가 없고, 파이프(| 나 |&)의 받는 쪽이 아닌 것.
판정하지 않는 것: heredoc 본문 밖 어디에든(따옴표 안이어도) 괄호, 중괄호, 백틱이 있는 명령. 명령 치환과 묶음과 함수를
손으로 해석하면 드문 경우가 끝없이 나와서다. heredoc 본문은 빼고 본다. PR 본문 같은 마크다운은 거의 늘 백틱을 담아,
본문까지 보면 그 앞의 입력 없는 cat 을 놓친다. 반복문이나 if 가 시작된 뒤의 조각도 판정하지 않는다
(`while read l; do cat; done < f` 처럼 바깥 리다이렉트로 입력이 들어온다. 그것이 끝난 뒤의 cat 도 판정하지 않는다).
표준 입력을 읽지 않는 `command -v cat`, `cat --help`, `cat --version` 은 넘긴다.
못 막는 것: 위의 판정하지 않는 꼴(`x=$(cat)`, `cat > ${f}`), 따옴표에 든 명령(`sh -c 'cat > f'`), `>|` 로 쓰는 cat.
토큰은 병합 훅의 해석기로 나눈다. 인용된 글자와 heredoc 본문, 주석은 명령으로 치지 않는다.
이 훅이 오류로 죽거나 명령을 해석하지 못하면 판정하지 않고 평소 권한 흐름으로 넘긴다. 실수를 막는 난간이지 보안 경계가 아니다.
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import merge_gate  # noqa: E402

GROUPING = set("(){}`")  # 명령 치환 $( 도 ( 로 걸린다
LOOPS = {"while", "until", "for", "select", "if", "case"}
PIPE = re.compile(r"(?<!\|)\|(?!\|)")  # | 와 |& 는 파이프, || 는 아니다


def reads_stdin(args):
    """cat 의 인자에 읽을 파일이 없어 표준 입력을 읽는가."""
    options = True
    for a in args:
        if options and a == "--":
            options = False
        elif options and a in ("--help", "--version"):
            return False  # 도움말이나 판만 찍고 끝난다
        elif a != "-" and not (options and a.startswith("-")):
            return False
    return True


def waiting_cat(command):
    """표준 입력을 기다릴 cat 명령의 글. 없으면 None. 해석하지 못하면 ValueError."""
    if GROUPING & set(merge_gate.without_heredoc_bodies(command)):
        return None
    words, redirected, before, skip = [], False, "", False
    for tok in merge_gate.tokens(command) + [";"]:
        if tok and set(tok) <= merge_gate.CONTROL:
            if words:
                if words[0] in LOOPS:
                    return None
                name = merge_gate.unwrapped(words)
                if (name and os.path.basename(name[0]) == "cat" and not redirected and not PIPE.search(before)
                        and reads_stdin(name[1:])):
                    return " ".join(words)
                words, redirected, before = [], False, ""
            before += tok
        elif skip:  # 리다이렉트 대상
            skip = False
        elif tok and set(tok) <= set("<>&"):  # 빈 낱말("")은 리다이렉트가 아니다
            redirected = redirected or "<" in tok
            skip = True
        else:
            words.append(tok.translate(merge_gate.SHOW))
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
