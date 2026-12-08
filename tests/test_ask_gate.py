"""설정의 permissions.ask 와 permissions.deny 규칙을 git 전역 옵션이나 옵션 순서를 바꾼 명령에도 다시 견주는 훅과, 이 훅과 승인 창 훅이
job 기록을 명령이 닿는 폴더, cwd, 세션을 띄운 폴더(CLAUDE_PROJECT_DIR) 순서로 찾는 것. 명령은 실행하지 않고 훅에 JSON 입력만 넣는다."""
import json
import os
import subprocess
import tempfile
import unittest

from helpers import ASK, DESTRUCTIVE, PERMISSION, STASH, commit_file, git_repo, hook, job, mistakes

# 사용자 설정(~/.claude/settings.json)의 지금 규칙, 글자 그대로
HELPER = "git -c credential.helper='!gh auth git-credential'"
USER_ASK = ["Bash(%s push --force:*)" % HELPER, "Bash(%s push -f:*)" % HELPER,
            "Bash(%s push --force-with-lease:*)" % HELPER, "Bash(git reset --hard:*)", "Bash(git rebase:*)",
            "Bash(git clean:*)", "Bash(git stash drop:*)", "Bash(git filter-branch:*)", "Bash(git -C * reset --hard *)",
            "Bash(git -C * rebase *)", "Bash(git -C * clean *)", "Bash(git -C * stash drop *)"]
USER_DENY = ["Bash(git push:*)", "Bash(git pull:*)", "Bash(git add -A:*)", "Bash(git add .:*)", "Bash(git add --all:*)"] + [
    "Bash(%s push %s origin %s:*)" % (HELPER, flag, branch)
    for flag in ("--force", "-f", "--force-with-lease") for branch in ("main", "master")]


class AskGateTest(unittest.TestCase):
    def setUp(self):
        self.repo = git_repo()
        self.addCleanup(self.repo.cleanup)
        self.cwd = os.path.realpath(self.repo.name)
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.home = home.name
        self.config = os.path.join(self.home, "config")
        # 진짜 사용자 설정을 읽지 않게 HOME 과 CLAUDE_CONFIG_DIR 을 임시 폴더로 둔다
        self.env = dict(os.environ, HOME=self.home, CLAUDE_CONFIG_DIR=self.config, CLAUDE_PROJECT_DIR=self.cwd)

    def write(self, path, settings):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(settings if isinstance(settings, str) else json.dumps(settings))
        return path

    def user(self, ask=None, deny=None):
        return self.write(os.path.join(self.config, "settings.json"),
                          {"permissions": {"ask": USER_ASK if ask is None else ask, "deny": deny or []}})

    def gate(self, command, cwd=None, env=None, crash=False):
        payload = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "cwd": cwd or self.cwd,
                   "tool_input": {"command": command}}
        r = hook(ASK, json.dumps(payload), env=env or self.env, crash=crash)
        return json.loads(r.stdout)["hookSpecificOutput"] if r.stdout.strip() else None

    def asks(self, command, **kw):
        out = self.gate(command, **kw)
        self.assertIsNotNone(out, command)
        self.assertEqual(out["permissionDecision"], "ask", command)
        return out["permissionDecisionReason"]

    def test_job_79_가_비켜_간_세_명령에_ask_를_낸다(self):
        settings = self.user()
        for command, rule in (("git -c user.name=x rebase origin/main", "Bash(git rebase:*)"),
                              ("GIT_EDITOR=true git -c user.name=x rebase --continue", "Bash(git rebase:*)"),
                              ("git reset -q --hard df65e3d", "Bash(git reset --hard:*)")):
            reason = self.asks(command)
            self.assertIn(rule, reason, command)
            self.assertIn(settings, reason, command)
            self.assertIn("전역 옵션이나 옵션 순서", reason, command)

    def test_다른_꼴도_잡는다(self):
        self.user()
        for command in ("git -C %s -c a=b rebase x" % self.cwd, "git --no-pager reset --hard", "env X=1 git rebase x",
                        "for i in 1; do git reset --hard x; done", "cd %s && git -c a=b stash drop" % self.cwd,
                        "%s push -fq origin feat/x" % HELPER, "git -P clean -fd", "git -c a=b filter-branch x",
                        "%s push --force-with-lease=feat/x:abc origin feat/x" % HELPER,
                        "timeout 5 git -c a=b rebase -i HEAD~2"):
            self.asks(command)

    def test_지금의_정상_작업에는_아무것도_내지_않는다(self):
        self.user(deny=USER_DENY)
        for command in ("%s push origin feat/x" % HELPER, "%s pull origin feat/x" % HELPER, "git merge -s ours origin/x",
                        "git merge origin/main", "git reset --soft HEAD~1", "git log --grep=rebase",
                        'git commit -m "rebase 문서"', 'job.py ask --stop "막힘: git rebase origin/main 이 거부됐다"',
                        'gh pr comment 3 --body "git reset --hard 는 쓰지 않았다"',
                        "cat > n.md <<'EOF'\ngit rebase origin/main\nEOF", "git stash list", "git status  # git rebase",
                        "git rebase-helper x", "echo git reset --hard"):
            self.assertIsNone(self.gate(command), command)

    def denies(self, command, **kw):
        out = self.gate(command, **kw)
        self.assertIsNotNone(out, command)
        self.assertEqual(out["permissionDecision"], "deny", command)
        return out["permissionDecisionReason"]

    def test_deny_규칙은_규칙에_없는_전역_옵션을_떼고_다시_견준다(self):
        settings = self.user(deny=USER_DENY)
        for command, rule in (("git -c user.name=x add -A", "Bash(git add -A:*)"),
                              ("git -c a=b add .", "Bash(git add .:*)"),
                              ("git -C %s push origin feat/x" % self.cwd, "Bash(git push:*)"),
                              ("git -c user.name=x pull origin main", "Bash(git pull:*)")):
            reason = self.denies(command)
            self.assertIn(rule, reason, command)
            self.assertIn(settings, reason, command)
            self.assertIn("permissions.deny", reason, command)

    def test_규칙에_적힌_전역_옵션만_붙은_명령은_deny_에_걸리지_않는다(self):
        self.user(deny=USER_DENY)
        for command in ("%s push origin feat/x" % HELPER, "%s pull origin feat/x" % HELPER,
                        "git -C %s -c credential.helper='!gh auth git-credential' push origin feat/x" % self.cwd,
                        "%s -c user.name=x push origin feat/x" % HELPER):
            self.assertIsNone(self.gate(command), command)

    def test_credential_helper_를_붙이고_옵션_순서를_바꾼_기본_브랜치_force_push_는_deny_다(self):
        self.user(deny=USER_DENY)
        reason = self.denies("%s push -q --force origin main" % HELPER)
        self.assertIn("Bash(%s push --force origin main:*)" % HELPER, reason)
        self.denies("%s push origin main -f" % HELPER)
        self.assertEqual(self.gate("%s push -q --force origin feat/x" % HELPER)["permissionDecision"], "ask")

    def test_deny_와_ask_에_다_걸리면_deny_가_이긴다(self):
        self.user(deny=["Bash(git rebase -i:*)"])  # ask 에는 git rebase:* 가 있다
        reason = self.denies("git -c a=b rebase -i HEAD~2")
        self.assertIn("Bash(git rebase -i:*)", reason)
        self.asks("git -c a=b rebase origin/main")

    def test_allow_에_적힌_전역_옵션도_명령의_일부로_남긴다(self):
        self.write(os.path.join(self.cwd, ".claude", "settings.json"),
                   {"permissions": {"allow": ["Bash(git -c core.editor=true commit:*)"], "deny": ["Bash(git commit:*)"]}})
        self.denies("git -c a=b commit --allow-empty -m x")
        self.assertIsNone(self.gate("git -c core.editor=true commit --allow-empty -m y"))

    def test_git_이_아닌_deny_규칙도_감싼_명령과_환경_변수를_떼고_견준다(self):
        self.user(ask=[], deny=["Bash(npm publish:*)"])
        self.denies("env CI=1 npm publish --tag next")
        self.assertIsNone(self.gate("npm publishx"))

    def test_deny_규칙이_없거나_설정_파일이_깨졌으면_지금과_같다(self):
        self.user(deny=[])
        self.assertIsNone(self.gate("git -c a=b push origin feat/x"))
        self.asks("git -c a=b rebase x")
        self.write(os.path.join(self.config, "settings.json"), "{깨진")
        self.assertIsNone(self.gate("git -c a=b push origin feat/x"))
        self.write(os.path.join(self.config, "settings.json"), {"permissions": {"deny": "Bash(git push:*)"}})
        self.assertIsNone(self.gate("git -c a=b push origin feat/x"))

    def test_ask_규칙이나_설정_파일이_없거나_깨졌으면_아무것도_내지_않는다(self):
        self.assertIsNone(self.gate("git -c a=b rebase x"))  # 설정 파일이 하나도 없다
        self.user(ask=[], deny=USER_DENY)
        self.assertIsNone(self.gate("git -c a=b rebase x"))  # ask 규칙이 없다
        self.write(os.path.join(self.config, "settings.json"), "{깨진")
        self.assertIsNone(self.gate("git -c a=b rebase x"))
        self.write(os.path.join(self.config, "settings.json"), {"permissions": {"ask": "Bash(git rebase:*)"}})
        self.assertIsNone(self.gate("git -c a=b rebase x"))  # 목록이 아닌 ask 도 깨진 파일로 친다

    def test_깨진_파일만_건너뛰고_나머지_파일의_규칙은_본다(self):
        self.write(os.path.join(self.config, "settings.json"), "{깨진")
        local = self.write(os.path.join(self.cwd, ".claude", "settings.local.json"),
                           {"permissions": {"ask": ["Bash(git rebase:*)"]}})
        self.assertIn(local, self.asks("git -c a=b rebase x"))

    def test_값을_받는_전역_옵션을_끼운_꼴도_잡는다(self):
        self.user()
        for command in ("git --config-env a=B rebase x", "git --attr-source HEAD reset --hard x",
                        "git --config-env=a=B rebase x"):
            self.asks(command)

    def test_규칙을_Claude_Code_가_읽는_자리에서_모두_읽는다(self):
        project = self.write(os.path.join(self.cwd, ".claude", "settings.json"),
                             {"permissions": {"ask": ["Bash(git cherry-pick:*)"]}})
        local = self.write(os.path.join(self.cwd, ".claude", "settings.local.json"),
                           {"permissions": {"ask": ["Bash(git revert:*)"]}})
        user = self.user(ask=["Bash(git rebase:*)"])
        self.assertIn(project, self.asks("git -c a=b cherry-pick x"))
        self.assertIn(local, self.asks("git -c a=b revert x"))
        self.assertIn(user, self.asks("git -c a=b rebase x"))
        # CLAUDE_CONFIG_DIR 이 없으면 사용자 설정은 ~/.claude/settings.json 이다
        env = dict(self.env)
        del env["CLAUDE_CONFIG_DIR"]
        home_user = self.write(os.path.join(self.home, ".claude", "settings.json"),
                               {"permissions": {"ask": ["Bash(git clean:*)"]}})
        self.assertIn(home_user, self.asks("git -c a=b clean -fd", env=env))
        self.assertIsNone(self.gate("git -c a=b rebase x", env=env))  # CLAUDE_CONFIG_DIR 아래 설정은 이제 읽지 않는다

    def test_워크트리에서_띄운_세션은_local_설정을_메인_체크아웃에서_읽는다(self):
        # Claude Code 문서 settings: 워크트리에서는 메인 체크아웃 맨 위의 settings.local.json 을 쓴다. 공유 설정은
        # 세션을 띄운 폴더의 .claude/ 에서만 읽고 위 폴더로 올라가지 않는다. 예전 버전이 띄운 폴더에 둔 local 파일도 읽는다
        commit_file(self.cwd, "a.txt", "a\n", "처음")
        wt = os.path.join(self.cwd, ".claude", "worktrees", "x")
        subprocess.run(["git", "worktree", "add", "-q", "-b", "feat/x", wt], cwd=self.cwd, check=True)
        env = dict(self.env, CLAUDE_PROJECT_DIR=wt)
        main_local = self.write(os.path.join(self.cwd, ".claude", "settings.local.json"),
                                {"permissions": {"ask": ["Bash(git rebase:*)"]}})
        self.write(os.path.join(self.cwd, ".claude", "settings.json"), {"permissions": {"ask": ["Bash(git revert:*)"]}})
        wt_shared = self.write(os.path.join(wt, ".claude", "settings.json"),
                               {"permissions": {"ask": ["Bash(git cherry-pick:*)"]}})
        wt_local = self.write(os.path.join(wt, ".claude", "settings.local.json"),
                              {"permissions": {"ask": ["Bash(git clean:*)"]}})
        self.assertIn(main_local, self.asks("git -c a=b rebase x", cwd=wt, env=env))
        self.assertIn(wt_shared, self.asks("git -c a=b cherry-pick x", cwd=wt, env=env))
        self.assertIn(wt_local, self.asks("git -c a=b clean -fd", cwd=wt, env=env))
        self.assertIsNone(self.gate("git -c a=b revert x", cwd=wt, env=env))

    def test_cd_나_git_C_로_가리킨_다른_레포의_설정은_보지_않는다(self):
        other = git_repo()
        self.addCleanup(other.cleanup)
        self.write(os.path.join(other.name, ".claude", "settings.json"), {"permissions": {"ask": ["Bash(git rebase:*)"]}})
        self.assertIsNone(self.gate("git -C %s -c a=b rebase x" % other.name))
        self.assertIsNone(self.gate("cd %s && git -c a=b rebase x" % other.name))

    def test_와일드카드가_없는_규칙은_낱말이_모두_같을_때만_건다(self):
        self.user(ask=["Bash(git reset --hard HEAD)", "Bash(npm publish:*)", "Bash(rm -rf build *)"])
        self.asks("git -c a=b reset HEAD --hard")
        self.assertIsNone(self.gate("git reset --hard HEAD~1"))
        self.assertIsNone(self.gate("git reset --hard HEAD x"))
        self.asks("env CI=1 npm publish --tag next")  # git 이 아닌 규칙은 감싼 명령과 환경 변수를 뗀 앞부분으로 견준다
        self.asks("rm -rf build")
        self.assertIsNone(self.gate("npm publishx"))
        self.assertIsNone(self.gate("rm -rf buildx"))

    def test_Bash_가_아니거나_입력이_깨지거나_명령을_해석하지_못하면_판정하지_않는다(self):
        self.user()
        payload = {"hook_event_name": "PreToolUse", "tool_name": "Read", "cwd": self.cwd,
                   "tool_input": {"file_path": "x"}}
        self.assertEqual(hook(ASK, json.dumps(payload), env=self.env).stdout.strip(), "")
        r = hook(ASK, "{깨진", env=self.env, crash=True)
        self.assertEqual((r.returncode, r.stdout.strip()), (0, ""))
        self.assertIn("fade ask_gate:", r.stderr)
        payload["tool_name"], payload["tool_input"] = "Bash", {"command": 'git rebase "x'}  # 닫히지 않은 따옴표
        r = hook(ASK, json.dumps(payload), env=self.env, crash=True)
        self.assertEqual(r.stdout.strip(), "")
        self.assertIn("No closing quotation", r.stderr)


class AskGateJobTest(unittest.TestCase):
    """job 기록이 있는 워크트리에서는 ask 대신 deny 를 내고, rebase 거부에만 base 를 merge 하는 길을 붙인다."""

    def setUp(self):
        self.repo = git_repo()
        self.addCleanup(self.repo.cleanup)
        self.main = os.path.realpath(self.repo.name)
        commit_file(self.main, "a.txt", "a\n", "처음")
        self.wt = os.path.join(self.main, ".claude", "worktrees", "x")
        subprocess.run(["git", "worktree", "add", "-q", "-b", "feat/x", self.wt], cwd=self.main, check=True)
        self.assertEqual(job(self.wt, "start", "--base=main", "작업").returncode, 0)
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        config = os.path.join(home.name, "config")
        os.makedirs(config)
        with open(os.path.join(config, "settings.json"), "w", encoding="utf-8") as f:
            json.dump({"permissions": {"ask": USER_ASK, "deny": USER_DENY}}, f)
        self.env = dict(os.environ, HOME=home.name, CLAUDE_CONFIG_DIR=config, CLAUDE_PROJECT_DIR=self.wt)

    def gate(self, command, cwd):
        payload = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "cwd": cwd, "tool_input": {"command": command}}
        r = hook(ASK, json.dumps(payload), env=self.env)
        return json.loads(r.stdout)["hookSpecificOutput"] if r.stdout.strip() else None

    def test_job_워크트리에서는_ask_대신_deny_를_내고_rebase_에는_merge_하는_길을_붙인다(self):
        self.env["CLAUDE_PROJECT_DIR"] = self.main  # -C 와 cd 경우가 세션 폴더가 아니라 명령이 닿는 폴더로 판정되게 한다
        for command, cwd in (("git -c user.name=x rebase origin/main", self.wt),
                             ("GIT_EDITOR=true git -c user.name=x rebase --continue", self.wt),
                             ("git -C %s rebase origin/main" % self.wt, self.main),
                             ("cd %s && git --no-pager rebase origin/main" % self.wt, self.main)):
            out = self.gate(command, cwd)
            self.assertEqual(out["permissionDecision"], "deny", command)
            reason = out["permissionDecisionReason"]
            self.assertIn("git fetch origin main", reason, command)
            self.assertIn("git merge origin/main", reason, command)
            self.assertIn("force push", reason, command)

    def test_rebase_가_아닌_거부에는_merge_하는_길이_붙지_않는다(self):
        out = self.gate("git reset -q --hard df65e3d", self.wt)
        self.assertEqual(out["permissionDecision"], "deny")
        self.assertNotIn("git merge origin/", out["permissionDecisionReason"])

    def test_거부하면_실수_기록에_남긴다(self):
        before = len(mistakes())
        self.gate("git -c a=b rebase origin/main", self.wt)
        rows = mistakes()[before:]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["source"], "permission")
        self.assertIn("git -c a=b rebase origin/main", rows[0]["what"])

    def test_job_기록이_없는_폴더에서_띄운_세션은_ask_다(self):
        self.env["CLAUDE_PROJECT_DIR"] = self.main  # 메인 체크아웃의 리드 세션
        out = self.gate("git -c a=b rebase origin/main", self.main)
        self.assertEqual(out["permissionDecision"], "ask")

    def test_세션을_띄운_폴더에_job_기록이_있으면_cwd_가_다른_폴더여도_deny_다(self):
        other = git_repo()
        self.addCleanup(other.cleanup)
        for cwd in (self.main, other.name):
            out = self.gate("git -c a=b rebase origin/main", cwd)
            self.assertEqual(out["permissionDecision"], "deny", cwd)
            self.assertIn("git merge origin/main", out["permissionDecisionReason"], cwd)

    def test_job_기록은_명령이_닿는_폴더_cwd_세션_폴더_순서로_찾는다(self):
        other = git_repo()
        self.addCleanup(other.cleanup)
        for args in (["branch", "release"], ["switch", "-q", "-c", "feat/y"]):
            subprocess.run(["git", *args], cwd=other.name, check=True)
        self.assertEqual(job(other.name, "start", "--base=release", "다른 작업").returncode, 0)
        before = len(mistakes())
        for command, base in (("git -c a=b rebase x", "release"),  # cwd 가 세션 폴더(self.wt)보다 앞
                              ("git -C %s rebase x" % self.wt, "main")):  # 명령이 닿는 폴더가 cwd 보다 앞
            reason = self.gate(command, other.name)["permissionDecisionReason"]
            self.assertIn("git fetch origin %s" % base, reason, command)
        self.assertEqual([r["branch"] for r in mistakes()[before:]], ["feat/y", "feat/x"])

    def test_job_에서_deny_에_걸리면_job_거부_문구로_거부하고_실수_기록에_남긴다(self):
        before = len(mistakes())
        out = self.gate("git -c a=b push origin feat/x", self.wt)
        self.assertEqual(out["permissionDecision"], "deny")
        self.assertIn("Bash(git push:*)", out["permissionDecisionReason"])
        self.assertIn("job.py ask --stop", out["permissionDecisionReason"])
        rows = mistakes()[before:]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["source"], "permission")
        self.assertIn("git -c a=b push origin feat/x", rows[0]["what"])


class PermissionGateRebaseTest(unittest.TestCase):
    """승인 창 훅이 settings 규칙으로 뜬 rebase 승인 창을 거부할 때도 같은 merge 안내를 붙인다."""

    def setUp(self):
        self.repo = git_repo()
        self.addCleanup(self.repo.cleanup)
        self.cwd = self.repo.name
        self.assertEqual(job(self.cwd, "start", "--base=main", "작업").returncode, 0)

    def message(self, command):
        payload = {"hook_event_name": "PermissionRequest", "tool_name": "Bash", "cwd": self.cwd,
                   "tool_input": {"command": command}}
        return json.loads(hook(PERMISSION, json.dumps(payload)).stdout)["hookSpecificOutput"]["decision"]["message"]

    def test_rebase_승인_창의_거부에는_merge_하는_길을_붙인다(self):
        for command in ("git rebase origin/main", "git -c a=b rebase --continue", "git --config-env a=B rebase x"):
            message = self.message(command)
            self.assertIn("git fetch origin main", message, command)
            self.assertIn("git merge origin/main", message, command)

    def test_세션을_띄운_폴더에_job_기록이_있으면_cwd_가_다른_폴더여도_거부한다(self):
        other = git_repo()
        self.addCleanup(other.cleanup)
        payload = {"hook_event_name": "PermissionRequest", "tool_name": "Bash", "cwd": other.name,
                   "tool_input": {"command": "git rebase origin/main"}}
        self.assertEqual(hook(PERMISSION, json.dumps(payload)).stdout.strip(), "")  # 세션 폴더를 모르면 지금과 같다
        lead = dict(os.environ, CLAUDE_PROJECT_DIR=other.name)  # job 기록이 없는 폴더에서 띄운 세션
        self.assertEqual(hook(PERMISSION, json.dumps(payload), env=lead).stdout.strip(), "")
        env = dict(os.environ, CLAUDE_PROJECT_DIR=self.cwd)
        out = json.loads(hook(PERMISSION, json.dumps(payload), env=env).stdout)["hookSpecificOutput"]
        self.assertEqual(out["decision"]["behavior"], "deny")
        self.assertIn("git merge origin/main", out["decision"]["message"])

    def test_rebase_가_아닌_거부에는_붙이지_않는다(self):
        for command in ("git reset --hard x", 'git commit -m "git rebase 이야기"'):
            self.assertNotIn("git merge origin/", self.message(command), command)


class GitValueOptionsTest(unittest.TestCase):
    """--config-env 와 --attr-source 는 띄어 쓴 값을 받는다. 같은 표를 쓰는 훅들이 그 뒤의 하위 명령을 바르게 읽는다."""

    def setUp(self):
        self.repo = git_repo()
        self.addCleanup(self.repo.cleanup)
        self.main = os.path.realpath(self.repo.name)
        commit_file(self.main, "a.txt", "a\n", "처음")
        self.wt = os.path.join(self.main, ".claude", "worktrees", "x")
        subprocess.run(["git", "worktree", "add", "-q", "-b", "feat/x", self.wt], cwd=self.main, check=True)
        self.assertEqual(job(self.wt, "start", "--base=main", "작업").returncode, 0)

    def decision(self, path, command, cwd):
        payload = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "cwd": cwd, "tool_input": {"command": command}}
        r = hook(path, json.dumps(payload))
        return json.loads(r.stdout)["hookSpecificOutput"]["permissionDecision"] if r.stdout.strip() else None

    def test_stash_훅(self):
        for command in ("git --config-env a=B stash", "git --attr-source HEAD stash push"):
            self.assertEqual(self.decision(STASH, command, self.wt), "deny", command)

    def test_되돌릴_수_없는_명령_훅(self):
        for command in ("git --config-env a=B push -f origin main", "git --attr-source HEAD push --force origin main"):
            self.assertEqual(self.decision(DESTRUCTIVE, command, self.main), "deny", command)

    def test_병합_훅(self):
        from helpers import GATE
        for command in ("git --config-env a=B merge feat/x", "git --attr-source HEAD merge feat/x",
                        "git --no-pager merge feat/x"):
            self.assertEqual(self.decision(GATE, command, self.main), "deny", command)


if __name__ == "__main__":
    unittest.main()
