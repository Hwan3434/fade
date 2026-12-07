#!/usr/bin/env python3
"""설정의 확인 요구 규칙(permissions.ask 의 Bash 규칙)을 git 전역 옵션이나 옵션 순서를 바꾼 명령에도 다시 견준다.

Claude Code 는 Bash 규칙을 명령 글자의 앞부분으로 견준다. 그래서 `Bash(git rebase:*)` 는 `git -c user.name=x rebase` 나
`git reset -q --hard` 를 놓친다. fade 를 깐 모든 세션의 Bash 호출에 걸리고, 걸리면 ask 를 낸다. 대상 목록을 따로 두지 않고
Claude Code 가 읽는 자리의 설정 파일에서 ask 규칙을 읽는다: 사용자 설정(`CLAUDE_CONFIG_DIR` 가 있으면 그 아래, 없으면
`~/.claude`), 세션을 띄운 폴더(`CLAUDE_PROJECT_DIR`)의 `.claude/settings.json` 과 `.claude/settings.local.json`, git 레포면
메인 체크아웃 맨 위의 `.claude/settings.local.json`. cd 나 git -C 로 가리킨 다른 레포의 설정은 보지 않는다.
깨진 설정 파일은 그 파일만 건너뛴다. 관리자 설정(managed-settings)은 읽지 않는다.

견주는 법: git 규칙은 규칙과 명령 모두 하위 명령 앞의 전역 옵션(-c 값, -C 폴더, --no-pager 등)을 뗀다. 남은 낱말 가운데
옵션은 순서 없이 모두 있어야 하고(-fq 처럼 붙인 짧은 옵션은 풀어 본다), 나머지 낱말은 앞에서부터 맞아야 한다(`*` 는 아무
낱말이나 여러 낱말). 규칙 끝의 `:*` 와 ` *` 는 「뒤는 무엇이든」이고, `*` 가 없는 규칙은 낱말이 모두 같을 때만 건다.
git 이 아닌 규칙은 감싸는 명령과 환경 변수 지정을 뗀 명령의 앞부분으로 견준다. 명령 해석은 병합 훅과 같다(인용된 글자,
heredoc 본문, 주석은 명령으로 치지 않는다).

못 잡는 것: 하위 명령 옵션의 값(`push -o ci.skip origin main`)이 규칙의 위치 낱말 사이에 끼는 꼴, 가운데 `*` 가 있고
끝이 닫힌 규칙에 옵션이 더 붙은 꼴, 따옴표에 든 명령(`sh -c 'git rebase x'`), git 별칭. 붙여 쓴 짧은 옵션의 값(`-ofoo`)은
글자마다 옵션으로 풀어 본다.

deny 규칙은 다시 견주지 않는다. 사용자가 `git push:*` 를 거부하고 `git -c credential.helper=… push` 만 쓰게 하는 설정에서
그 push 를 막게 된다. allow 는 내지 않는다.
명령이 닿는 폴더(같은 줄의 cd, git -C)나 세션 폴더에 job 기록이 있으면 ask 대신 deny 를 내고 실수 기록에 한 줄 남긴다.
ask 로 뜬 승인 창에서 승인 창 훅이 돈다는 데 기대지 않는다. rebase 의 거부에는 base 를 merge 하는 길을 붙인다.
이 훅이 오류로 죽거나 명령을 해석하지 못하면 판정하지 않고 평소 권한 흐름으로 넘긴다. 실수를 막는 난간이지 보안 경계가 아니다.
"""
import json
import os
import re
import shlex
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import merge_gate  # noqa: E402

job = merge_gate.job


def settings_files(project, home):
    """Claude Code 가 ask 규칙을 읽는 설정 파일들(문서 settings). 같은 파일은 한 번만."""
    user = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(home, ".claude")
    files = [os.path.join(user, "settings.json"), os.path.join(project, ".claude", "settings.json"),
             os.path.join(project, ".claude", "settings.local.json")]  # 띄운 폴더의 local 은 예전 버전이 둔 자리다
    root = job.main_checkout(project) if os.path.isdir(project) else ""
    if root and os.path.isdir(root) and os.path.realpath(root) != os.path.realpath(home):
        files.append(os.path.join(root, ".claude", "settings.local.json"))  # git 레포에서는 메인 체크아웃 맨 위
    seen, out = set(), []
    for f in files:
        if os.path.realpath(f) not in seen:
            seen.add(os.path.realpath(f))
            out.append(f)
    return out


def ask_rules(files):
    """(규칙 글, 파일) 목록. 없거나 깨진 파일은 건너뛴다."""
    out = []
    for path in files:
        try:
            with open(path, encoding="utf-8") as f:
                rules = (json.load(f).get("permissions") or {}).get("ask") or []
        except (OSError, ValueError, AttributeError):
            continue
        if isinstance(rules, list):
            out += [(r, path) for r in rules if isinstance(r, str)]
    return out


def parsed(rule):
    """Bash 규칙의 (낱말들, 뒤는 무엇이든인가). Bash 규칙이 아니거나 모든 명령에 걸리는 규칙(비켜 갈 꼴이 없다)이면 None."""
    m = re.fullmatch(r"\s*Bash\((.*)\)\s*", rule, re.S)
    if not m:
        return None
    spec, open_end = m.group(1).strip(), False
    if spec.endswith(":*"):
        spec, open_end = spec[:-2], True
    try:
        words = shlex.split(spec)
    except ValueError:
        return None
    if words and words[-1] == "*":
        words, open_end = words[:-1], True
    elif words and words[-1].endswith("*"):
        open_end = True
    return (words, open_end) if words else None


def without_globals(words):
    """git 의 낱말들에서 하위 명령 앞의 전역 옵션(값을 받는 것은 값째)을 뗀다."""
    rest = list(words)
    while rest and rest[0].startswith("-"):
        rest = rest[2:] if rest[0] in merge_gate.GIT_VALUE_OPTIONS else rest[1:]
    return rest


def options_and_rest(words):
    """옵션 낱말들(집합)과 나머지 낱말들(목록). 붙인 짧은 옵션(-fq)은 풀고, --x=y 는 --x 로도 친다. -- 뒤는 옵션이 아니다."""
    opts, rest, done = set(), [], False
    for w in words:
        if done or not w.startswith("-") or w == "-":
            rest.append(w)
        elif w == "--":
            done = True
        elif w.startswith("--"):
            opts |= {w, w.split("=", 1)[0]}
        else:
            opts |= {"-" + c for c in w[1:]}
    return opts, rest


def word_hits(pattern, word):
    return re.fullmatch(".*".join(re.escape(p) for p in pattern.split("*")), word, re.S) is not None


def words_hit(pattern, words, open_end):
    """낱말 목록이 규칙의 낱말들에 맞는가. 낱말 하나뿐인 `*` 는 낱말 몇 개든(없어도) 맞는다."""
    if not pattern:
        return open_end or not words
    if pattern[0] == "*":
        return any(words_hit(pattern[1:], words[i:], open_end) for i in range(len(words) + 1))
    return bool(words) and word_hits(pattern[0], words[0]) and words_hit(pattern[1:], words[1:], open_end)


def hits(rule, seg):
    """규칙 (낱말들, 뒤는 무엇이든인가)이 located 의 조각에 걸리는가."""
    words, open_end = rule
    if words[0] == "git":
        if os.path.basename(seg[0]) != "git":
            return False
        rule_opts, rule_rest = options_and_rest(without_globals(words[1:]))
        opts, rest = options_and_rest(merge_gate.git_words(seg))
        if not rule_opts <= opts or (not open_end and opts != rule_opts):
            return False
        return bool(rule_rest) and words_hit(rule_rest, rest, open_end)
    return words_hit(words, seg, open_end)


def matched(command, cwd, rules):
    """걸린 (규칙 글, 파일, 조각 글, 조각의 폴더들). 없으면 None. 해석하지 못하면 ValueError."""
    segs = merge_gate.located(command, cwd)
    for text, path in rules:
        rule = parsed(text)
        if not rule:
            continue
        for _, seg in segs:
            if hits(rule, seg):
                return text, path, " ".join(seg), [here for here, _ in segs]
    return None


def main():
    data = json.load(sys.stdin)
    if data.get("tool_name") != "Bash":
        return
    command = (data.get("tool_input") or {}).get("command")
    if not command:
        return
    cwd = data.get("cwd") or os.getcwd()
    home = os.path.expanduser("~")
    rules = ask_rules(settings_files(os.environ.get("CLAUDE_PROJECT_DIR") or cwd, home))
    found = matched(command, cwd, rules) if rules else None
    if not found:
        return
    rule, path, seg, places = found
    reason = ("`%s` 는 %s 의 permissions.ask `%s` 에 걸린다. git 의 전역 옵션이나 옵션 순서를 바꿔도 같은 명령이다."
              % (seg, path, rule))
    in_job = next((f for f in (merge_gate.job_at(p, merged_too=True) for p in [p for p in places if p] + [cwd]) if f),
                  None)
    if not in_job:
        decision = "ask"
    else:
        decision = "deny"
        reason = ("fade job 이라 확인을 기다리지 않고 거부했다: " + reason + " 형태를 바꿔 다시 시도하지 않는다. "
                  "완료 기준을 채우는 데 꼭 필요한 일이면 `job.py ask --stop \"<막힌 자리와 이유, 사람에게 물을 것>\"` 으로 "
                  "남기고 보고한 뒤 끝낸다. 필요하지 않은 곁가지면 그 일을 빼고 진행하고 보고에 적는다.")
        if merge_gate.rebases(command, cwd):
            reason += merge_gate.rebase_note(in_job[0])
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": decision,
                                             "permissionDecisionReason": reason}}, ensure_ascii=False), flush=True)
    if in_job:  # 판정을 먼저 내보내 기록이 실패해도 거부한다
        job.add_mistake(in_job[1], in_job[0], "permission", "확인이 필요한 명령을 하려 했다: Bash `%s`" % command)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # 훅이 죽으면 판정하지 않고 평소 권한 흐름으로 넘긴다
        print("fade ask_gate: %s" % e, file=sys.stderr)
