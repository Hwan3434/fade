"""job 워크트리에서 HEAD 가 origin/<base> 와 충돌하면 병합 훅이 `gh pr create` 를 막는다."""
import json
import os
import shutil
import subprocess
import tempfile
import unittest

from helpers import GATE, hook, job, mistakes

REAL_GIT = shutil.which("git")  # 가짜 git 을 PATH 앞에 두기 전에 잡는다


def git(cwd, *args):
    r = subprocess.run(["git", "-c", "user.name=fade-test", "-c", "user.email=fade-test@example.invalid", *args],
                       cwd=cwd, capture_output=True, text=True)
    if r.returncode != 0:
        raise AssertionError("git %s: %s" % (" ".join(args), r.stderr))
    return r.stdout.strip()


def write(cwd, name, text):
    with open(os.path.join(cwd, name), "w", encoding="utf-8") as f:
        f.write(text)


class PrCreateGateTest(unittest.TestCase):
    """origin(bare) 의 main 에서 딴 작업 브랜치가 「설명.md」를 고친 뒤, 다른 clone 이 origin 의 main 에서 같은 줄을
    고쳐 올린다. 작업 clone 의 origin/main 은 낡은 채로 둔다(훅이 받아 와야만 충돌이 보인다)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.bin = tempfile.TemporaryDirectory()
        self.addCleanup(self.bin.cleanup)
        t = self.tmp.name
        self.origin = os.path.join(t, "origin.git")
        seed, self.cwd, self.other = (os.path.join(t, n) for n in ("seed", "work", "other"))
        git(t, "init", "-q", "--bare", "-b", "main", self.origin)
        git(t, "init", "-q", "-b", "main", seed)
        write(seed, "설명.md", "처음\n")
        write(seed, "b.txt", "b\n")
        git(seed, "add", ".")
        git(seed, "commit", "-q", "-m", "처음")
        git(seed, "remote", "add", "origin", self.origin)
        git(seed, "push", "-q", "origin", "main")
        git(t, "clone", "-q", self.origin, self.cwd)
        git(t, "clone", "-q", self.origin, self.other)
        git(self.cwd, "switch", "-q", "-c", "feat/x")
        write(self.cwd, "설명.md", "작업\n")
        git(self.cwd, "commit", "-q", "-am", "작업")
        self.env = dict(os.environ, PATH=self.bin.name + os.pathsep + os.environ["PATH"])

    def start(self):
        r = job(self.cwd, "start", "--base=main", "작업")
        self.assertEqual(r.returncode, 0, r.stderr)  # 기록이 없어 통과하는 「막지 않는다」 테스트가 되지 않게

    def base_moves(self, name="설명.md", text="base\n", branch="main"):
        """다른 clone 이 origin 의 branch 에서 name 을 고쳐 올린다."""
        git(self.other, "fetch", "-q", "origin")
        git(self.other, "switch", "-q", "-C", branch, "origin/" + branch)
        write(self.other, name, text)
        git(self.other, "commit", "-q", "-am", "base 가 움직임")
        git(self.other, "push", "-q", "origin", branch)

    def gate(self, command, cwd=None):
        payload = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "cwd": cwd or self.cwd,
                   "tool_input": {"command": command}}
        r = hook(GATE, json.dumps(payload), env=self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)["hookSpecificOutput"] if r.stdout.strip() else None

    def denied(self, command, base="main", cwd=None):
        out = self.gate(command, cwd)
        self.assertIsNotNone(out, command)
        self.assertEqual(out["permissionDecision"], "deny", command)
        reason = out["permissionDecisionReason"]
        self.assertIn("설명.md", reason, command)
        self.assertIn("git fetch origin %s" % base, reason, command)
        self.assertIn("git merge origin/%s" % base, reason, command)
        self.assertIn("써 보기", reason, command)
        self.assertIn("push 하고 PR 을 연다", reason, command)
        self.assertNotIn("squash", reason, command)
        return reason

    def test_base_와_충돌하면_옵션_꼴과_순서와_cd_에_무관하게_막는다(self):
        self.start()
        self.base_moves()
        for command in ("gh pr create --base main --title t --body b",
                        "gh pr create --title t --base=main --body b",
                        "gh pr create -B main --fill",
                        "gh pr create --fill",
                        "cd %s && gh pr create --base main --fill" % self.cwd,
                        "git -C %s push -u origin feat/x && gh pr create --fill" % self.cwd,
                        "git push origin feat/x\ngh pr create --title t --body \"$(cat <<'EOF'\n본문\nEOF\n)\""):
            self.denied(command)

    def test_다른_폴더의_세션에서도_cd_한_job_워크트리의_충돌을_본다(self):
        self.start()
        self.base_moves()
        self.denied("cd %s && gh pr create --fill" % self.cwd, cwd=self.tmp.name)

    def test_기록과_다른_base_를_주면_그_base_와_견준다(self):
        self.start()
        git(self.other, "push", "-q", "origin", "main:develop")
        self.base_moves(branch="develop")  # main 과는 충돌하지 않고 develop 과만 충돌한다
        self.assertIsNone(self.gate("gh pr create --fill"))
        self.denied("gh pr create -B develop --fill", base="develop")

    def test_base_칸이_없는_옛_기록은_base_옵션이_있을_때만_본다(self):
        self.start()
        path = os.path.join(git(self.cwd, "rev-parse", "--absolute-git-dir"), "fade-job.json")
        with open(path, encoding="utf-8") as f:
            state = json.load(f)
        del state["base"]
        with open(path, "w", encoding="utf-8") as f:
            json.dump(state, f)
        self.base_moves()
        self.assertIsNone(self.gate("gh pr create --fill"))
        self.denied("gh pr create --base main --fill")

    def test_한_브랜치만_받은_clone_에서도_최신_base_와_견준다(self):
        git(self.cwd, "config", "remote.origin.fetch", "+refs/heads/feat/x:refs/remotes/origin/feat/x")
        self.start()
        self.base_moves()
        self.denied("gh pr create --fill")

    def test_막으면_실수_기록에_남긴다(self):
        self.start()
        self.base_moves()
        before = len(mistakes())
        self.denied("gh pr create --fill")
        rows = mistakes()[before:]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["source"], "gate")
        self.assertIn("PR 을 열려 했으나 막힘: base 와 충돌", rows[0]["what"])
        self.assertIn("설명.md", rows[0]["what"])

    def test_충돌이_없으면_막지_않는다(self):
        self.start()
        self.base_moves(name="b.txt")  # base 가 움직였지만 다른 파일이다
        self.assertIsNone(self.gate("gh pr create --base main --fill"))

    def test_base_를_merge_해_충돌을_풀면_막지_않는다(self):
        self.start()
        self.base_moves()
        self.denied("gh pr create --fill")
        git(self.cwd, "fetch", "-q", "origin", "main")
        r = subprocess.run(["git", "-c", "user.name=fade-test", "-c", "user.email=fade-test@example.invalid",
                            "merge", "-q", "origin/main"], cwd=self.cwd, capture_output=True, text=True)
        self.assertIn("CONFLICT", r.stdout + r.stderr)  # merge 가 시작해 충돌에서 멈췄다(사용자 정보가 없는 CI 에서도)
        write(self.cwd, "설명.md", "작업과 base\n")
        git(self.cwd, "commit", "-q", "-am", "base 를 merge")
        self.assertIsNone(self.gate("gh pr create --fill"))

    def test_base_를_받아_오지_못하면_막지_않는다(self):
        self.start()
        self.base_moves()
        git(self.cwd, "fetch", "-q", "origin")  # 로컬의 origin/main 은 충돌하는 커밋을 이미 안다
        git(self.cwd, "remote", "set-url", "origin", os.path.join(self.tmp.name, "없는 원격.git"))
        self.assertIsNone(self.gate("gh pr create --fill"))
        git(self.cwd, "remote", "remove", "origin")
        self.assertIsNone(self.gate("gh pr create --fill"))

    def test_git_이_merge_tree_write_tree_를_모르면_막지_않는다(self):
        self.start()
        self.base_moves()
        fake = os.path.join(self.bin.name, "git")
        with open(fake, "w", encoding="utf-8") as f:
            f.write("#!/bin/sh\nfor a in \"$@\"; do [ \"$a\" = merge-tree ] && { echo 'usage: git merge-tree' >&2; "
                    "exit 129; }; done\nexec %s \"$@\"\n" % REAL_GIT)
        os.chmod(fake, 0o755)
        self.assertIsNone(self.gate("gh pr create --fill"))

    def test_job_기록이_없는_곳은_판정하지_않는다(self):
        self.base_moves()
        self.assertIsNone(self.gate("gh pr create --fill"))

    def test_다른_gh_명령은_판정하지_않는다(self):
        self.start()
        self.base_moves()
        for command in ("gh pr view 3", "gh pr list", "gh issue create --title t", "echo gh pr create"):
            self.assertIsNone(self.gate(command), command)

    def test_기록_없는_다른_레포로_cd_한_줄은_세션_폴더의_기록을_대지_않는다(self):
        self.start()
        self.base_moves()
        self.assertIsNone(self.gate("cd %s && gh pr create --fill" % self.other))
        self.assertIsNone(self.gate("cd \"$SOMEWHERE\" && gh pr create --fill"))  # 폴더를 알 수 없다

    def test_해석하지_못한_줄은_막지_않는다(self):
        self.start()
        self.base_moves()
        self.assertIsNone(self.gate("echo 'unterminated; gh pr create --fill"))


if __name__ == "__main__":
    unittest.main()
