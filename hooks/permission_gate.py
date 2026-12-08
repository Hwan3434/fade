#!/usr/bin/env python3
"""fade job 에서 승인 창이 뜨려 하면 기다리지 않고 거부한다.

job 은 사람을 기다리지 않고 병합까지 간다. 그래서 job 기록이 있는 워크트리(병합이 기록된 작업도)에 닿는 일이면
사람이 자리에 있든 없든 늘 거부하고, 막힌 명령으로 남긴다. 병합 전 기록은 브랜치를 옮겨도 그 워크트리의 job 이고, 병합이 기록된
작업은 기록의 브랜치가 지금 브랜치일 때만 본다(merge_gate.job_at). 기록은 명령이 가리키는 폴더(같은
명령 줄의 cd, git -C)와 파일 도구가 고치는 파일의 폴더, 세션의 현재 폴더, 세션을 띄운 폴더(`CLAUDE_PROJECT_DIR`) 순서로
찾는다. 워커가 cd 로 다른 레포에 가 있어도 아무도 답하지 않는 승인 창 앞에서 기다리지 않게 한다.
PR 이 기록된 「PR 까지만」 기록은 거부하기 직전에 gh 로 그 PR 을 보아 GitHub 에서 병합됐으면 병합을 적고, 병합이 기록된 작업처럼 본다.
그 밖의 세션이나 이 훅이 오류로 죽은 경우에는 아무 판정도 내지 않고 평소처럼 승인 창이 뜬다. 막기만 하고 허용은 하지 않는다. 거부하면 실수 기록에 한 줄 남긴다.
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "skills", "job"))
import job  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import merge_gate  # noqa: E402


def touched_job(data):
    """승인 창을 띄우려는 일이 닿는 job 의 (기록, 워크트리). 없으면 None."""
    cwd = data.get("cwd") or os.getcwd()
    tool_input = data.get("tool_input") or {}
    try:
        places = [here for here, _ in merge_gate.located(tool_input.get("command") or "", cwd)]
    except ValueError:  # 셸은 받지만 shlex 가 못 읽는 명령($'...' 등)은 세션 폴더로만 판정한다
        places = []
    for key in ("file_path", "notebook_path", "path"):
        if isinstance(tool_input.get(key), str):
            path = os.path.join(cwd, tool_input[key])
            while path and not os.path.isdir(path) and os.path.dirname(path) != path:
                path = os.path.dirname(path)  # 아직 없는 폴더에 쓰는 Write 는 있는 가장 가까운 위 폴더로 찾는다
            places.append(path)
    for place in [p for p in places if p] + [cwd, os.environ.get("CLAUDE_PROJECT_DIR")]:
        found = merge_gate.job_at(place, merged_too=True)
        if found and merge_gate.live(found, merged_too=True):  # PR 이 병합된 「PR 까지만」 기록이면 다음 폴더를 본다
            return found
    return None


def main():
    data = json.load(sys.stdin)
    found = touched_job(data)
    if not found:
        return
    state, cwd = found
    what = data.get("tool_name", "")
    command = (data.get("tool_input") or {}).get("command")
    if command:
        what += " `" + command + "`"
    message = ("fade job 이라 승인을 기다리지 않고 거부했다: " + what + ". 형태를 바꿔 다시 시도하지 않는다. "
               "완료 기준을 채우는 데 꼭 필요한 일이면 `job.py ask --stop \"<막힌 자리와 이유, 사람에게 물을 것>\"` 으로 남기고 "
               "보고한 뒤 끝낸다. 필요하지 않은 곁가지(정리, 미리 보기, 병합 뒤 단계)면 그 일을 빼고 진행하고 보고에 적는다.")
    if command and merge_gate.rebases(command, data.get("cwd") or os.getcwd()):
        message += merge_gate.rebase_note(state)
    if any(isinstance((data.get("tool_input") or {}).get(k), str) for k in ("file_path", "notebook_path")):
        message += (" 레포의 훅이나 설정이 사람 확인을 요구하는 파일(보호 경로)을 고치는 일이면, 고친 내용을 보호 경로 밖의 "
                    "초안 파일에 쓰고 `job.py ask --stop \"<바뀌는 내용 요약>\" --patch <레포 경로> <초안 파일>` 로 넘겨 "
                    "사람이 적용하게 한다. Bash 로 그 파일에 직접 쓰지 않는다.")
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PermissionRequest",
                                             "decision": {"behavior": "deny", "message": message, "interrupt": False}}},
                     ensure_ascii=False), flush=True)
    job.add_mistake(cwd, state, "permission", "승인이 필요한 일을 하려 했다: " + what)  # 판정을 먼저 내보내 기록이 실패해도 거부한다


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # 훅이 죽으면 판정하지 않고 평소 승인 창으로 넘긴다
        print("fade permission_gate: %s" % e, file=sys.stderr)
