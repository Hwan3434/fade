import json
import os
import queue
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
JOB = os.path.join(ROOT, "skills", "job", "job.py")
RUN = os.path.join(ROOT, "tests", "run.py")
HOOKLOG = os.path.join(ROOT, "bin", "hooklog.py")
GATE = os.path.join(ROOT, "hooks", "merge_gate.py")
PERMISSION = os.path.join(ROOT, "hooks", "permission_gate.py")
DESTRUCTIVE = os.path.join(ROOT, "hooks", "destructive_gate.py")
STDIN = os.path.join(ROOT, "hooks", "stdin_gate.py")
STASH = os.path.join(ROOT, "hooks", "stash_gate.py")
ASK = os.path.join(ROOT, "hooks", "ask_gate.py")
AGENTS = os.path.join(ROOT, "agents")
READMES = ("README.md", "README.en.md")

# 테스트가 부르는 job.py 와 훅이 사용자의 실제 실수 기록(~/.claude/fade/mistakes.jsonl)에 쓰지 않게,
# 이 모듈을 읽는 순간 모든 하위 프로세스가 물려받을 기록 경로를 임시 폴더로 바꾼다.
_MISTAKES_DIR = tempfile.TemporaryDirectory()
os.environ["FADE_MISTAKES"] = os.path.join(_MISTAKES_DIR.name, "mistakes.jsonl")

# 훅은 세션을 띄운 폴더(CLAUDE_PROJECT_DIR)로도 job 기록을 찾는다. 테스트를 띄운 세션의 폴더(job 워크트리일 수 있다)에
# 판정이 기대지 않게 지운다. 그 값이 필요한 테스트는 env 로 직접 준다.
os.environ.pop("CLAUDE_PROJECT_DIR", None)

# git init 의 첫 브랜치 이름은 사용자 설정(init.defaultBranch)마다 다르다. CI 러너처럼 설정이 없을 때의 git 기본값(master)으로
# 모든 하위 프로세스를 맞춰, main 을 쓰는 테스트가 개발자의 전역 설정에 기대어 통과하지 않게 한다.
os.environ.update(GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="init.defaultBranch", GIT_CONFIG_VALUE_0="master")

# job.py pr 과 병합 훅은 gh 로 GitHub 에 묻는다. fake_gh 를 두지 않은 테스트가 진짜 GitHub 과 네트워크, gh 로그인에 기대지
# 않게, 늘 실패하는 gh 를 PATH 맨 앞에 둔다. fake_gh 를 쓰는 테스트는 그 폴더를 다시 앞에 둔다.
_NO_GH = tempfile.TemporaryDirectory()
with open(os.path.join(_NO_GH.name, "gh"), "w", encoding="utf-8") as _f:
    _f.write("#!/bin/sh\necho '테스트의 기본 gh: 진짜 GitHub 에 묻지 않는다' >&2\nexit 1\n")
os.chmod(os.path.join(_NO_GH.name, "gh"), 0o755)
os.environ["PATH"] = _NO_GH.name + os.pathsep + os.environ["PATH"]

# 커밋 뒤 git 이 띄우는 자동 정리(maintenance, gc)는 테스트 레포에서 뒤로 돌며 .git 안에 잠금 파일을 만들었다 지운다.
# copied() 의 복사나 임시 폴더 정리와 겹치면 사라진 파일을 복사하려다 실패한다(macOS 러너에서 겪었다). 테스트에서는 끈다
_count = int(os.environ.get("GIT_CONFIG_COUNT", "0"))
for _i, (_key, _value) in enumerate((("maintenance.auto", "false"), ("gc.auto", "0")), _count):
    os.environ["GIT_CONFIG_KEY_%d" % _i], os.environ["GIT_CONFIG_VALUE_%d" % _i] = _key, _value
os.environ["GIT_CONFIG_COUNT"] = str(_count + 2)


def mistakes(path=None):
    """실수 기록의 줄들. 파일이 없으면 빈 목록."""
    path = path or os.environ["FADE_MISTAKES"]
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def git_repo():
    """main 에 빈 커밋 하나가 있는 레포. job.py start 는 --base 의 브랜치가 있어야 시작하니 테스트의 base 인 main 을 둔다."""
    d = tempfile.TemporaryDirectory()
    subprocess.run(["git", "init", "-q", "-b", "main", d.name], check=True)
    subprocess.run(["git", "-c", "user.name=fade-test", "-c", "user.email=fade-test@example.invalid",
                    "commit", "-q", "--allow-empty", "-m", "처음"], cwd=d.name, check=True)
    return d


def copied(src, dir=None):
    """src 를 새 임시 폴더에 수정 시각까지 그대로 복사한다. 클래스에서 한 번 만든 레포를 테스트마다 새것처럼 쓰려고.
    job.py 는 기록을 .git 안에 두니 워크트리와 함께 옮겨야 한다."""
    d = tempfile.TemporaryDirectory(dir=dir)
    shutil.copytree(src, d.name, symlinks=True, dirs_exist_ok=True)
    return d


def must(r):
    """setUpClass 처럼 self.assertEqual 을 쓸 수 없는 곳에서, 명령이 실패하면 그 오류로 멈춘다."""
    if r.returncode != 0:
        raise AssertionError(r.stderr)
    return r


def commit_and_switch(cwd, branch):
    """빈 커밋을 하나 만들고 새 브랜치로 옮긴다. CI 러너에는 git 사용자 정보가 없어 여기서 준다."""
    subprocess.run(["git", "-c", "user.name=fade-test", "-c", "user.email=fade-test@example.invalid",
                    "commit", "-q", "--allow-empty", "-m", "x"], cwd=cwd, check=True)
    subprocess.run(["git", "switch", "-q", "-c", branch], cwd=cwd, check=True)


def commit_file(cwd, name, text, message="수정"):
    """파일 하나를 쓰고 그것만 담아 커밋한다."""
    path = os.path.join(cwd, name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    subprocess.run(["git", "add", name], cwd=cwd, check=True)
    subprocess.run(["git", "-c", "user.name=fade-test", "-c", "user.email=fade-test@example.invalid",
                    "commit", "-q", "-m", message], cwd=cwd, check=True)


def job(cwd, *args, env=None):
    return subprocess.run([sys.executable, JOB, *args], cwd=cwd, capture_output=True, text=True, env=env)


def saved(cwd, env=None):
    """`show --save` 가 파일에 쓴 기록 전문. 전문은 이 파일로만 나온다."""
    r = job(cwd, "show", "--save", env=env)
    if r.returncode != 0:
        raise AssertionError(r.stderr)
    with open(r.stdout.strip(), encoding="utf-8") as f:
        return f.read()


def hook(path, payload, env=None, crash=False):
    """훅을 부른다. 훅은 죽어도 종료 코드 0 으로 끝나 막지도 허용하지도 않고 stderr 에 `fade <훅 이름>:` 만 남기니,
    그 글이 있으면 테스트를 실패시킨다. 일부러 죽이는 테스트만 crash=True 로 연다."""
    r = subprocess.run([sys.executable, path], input=payload if isinstance(payload, str) else json.dumps(payload),
                       capture_output=True, text=True, env=env)
    name = os.path.splitext(os.path.basename(path))[0]
    if r.returncode != 0 or (not crash and "fade %s:" % name in r.stderr):
        raise AssertionError("훅 %s 이 죽었다(종료 코드 %d): %s" % (name, r.returncode, r.stderr))
    return r


def fake_gh(dirpath, exit_code=0, output="", error="", head=None, head_exit=0, api=None, branch=None, base=None,
            pr_state=None):
    """PATH 앞에 둘 가짜 gh. 아래 꼴의 명령에만 답하고, 그 밖의 것은 stderr 에 `가짜 gh: 모르는 명령` 을 내고
    종료 코드 64 로 끝난다. 받은 인자는 dirpath 의 calls.txt 에 한 줄씩 남긴다.

    `gh pr checks [PR] [--repo 저장소]` 는 exit_code, output, error 로 답한다.
    `gh pr view [PR] [--repo 저장소] --json <칸> -q .<칸>` 은 칸이 headRefOid 면 head 를 내고 head_exit 로 끝나며,
    headRefName 이면 branch 를 낸다. 그 값이 None 이면 PR 을 못 찾은 오류로 끝난다.
    baseRefName 은 base 가 있을 때만 그 값을 내고, None 이면 모르는 명령으로 끝난다.
    `gh pr view [PR] [--repo 저장소] --json state,mergeCommit` 은 pr_state 가 있을 때만 받는다. pr_state 는 (종료 코드, stdout)
    이고, None 이면 모르는 명령으로 끝난다.
    `gh api <경로>` 는 api 가 있을 때만 받는다. api 는 경로(셸 case 패턴)에서 (종료 코드, stdout, stderr) 로 가는 dict 이고
    앞에 적은 것이 먼저 맞는다.
    """
    def view(value, code):
        if value is None:
            return "printf '%s' 'no pull requests found' >&2; exit 1"
        return "printf '%%s\\n' %s; exit %d" % (shlex.quote(value), code)

    cases = "".join("    %s) printf '%%s' %s; printf '%%s' %s >&2; exit %d;;\n"
                    % (pattern, shlex.quote(out), shlex.quote(err), code) for pattern, (code, out, err) in (api or {}).items())
    script = """#!/bin/sh
all="$*"
printf '%%s\\n' "$all" >> %(calls)s
if [ "$1" = api ] && [ $# -eq 2 ]; then
  case "$2" in
%(cases)s    *) ;;
  esac
fi
if [ "$1" = pr ] && [ $# -ge 2 ]; then
  sub=$2; shift 2
  case "$1" in ""|-*) ;; *) shift;; esac
  case "$1" in --repo|-R) [ $# -ge 2 ] && shift 2;; esac
  case "$sub $*" in
    "checks ") printf '%%s' %(output)s; printf '%%s' %(error)s >&2; exit %(exit_code)d;;
    "view --json headRefOid -q .headRefOid") %(oid)s;;
    "view --json headRefName -q .headRefName") %(name)s;;
%(base)s%(state)s  esac
fi
printf '가짜 gh: 모르는 명령: %%s\\n' "$all" >&2
exit 64
""" % {"calls": shlex.quote(os.path.join(dirpath, "calls.txt")), "cases": cases, "output": shlex.quote(output),
       "error": shlex.quote(error), "exit_code": exit_code, "oid": view(head, head_exit), "name": view(branch, 0),
       "base": "" if base is None else '    "view --json baseRefName -q .baseRefName") %s;;\n' % view(base, 0),
       "state": "" if pr_state is None else '    "view --json state,mergeCommit") printf \'%%s\\n\' %s; exit %d;;\n'
                % (shlex.quote(pr_state[1]), pr_state[0])}
    path = os.path.join(dirpath, "gh")
    with open(path, "w", encoding="utf-8") as f:
        f.write(script)
    os.chmod(path, 0o755)
    return dirpath


def gh_calls(dirpath):
    """fake_gh 가 받은 명령들. 한 번도 불리지 않았으면 빈 목록."""
    path = os.path.join(dirpath, "calls.txt")
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return f.read().splitlines()


# spied_job 이 자식으로 띄우는 파이썬. fcntl.flock 을 감싸 진짜 flock 직전에 [파일 이름, op] 한 줄을 argv[1] 의 fd 로
# 내보낸 뒤, 나머지 인자를 argv 로 job.py 를 __main__ 으로 돈다.
_FLOCK_SPY = """import fcntl, json, os, runpy, sys
out = os.fdopen(int(sys.argv[1]), "w", buffering=1, encoding="utf-8")
real = fcntl.flock
def flock(f, op):
    out.write(json.dumps([f.name, op]) + "\\n")
    return real(f, op)
fcntl.flock = flock
sys.argv = sys.argv[2:]
runpy.run_path(sys.argv[0], run_name="__main__")
"""


def spied_job(test, cwd, *args, env=None):
    """job.py 를 fcntl.flock 이 불릴 때마다 알리게 띄운다. 끝까지 기다리지 않은 자식은 테스트가 끝날 때 죽인다.
    flock_on 으로 자식이 어느 파일에 어떤 op 로 flock 을 부르는 자리에 닿았는지 본다."""
    r, w = os.pipe()
    p = subprocess.Popen([sys.executable, "-c", _FLOCK_SPY, str(w), JOB, *args], cwd=cwd, env=env, pass_fds=(w,),
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    os.close(w)  # 쓰는 쪽이 자식에만 남아야 자식이 끝날 때 파이프가 닫힌다
    p.flocks = queue.Queue()

    def pump():
        with os.fdopen(r, encoding="utf-8") as f:
            for line in f:
                p.flocks.put(json.loads(line))
        p.flocks.put(None)

    threading.Thread(target=pump, daemon=True).start()

    def reap():
        if p.poll() is None:
            p.kill()
        p.communicate()

    test.addCleanup(reap)
    return p


def flock_on(test, p, path, timeout=30):
    """spied_job 의 자식이 path 에 flock 을 부르는 자리에 닿으면 그 op 를 돌려준다. 그 자리에 닿지 않고 끝났거나
    timeout 안에 닿지 않으면 테스트를 실패시킨다."""
    deadline = time.monotonic() + timeout
    while True:
        try:
            call = p.flocks.get(timeout=max(0, deadline - time.monotonic()))
        except queue.Empty:
            test.fail("자식이 %d초 안에 %s 에 flock 을 부르지 않았다" % (timeout, path))
        if call is None:
            test.fail("자식이 %s 에 flock 을 부르지 않고 끝났다: %s" % (path, p.communicate()[1]))
        if call[0] == path:
            return call[1]
