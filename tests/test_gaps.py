"""병합 조건이 gh pr merge 한 지점에만 걸려 조용히 빠지던 길: base 로 가는 git merge·push, 다른 폴더에서 부른 명령,
테스트 먼저(red 뒤에 구현이 바뀌었나), red 의 실패 출력."""
import json
import os
import subprocess
import tempfile
import unittest

import helpers
from helpers import GATE, PERMISSION, commit_and_switch, commit_file, gh_calls, git_repo, hook, job, saved

GIT = ["git", "-c", "user.name=fade-test", "-c", "user.email=fade-test@example.invalid"]


def fake_gh(dirpath, branch="feat/x", head="", base=None):
    """PR 의 브랜치와 최신 커밋(base 를 주면 대상 브랜치도)을 답하고 CI 는 통과했다고 답하는 가짜 gh."""
    return helpers.fake_gh(dirpath, head=head, branch=branch, base=base)


class Repo(unittest.TestCase):
    """메인 체크아웃(main)과 작업 워크트리(feat/x). 작업 워크트리에서 사람 없는 job 을 시작해 둔다."""

    def setUp(self):
        self.repo = git_repo()
        self.addCleanup(self.repo.cleanup)
        self.main = os.path.realpath(self.repo.name)
        commit_file(self.main, "a.txt", "a\n", "처음")
        self.wt = os.path.join(self.main, ".claude", "worktrees", "x")
        subprocess.run(["git", "worktree", "add", "-q", "-b", "feat/x", self.wt], cwd=self.main, check=True)
        self.assertEqual(job(self.wt, "start", "--base=main", "작업").returncode, 0)
        self.bin = tempfile.TemporaryDirectory()
        self.addCleanup(self.bin.cleanup)
        self.outside = tempfile.TemporaryDirectory()  # git 레포가 아닌 폴더
        self.addCleanup(self.outside.cleanup)

    def complete(self):
        job(self.wt, "red", "test -f done.txt")
        commit_file(self.wt, "done.txt", "", "구현")
        job(self.wt, "green")
        shot = os.path.join(job_dir(self.wt), "s.png")
        open(shot, "w").close()
        job(self.wt, "evidence", "기준", shot)
        job(self.wt, "tried", "써 봄", shot)
        job(self.wt, "review", "0", "작은 변경이라 버그 축만")
        job(self.wt, "door", "two-way", "스크립트만")
        job(self.wt, "proposed", "0", "늦게 잡힌 것이 없다")

    def gate(self, command, cwd, branch="feat/x", base=None):
        fake_gh(self.bin.name, branch, head=subprocess.run(["git", "rev-parse", "HEAD"], cwd=self.wt, capture_output=True,
                                                           text=True).stdout.strip(), base=base)
        env = dict(os.environ, PATH=self.bin.name + os.pathsep + os.environ["PATH"])
        payload = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "cwd": cwd, "tool_input": {"command": command}}
        r = hook(GATE, json.dumps(payload), env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stderr, "", r.stderr)
        return json.loads(r.stdout)["hookSpecificOutput"] if r.stdout.strip() else None

    def denied(self, command, cwd):
        out = self.gate(command, cwd)
        self.assertIsNotNone(out, command)
        self.assertEqual(out["permissionDecision"], "deny", command)
        return out["permissionDecisionReason"]


def job_dir(cwd):
    return subprocess.run(["git", "rev-parse", "--absolute-git-dir"], cwd=cwd, capture_output=True, text=True).stdout.strip()


class GitMergeTest(Repo):
    """PR 없이 base 에 바로 반영하는 갈래도 그 브랜치의 job 기록을 본다."""

    def test_base_에서_작업_브랜치를_합치면_기록을_본다(self):
        self.assertIn("테스트", self.denied("git merge --ff-only feat/x", self.main))

    def test_다른_폴더에서_git_C_로_base_에_합쳐도_본다(self):
        self.denied("git -C %s merge feat/x" % self.main, self.wt)
        self.denied("git -C %s merge feat/x" % self.main, self.outside.name)

    def test_cd_로_base_체크아웃에_들어가_합쳐도_본다(self):
        self.denied("cd %s && git merge --no-ff -m m feat/x" % self.main, self.outside.name)

    def test_원격_추적_브랜치_이름으로_합쳐도_본다(self):
        self.denied("git merge origin/feat/x", self.main)

    def test_작업_브랜치에서_base_를_합치는_것은_막지_않는다(self):
        self.assertIsNone(self.gate("git merge origin/main", self.wt))
        self.assertIsNone(self.gate("git -C %s merge main" % self.wt, self.main))

    def test_기록을_다_채우면_막지_않는다(self):
        self.complete()
        self.assertIsNone(self.gate("git merge --ff-only feat/x", self.main))

    def test_job_기록이_없는_브랜치는_보지_않는다(self):
        subprocess.run(["git", "branch", "feat/y"], cwd=self.main, check=True)
        self.assertIsNone(self.gate("git merge feat/y", self.main))

    def test_base_에서_작업_브랜치를_pull_해도_본다(self):
        self.denied("git pull origin feat/x", self.main)
        self.assertIsNone(self.gate("git pull origin main", self.wt))

    def test_달러_작은따옴표가_든_줄의_병합도_막고_병합이_아닌_것은_둔다(self):
        self.denied("gh pr merge 3 --squash && echo $'it\\'s'", self.wt)
        self.assertIsNone(self.gate("echo $'it\\'s'", self.wt))  # 병합이 아닌 명령은 그대로 둔다
        self.assertIsNone(self.gate("git commit -m $'it\\'s ready to push'", self.wt))  # 메시지 속 글자는 병합이 아니다
        self.denied("git -C %s merge feat/x && echo $'it\\'s'" % self.main, self.wt)
        # $'...' 가 든 줄이라도 작업 브랜치 push 와 충돌 풀기 merge 는 그대로 둔다
        self.assertIsNone(self.gate("git commit -m $'it\\'s done' && git push -u origin feat/x", self.wt))
        self.assertIsNone(self.gate("git merge main -m $'resolve it\\'s conflict'", self.wt))
        self.assertIsNone(self.gate("echo $'next: git push origin HEAD:main later'", self.wt))
        self.denied("gh pr merge 3 --squash && echo $'it\\'s'", self.main)  # 메인 체크아웃에서도 PR 브랜치로 찾는다

    UNREADABLE = 'echo "$(echo \'a"b\')"'  # 셸은 받지만 훅의 해석기는 닫는 따옴표를 못 찾는다

    def test_해석하지_못한_줄에_gh_pr_merge_가_명령으로_있으면_따로_부르라고_막는다(self):
        self.assertEqual(subprocess.run(["sh", "-n", "-c", self.UNREADABLE]).returncode, 0)
        for command in (self.UNREADABLE + " && gh pr merge 3 --squash", "gh pr merge 3 --squash; " + self.UNREADABLE,
                        self.UNREADABLE + "\n/opt/homebrew/bin/gh pr merge 3"):
            self.assertIn("따로", self.denied(command, self.wt))

    def test_해석하지_못한_줄이라도_병합이_명령이_아니거나_job_기록이_없으면_둔다(self):
        self.assertIsNone(self.gate(self.UNREADABLE, self.wt))
        self.assertIsNone(self.gate(self.UNREADABLE + ' && grep "gh pr merge" notes.txt', self.wt))
        self.assertIsNone(self.gate(self.UNREADABLE + " && gh pr merge-queue 3", self.wt))
        self.assertIsNone(self.gate(self.UNREADABLE + " && gh pr merge 3 --squash", self.outside.name))

    def test_따옴표_안의_달러_작은따옴표는_명령을_지우지_않는다(self):
        # $'...' 바꾸기는 따옴표 밖에서만 한다. 작은따옴표 안의 $' 나 주석 속 작은따옴표에 속지 않는다
        self.denied("grep -q 'ready$' notes.txt && git -C %s merge feat/x && echo 'done'" % self.main, self.wt)
        self.denied('echo "$\'" && git -C %s merge feat/x && echo \'x\'' % self.main, self.wt)
        self.denied("ls # don't\ngit -C %s merge feat/x && echo $'a\\'b' 'c'" % self.main, self.wt)

    def test_파괴_명령_훅도_따옴표_안의_달러_작은따옴표에_속지_않는다(self):
        from helpers import DESTRUCTIVE
        for command in ("grep -q 'x$' f && rm -rf ~ && echo 'y'", "rm -rf ~ && echo $'it\\'s'"):
            payload = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "cwd": self.wt, "tool_input": {"command": command}}
            r = hook(DESTRUCTIVE, json.dumps(payload))
            self.assertEqual(json.loads(r.stdout)["hookSpecificOutput"]["permissionDecision"], "deny", command)

    def test_작업_브랜치를_base_로_push_해도_본다(self):
        for command in ("git push origin feat/x:main", "git push origin HEAD:main", "git push origin HEAD:refs/heads/main"):
            self.denied(command, self.wt)
        self.denied("git -C %s push origin HEAD:main" % self.wt, self.main)
        self.assertIsNone(self.gate("git push origin feat/x", self.wt))
        self.assertIsNone(self.gate("git push -u origin HEAD", self.wt))


class DevelopBaseTest(Repo):
    """base 가 develop 인 작업. 병합 훅은 합쳐지는 브랜치의 job 을 먼저 찾고, 합치는 곳이 그 기록의 base 인지로 판정한다."""

    WRONG = "이 작업의 base 는 develop"
    NOT_IN_CHECK = "check 에 나오지 않으니"  # base 가 어긋난 줄이 있는 거부에만 붙는 안내

    def setUp(self):
        self.repo = git_repo()
        self.addCleanup(self.repo.cleanup)
        self.main = os.path.realpath(self.repo.name)
        commit_file(self.main, "a.txt", "a\n", "처음")
        subprocess.run(["git", "branch", "develop"], cwd=self.main, check=True)
        self.wt = os.path.join(self.main, ".claude", "worktrees", "x")
        subprocess.run(["git", "worktree", "add", "-q", "-b", "feat/x", self.wt, "develop"], cwd=self.main, check=True)
        self.assertEqual(job(self.wt, "start", "--base=develop", "작업").returncode, 0)
        self.bin = tempfile.TemporaryDirectory()
        self.addCleanup(self.bin.cleanup)
        self.outside = tempfile.TemporaryDirectory()
        self.addCleanup(self.outside.cleanup)

    def on_develop(self):
        subprocess.run(["git", "switch", "-q", "develop"], cwd=self.main, check=True)

    def test_develop_을_체크아웃한_곳에서_합치면_기록을_본다(self):
        self.on_develop()
        self.assertIn("테스트", self.denied("git merge --ff-only feat/x", self.main))
        self.complete()
        self.assertIsNone(self.gate("git merge --ff-only feat/x", self.main))

    def test_develop_으로_push_하면_기록을_본다(self):
        reason = self.denied("git push origin HEAD:develop", self.wt)
        self.assertIn("테스트", reason)
        self.assertNotIn(self.NOT_IN_CHECK, reason)  # 합치는 곳은 base 다. 빠진 것은 모두 check 에도 나온다
        self.complete()
        self.assertIsNone(self.gate("git push origin HEAD:refs/heads/develop", self.wt))

    def test_기록의_base_가_아닌_곳으로_합치면_기록을_다_채워도_막는다(self):
        self.complete()
        for command, cwd in (("git push origin HEAD:main", self.wt), ("git push origin feat/x:release", self.wt),
                             ("git merge --ff-only feat/x", self.main), ("git -C %s merge feat/x" % self.main, self.wt)):
            reason = self.denied(command, cwd)
            self.assertIn(self.WRONG, reason, command)
            self.assertIn(self.NOT_IN_CHECK, reason, command)

    def test_PR_의_대상_브랜치가_기록과_다르면_gh_pr_merge_를_막는다(self):
        self.complete()
        out = self.gate("gh pr merge 3 --squash", self.wt, base="main")
        self.assertEqual(out["permissionDecision"], "deny")
        self.assertIn(self.WRONG, out["permissionDecisionReason"])
        self.assertIn("gh pr edit", out["permissionDecisionReason"])
        self.assertIn(self.NOT_IN_CHECK, out["permissionDecisionReason"])  # PR 의 대상 브랜치 어긋남도 check 에 나오지 않는다
        self.assertIsNone(self.gate("gh pr merge 3 --squash", self.wt, base="develop"))
        self.assertIsNone(self.gate("gh pr merge 3 --squash", self.wt))  # 대상 브랜치를 읽지 못하면 대조하지 않는다

    def test_작업_브랜치_자신으로_push_하는_것은_병합이_아니다(self):
        for command in ("git push origin HEAD:feat/x", "git push origin feat/x:refs/heads/feat/x", "git push -u origin HEAD"):
            self.assertIsNone(self.gate(command, self.wt), command)

    def test_병합이_기록된_작업은_다른_곳으로_다시_합쳐도_보지_않는다(self):
        job(self.wt, "merged", "abc1234")
        self.assertIsNone(self.gate("git push origin HEAD:main", self.wt))
        self.assertIsNone(self.gate("git merge feat/x", self.main))


    def test_앞_이름에_든_다른_브랜치로_합쳐도_자기_자신으로_보지_않는다(self):
        # base 가 아닌 main 에서 시작해 브랜치를 딴 기록은 앞 이름(branches)에 main 이 남는다
        self.complete()
        path = os.path.join(job_dir(self.wt), "fade-job.json")
        with open(path, encoding="utf-8") as f:
            state = json.load(f)
        state["branches"] = ["main"]
        with open(path, "w", encoding="utf-8") as f:
            json.dump(state, f)
        self.assertIn(self.WRONG, self.denied("git push origin HEAD:main", self.wt))
        self.assertIn(self.WRONG, self.denied("git merge --ff-only feat/x", self.main))


class UnstartedTest(Repo):
    """start 가 거부된 뒤 ask --stop 으로 생긴 기록에는 base 가 없다. 이 기록은 병합을 막으려고 만드니 어디로 합쳐도 막는다."""

    def setUp(self):
        self.repo = git_repo()
        self.addCleanup(self.repo.cleanup)
        self.main = os.path.realpath(self.repo.name)
        self.wt = os.path.join(self.main, ".claude", "worktrees", "x")
        subprocess.run(["git", "worktree", "add", "-q", "-b", "feat/x", self.wt], cwd=self.main, check=True)
        self.assertNotEqual(job(self.wt, "start", "작업").returncode, 0)  # base 가 없어 거부된다
        self.assertEqual(job(self.wt, "ask", "--stop", "base 를 모른다").returncode, 0)
        self.bin = tempfile.TemporaryDirectory()
        self.addCleanup(self.bin.cleanup)

    def test_시작하지_못한_기록도_병합을_막는다(self):
        for command, cwd in (("gh pr merge 3 --squash", self.wt), ("git push origin HEAD:main", self.wt),
                             ("git merge feat/x", self.main), ("gh pr merge 3 --squash", self.main)):
            reason = self.denied(command, cwd)
            self.assertIn("base 를 모른다", reason, command)
            self.assertIn("base: 기록에 없다", reason, command)
            self.assertNotIn("check 에 나오지 않으니", reason, command)  # 이 줄은 check 에도 나온다


class OtherFolderTest(Repo):
    """세션의 현재 폴더가 아니라 명령이 가리키는 폴더와 PR 의 브랜치로 기록을 찾는다."""

    def test_메인_체크아웃에서_gh_pr_merge_해도_PR_브랜치의_워크트리_기록을_본다(self):
        self.denied("gh pr merge 3 --squash", self.main)

    def test_cd_로_워크트리에_들어가_gh_pr_merge_해도_본다(self):
        self.denied("cd %s && gh pr merge 3 --squash" % self.wt, self.outside.name)

    def test_명령이_가리키는_폴더에_기록이_없으면_세션_폴더의_기록을_본다(self):
        for command in ("cd %s && gh pr merge 3 --repo o/r" % self.outside.name, "cd $WT && gh pr merge 3",
                        'cd "$(git rev-parse --show-toplevel)" && gh pr merge 3'):
            self.assertEqual(self.gate(command, self.wt, branch="feat/none")["permissionDecision"], "deny", command)

    def test_병합_훅은_브랜치와_CI_와_최신_커밋을_병합하는_PR_과_저장소로_묻는다(self):
        self.denied("gh pr merge 3 --repo o/r --squash", self.main)
        self.assertEqual(gh_calls(self.bin.name), ["pr view 3 --repo o/r --json headRefName -q .headRefName",
                                                   "pr view 3 --repo o/r --json baseRefName -q .baseRefName",
                                                   "pr checks 3 --repo o/r",
                                                   "pr view 3 --repo o/r --json headRefOid -q .headRefOid"])

    def test_PR_브랜치의_워크트리가_없으면_말하지_않는다(self):
        self.assertIsNone(self.gate("gh pr merge 3 --squash", self.main, branch="feat/none"))

    def test_기록을_다_채우면_메인_체크아웃에서도_막지_않는다(self):
        self.complete()
        self.assertIsNone(self.gate("gh pr merge 3 --squash", self.main))

    def ask(self, cwd, tool="Bash", tool_input=None):
        payload = {"hook_event_name": "PermissionRequest", "tool_name": tool, "cwd": cwd, "tool_input": tool_input or {}}
        r = hook(PERMISSION, json.dumps(payload))
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)["hookSpecificOutput"] if r.stdout.strip() else None

    def test_승인_창_훅도_명령이_가리키는_워크트리의_기록을_본다(self):
        for command in ("git -C %s push" % self.wt, "cd %s && git rebase origin/main" % self.wt):
            out = self.ask(self.main, tool_input={"command": command})
            self.assertEqual(out["decision"]["behavior"], "deny", command)

    def test_승인_창_훅은_파일_도구의_경로로도_찾는다(self):
        out = self.ask(self.main, "Edit", {"file_path": os.path.join(self.wt, "a.txt")})
        self.assertEqual(out["decision"]["behavior"], "deny")

    def test_승인_창_훅은_해석하지_못하는_명령에도_세션_폴더로_거부한다(self):
        # 셸은 받지만(sh -n) 훅의 해석기는 따옴표가 안 닫혔다며 못 읽는 꼴이다
        out = self.ask(self.wt, tool_input={"command": "echo \"$(echo 'a\"b')\" && git status"})
        self.assertEqual(out["decision"]["behavior"], "deny")

    def test_승인_창_훅은_검색_도구의_폴더_경로로도_찾는다(self):
        out = self.ask(self.main, "Grep", {"pattern": "x", "path": self.wt})
        self.assertEqual(out["decision"]["behavior"], "deny")

    def test_승인_창_훅은_job_과_무관한_명령에_말하지_않는다(self):
        self.assertIsNone(self.ask(self.main, tool_input={"command": "git status"}))
        self.assertIsNone(self.ask(self.outside.name, tool_input={"command": "ls %s" % self.outside.name}))


class TestFirstTest(unittest.TestCase):
    """red 뒤에 red 때 이미 바뀌어 있던 파일 말고 바뀐 것이 없으면 green 을 받지 않는다."""

    def setUp(self):
        self.repo = git_repo()
        self.addCleanup(self.repo.cleanup)
        self.cwd = self.repo.name
        commit_and_switch(self.cwd, "feat/x")
        commit_file(self.cwd, "impl.py", "x = 0\n")
        job(self.cwd, "start", "--base=main", "작업")

    def write(self, name, text):
        with open(os.path.join(self.cwd, name), "w") as f:
            f.write(text)

    def test_red_때의_내용_그대로_커밋만_하고_통과하면_받지_않는다(self):
        self.write("impl.py", "x = 1\n")  # 구현을 먼저 했고
        self.write("t.sh", "grep -q 'x = 1' impl.py && test -f .git/flag\n")
        self.assertEqual(job(self.cwd, "red", "sh t.sh").returncode, 0)
        subprocess.run(["git", "add", "impl.py", "t.sh"], cwd=self.cwd, check=True)
        subprocess.run(GIT + ["commit", "-q", "-m", "x"], cwd=self.cwd, check=True)  # 내용은 그대로 커밋만 했다
        open(os.path.join(job_dir(self.cwd), "flag"), "w").close()
        r = job(self.cwd, "green")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("red 뒤에", r.stderr)

    def test_테스트와_구현이_한_파일이어도_red_뒤에_더_바뀌면_받는다(self):
        # Rust 의 #[cfg(test)] 처럼 테스트와 구현이 한 파일에 있거나, 빈 틀을 둔 채 red 를 찍은 경우
        self.write("impl.py", "x = 0\nassert x == 1\n")
        self.assertEqual(job(self.cwd, "red", "python3 impl.py").returncode, 0)
        self.write("impl.py", "x = 1\nassert x == 1\n")
        r = job(self.cwd, "green")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_아무것도_바꾸지_않고_통과하면_받지_않는다(self):
        self.assertEqual(job(self.cwd, "red", "test -f .git/flag").returncode, 0)
        open(os.path.join(job_dir(self.cwd), "flag"), "w").close()  # 작업 트리 밖이 바뀌어 통과한다(흔들리는 테스트)
        r = job(self.cwd, "green")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("red 뒤에", r.stderr)

    def test_테스트를_먼저_쓰고_구현을_더하면_받는다(self):
        self.write("t.sh", "grep -q 'x = 1' impl.py\n")
        self.assertEqual(job(self.cwd, "red", "sh t.sh").returncode, 0)
        commit_file(self.cwd, "t.sh", "grep -q 'x = 1' impl.py\n", "테스트")
        commit_file(self.cwd, "impl.py", "x = 1\n", "구현")
        r = job(self.cwd, "green")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_테스트를_커밋한_뒤_찍은_red_도_받는다(self):
        commit_file(self.cwd, "t.sh", "grep -q 'x = 1' impl.py\n", "테스트")
        job(self.cwd, "red", "sh t.sh")
        self.write("impl.py", "x = 1\n")  # 커밋 전 구현도 구현이다
        self.assertEqual(job(self.cwd, "green").returncode, 0)


class RedOutputTest(unittest.TestCase):
    """red 는 실패 출력의 끝을 보여 준다. show --save 파일은 앞서 기록한 실패의 출력도 보여 줘 문법 오류와 진짜 red 가 갈린다."""

    def setUp(self):
        self.repo = git_repo()
        self.addCleanup(self.repo.cleanup)
        self.cwd = self.repo.name
        commit_and_switch(self.cwd, "feat/x")
        job(self.cwd, "start", "--base=main", "작업")

    def test_red_는_실패_출력의_끝을_찍는다(self):
        # 출력이 명령 글과 다르게 printf 로 찍는다. red 는 명령도 되찍기 때문이다
        r = job(self.cwd, "red", "echo 앞줄; printf 'Assertion%sError: 기대 1 실제 0\\n' ''; exit 1")
        self.assertEqual(r.returncode, 0, r.stderr)
        lines = r.stdout.splitlines()
        self.assertIn("red 를 기록했다", lines[0])
        self.assertIn("AssertionError: 기대 1 실제 0", r.stdout)
        self.assertIn("실패 이유", r.stdout)

    def test_red_는_따옴표_없이_나뉜_명령을_받지_않는다(self):
        r = job(self.cwd, "red", "python3", "-c", "raise SystemExit(1)")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("따옴표", r.stderr)

    def test_show_save_는_앞서_기록한_실패의_출력도_보인다(self):
        # 출력이 명령 글과 다르게 printf 로 찍는다. 기본 출력에도 명령은 나오기 때문이다
        job(self.cwd, "red", "printf 'Syn%sError: invalid syntax\\n' tax; exit 1")
        job(self.cwd, "red", "printf 'Assertion%sError: 구현 없음\\n' ''; exit 1")
        full = saved(self.cwd)
        self.assertIn("SyntaxError: invalid syntax", full)
        self.assertIn("AssertionError: 구현 없음", full)
        self.assertNotIn("SyntaxError", job(self.cwd, "show").stdout)  # 기본 출력은 짧게 둔다


if __name__ == "__main__":
    unittest.main()
