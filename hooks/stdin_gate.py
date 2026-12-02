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
백틱 치환이 든 cat(``cat > `date`.md``).
잘못 막는 것: 리다이렉트 대상 안의 명령 치환 바로 뒤 낱말은 대상의 나머지로 읽어, 띄어 쓴 파일 인자(`cat > $(mktemp) a.md`)를 못 본다.
토큰은 병합 훅의 해석기로 나눈다. 인용된 글자와 heredoc 본문, 주석은 명령으로 치지 않는다.
이 훅이 오류로 죽거나 명령을 해석하지 못하면 판정하지 않고 평소 권한 흐름으로 넘긴다. 실수를 막는 난간이지 보안 경계가 아니다.
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import merge_gate  # noqa: E402

# 묶음을 여는 말과 그것을 닫는 말. 명령의 첫머리에 올 때만 친다. 괄호는 잇는 글자에서 따로 센다
OPENERS = {"{": "}", "if": "fi", "case": "esac", "while": "done", "until": "done", "for": "done"}
PIPE = re.compile(r"(?<!\|)\|(?!\|)")  # | 와 |& 는 파이프, || 는 아니다


def frame(glue=False):
    """명령 치환 하나의 틀. closers 는 이 틀에서 연 묶음의 닫는 말들, words·redirects 는 지금 단순 명령의 낱말과
    리다이렉트 연산자, before 는 그 명령 앞의 잇는 글자, link 는 다음 명령 앞에 쌓이는 잇는 글자다. glue 는 이 틀이
    리다이렉트 대상 안에서 열렸는지다. 그러면 닫힌 바로 뒤의 낱말은 그 대상의 나머지다(`> pr-$(date).md` 의 `.md`)."""
    return {"closers": [], "words": [], "redirects": [], "before": "", "link": "", "started": False,
            "function": False, "glue": glue}


def start(f):
    if not f["started"]:
        f.update(started=True, before=f["link"], link="")


def judge(f, inner):
    """f 의 지금 단순 명령을 끝낸다. 첫머리의 예약어로 묶음 깊이를 따라가고, 표준 입력을 기다릴 cat 이면 그 글을 돌려준다.
    명령 치환 안(inner), 묶음 안, 함수 정의(`cat() {`)는 판정하지 않는다."""
    words, closers = f["words"], f["closers"]
    redirects, before, function = f["redirects"], f["before"], f["function"]
    f.update(words=[], redirects=[], started=False, function=False)
    while words and (words[0] in OPENERS or words[0] in merge_gate.RESERVED or words[0] in closers[-1:]):
        word = words.pop(0)
        if word in OPENERS:
            closers.append(OPENERS[word])
        elif word in closers[-1:]:
            closers.pop()
    name = merge_gate.unwrapped(words)
    if inner or closers or function or not name or os.path.basename(name[0]) != "cat":
        return None
    if PIPE.search(before) or any("<" in r for r in redirects):
        return None
    files, options, reads = [], True, True
    for a in name[1:]:
        if options and a == "--":
            options = False
        elif options and a in ("--help", "--version"):
            reads = False  # 도움말이나 판만 찍고 끝난다
        elif a != "-" and not (options and a.startswith("-")):
            files.append(a)
    return " ".join(words) if reads and not files else None


def waiting_cat(command):
    """표준 입력을 기다릴 cat 명령의 글. 없으면 None. 해석하지 못하면 ValueError.
    병합 훅의 토큰을 직접 걷는다. `$(`·`$((`·`<(`·`>(` 는 지금 명령을 멈춰 두고 안쪽을 새 틀로 읽은 뒤, 짝 `)` 에서
    바깥 명령을 이어 읽는다. 그 뒤의 낱말과 리다이렉트는 바깥 명령의 것이다(`x=$(date) cat`, `cat > $(mktemp) <<EOF`).
    닫는 말은 그것을 연 묶음이 맨 위일 때만 닫는다(case 의 `a)` 처럼 짝 없는 `)` 에 깊이가 흔들리지 않게)."""
    frames, found = [frame()], None
    skip = glue = dollar = target = False  # dollar: 바로 앞 낱말이 $ 로 끝났다. target: 그 낱말이 리다이렉트 대상이었다
    for tok in merge_gate.tokens(command) + [";"]:
        f = frames[-1]
        if set(tok) <= merge_gate.CONTROL:
            for part in re.findall(r"[()]|[^()]+", tok):
                f, closed = frames[-1], False
                if part == "(" and dollar:
                    frames.append(frame(target))
                elif part == "(":  # 서브셸. 명령의 낱말 뒤면 함수 정의다
                    f["function"] = any(w not in merge_gate.RESERVED and w not in OPENERS for w in f["words"])
                    found = found or judge(f, len(frames) > 1)
                    f["closers"].append(")")
                elif part == ")":
                    found = found or judge(f, len(frames) > 1)
                    if f["closers"][-1:] == [")"]:
                        f["closers"].pop()
                    elif not f["closers"] and len(frames) > 1:
                        closed = frames.pop()["glue"]
                else:
                    found = found or judge(f, len(frames) > 1)
                    f["link"] += part
                skip, glue, dollar, target = False, closed, False, False
        elif tok in ("<(", ">("):  # 프로세스 치환: 파일 이름 하나로 펼쳐지는 인자(또는 리다이렉트 대상)다
            if not skip:
                start(f)
                f["words"].append(tok)
            frames.append(frame())
            skip = glue = dollar = target = False
        elif skip or glue:  # 리다이렉트 대상, 또는 치환 바로 뒤에 붙은 그 나머지
            skip, glue, dollar, target = False, False, tok.endswith("$"), True
        elif set(tok) <= set("<>&"):
            start(f)
            f["redirects"].append(tok)
            skip, dollar, target = True, False, False
        else:
            start(f)
            f["words"].append(tok.translate(merge_gate.SHOW))
            dollar, target = tok.endswith("$"), False
    return found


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
