#!/usr/bin/env python3
"""job 의 작업 브랜치를 합치는 병합 직전에 job 기록을 본다. 막으면 실수 기록에 한 줄 남긴다.

보는 병합은 셋이다. `gh pr merge`(CI, PR 의 최신 커밋, PR 의 대상 브랜치도 본다), 다른 브랜치를 체크아웃한 곳에서 작업
브랜치를 합치는 `git merge`, 작업 브랜치를 다른 브랜치로 보내는 `git push <원격> <src>:<dst>`. 합쳐지는 브랜치의 job 을
먼저 찾고, 합치는 곳이 그 기록의 base 면 병합 조건을 보고, base 가 아니면 기록이 다 채워졌어도 막는다(base 는 작업마다
start --base 로 적는다). 작업 브랜치 자신으로 보내는 push 는 병합이 아니다. job 기록이 없는 base 를 작업 브랜치로 합치는
`git merge` 는 보지 않는다(충돌 풀기). 기록은 세션의 현재 폴더만이 아니라 명령이 가리키는 폴더(같은 명령 줄의 cd, git -C)와
병합하는 브랜치가 체크아웃된 워크트리에서 찾는다. gh pr merge 는 PR 의 브랜치(headRefName)로 워크트리를 찾는다.
병합 앞의 `gh pr create` 도 본다. 그 명령이 도는 job 워크트리의 HEAD 가 origin/<base>(--base·-B 가 있으면 그 값, 없으면
기록의 base)와 충돌하면 막는다. 충돌한 PR 에서는 GitHub 이 병합 ref 를 만들지 못해 CI 가 돌지 않아서다. base 를 받아 오지
못하거나 git 이 판정하지 못하면 막지 않는다. 이 판정은 세션 폴더의 기록으로 되돌아가지 않는다.
job 기록이 있는 워크트리에서만 판정한다. 기록이 없는 곳이나 이 훅이 오류로 죽은 경우에는
아무 판정도 내지 않고 Claude 의 평소 권한 흐름으로 넘긴다. 명령 줄을 해석하지 못하면 넘기되, 세션 폴더에 job 기록이
있고 그 줄에 `gh pr merge` 가 명령으로 보이면 따로 부르라고 막는다. 실수를 막는 난간이지 보안 경계가 아니다.
막기 직전에, 막는 까닭인 기록이 PR 이 기록된 「PR 까지만」 기록이고 병합 기록이 없으면 gh 로 그 PR 을 본다. GitHub 에서
병합(MERGED)됐으면 그 기록에 병합을 적고 막지 않는다(job.landed). 열려 있거나 닫혔거나 gh 로 보지 못하면 지금처럼 막는다.
"""
import datetime
import glob
import json
import os
import re
import shlex
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "skills", "job"))
import job  # noqa: E402

PUNCTUATION = ";&|()<>\n"
CONTROL = set(";&|()\n")  # 명령을 나누는 글자. < > 는 리다이렉트라 나누지 않는다
# heredoc 의 시작(<< 의 자리에서 맞춘다). 끝 글은 따옴표를 쳤으면 따옴표 안 전부(END-NOTES, A.B), 아니면 글자나 _ 로
# 시작하는 연산자와 따옴표가 아닌 글자들이다. 따옴표 없는 끝 글이 숫자면 시프트($((1<<2)))일 수 있어 치지 않는다
HEREDOC = re.compile(r"<<(-?)\s*(?:'([^'\n]*)'|\"([^\"\n]*)\"|\\?([A-Za-z_][^\s;&|<>()'\"]*))")
QUOTED = ";&|()<>\n"  # 따옴표 안이나 \ 뒤에 있으면 글자일 뿐인 연산자 글자
HIDE = {ord(c): 0xE000 + i for i, c in enumerate(QUOTED)}  # 해석하는 동안 쓰는 사용 영역 글자
SHOW = {v: k for k, v in HIDE.items()}
# 해석하지 못한 명령 줄이 gh pr merge 를 부르는 것으로 보이는가: 명령 자리(줄 첫머리나 ; & | ( 뒤)의 gh pr merge.
# grep "gh pr merge 같은 다른 명령의 인자는 치지 않는다
MERGE_WORDS = re.compile(r"(?:^|[;&|(\n])\s*(?:\S*/)?gh\s+pr\s+merge(?![-\w])")


def without_heredoc_bodies(command):
    """heredoc 본문 줄과 끝 줄을 뺀다. 파일에 쓰는 글이 명령으로 읽히지 않게 한다. 명령 줄 전체를 한 번 훑으며 따옴표,
    명령 치환($(...)), 산술($((...)), ((...)))의 안팎을 줄을 넘어 따라간다. 그래서 큰따옴표 안의 << 는 heredoc 이
    아니지만, 큰따옴표 안 명령 치환("$(cat <<'EOF' ... EOF )", 백틱)의 << 는 heredoc 이다. $'...' 의 \' 는 따옴표를
    닫지 않는다. 끝 글 뒤에 ) 가 붙은 끝 줄(EOF)")도 끝 줄이다. 주석 안은 보지 않는다."""
    command = command.replace("\\\n", " ")
    out, stack, pending, i, n = [], [], [], 0, len(command)
    while i < n:
        c, top = command[i], (stack[-1] if stack else None)
        if top == "'":
            if c == "'":
                stack.pop()
            out.append(c)
            i += 1
            continue
        if c == "\\" and i + 1 < n:
            out.append(command[i:i + 2])
            i += 2
            continue
        if top == '"':
            if c == '"':
                stack.pop()
            elif c == "`":
                stack.append("`")
            elif command.startswith("$(", i) and not command.startswith("$((", i):
                stack.append("$(")
                out.append("$(")
                i += 2
                continue
            out.append(c)
            i += 1
            continue
        if c == "\n" and pending:  # heredoc 을 연 줄이 끝났다: 본문 줄을 끝 줄까지 버린다
            out.append(c)
            i += 1
            for strip_tabs, end in pending:
                while i < n:
                    j = command.find("\n", i)
                    j = n if j < 0 else j
                    start, line = i, command[i:j]
                    i = min(j + 1, n)
                    body = line.lstrip("\t") if strip_tabs else line
                    if body.strip() == end:
                        break
                    # 명령 치환($( 나 백틱) 안에서 연 heredoc 만 EOF)" 줄에서 끝난다. 맨 위 heredoc 은 끝나지 않는다
                    if any(s in ("$(", "`") for s in stack) and body.startswith(end) \
                            and body[len(end):].lstrip().startswith(")"):
                        i = start + (len(line) - len(body)) + len(end)  # EOF)" : 끝 글 뒤의 ) 부터 다시 읽는다
                        break
            pending = []
            continue
        if command.startswith("((", i) or command.startswith("$((", i):  # 산술: 그 안의 << 는 시프트다
            k, depth = i + (c == "$"), 0
            while k < n:
                depth += {"(": 1, ")": -1}.get(command[k], 0)
                k += 1
                if depth == 0:
                    break
            out.append(command[i:k])
            i = k
            continue
        if command.startswith("$'", i):  # $'...' 안의 \' 는 따옴표를 닫지 않는다
            j = i + 2
            while j < n and command[j] != "'":
                j += 2 if command[j] == "\\" else 1
            out.append(command[i:j + 1])
            i = j + 1
            continue
        if c in "'\"":
            stack.append(c)
        elif c == "`":
            if top == "`":
                stack.pop()
            else:
                stack.append("`")
        elif command.startswith("$(", i):
            stack.append("$(")
            out.append("$(")
            i += 2
            continue
        elif c == "(":
            stack.append("(")
        elif c == ")" and stack and stack[-1] in ("$(", "("):
            stack.pop()
        elif c == "#" and (i == 0 or command[i - 1].isspace() or command[i - 1] in PUNCTUATION):
            j = command.find("\n", i)
            j = n if j < 0 else j
            out.append(command[i:j])
            i = j
            continue
        elif command.startswith("<<", i) and not command.startswith("<<<", i) and (i == 0 or command[i - 1] != "<"):
            m = HEREDOC.match(command, i)
            if m:
                pending.append((m.group(1) == "-", next(g for g in m.groups()[1:] if g is not None)))
                out.append(m.group(0))
                i = m.end()
                continue
        out.append(c)
        i += 1
    return "".join(out)


def without_comments(command):
    """따옴표 밖에서 낱말 첫머리의 # 부터 그 줄 끝까지를 뺀다. 줄바꿈은 남겨 다음 줄을 새 명령으로 읽게 한다.
    shlex 의 주석 처리는 줄바꿈까지 먹어 다음 줄을 앞 명령에 붙이고, 낱말 가운데의 # 도 주석으로 읽어 쓰지 않는다."""
    out, quote, prev, i = [], None, "\n", 0
    while i < len(command):
        c = command[i]
        if quote is None and c == "#" and (prev.isspace() or prev in PUNCTUATION):
            end = command.find("\n", i)
            if end < 0:
                break
            i = end
            continue
        if c == "\\" and quote != "'" and i + 1 < len(command):
            out.append(command[i:i + 2])
            prev, i = "\\", i + 2  # 이스케이프한 공백 뒤의 # 는 낱말 가운데다
            continue
        if c in "'\"" and quote in (None, c):
            quote = None if quote else c
        out.append(c)
        prev, i = c, i + 1
    return "".join(out)


def without_ansi_c(command):
    """따옴표 밖에서 시작하는 bash 의 $'...' 를 빈 따옴표로 바꾼다. shlex 가 못 읽는 꼴이라서다. 작은따옴표나
    큰따옴표 안의 $' 와 주석은 그대로 둔다(주석 속 작은따옴표에 따옴표 상태가 흔들리지 않게 주석은 건너뛴다).
    닫히지 않은 $' 는 그대로 둬 shlex 가 해석하지 못했다고 알리게 한다."""
    out, quote, prev, i, n = [], None, "\n", 0, len(command)
    while i < n:
        c = command[i]
        if quote is None and c == "#" and (prev.isspace() or prev in PUNCTUATION):
            end = command.find("\n", i)
            end = n if end < 0 else end
            out.append(command[i:end])
            prev, i = "#", end
            continue
        if quote is None and command.startswith("$'", i):
            j = i + 2
            while j < n and command[j] != "'":
                j += 2 if command[j] == "\\" else 1
            if j < n:
                out.append("''")
                prev, i = "'", j + 1
                continue
        if c == "\\" and quote != "'" and i + 1 < n:
            out.append(command[i:i + 2])
            prev, i = "\\", i + 2
            continue
        if c in "'\"" and quote in (None, c):
            quote = None if quote else c
        out.append(c)
        prev, i = c, i + 1
    return "".join(out)


def hide_quoted(command):
    """따옴표 안과 \\ 뒤의 연산자 글자를 사용 영역 글자로 바꾼다. shlex 는 따옴표를 벗긴 뒤 「">"」와 「>」를 같은 낱말로
    내어, 따옴표로 묶은 글자를 리다이렉트나 명령 구분으로 읽게 된다. segments 가 나눈 뒤 되돌린다."""
    out, quote, i, n = [], None, 0, len(command)
    while i < n:
        c = command[i]
        if c == "\\" and quote != "'" and i + 1 < n:
            out.append(c + command[i + 1].translate(HIDE))
            i += 2
            continue
        if c in "'\"" and quote in (None, c):
            quote = None if quote else c
        out.append(c.translate(HIDE) if quote else c)
        i += 1
    return "".join(out)


def segments(command):
    """명령 줄의 단순 명령 조각(토큰 목록)들. joined 에서 잇는 글자를 뺀 것이다."""
    return [seg for seg, _ in joined(command)]


def tokens(command):
    """명령 줄을 shlex 토큰으로 나눈다. heredoc 본문과 주석은 빼고, shlex 가 못 읽는 bash 의 $'...' 는 빈 따옴표로 바꾼다.
    따옴표 안이나 \\ 뒤의 연산자 글자는 숨겨 둔다(낱말은 SHOW 로 되돌려 쓴다).
    해석하지 못하면 ValueError."""
    # 리다이렉트에 붙은 fd 번호(2>, 1>&2)를 뗀다. shlex 는 「3 >」과 「3>」을 같은 낱말로 나눠, 나눈 뒤에는
    # 띄어 쓴 인자(gh pr merge 3 >/dev/null 의 PR 번호)와 가를 수 없다
    command = re.sub(r"(?<![\w$\"'/.~-])\d+(?=[<>])", "", without_heredoc_bodies(command))
    lex = shlex.shlex(hide_quoted(without_comments(without_ansi_c(command))), posix=True,
                      punctuation_chars=PUNCTUATION)
    lex.whitespace_split = True
    lex.whitespace = " \t\r"  # 줄바꿈은 명령을 나누는 글자로 읽는다
    lex.commenters = ""
    return list(lex)


def joined(command, assigned=None):
    """명령 줄을 실제로 실행될 단순 명령 조각(토큰 목록)과 그 뒤를 잇는 글자의 짝들로 나눈다. 앞에 붙은 환경 변수 지정과 리다이렉트(그 대상까지)는
    뗀다. 인용된 글자, heredoc 본문, 주석은 명령으로 치지 않는다. 해석하지 못하면 ValueError.
    shlex 가 못 읽는 bash 의 $'...' 는 빈 따옴표로 바꿔 읽는다. 인용된 글자라 명령으로 치지 않는 것은 같다.
    assigned 목록을 주면 변수 지정만 있는 조각(`D=/경로;`)을 (그 뒤에 올 조각의 번호, 이름, 값)으로 담는다."""
    segment, found, skip = [], [], False
    for tok in tokens(command) + [";"]:
        if tok and set(tok) <= CONTROL:
            alone = []
            while segment and "=" in segment[0] and not segment[0].startswith("-"):
                alone.append(segment[0].split("=", 1))
                segment = segment[1:]
            if not segment and assigned is not None:  # 명령 앞에 붙은 지정(D=x cmd)은 그 명령에만 듣는다
                assigned += [(len(found), name, value) for name, value in alone]
            if segment:
                found.append((segment, tok))  # 조각과 그 뒤를 잇는 글자(&&, ;, ||, 줄바꿈 등)
            segment, skip = [], False
        elif skip:
            skip = False  # 리다이렉트의 대상
        elif tok and set(tok) <= set("<>&"):
            skip = True  # 리다이렉트(>/dev/null, 2>&1, < f). 따옴표로 묶은 글자는 hide_quoted 가 숨겨 여기 오지 않는다
        else:
            segment.append(tok.translate(SHOW))
    return found


# git 의 전역 옵션 가운데 띄어 쓴 값을 받는 것. located 가 값째 뗀다
GIT_VALUE_OPTIONS = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--config-env", "--attr-source"}
PUSH_VALUE_OPTIONS = {"-o", "--push-option", "--repo", "--receive-pack", "--exec"}
MERGE_VALUE_OPTIONS = {"-m", "-F", "-s", "-X", "--strategy", "--strategy-option", "--file"}
RESERVED = {"!", "{", "if", "then", "elif", "else", "while", "until", "do"}
# 명령을 감싸는 명령과 그 옵션 가운데 값을 받는 것. job.py 의 log·red 와 같은 표다. timeout 은 옵션 뒤에 시간 하나를 더 받는다
WRAPPERS = job.WRAPPERS
WRAPPER_ARGS = {"timeout": 1}


def looks_up(seg):
    """`command -v cat`, `command -pv cat`, `command -p -V cat` 처럼 명령을 찾기만 하고 돌리지 않는 command 인가."""
    for a in seg[1:]:
        if a == "--" or not a.startswith("-"):
            return False
        if "v" in a or "V" in a:
            return True
    return False


def unwrapped(seg):
    """셸 예약어, 환경 변수 지정, 감싸는 명령(sudo -u root, env -i, timeout 5, nice -n 5, time -p)과 그 옵션을 뗀다."""
    seg = list(seg)
    while seg:
        if seg[0] in RESERVED or ("=" in seg[0] and not seg[0].startswith("-")):
            seg.pop(0)
            continue
        name = os.path.basename(seg[0])
        if name not in WRAPPERS or (name == "command" and looks_up(seg)):
            break
        seg.pop(0)
        while seg and seg[0].startswith("-") and seg[0] != "-":
            a = seg.pop(0)
            if a == "--":
                break
            if a in WRAPPERS[name] and seg:
                seg.pop(0)
        if name == "env" and seg and seg[0] == "-":
            seg.pop(0)
        del seg[:WRAPPER_ARGS.get(name, 0)]
    return seg


def expand_home(value, home=None, cwd=None):
    """`~`, `$HOME`, `${HOME}` 로 시작하는 경로의 그 머리를 홈으로, cwd 를 알면 `$PWD`, `${PWD}`, `$(pwd)`, `` `pwd` `` 를
    그 폴더로 펼친다. 세 훅이 같은 것을 쓴다. 그 밖의 셸 변수는 펼치지 않는다."""
    home = home or os.path.expanduser("~")
    for var in ("${HOME}", "$HOME", "~"):
        if value == var or value.startswith(var + "/"):
            return home + value[len(var):]
    for var in ("${PWD}", "$PWD", "$(pwd)", "`pwd`"):
        if cwd and (value == var or value.startswith(var + "/")):
            return cwd + value[len(var):]
    return value


def expand_assigned(value, known):
    """같은 명령 줄에서 앞서 정한 셸 변수(`D=/경로; cd $D/repo`)를 그 값으로 펼친다. 모르는 변수는 그대로 둔다."""
    return re.sub(r"\$(\w+)|\$\{(\w+)\}", lambda m: known.get(m.group(1) or m.group(2), m.group(0)), value)


def job_command(seg):
    """`job.py <명령> ...` 의 명령 이름. 아니면 None. 감싸서 부른 것(python3 -W x, uv run)도 치도록 조각 어디에 있든
    job.py 뒤의 낱말을 본다. 리뷰 훅도 같은 것을 쓴다."""
    for i, tok in enumerate(seg[:-1]):
        if os.path.basename(tok) == "job.py":
            return seg[i + 1]
    return None


def seconds(stamp):
    """세션 기록 줄의 시각(ISO)을 초로. 읽지 못하면 None."""
    try:
        return datetime.datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()
    except (AttributeError, ValueError):
        return None


def transcript_files(transcript):
    """세션 기록 파일과 그 하위 에이전트 기록 파일들."""
    return [transcript] + sorted(glob.glob(os.path.join(transcript[:-len(".jsonl")], "subagents", "*.jsonl")))


def folder(base, value, lexical=False):
    """cd 나 git -C 의 값으로 간 폴더. 셸 변수처럼 펼칠 수 없거나 없는 폴더면 None(알 수 없음)이다.
    lexical 이면 없는 폴더도 글자 그대로의 경로로 푼다(같은 줄에서 mkdir 한 폴더). `$HOME`, `${HOME}` 은 홈으로 펼친다."""
    value = expand_home(value, cwd=base)
    if "$" in value or "`" in value or (base is None and not os.path.isabs(os.path.expanduser(value))):
        return None
    path = os.path.normpath(os.path.join(base or "/", os.path.expanduser(value)))
    return path if lexical or os.path.isdir(path) else None


def located(command, cwd, lexical=False, keep_values=False):
    """명령 줄의 단순 명령 조각마다 (그 조각이 도는 폴더, 토큰들)을 돌려준다. 같은 명령 줄의 cd 를 따라가고,
    git 의 -C 는 그 조각의 폴더로 읽어 토큰에서 뗀다. 값을 받는 git 전역 옵션(-c 등)도 값째 떼고, keep_values 면
    -C 까지 값째 남긴다. 셸 예약어, 감싸는 명령, 리다이렉트는 뗀다.
    폴더를 알 수 없으면(셸 변수, 없는 폴더) 그 조각의 폴더는 None 이다. 부르는 쪽이 세션 폴더로 판정한다.
    같은 명령 줄에서 앞서 정한 셸 변수는 펼친다. 줄 밖에서 정한 변수는 알 수 없다.
    리다이렉트는 segments 가 이미 뗐다."""
    out, assigned, known = [], [], {}
    for i, (seg, join) in enumerate(joined(command, assigned)):
        for at, var, value in assigned:
            if at == i:
                known[var] = expand_assigned(value, known)
        seg = unwrapped(seg)
        if not seg:
            continue
        name = os.path.basename(seg[0])
        if name == "cd":
            target = next((a for a in seg[1:] if not a.startswith("-") or a == "-"), "~")
            if target != "-":
                # 없는 폴더를 글자 그대로 푸는 것은 && 로 이을 때뿐이다. cd 가 실패하면 && 뒤는 돌지 않지만,
                # ; || 줄바꿈 뒤는 앞 폴더에서 돈다
                target = expand_assigned(target, known)
                cwd = folder(cwd, target) or (folder(cwd, target, True) if lexical and join.startswith("&&") else None)
            continue
        here = cwd
        if name == "git":
            args, rest = [seg[0]], seg[1:]
            while rest and rest[0].startswith("-"):
                a = rest.pop(0)
                if a in GIT_VALUE_OPTIONS and rest:
                    value = rest.pop(0)
                    if a == "-C":
                        here = folder(here, expand_assigned(value, known), lexical)
                    if keep_values:
                        args += [a, value]
                    continue
                args.append(a)
            seg = args + rest
        out.append((here, seg))
    return out


def git_out(cwd, *args):
    try:
        r = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return r.stdout.strip() if r.returncode == 0 else ""


def worktree_of(cwd, branch):
    """cwd 의 레포에서 branch 가 체크아웃된 워크트리 경로. 없으면 None. 원격 추적 이름(origin/x)도 x 로 찾는다."""
    if not branch or not os.path.isdir(cwd):
        return None
    listing = git_out(cwd, "worktree", "list", "--porcelain")
    names = {branch[len(p):] for p in ("refs/heads/", "refs/remotes/origin/", "origin/") if branch.startswith(p)} | {branch}
    path = None
    for line in listing.split("\n"):
        if line.startswith("worktree "):
            path = line[len("worktree "):]
        elif line.startswith("branch refs/heads/") and line[len("branch refs/heads/"):] in names:
            return path
    return None


def job_at(cwd, merged_too=False):
    """cwd 의 워크트리에 job 기록이 있으면 (기록, 워크트리), 아니면 None. 기록은 워크트리마다 하나라, 병합 전 기록은
    브랜치 이름을 바꿨거나 다른 브랜치로 옮겼어도 이 워크트리의 job 이다. 병합이 기록된 작업은 merged_too 일 때만 치고
    (승인 창 훅은 병합 뒤에도 사람이 없다), 기록의 브랜치가 지금 브랜치일 때만 친다(같은 워크트리를 다른 일에 다시 쓴 경우)."""
    if not cwd or not os.path.isdir(cwd) or not job.git_dir(cwd):
        return None
    state = job.load(cwd)
    if state is None or (state["merged"] and (not merged_too or state.get("branch") != job.branch(cwd))):
        return None
    return state, cwd


def live(found, merged_too=False):
    """job_at 이 찾은 (기록, 워크트리)가 지금도 막을 job 인가. 「PR 까지만」 기록의 PR 이 GitHub 에서 병합됐으면(job.landed 가
    기록에 병합을 적는다) 병합이 기록된 작업과 같게 본다: merged_too 이고 기록의 브랜치가 지금 브랜치일 때만 친다.
    gh 를 부를 수 있으니 그 기록 때문에 막기 직전에만 부른다."""
    state, wt = found
    if not job.landed(wt, state)[0]:
        return True
    return merged_too and state.get("branch") == job.branch(wt)


WRONG_BASE = "이 작업의 base 는 %s 이고 합치는 곳(%s)은 base 가 아니다"  # check 에 나오지 않는 줄. 거부 안내가 이 머리로 가른다


def wrong_base(state, dest):
    """합치는 곳(dest)이 기록의 base 가 아니면 막는 글. base 가 없는 기록은 병합 조건(job.missing)이 막는다."""
    base = state.get("base")
    if not base or dest == base:
        return None
    return (WRONG_BASE + ". 계획서의 base 가 맞는지 보고 기록의 base 에 합친다") % (base, dest)


def into(found, dest):
    """job (기록, 워크트리)을 dest 브랜치로 합칠 때의 (기록, 워크트리, 빠진 것들). 작업 브랜치 자신이나 브랜치가 아닌 곳이면 None.
    자신은 워크트리의 지금 브랜치뿐이다. 기록의 branch 칸과 앞 이름(branches)은 이름을 바꾸기 전 이름이거나, base 가 아닌
    main 처럼 작업을 시작한 브랜치일 수 있다."""
    if not found or not dest:
        return None
    state, wt = found
    if dest == job.branch(wt):
        return None
    wrong = wrong_base(state, dest)
    return state, wt, [wrong] if wrong else job.missing(state, wt)


def git_words(seg):
    """located 가 준 git 조각의 하위 명령과 그 뒤 낱말. 값 없는 전역 옵션(--no-pager, -P, --git-dir=x)을 뗀다.
    git 조각이 아니면 빈 목록."""
    if not seg or os.path.basename(seg[0]) != "git":
        return []
    rest = seg[1:]
    while rest and rest[0].startswith("-"):
        rest = rest[1:]
    return rest


def merge_base_note(base):
    """base 와의 충돌을 푸는 길. rebase 거부와 충돌한 PR 열기 거부가 같은 글을 쓴다."""
    return ("base 와의 충돌은 `git fetch origin %s` 뒤 `git merge origin/%s` 로 풀고, 바뀐 HEAD 에서 green, 리뷰, "
            "그리고 `job.py check` 가 낡았다고 알리는 증거와 써 보기를 다시 한다. 묻고 멈추지 않는다." % (base, base))


def rebase_note(state):
    """job 에서 rebase 를 거부할 때 덧붙이는 다른 길. 새 PreToolUse 훅(ask_gate)과 승인 창 훅이 같은 글을 쓴다."""
    return " 이미 push 한 브랜치는 force push 없이 이력을 다시 쓸 수 없다. " + merge_base_note(state.get("base") or "<base>")


def rebases(command, cwd):
    """명령 줄에 git rebase 조각이 있는가. 해석하지 못하면 False."""
    try:
        return any(git_words(seg)[:1] == ["rebase"] for _, seg in located(command, cwd))
    except ValueError:
        return False


def merged_from(wt):
    """들이는 브랜치가 체크아웃된 워크트리 wt 의 job. 그 워크트리가 지금 기록의 base 에 있으면 None 이다. 병합 전 기록은
    브랜치를 옮겨도 그 워크트리의 job 이지만, base 를 들이는 것(다른 작업이 base 를 merge 하는 길)은 그 작업의 병합이 아니다."""
    found = job_at(wt)
    return None if found and job.branch(wt) == found[0].get("base") else found


def git_targets(here, seg):
    """`git merge`·`git push` 조각이 작업 브랜치를 다른 브랜치로 들이는 job 마다 (기록, 워크트리, 빠진 것들)."""
    seg = seg[:1] + git_words(seg)
    if len(seg) < 2 or os.path.basename(seg[0]) != "git" or seg[1] not in ("merge", "pull", "push"):
        return []
    values = PUSH_VALUE_OPTIONS if seg[1] == "push" else MERGE_VALUE_OPTIONS
    args, rest = [], seg[2:]
    while rest:
        a = rest.pop(0)
        if a in values:
            rest = rest[1:]
        elif not a.startswith("-"):
            args.append(a)
    if seg[1] in ("merge", "pull"):
        # pull 은 첫 인자가 원격이고 그 뒤가 합칠 브랜치다. 체크아웃한 브랜치가 없으면(detached) 합치는 곳은 브랜치가 아니다
        dest = job.branch(here)
        found = [into(merged_from(worktree_of(here, b)), dest) for b in (args if seg[1] == "merge" else args[1:])]
    else:
        found = []
        for spec in args[1:]:
            src, _, dst = spec.lstrip("+").partition(":")
            if dst.startswith("refs/") and not dst.startswith("refs/heads/"):
                continue  # 태그 같은 브랜치가 아닌 곳
            dst = dst[len("refs/heads/"):] if dst.startswith("refs/heads/") else dst
            src_job = job_at(here) if src in ("HEAD", "@", job.branch(here)) else job_at(worktree_of(here, src))
            found.append(into(src_job, dst))
    return [f for f in found if f]


def pr_branch(cwd, merge_args):
    """`gh pr merge` 의 PR 이 올라온 브랜치. 읽지 못하면 빈 글."""
    target, repo = pr_target(merge_args)
    try:
        r = subprocess.run(["gh", "pr", "view", *target, *repo, "--json", "headRefName", "-q", ".headRefName"],
                           cwd=cwd, capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return r.stdout.strip() if r.returncode == 0 else ""


def gh_target(here, merge_args):
    """`gh pr merge` 가 들이는 작업의 job (기록, 워크트리). PR 의 브랜치가 체크아웃된 워크트리의 기록이 먼저다(다른 작업의
    워크트리에서 합쳐도 그 PR 의 기록을 본다). PR 의 브랜치를 못 읽거나 그 워크트리가 없으면 그 폴더의 기록을 본다."""
    if here is None:
        return None
    return job_at(worktree_of(here, pr_branch(here, merge_args))) or job_at(here)


VALUE_FLAGS = {"-R", "--repo", "-t", "--subject", "-b", "--body", "-F", "--body-file",
               "-A", "--author-email", "--match-head-commit"}


def pr_target(merge_args):
    """`gh pr merge` 의 인자에서 (PR 지정, 저장소 지정)을 뽑는다. 값이 붙는 옵션의 값은 PR 로 치지 않는다."""
    target, repo, args = [], [], list(merge_args)
    while args:
        a = args.pop(0)
        if a in VALUE_FLAGS:
            value = args.pop(0) if args else ""
            if a in ("-R", "--repo"):
                repo = [a, value]
        elif not a.startswith("-") and not target:
            target = [a]
    return target, repo


def ci_problem(cwd, merge_args):
    """CI 가 아직 돌거나 실패했으면 그 이유. 통과했거나 CI 가 없거나 읽지 못하면 None."""
    target, repo = pr_target(merge_args)
    try:
        r = subprocess.run(["gh", "pr", "checks", *target, *repo], cwd=cwd, capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if r.returncode == 0:
        return None
    if r.returncode == 8:
        return "CI 가 아직 돌고 있다. 끝난 뒤 병합한다"
    if not r.stdout.strip():
        return None  # 검사 줄이 없다: CI 가 없거나(no checks reported) gh 가 PR 을 못 찾은 오류
    return "CI 가 실패했다. 원인을 고친 뒤 병합한다\n" + "\n".join(r.stdout.rstrip("\n").split("\n")[-10:])


def base_problem(cwd, merge_args, state):
    """PR 의 대상 브랜치(baseRefName)가 기록의 base 와 다르면 그 이유. 읽지 못하거나 기록에 base 가 없으면 None."""
    target, repo = pr_target(merge_args)
    try:
        r = subprocess.run(["gh", "pr", "view", *target, *repo, "--json", "baseRefName", "-q", ".baseRefName"],
                           cwd=cwd, capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if r.returncode != 0 or not r.stdout.strip():
        return None
    wrong = wrong_base(state, r.stdout.strip())
    return wrong and "%s. PR 의 대상 브랜치를 gh pr edit %s --base %s 로 바꾼 뒤 병합한다" % (
        wrong, " ".join(target + repo) or "<PR>", state["base"])


def head_problem(cwd, merge_args):
    """PR 의 최신 커밋이 검증한 로컬 HEAD 와 다르면 그 이유. gh 가 오류로 끝나거나 값을 못 읽으면 None."""
    target, repo = pr_target(merge_args)
    try:
        r = subprocess.run(["gh", "pr", "view", *target, *repo, "--json", "headRefOid", "-q", ".headRefOid"],
                           cwd=cwd, capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return None
    remote, local = r.stdout.strip(), job.head(cwd)
    if r.returncode != 0 or not remote or remote == local:
        return None
    return ("PR 의 최신 커밋(%s)이 검증한 로컬 HEAD(%s)와 다르다. push 하지 않은 커밋이 있거나 PR 에 다른 커밋이 올라왔다. "
            "맞춘 뒤 그 커밋에서 다시 검증하고 병합한다" % (job.short(remote), job.short(local)))


# gh pr create 의 옵션 가운데 띄어 쓴 값을 받는 것. 값을 --base 로 읽지 않게 값째 건너뛴다
CREATE_VALUE_FLAGS = {"-a", "--assignee", "-B", "--base", "-b", "--body", "-F", "--body-file", "-H", "--head",
                      "-l", "--label", "-m", "--milestone", "-p", "--project", "-r", "--reviewer", "-R", "--repo",
                      "-T", "--template", "-t", "--title", "--recover"}


def create_base(args):
    """`gh pr create` 의 인자에서 --base·-B 의 값. 없으면 None."""
    args, base = list(args), None
    while args:
        a = args.pop(0)
        if a in ("--base", "-B"):
            base = args.pop(0) if args else None
        elif a.startswith("--base="):
            base = a[len("--base="):]
        elif a.startswith("-B") and not a.startswith("--"):
            base = a[2:].lstrip("=")
        elif a in CREATE_VALUE_FLAGS and args:
            args.pop(0)
    return base


def conflicts(wt, base):
    """wt 의 HEAD 가 origin 의 base 와 충돌하면 충돌한 파일들. 충돌이 없거나, base 를 받아 오지 못했거나, git 이
    판정하지 못하면(merge-tree --write-tree 를 모르는 git, 시간 초과) 빈 목록이다.
    refspec 을 적어 받아 한 브랜치만 받는 clone 에서도 origin/<base> 를 최신으로 맞춘다."""
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    try:
        fetched = subprocess.run(["git", "fetch", "-q", "origin", "+refs/heads/%s:refs/remotes/origin/%s" % (base, base)],
                                 cwd=wt, capture_output=True, text=True, timeout=30, env=env)
        if fetched.returncode != 0:
            return []
        r = subprocess.run(["git", "-c", "core.quotePath=false", "merge-tree", "--write-tree", "--name-only",
                            "--no-messages", "HEAD", "refs/remotes/origin/" + base],
                           cwd=wt, capture_output=True, text=True, errors="replace", timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return []
    if r.returncode != 1:  # 0 은 충돌 없음, 그 밖은 git 이 판정하지 못한 것이다
        return []
    files = r.stdout.split("\n")[1:]  # 첫 줄은 만든 tree 다
    return [f for f in files if f] or ["(파일을 읽지 못했다)"]


def create_problem(here, seg):
    """`gh pr create` 조각이 base 와 충돌한 job 워크트리에서 도는가. 그렇다면 [(기록, 워크트리, [이유], 충돌 파일들)].
    세션 폴더로 되돌아가지 않는다. 다른 레포로 cd 한 줄이나 폴더를 알 수 없는 줄은 판정하지 않는다."""
    found = here is not None and job_at(here)
    if not found:
        return []
    state, wt = found
    base = create_base(seg[3:]) or state.get("base")
    files = base and conflicts(wt, base)
    if not files:
        return []
    reason = ("이 작업의 HEAD 가 origin/%s 와 충돌한다(%s). 충돌한 채로 연 PR 은 GitHub 이 병합 ref 를 만들지 못해 CI 가 "
              "돌지 않는다. %s 그 뒤 push 하고 PR 을 연다." %(base, ", ".join(files), merge_base_note(base)))
    return [(state, wt, [reason], files)]


def problems(command, cwd):
    """명령 줄이 base 로 들이는 job 마다 빠진 것을 모은다. (기록, 워크트리, 빠진 것들) 의 목록이고,
    충돌한 채로 PR 을 여는 조각은 넷째 칸에 충돌 파일들이 붙는다."""
    out = []
    for here, seg in located(command, cwd):
        try:  # 한 조각의 판정이 실패해도 같은 줄의 다른 병합 판정은 남긴다
            out += judge(here, seg, cwd)
        except Exception as e:
            print("fade merge_gate: %s 조각을 판정하지 못했다: %s" % (" ".join(seg[:3]), e), file=sys.stderr)
    return [o for o in out if o[2] and live(o[:2])]  # 막을 것이 남은 조각만 PR 이 병합된 「PR 까지만」 기록인지 본다


def judge(here, seg, cwd):
    """한 조각이 base 로 들이는 job 들의 (기록, 워크트리, 빠진 것들)."""
    if len(seg) >= 3 and os.path.basename(seg[0]) == "gh" and seg[1:3] == ["pr", "create"]:
        return create_problem(here, seg)
    if len(seg) >= 3 and os.path.basename(seg[0]) == "gh" and seg[1:3] == ["pr", "merge"]:
        # 폴더를 알 수 없거나(셸 변수, 없는 폴더) 그 폴더에서 기록을 못 찾으면(기록 없는 다른 레포 포함) 세션 폴더의 기록을 본다
        found = gh_target(here, seg[3:]) or (here != cwd and gh_target(cwd, seg[3:]))
        if not found:
            return []
        state, wt = found
        return [(state, wt, job.missing(state, wt) + [p for p in (base_problem(wt, seg[3:], state), ci_problem(wt, seg[3:]),
                                                                  head_problem(wt, seg[3:])) if p])]
    if here is None:
        # 폴더를 알 수 없는 git merge·pull·push(셸 변수, 실패했을 수 있는 cd 뒤)는 세션 폴더에서 도는 것으로 본다.
        # 실패한 cd 뒤의 ; || 줄바꿈은 앞 폴더(세션 폴더)에서 돈다. 삭제 훅이 「앞 폴더일 수 있다」로 막는 것과 같다
        here = cwd
    return git_targets(here, seg)


def main():
    data = json.load(sys.stdin)
    if data.get("tool_name") != "Bash":
        return
    command, session = data.get("tool_input", {}).get("command", ""), data.get("cwd") or os.getcwd()
    try:
        found = problems(command, session)
    except ValueError:  # 셸은 받지만 해석기가 못 읽는 줄. 병합 조건을 볼 수 없다
        here = MERGE_WORDS.search(command) and job_at(session)
        if not here or not live(here):
            return
        state, cwd = here
        left = ["명령 줄을 해석하지 못해 병합 조건을 볼 수 없다"]
        reason = "fade 병합 훅이 이 명령 줄을 해석하지 못했다. `gh pr merge` 를 다른 명령과 잇지 않고 따로 부른다."
        slip = "병합하려 했으나 막힘: " + left[0]
    else:
        if not found:
            return
        state, cwd, left = found[0][:3]
        if len(found[0]) > 3:  # 충돌한 채로 PR 을 열려 했다
            reason = "fade job: " + left[0]
            slip = "PR 을 열려 했으나 막힘: base 와 충돌(%s)" % ", ".join(found[0][3])
        else:
            # base 가 어긋난 줄(wrong_base, base_problem)만 check 에 나오지 않는다. 그 줄이 있을 때만 그 안내를 붙인다
            off_base = any(m.startswith(WRONG_BASE.split("%s")[0]) for m in left)
            reason = "fade job 의 병합 조건이 채워지지 않았다.\n" + "\n".join("- " + m for m in left) + \
                     "\n채운 뒤 `job.py check` 로 빠진 것이 없는지 보고 다시 병합한다. " + \
                     ("합치는 곳이 base 가 아니라는 줄은 check 에 나오지 않으니 기록의 base(`job.py show` 의 base 줄)에 합친다. "
                      if off_base else "") + "채울 수 없으면 병합하지 않고 보고한다."
            slip = "병합하려 했으나 막힘: " + "; ".join(left)
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                             "permissionDecisionReason": reason}}, ensure_ascii=False), flush=True)
    job.add_mistake(cwd, state, "gate", slip)  # 판정을 먼저 내보내 기록이 실패해도 막는다


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # 훅이 죽으면 막지도 허용하지도 않는다
        print("fade merge_gate: %s" % e, file=sys.stderr)
