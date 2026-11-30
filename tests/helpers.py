import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
JOB = os.path.join(ROOT, "skills", "job", "job.py")
RUN = os.path.join(ROOT, "tests", "run.py")
GATE = os.path.join(ROOT, "hooks", "merge_gate.py")
PERMISSION = os.path.join(ROOT, "hooks", "permission_gate.py")
DESTRUCTIVE = os.path.join(ROOT, "hooks", "destructive_gate.py")
AGENTS = os.path.join(ROOT, "agents")
READMES = ("README.md", "README.en.md")

# 테스트가 부르는 job.py 와 훅이 사용자의 실제 실수 기록(~/.claude/fade/mistakes.jsonl)에 쓰지 않게,
# 이 모듈을 읽는 순간 모든 하위 프로세스가 물려받을 기록 경로를 임시 폴더로 바꾼다.
_MISTAKES_DIR = tempfile.TemporaryDirectory()
os.environ["FADE_MISTAKES"] = os.path.join(_MISTAKES_DIR.name, "mistakes.jsonl")


def mistakes(path=None):
    """실수 기록의 줄들. 파일이 없으면 빈 목록."""
    path = path or os.environ["FADE_MISTAKES"]
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def git_repo():
    d = tempfile.TemporaryDirectory()
    subprocess.run(["git", "init", "-q", d.name], check=True)
    return d


def copied(src, dir=None):
    """src 를 새 임시 폴더에 수정 시각까지 그대로 복사한다. 클래스에서 한 번 만든 레포를 테스트마다 새것처럼 쓰려고.
    job.py 는 기록을 .git 안에, review-files 는 파일의 수정 시각을 기록에 두니 둘 다 함께 옮겨야 한다."""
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


def hook(path, payload, env=None, crash=False):
    """훅을 부른다. 훅은 죽어도 종료 코드 0 으로 끝나 막지도 허용하지도 않고 stderr 에 `fade <훅 이름>:` 만 남기니,
    그 글이 있으면 테스트를 실패시킨다. 일부러 죽이는 테스트만 crash=True 로 연다."""
    r = subprocess.run([sys.executable, path], input=payload if isinstance(payload, str) else json.dumps(payload),
                       capture_output=True, text=True, env=env)
    name = os.path.splitext(os.path.basename(path))[0]
    if r.returncode != 0 or (not crash and "fade %s:" % name in r.stderr):
        raise AssertionError("훅 %s 이 죽었다(종료 코드 %d): %s" % (name, r.returncode, r.stderr))
    return r


def fake_gh(dirpath, exit_code=0, output="", error="", head=None, head_exit=0, api=None):
    """PATH 앞에 둘 가짜 gh.

    `gh pr checks` 는 exit_code, output, error 로 답한다. `gh pr view` 는 head 가 있으면 그 커밋을 내고
    head_exit 로 끝나며, head 가 없으면 PR 을 못 찾은 오류로 끝난다.
    `gh api <경로>` 는 api 가 있을 때만 받는다. api 는 커밋 SHA 에서 (종료 코드, stdout, stderr) 로 가는 dict 이고,
    경로에 든 SHA 가 없으면 빈 목록([])으로 답한다(그 커밋에 PR 이 없다).
    """
    path = os.path.join(dirpath, "gh")
    if head is None:
        view = "printf '%s' 'no pull requests found' >&2\n  exit 1\n"
    else:
        view = "printf '%s\\n' " + repr(head) + "\n  exit " + str(head_exit) + "\n"
    answers = ""
    if api is not None:
        cases = "".join("    *%s*) printf '%%s' %s; printf '%%s' %s >&2; exit %d;;\n"
                        % (sha, shlex.quote(out), shlex.quote(err), code) for sha, (code, out, err) in api.items())
        answers = "if [ \"$1\" = api ]; then\n  case \"$2\" in\n" + cases + "  esac\n  printf '[]'\n  exit 0\nfi\n"
    with open(path, "w") as f:
        f.write("#!/bin/sh\n" + answers + "if [ \"$2\" = view ]; then\n  " + view + "fi\n"
                "printf '%s' " + repr(output) + "\nprintf '%s' " + repr(error) + " >&2\nexit "
                + str(exit_code) + "\n")
    os.chmod(path, 0o755)
    return dirpath
