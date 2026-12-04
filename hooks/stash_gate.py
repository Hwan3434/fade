#!/usr/bin/env python3
"""job 이 도는 워크트리에서 stash 를 새로 만드는 명령을 막는다.

stash 목록은 레포의 모든 워크트리가 함께 쓴다. job 이 만든 stash 가 남으면 어느 세션 것인지 가릴 수 없고, 다른 세션이
꺼내 갈 수 있다. 그래서 아직 끝나지 않은 job 의 워크트리에서 도는 `git stash`, `git stash push`, `git stash save` 를
막는다(`git stash -u` 처럼 옵션만 붙인 것도 push 다). 끝난 job 은 병합이 기록된 작업과, PR 까지만인데 PR 을 올린 작업이다.
폴더는 같은 명령 줄의 cd 와 git -C 를 따라 정하고, 알 수 없으면 세션의 현재 폴더로 본다. 막기만 하고 허용은 하지 않는다.
막지 않는 것: 보기와 꺼내기(list, show, apply, pop, drop, branch, clear), job 기록이 없는 폴더, 끝난 job.
사람이 터미널에서 직접 치는 명령은 훅을 거치지 않는다.
못 막는 것: 따옴표에 든 명령(`sh -c 'git stash'`), git 별칭, `git stash create` 뒤의 `store`.
이 훅이 오류로 죽거나 명령을 해석하지 못하면 판정하지 않고 평소 권한 흐름으로 넘긴다. 실수를 막는 난간이지 보안 경계가 아니다.
"""
import json
import os
import sys

MAKES = ("push", "save")


def made_stash(command, cwd):
    """job 이 도는 워크트리에서 stash 를 새로 만드는 조각의 글. 없으면 None. 해석하지 못하면 ValueError."""
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import merge_gate  # stash 를 말하는 명령에서만 읽는다. Bash 호출마다 도는 훅이라 나머지는 가볍게 끝낸다

    for here, seg in merge_gate.located(command, cwd):
        if os.path.basename(seg[0]) != "git":
            continue
        rest = seg[1:]
        while rest and rest[0].startswith("-"):  # located 가 값을 떼고 남긴 git 의 옵션(--no-pager 등)
            rest = rest[1:]
        if not rest or rest[0] != "stash":
            continue
        sub = rest[1] if len(rest) > 1 else ""
        if not sub or sub.startswith("-") or sub in MAKES:
            found = merge_gate.job_at(here or cwd)  # 병합이 기록된 작업은 여기서 빠진다
            if found and not (found[0]["scope"] == "pr" and found[0]["pr"]):  # PR 까지만인 작업은 PR 을 올리면 끝난다
                return " ".join(seg)
    return None


def main():
    data = json.load(sys.stdin)
    if data.get("tool_name") != "Bash":
        return
    command = (data.get("tool_input") or {}).get("command")
    if not command or "stash" not in command:
        return
    found = made_stash(command, data.get("cwd") or os.getcwd())
    if not found:
        return
    reason = ("fade job 이 도는 워크트리라 stash 를 새로 만드는 명령을 막았다(`%s`). stash 목록은 레포의 모든 워크트리가 "
              "함께 써서, 남으면 어느 세션 것인지 가릴 수 없고 다른 세션이 꺼내 갈 수 있다. 잠깐 치울 변경은 커밋으로 남긴다. "
              "사용자가 stash 를 시킨 것이면 이 명령을 사용자에게 건네 직접 돌리게 한다." % found)
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                             "permissionDecisionReason": reason}}, ensure_ascii=False))


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # 훅이 죽으면 막지도 허용하지도 않는다
        print("fade stash_gate: %s" % e, file=sys.stderr)
