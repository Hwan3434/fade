#!/usr/bin/env python3
"""job 의 작업 브랜치를 합치는 병합 직전에 job 기록을 본다.

보는 병합은 둘이다. `gh pr merge`(CI, PR 의 최신 커밋, PR 의 대상 브랜치도 본다), 그리고 다른 브랜치를 체크아웃한 곳에서
작업 브랜치를 합치는 `git merge`. 합쳐지는 브랜치의 job 을 먼저 찾고, 합치는 곳이 그 기록의 base 면 병합 조건을 보고,
base 가 아니면 기록이 다 채워졌어도 막는다(base 는 작업마다 start --base 로 적는다). job 기록이 없는 base 를 작업 브랜치로
합치는 `git merge` 는 보지 않는다(충돌 풀기). 기록은 세션의 현재 폴더만이 아니라 명령이 가리키는 폴더(같은 명령 줄의 cd,
git -C)와 병합하는 브랜치가 체크아웃된 워크트리에서 찾는다. gh pr merge 는 PR 의 브랜치(headRefName)로 워크트리를 찾는다.
막기 직전에, 막는 까닭인 기록이 PR 이 기록된 「PR 까지만」 기록이고 병합 기록이 없으면 gh 로 그 PR 을 본다. GitHub 에서
병합(MERGED)됐으면 그 기록에 병합을 적고 막지 않는다(job.landed). 열려 있거나 닫혔거나 gh 로 보지 못하면 지금처럼 막는다.

명령 줄은 shlex 로 낱말과 연산자를 나누는 것만으로 읽는다. bash 와 똑같이 읽으려 하지 않는다. heredoc 본문도 명령으로
읽히고, 따옴표 묘기나 셸 변수, `bash -c` 로 감춘 명령은 잡지 못하며 잡으려 하지도 않는다. 실수를 막는 난간이지 보안 경계가
아니다. shlex 가 못 읽은 줄과 훅이 예상하지 못한 오류로 죽은 줄은 run 의 한 규칙으로 다룬다. 삭제 훅도 같은 run 을 쓴다.
"""
import io
import json
import os
import re
import shlex
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "skills", "job"))
import job  # noqa: E402

# 못 읽은 줄이나 훅 오류일 때 이 훅이 보는 낱말. 삭제 훅의 낱말과 겹치지 않아 한 줄을 두 훅이 함께 거부하지 않는다
WORDS = re.compile(r"\bgh\s+pr\s+merge\b")
UNREAD_HEAD = "fade merge_gate 훅이 이 명령 줄을 읽지 못했다."  # hooklog 가 이 머리로 이 훅의 거부를 가린다
UNREAD = (" 명령을 나눠 단순하게 다시 쓴다(이 경우는 형태를 바꿔 다시 써도 된다). 커밋 메시지나 PR 본문 같은 긴 글은 "
          "Write 도구로 파일에 써서 `-F` 나 `--body-file` 로 넘긴다. 그래도 막히면 멈추고 보고한다.")
# 평소 거부 글에 붙인다. heredoc 본문도 명령으로 읽으니, 글이 명령으로 읽혀 막혔을 때 워커가 멈추지 않고 갈 길이다
AS_FILE = (" heredoc 본문이나 따옴표 밖의 글이 명령으로 읽혀 막힌 것이면, 그 글을 Write 도구로 파일에 써서 `-F` 나 "
           "`--body-file` 로 넘긴다.")
PUNCTUATION = ";&|()<>\n"
CONTROL = set(";&|()\n")  # 명령을 나누는 글자. < > 는 리다이렉트라 나누지 않는다


class Unread(ValueError):
    """shlex 가 명령 줄을 읽지 못했다(닫히지 않은 따옴표 등)."""


class Lines(io.StringIO):
    """shlex 는 주석을 만나면 readline 으로 줄바꿈까지 버려 다음 줄을 앞 명령에 붙인다. 줄바꿈은 남긴다."""

    def readline(self, *args):
        start = self.tell()
        line = super().readline(*args)
        if line.endswith("\n"):
            self.seek(start + len(line) - 1)
        return line


class Lexer(shlex.shlex):
    """bash 처럼 낱말 첫머리의 # 만 주석으로 읽는다. shlex 는 낱말 가운데의 # 부터 줄 끝도 버린다."""

    @property
    def commenters(self):
        return "#" if self.state == " " else ""

    @commenters.setter
    def commenters(self, value):
        pass


def tokens(command):
    """명령 줄의 낱말과 연산자. 주석은 뺀다. 못 읽으면 Unread."""
    # 리다이렉트에 붙은 fd 번호(2>&1 의 2)를 뗀다. 나눈 뒤에는 띄어 쓴 인자(gh pr merge 3 >log 의 3)와 가를 수 없다
    command = re.sub(r"(?<![\w$\"'/.~-])\d+(?=[<>])", "", command)
    lex = Lexer(Lines(command), posix=True, punctuation_chars=PUNCTUATION)
    lex.whitespace_split = True
    lex.whitespace = " \t\r"  # 줄바꿈은 명령을 나누는 글자로 읽는다
    try:
        return list(lex)
    except ValueError as e:
        raise Unread(str(e))


def segments(command):
    """명령 줄을 (단순 명령의 낱말들, 그 뒤를 잇는 연산자)로 나눈다. 리다이렉트는 그 대상째 뗀다."""
    out, seg, skip = [], [], False
    for tok in tokens(command) + [";"]:
        if tok and set(tok) <= CONTROL:  # 따옴표로 쓴 빈 인자("")는 빈 낱말로 나온다
            if seg:
                out.append((seg, tok))
            seg, skip = [], False
        elif skip:
            skip = False
        elif tok and set(tok) <= set("<>&"):
            skip = True
        else:
            seg.append(tok)
    return out


# git 의 전역 옵션 가운데 띄어 쓴 값을 받는 것. located 가 값째 뗀다
GIT_VALUE_OPTIONS = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--config-env", "--attr-source"}
MERGE_VALUE_OPTIONS = {"-m", "-F", "-s", "-X", "--strategy", "--strategy-option", "--file"}
RESERVED = {"!", "{", "if", "then", "elif", "else", "while", "until", "do"}
# 명령을 감싸는 명령과 그 옵션 가운데 값을 받는 것. job.py 의 log·red 와 같은 표다. timeout 은 옵션 뒤에 시간 하나를 더 받는다
WRAPPERS = job.WRAPPERS
WRAPPER_ARGS = {"timeout": 1}


def unwrapped(seg):
    """셸 예약어, 환경 변수 지정, 감싸는 명령(sudo -u root, env -i, timeout 5, nice -n 5, time -p)과 그 옵션을 뗀다."""
    seg = list(seg)
    while seg:
        if seg[0] in RESERVED or ("=" in seg[0] and not seg[0].startswith("-")):
            seg.pop(0)
            continue
        name = os.path.basename(seg[0])
        if name not in WRAPPERS:
            break
        seg.pop(0)
        while seg and seg[0].startswith("-") and seg[0] != "-":
            a = seg.pop(0)
            if a == "--":
                break
            if a in WRAPPERS[name] and seg:
                seg.pop(0)
        del seg[:WRAPPER_ARGS.get(name, 0)]
    return seg


def expand_home(value, home=None):
    """`~`, `$HOME`, `${HOME}` 로 시작하는 경로의 그 머리를 홈으로 펼친다. 그 밖의 셸 변수는 펼치지 않는다."""
    home = home or os.path.expanduser("~")
    for var in ("${HOME}", "$HOME", "~"):
        if value == var or value.startswith(var + "/"):
            return home + value[len(var):]
    return value


def folder(base, value, lexical=False):
    """cd 나 git -C 의 값으로 간 폴더. 셸 변수처럼 펼칠 수 없거나 없는 폴더면 None(알 수 없음)이다.
    lexical 이면 없는 폴더도 글자 그대로의 경로로 푼다(같은 줄에서 mkdir 한 폴더)."""
    value = expand_home(value)
    if "$" in value or "`" in value or (base is None and not os.path.isabs(value)):
        return None
    path = os.path.normpath(os.path.join(base or "/", value))
    return path if lexical or os.path.isdir(path) else None


def located(command, cwd, lexical=False):
    """명령 줄의 단순 명령 조각마다 (그 조각이 도는 폴더, 낱말들). 같은 줄의 단순한 `cd <경로>` 를 따라가고, git 의 -C 는
    그 조각의 폴더로 읽는다. git 전역 옵션의 값, 셸 예약어, 감싸는 명령, 리다이렉트는 뗀다. 폴더를 알 수 없으면(셸 변수,
    없는 폴더) None 이다. lexical 이면 && 로 이은 cd 의 없는 폴더는 글자 그대로 푼다(cd 가 실패하면 && 뒤는 돌지 않는다).
    못 읽으면 Unread."""
    out = []
    for seg, join in segments(command):
        seg = unwrapped(seg)
        if not seg:
            continue
        name = os.path.basename(seg[0])
        if name == "cd":
            target = next((a for a in seg[1:] if not a.startswith("-") or a == "-"), "~")
            if target != "-":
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
                        here = folder(here, value, lexical)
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
    """located 가 준 git 조각의 하위 명령과 그 뒤 낱말. 값 없는 전역 옵션(--no-pager, -P)을 뗀다. git 조각이 아니면 빈 목록."""
    if not seg or os.path.basename(seg[0]) != "git":
        return []
    rest = seg[1:]
    while rest and rest[0].startswith("-"):
        rest = rest[1:]
    return rest


def merge_base_note(base):
    """base 와의 충돌을 푸는 길. rebase 를 거부할 때 쓴다."""
    return ("base 와의 충돌은 `git fetch origin %s` 뒤 `git merge origin/%s` 로 풀고, 바뀐 HEAD 에서 green, 리뷰, "
            "그리고 `job.py check` 가 낡았다고 알리는 증거와 써 보기를 다시 한다. 묻고 멈추지 않는다." % (base, base))


def rebase_note(state):
    """job 에서 rebase 를 거부할 때 덧붙이는 다른 길. 승인 창 훅이 쓴다."""
    return " 이미 push 한 브랜치는 force push 없이 이력을 다시 쓸 수 없다. " + merge_base_note(state.get("base") or "<base>")


def rebases(command, cwd):
    """명령 줄에 git rebase 조각이 있는가. 못 읽으면 False."""
    try:
        return any(git_words(seg)[:1] == ["rebase"] for _, seg in located(command, cwd))
    except Unread:
        return False


def merged_from(wt):
    """들이는 브랜치가 체크아웃된 워크트리 wt 의 job. 그 워크트리가 지금 기록의 base 에 있으면 None 이다. 병합 전 기록은
    브랜치를 옮겨도 그 워크트리의 job 이지만, base 를 들이는 것(다른 작업이 base 를 merge 하는 길)은 그 작업의 병합이 아니다."""
    found = job_at(wt)
    return None if found and job.branch(wt) == found[0].get("base") else found


def git_targets(here, seg):
    """`git merge` 조각이 작업 브랜치를 다른 브랜치로 들이는 job 마다 (기록, 워크트리, 빠진 것들)."""
    words = git_words(seg)
    if words[:1] != ["merge"]:
        return []
    args, rest = [], words[1:]
    while rest:
        a = rest.pop(0)
        if a in MERGE_VALUE_OPTIONS:
            rest = rest[1:]
        elif not a.startswith("-"):
            args.append(a)
    dest = job.branch(here)  # 체크아웃한 브랜치가 없으면(detached) 합치는 곳은 브랜치가 아니다
    return [f for f in (into(merged_from(worktree_of(here, b)), dest) for b in args) if f]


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


def judge(here, seg, cwd):
    """한 조각이 base 로 들이는 job 들의 (기록, 워크트리, 빠진 것들)."""
    if len(seg) >= 3 and os.path.basename(seg[0]) == "gh" and seg[1:3] == ["pr", "merge"]:
        # 폴더를 알 수 없거나(셸 변수, 없는 폴더) 그 폴더에서 기록을 못 찾으면(기록 없는 다른 레포 포함) 세션 폴더의 기록을 본다
        found = gh_target(here, seg[3:]) or (here != cwd and gh_target(cwd, seg[3:]))
        if not found:
            return []
        state, wt = found
        return [(state, wt, job.missing(state, wt) + [p for p in (base_problem(wt, seg[3:], state), ci_problem(wt, seg[3:]),
                                                                  head_problem(wt, seg[3:])) if p])]
    # 폴더를 알 수 없는 git merge(셸 변수, 실패했을 수 있는 cd 뒤)는 세션 폴더에서 도는 것으로 본다
    return git_targets(cwd if here is None else here, seg)


def problems(command, cwd):
    """명령 줄이 base 로 들이는 job 마다 빠진 것을 모은다. (기록, 워크트리, 빠진 것들) 의 목록."""
    out = []
    for here, seg in located(command, cwd):
        out += judge(here, seg, cwd)
    return [o for o in out if o[2] and live(o[:2])]  # 막을 것이 남은 조각만 PR 이 병합된 「PR 까지만」 기록인지 본다


def reason(command, cwd):
    """막을 병합이면 거부 글, 아니면 None."""
    found = problems(command, cwd)
    if not found:
        return None
    left = found[0][2]
    # base 가 어긋난 줄(wrong_base, base_problem)만 check 에 나오지 않는다. 그 줄이 있을 때만 그 안내를 붙인다
    off_base = any(m.startswith(WRONG_BASE.split("%s")[0]) for m in left)
    return ("fade job 의 병합 조건이 채워지지 않았다.\n" + "\n".join("- " + m for m in left) +
            "\n채운 뒤 `job.py check` 로 빠진 것이 없는지 보고 다시 병합한다. " +
            ("합치는 곳이 base 가 아니라는 줄은 check 에 나오지 않으니 기록의 base(`job.py show` 의 base 줄)에 합친다. "
             if off_base else "") + "채울 수 없으면 병합하지 않고 보고한다." + AS_FILE)


def run(name, head, words, judge):
    """두 Bash 훅(이 훅과 삭제 훅)의 main. judge(명령, 세션 폴더)가 낸 거부 글이 있으면 거부한다.
    shlex 가 못 읽었거나(Unread) judge 가 예상하지 못한 오류로 죽었으면, 그 훅의 낱말(words)이 줄에 있을 때만
    「읽지 못했다」로 거부하고 없으면 판정하지 않는다. job 기록과 상관없이 모든 세션에 건다. 못 읽은 줄은 stderr 를 남기지
    않고, 예상하지 못한 오류는 stderr 에 `fade <훅>:` 을 남긴다. Bash 가 아니거나 명령이 비었으면 판정하지 않는다."""
    data = json.load(sys.stdin)
    if data.get("tool_name") != "Bash":
        return
    command = (data.get("tool_input") or {}).get("command")
    if not command or not isinstance(command, str):
        return
    try:
        why = judge(command, data.get("cwd") or os.getcwd())
    except Exception as e:
        if not isinstance(e, Unread):
            print("fade %s: %s" % (name, e), file=sys.stderr)
        why = head + UNREAD if words.search(command) else None
    if why:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                                 "permissionDecisionReason": why}}, ensure_ascii=False))


def main():
    run("merge_gate", UNREAD_HEAD, WORDS, lambda command, cwd: reason(command, cwd))


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # 입력이 깨지는 등 명령을 읽기 전에 죽으면 막지도 허용하지도 않는다
        print("fade merge_gate: %s" % e, file=sys.stderr)
