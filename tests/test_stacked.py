"""아직 병합되지 않은 다른 작업 브랜치 위에 딴 브랜치를 start 와 check 가 막는다.

그 작업이 squash 로 병합되면 이 브랜치의 PR 이 base 와 충돌하고, 사람 없는 작업은 rebase 가 승인 창에 막혀 멈춘다.
`origin/<base>..HEAD` 의 커밋마다 GitHub 에 그 커밋이 든 PR 을 물어, 이 작업이 아닌 PR 의 커밋이 섞였으면 막는다.
gh 는 가짜(helpers.fake_gh 의 api)로 대신한다.
"""
import json
import os
import shutil
import subprocess
import tempfile
import unittest

from helpers import commit_and_switch, commit_file, fake_gh, git_repo, job

STACKED = "base 위로 옮겨야 한다"
UNKNOWN = "판정 못 함"
URL = "https://github.com/o/r.git"


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()


def remote(test, cwd, default, branches):
    """cwd 의 브랜치들(branches)을 담고 기본 브랜치(HEAD)가 default 인 로컬 bare 원격을 만들어 그 경로를 돌려준다.
    경로가 github.com/o/r.git 으로 끝나야 job.py 가 GitHub 레포로 읽고 gh 에 PR 을 묻는다."""
    d = tempfile.TemporaryDirectory()
    test.addCleanup(d.cleanup)
    path = os.path.join(d.name, "github.com", "o", "r.git")
    subprocess.run(["git", "init", "-q", "--bare", path], check=True)
    for b in branches:
        git(cwd, "push", "-q", path, "refs/remotes/origin/%s:refs/heads/%s" % (b, b))
    git(path, "symbolic-ref", "HEAD", "refs/heads/" + default)
    return path


def pulls(ref, number, state="open", merged_at=None):
    """`gh api repos/o/r/commits/<sha>/pulls` 의 답(그 커밋이 든 PR 목록). 병합된 PR 은 state 가 closed 이고
    merged_at 에 시각이 있다. GitHub 이 내지 않는 상태로는 만들지 않는다."""
    if state not in ("open", "closed") or (merged_at and state != "closed"):
        raise ValueError("GitHub 이 내지 않는 PR 상태: state=%r merged_at=%r" % (state, merged_at))
    return 0, json.dumps([{"head": {"ref": ref}, "base": {"ref": "main"}, "state": state, "merged_at": merged_at,
                           "html_url": "https://github.com/o/r/pull/%d" % number}]), ""


class PullsTest(unittest.TestCase):
    """가짜 GitHub 답은 GitHub 이 실제로 낼 수 있는 것만 만든다. state 는 open 과 closed 뿐이고, 병합된 PR 은 closed 다.
    없는 상태(merged)로 만든 답에 기대는 테스트는 job.py 가 그 상태를 잘못 다뤄도 통과한다."""

    def test_GitHub_이_내는_상태는_만든다(self):
        for state, merged_at in (("open", None), ("closed", None), ("closed", "2026-11-01T00:00:00Z")):
            with self.subTest(state=state, merged_at=merged_at):
                code, out, _ = pulls("feat/a", 1, state, merged_at)
                self.assertEqual(code, 0)
                self.assertEqual((json.loads(out)[0]["state"], json.loads(out)[0]["merged_at"]), (state, merged_at))

    def test_GitHub_이_내지_않는_상태는_오류다(self):
        for state, merged_at in (("merged", None), ("open", "2026-11-01T00:00:00Z")):
            with self.subTest(state=state, merged_at=merged_at):
                with self.assertRaises(ValueError):
                    pulls("feat/a", 1, state, merged_at)


class Base(unittest.TestCase):
    def setUp(self):
        self.repo = git_repo()
        self.addCleanup(self.repo.cleanup)
        self.cwd = self.repo.name
        commit_and_switch(self.cwd, "base")
        git(self.cwd, "branch", "-q", "-M", "main")  # git 설정마다 첫 브랜치 이름이 달라 main 으로 맞춘다
        git(self.cwd, "remote", "add", "origin", URL)
        git(self.cwd, "update-ref", "refs/remotes/origin/main", "HEAD")  # 테스트는 fetch 하지 않으니 원격 브랜치는 손으로 둔다
        self.bin = tempfile.TemporaryDirectory()
        self.addCleanup(self.bin.cleanup)

    def env(self, api):
        fake_gh(self.bin.name, api=api)
        return dict(os.environ, PATH=self.bin.name + os.pathsep + os.environ["PATH"])

    def stack(self):
        """병합되지 않은 feat/a 위에 feat/b 를 딴다. feat/a 의 커밋 SHA 를 돌려준다."""
        git(self.cwd, "switch", "-q", "-c", "feat/a")
        commit_file(self.cwd, "a.txt", "a\n", "A 작업")
        sha = git(self.cwd, "rev-parse", "HEAD")
        git(self.cwd, "switch", "-q", "-c", "feat/b")
        return sha

    def own(self, name="feat/b"):
        git(self.cwd, "switch", "-q", "-c", name, "main")
        commit_file(self.cwd, "b.txt", "b\n", "B 작업")
        return git(self.cwd, "rev-parse", "HEAD")

    def fill(self, env):
        """병합 조건을 모두 채운다. 그 뒤 check 의 결과는 쌓기 검사만 가른다."""
        for args in (("no-test", "장치 없음"), ("log", "기준", "echo 실제=1"), ("try-na", "써 볼 것 없음"),
                     ("door", "two-way", "revert 하면 돌아간다"), ("review", "0", "작은 변경이라 버그 축만")):
            r = job(self.cwd, *args, env=env)
            self.assertEqual(r.returncode, 0, (args, r.stderr))


class StartTest(Base):
    def test_다른_PR_의_커밋이_섞이면_start_가_거부하고_다시_따라고_알린다(self):
        a = self.stack()
        r = job(self.cwd, "start", "B", env=self.env({a: pulls("feat/a", 1)}))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn(STACKED, r.stderr)
        self.assertIn(a[:7], r.stderr)
        self.assertIn("https://github.com/o/r/pull/1", r.stderr)
        self.assertIn("origin/main 에서 브랜치를 다시 따라", r.stderr)
        self.assertIn("job.py ask --stop", r.stderr)
        self.assertIn("작업 기록이 없다", job(self.cwd, "show").stderr)  # 시작되지 않았다

    def test_거부된_뒤_안내대로_멈춤_질문을_남기면_멈춘_기록이_남아_병합을_막는다(self):
        a = self.stack()
        env = self.env({a: pulls("feat/a", 1)})
        job(self.cwd, "start", "B", env=env)
        r = job(self.cwd, "ask", "--stop", "다른 PR 위에 딴 브랜치라 시작하지 못했다", env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("멈춤", job(self.cwd, "show", env=env).stdout.split("\n")[0])
        check = job(self.cwd, "check", env=env)
        self.assertEqual(check.returncode, 1)
        self.assertIn("답을 받지 못한 질문 1: 다른 PR 위에 딴 브랜치라", check.stdout)
        self.assertIn(STACKED, check.stdout)

    def test_멈춘_뒤_base_위로_다시_따면_같은_브랜치에서_다시_시작한다(self):
        a = self.stack()
        env = self.env({a: pulls("feat/a", 1)})
        job(self.cwd, "start", "B", env=env)
        job(self.cwd, "ask", "--stop", "다른 PR 위에 딴 브랜치라 시작하지 못했다", env=env)
        git(self.cwd, "reset", "-q", "--hard", "origin/main")
        r = job(self.cwd, "start", "B", env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("멈춤", job(self.cwd, "show", env=env).stdout.split("\n")[0])

    def test_닫히거나_병합된_다른_PR_도_다른_PR_이다(self):
        for merged_at in (None, "2026-11-01T00:00:00Z"):
            with self.subTest(merged_at=merged_at):
                git(self.cwd, "switch", "-q", "main")
                for b in ("feat/a", "feat/b"):
                    subprocess.run(["git", "branch", "-q", "-D", b], cwd=self.cwd, capture_output=True)
                a = self.stack()
                r = job(self.cwd, "start", "B", env=self.env({a: pulls("feat/a", 1, "closed", merged_at)}))
                self.assertNotEqual(r.returncode, 0)
                self.assertIn(STACKED, r.stderr)

    def test_이_작업의_커밋만_있으면_start_가_알림_없이_시작한다(self):
        b = self.own()
        r = job(self.cwd, "start", "B", env=self.env({b: (0, "[]", "")}))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stderr, "")

    def test_push_하지_않은_커밋의_422_는_PR_없음이다(self):
        b = self.own()
        r = job(self.cwd, "start", "B", env=self.env({b: (1, "", "gh: No commit found for SHA: %s (HTTP 422)" % b)}))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stderr, "")


class CheckTest(Base):
    def test_시작한_뒤_다른_PR_의_커밋이_섞이면_check_가_실패한다(self):
        git(self.cwd, "switch", "-q", "-c", "feat/b")
        job(self.cwd, "start", "B", env=self.env({}))
        git(self.cwd, "switch", "-q", "-c", "feat/a", "origin/main")
        commit_file(self.cwd, "a.txt", "a\n", "A 작업")
        a = git(self.cwd, "rev-parse", "HEAD")
        git(self.cwd, "switch", "-q", "feat/b")
        git(self.cwd, "merge", "-q", "--ff-only", "feat/a")
        env = self.env({a: pulls("feat/a", 1)})
        self.fill(env)
        r = job(self.cwd, "check", env=env)
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn(STACKED, r.stdout)
        self.assertIn("origin/main", r.stdout)

    def test_이_작업의_커밋만_있으면_check_가_통과한다(self):
        b = self.own()
        env = self.env({b: (0, "[]", "")})
        job(self.cwd, "start", "B", env=env)
        self.fill(env)
        r = job(self.cwd, "check", env=env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn(UNKNOWN, r.stdout + r.stderr)

    def test_이미_열린_이_작업의_PR_은_섞인_것으로_치지_않는다(self):
        b = self.own()
        env = self.env({b: pulls("feat/b", 2)})
        self.assertEqual(job(self.cwd, "start", "B", env=env).returncode, 0)
        self.fill(env)
        self.assertEqual(job(self.cwd, "check", env=env).returncode, 0)

    def test_이_브랜치_위에_다른_PR_이_쌓여도_아래_브랜치의_check_는_통과한다(self):
        # GitHub 은 default 브랜치에 없는 커밋이면 그 커밋이 든 열린 PR 을 모두 돌려준다. 위에 쌓은 PR 의 base 는 이 브랜치다
        b = self.own()
        env = self.env({b: (0, json.dumps([
            {"head": {"ref": "feat/b"}, "base": {"ref": "main"}, "html_url": "https://github.com/o/r/pull/2"},
            {"head": {"ref": "feat/c"}, "base": {"ref": "feat/b"}, "html_url": "https://github.com/o/r/pull/3"}]), "")})
        self.assertEqual(job(self.cwd, "start", "B", env=env).returncode, 0)
        self.fill(env)
        r = job(self.cwd, "check", env=env)
        self.assertEqual(r.returncode, 0, r.stdout)

    def test_base_브랜치에서_시작해도_base_로_가는_다른_PR_을_잡는다(self):
        # 지금 브랜치가 main 이면, base 가 main 인 PR 을 「이 브랜치 위에 쌓인 PR」로 빼서는 안 된다
        git(self.cwd, "update-ref", "refs/remotes/origin/main", "HEAD")
        git(self.cwd, "switch", "-q", "-c", "feat/a")
        commit_file(self.cwd, "a.txt", "a\n", "A 작업")
        a = git(self.cwd, "rev-parse", "HEAD")
        git(self.cwd, "switch", "-q", "main")
        git(self.cwd, "merge", "-q", "--ff-only", "feat/a")
        r = job(self.cwd, "start", "B", env=self.env({a: pulls("feat/a", 1)}))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn(STACKED, r.stderr)

    def test_PR_하나의_커밋이_여럿이어도_주소는_한_번만_적는다(self):
        a = self.stack()
        commit_file(self.cwd, "a2.txt", "a\n", "A 작업 2")
        a2 = git(self.cwd, "rev-parse", "HEAD")
        r = job(self.cwd, "start", "B", env=self.env({a: pulls("feat/a", 1), a2: pulls("feat/a", 1)}))
        self.assertEqual(r.stderr.count("https://github.com/o/r/pull/1"), 1, r.stderr)
        self.assertIn("커밋 2개", r.stderr)

    def test_head_ref_가_달라도_기록한_PR_주소와_같으면_이_작업의_PR_이다(self):
        b = self.own()
        job(self.cwd, "start", "B", env=self.env({}))
        job(self.cwd, "pr", "https://github.com/o/r/pull/2", env=self.env({}))
        env = self.env({b: pulls("old-name", 2)})
        self.fill(env)
        self.assertEqual(job(self.cwd, "check", env=env).returncode, 0)

    def test_이름을_바꾸기_전_브랜치의_PR_도_이_작업의_PR_이다(self):
        b = self.own("feat/old")
        job(self.cwd, "start", "B", env=self.env({}))
        git(self.cwd, "branch", "-m", "feat/b")
        env = self.env({b: pulls("feat/old", 2)})
        self.fill(env)  # 기록할 때 앞 이름이 branches 에 남는다
        self.assertEqual(job(self.cwd, "check", env=env).returncode, 0)


class UnknownTest(Base):
    """판정하지 못하면 알림 한 줄만 남기고 막지 않는다."""

    def passes_with_notice(self, env):
        r = job(self.cwd, "start", "B", env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(UNKNOWN, r.stderr)
        self.fill(env)
        r = job(self.cwd, "check", env=env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(len([line for line in r.stderr.split("\n") if UNKNOWN in line]), 1, r.stderr)
        return r

    def test_원격이_없으면_판정_못_함을_알리고_막지_않는다(self):
        git(self.cwd, "remote", "remove", "origin")
        self.own()
        self.passes_with_notice(self.env({}))

    def test_gh_가_실패하면_판정_못_함을_알리고_막지_않는다(self):
        b = self.own()
        self.passes_with_notice(self.env({b: (1, "", "gh: Server Error (HTTP 500)")}))

    def test_gh_의_답이_JSON_이_아니면_판정_못_함이다(self):
        b = self.own()
        self.passes_with_notice(self.env({b: (0, "not json", "")}))

    def test_gh_가_없으면_판정_못_함이다(self):
        self.own()
        only_git = tempfile.TemporaryDirectory()
        self.addCleanup(only_git.cleanup)
        os.symlink(shutil.which("git"), os.path.join(only_git.name, "git"))
        self.passes_with_notice(dict(os.environ, PATH=only_git.name))

    def test_GitHub_가_아닌_원격은_판정_못_함이다(self):
        git(self.cwd, "remote", "set-url", "origin", "https://example.com/o/r.git")
        self.own()
        self.passes_with_notice(self.env({}))

    def test_origin_의_base_브랜치가_하나도_없으면_판정_못_함이다(self):
        git(self.cwd, "update-ref", "-d", "refs/remotes/origin/main")
        self.own()
        self.passes_with_notice(self.env({}))


class BaseRefTest(Base):
    def test_origin_HEAD_가_가리키는_브랜치를_base_로_본다(self):
        git(self.cwd, "update-ref", "refs/remotes/origin/develop", "HEAD")
        git(self.cwd, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/develop")
        git(self.cwd, "update-ref", "-d", "refs/remotes/origin/main")
        # start 가 원격의 기본 브랜치를 물으니 진짜 github.com 대신 기본 브랜치가 develop 인 로컬 원격을 둔다
        git(self.cwd, "remote", "set-url", "origin", remote(self, self.cwd, "develop", ["develop"]))
        a = self.stack()
        r = job(self.cwd, "start", "B", env=self.env({a: pulls("feat/a", 1)}))
        self.assertIn("origin/develop 에서 브랜치를 다시 따라", r.stderr)
        self.assertEqual(git(self.cwd, "symbolic-ref", "refs/remotes/origin/HEAD"), "refs/remotes/origin/develop")

    def test_origin_main_이_없으면_origin_master_를_base_로_본다(self):
        git(self.cwd, "update-ref", "refs/remotes/origin/master", "HEAD")
        git(self.cwd, "update-ref", "-d", "refs/remotes/origin/main")
        a = self.stack()
        r = job(self.cwd, "start", "B", env=self.env({a: pulls("feat/a", 1)}))
        self.assertIn("origin/master 에서 브랜치를 다시 따라", r.stderr)


class OriginHeadSyncTest(Base):
    """원격(GitHub)의 기본 브랜치가 바뀌어도 클론의 로컬 origin/HEAD 는 예전 브랜치를 가리킨 채 남는다.
    start 는 base 를 정하기 전에 원격의 기본 브랜치를 물어 로컬 origin/HEAD 를 맞춘다."""

    def setUp(self):
        super().setUp()
        # develop 에는 main 에 없는, 이미 병합된 PR #13 의 커밋이 있다
        git(self.cwd, "switch", "-q", "-c", "develop")
        commit_file(self.cwd, "merged.txt", "m\n", "병합된 PR 13")
        self.merged = git(self.cwd, "rev-parse", "HEAD")
        git(self.cwd, "update-ref", "refs/remotes/origin/develop", "HEAD")
        self.api = {self.merged: pulls("feat/merged", 13, state="closed", merged_at="2026-12-01T00:00:00Z")}

    def head_ref(self):
        r = subprocess.run(["git", "symbolic-ref", "-q", "refs/remotes/origin/HEAD"], cwd=self.cwd,
                           capture_output=True, text=True)
        return r.stdout.strip() or None

    def stale(self, url):
        """로컬 origin/HEAD 는 main 을 가리키고, 작업 브랜치는 develop 에서 딴다."""
        git(self.cwd, "remote", "set-url", "origin", url)
        git(self.cwd, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")
        git(self.cwd, "switch", "-q", "-c", "feat/b", "develop")
        commit_file(self.cwd, "b.txt", "b\n", "B 작업")

    def test_낡은_origin_HEAD_를_원격_기본_브랜치로_맞추고_base_를_develop_으로_잡는다(self):
        self.stale(remote(self, self.cwd, "develop", ["main", "develop"]))
        r = job(self.cwd, "start", "B", env=self.env(self.api))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn(STACKED, r.stderr)
        self.assertIn("origin/main", r.stderr)  # 무엇을 무엇으로 맞췄는지 알린다
        self.assertIn("origin/develop", r.stderr)
        self.assertEqual(self.head_ref(), "refs/remotes/origin/develop")

    def test_원격을_못_읽으면_로컬_값으로_진행하고_막히지_않는다(self):
        gone = tempfile.TemporaryDirectory()
        self.addCleanup(gone.cleanup)
        self.stale(os.path.join(gone.name, "github.com", "o", "r.git"))  # 없는 경로: 원격 접근이 실패한다
        git(self.cwd, "switch", "-q", "-C", "feat/b", "main")  # 로컬 값(main) 기준으로도 쌓이지 않은 브랜치
        commit_file(self.cwd, "b.txt", "b\n", "B 작업")
        r = job(self.cwd, "start", "B", env=self.env(self.api))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn(STACKED, r.stderr)
        self.assertEqual(self.head_ref(), "refs/remotes/origin/main")

    def test_원격을_못_읽으면_로컬_base_로_쌓기를_판정한다(self):
        gone = tempfile.TemporaryDirectory()
        self.addCleanup(gone.cleanup)
        self.stale(os.path.join(gone.name, "github.com", "o", "r.git"))
        r = job(self.cwd, "start", "B", env=self.env(self.api))
        self.assertIn("origin/main 에서 브랜치를 다시 따라", r.stderr)  # 죽지 않고 지금처럼 로컬 값으로 판정한다
        self.assertEqual(self.head_ref(), "refs/remotes/origin/main")

    def test_원격의_기본_브랜치가_로컬에_없으면_바꾸지_않는다(self):
        self.stale(remote(self, self.cwd, "develop", ["main", "develop"]))
        git(self.cwd, "update-ref", "-d", "refs/remotes/origin/develop")  # fetch 하지 않아 원격 브랜치가 없다
        git(self.cwd, "switch", "-q", "-C", "feat/b", "main")
        r = job(self.cwd, "start", "B", env=self.env(self.api))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.head_ref(), "refs/remotes/origin/main")
        self.assertEqual(git(self.cwd, "rev-parse", "--abbrev-ref", "refs/remotes/origin/HEAD"), "origin/main")

    def test_이미_맞으면_그대로_두고_알리지_않는다(self):
        self.stale(remote(self, self.cwd, "main", ["main", "develop"]))
        git(self.cwd, "switch", "-q", "-C", "feat/b", "main")
        r = job(self.cwd, "start", "B", env=self.env(self.api))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stderr, "")
        self.assertEqual(self.head_ref(), "refs/remotes/origin/main")

    def test_origin_HEAD_가_없으면_원격에_묻지_않고_만들지도_않는다(self):
        git(self.cwd, "remote", "set-url", "origin", remote(self, self.cwd, "develop", ["main", "develop"]))
        git(self.cwd, "switch", "-q", "-c", "feat/b", "main")
        commit_file(self.cwd, "b.txt", "b\n", "B 작업")
        r = job(self.cwd, "start", "B", env=self.env(self.api))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIsNone(self.head_ref())


if __name__ == "__main__":
    unittest.main()
