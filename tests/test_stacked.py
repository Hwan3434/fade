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
        """api 는 커밋 SHA 에서 가짜 gh 의 답으로 가는 dict 다. 거기 없는 커밋에는 PR 이 없다([])고 답한다."""
        paths = {"repos/o/r/commits/%s/pulls" % sha: answer for sha, answer in api.items()}
        fake_gh(self.bin.name, api=dict(paths, **{"repos/o/r/commits/*/pulls": (0, "[]", "")}))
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
                     ("door", "two-way", "revert 하면 돌아간다"), ("review", "0", "작은 변경이라 버그 축만"),
                     ("proposed", "0", "늦게 잡힌 것이 없다")):
            r = job(self.cwd, *args, env=env)
            self.assertEqual(r.returncode, 0, (args, r.stderr))


class StartTest(Base):
    def test_다른_PR_의_커밋이_섞이면_start_가_거부하고_다시_따라고_알린다(self):
        a = self.stack()
        r = job(self.cwd, "start", "--base=main", "B", env=self.env({a: pulls("feat/a", 1)}))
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
        job(self.cwd, "start", "--base=main", "B", env=env)
        r = job(self.cwd, "ask", "--stop", "다른 PR 위에 딴 브랜치라 시작하지 못했다", env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("멈춤", job(self.cwd, "show", env=env).stdout.split("\n")[0])
        check = job(self.cwd, "check", env=env)
        self.assertEqual(check.returncode, 1)
        self.assertIn("답을 받지 못한 질문 1: 다른 PR 위에 딴 브랜치라", check.stdout)
        self.assertIn("base: 기록에 없다", check.stdout)  # 시작하지 못한 기록에는 base 가 없다

    def test_멈춘_뒤_base_위로_다시_따면_같은_브랜치에서_다시_시작한다(self):
        a = self.stack()
        env = self.env({a: pulls("feat/a", 1)})
        job(self.cwd, "start", "--base=main", "B", env=env)
        job(self.cwd, "ask", "--stop", "다른 PR 위에 딴 브랜치라 시작하지 못했다", env=env)
        git(self.cwd, "reset", "-q", "--hard", "origin/main")
        r = job(self.cwd, "start", "--base=main", "B", env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("멈춤", job(self.cwd, "show", env=env).stdout.split("\n")[0])

    def test_닫히거나_병합된_다른_PR_도_다른_PR_이다(self):
        for merged_at in (None, "2026-11-01T00:00:00Z"):
            with self.subTest(merged_at=merged_at):
                git(self.cwd, "switch", "-q", "main")
                for b in ("feat/a", "feat/b"):
                    subprocess.run(["git", "branch", "-q", "-D", b], cwd=self.cwd, capture_output=True)
                a = self.stack()
                r = job(self.cwd, "start", "--base=main", "B", env=self.env({a: pulls("feat/a", 1, "closed", merged_at)}))
                self.assertNotEqual(r.returncode, 0)
                self.assertIn(STACKED, r.stderr)

    def test_이_작업의_커밋만_있으면_start_가_알림_없이_시작한다(self):
        b = self.own()
        r = job(self.cwd, "start", "--base=main", "B", env=self.env({b: (0, "[]", "")}))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stderr, "")

    def test_push_하지_않은_커밋의_422_는_PR_없음이다(self):
        b = self.own()
        r = job(self.cwd, "start", "--base=main", "B", env=self.env({b: (1, "", "gh: No commit found for SHA: %s (HTTP 422)" % b)}))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stderr, "")


class CheckTest(Base):
    def test_시작한_뒤_다른_PR_의_커밋이_섞이면_check_가_실패한다(self):
        git(self.cwd, "switch", "-q", "-c", "feat/b")
        job(self.cwd, "start", "--base=main", "B", env=self.env({}))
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
        job(self.cwd, "start", "--base=main", "B", env=env)
        self.fill(env)
        r = job(self.cwd, "check", env=env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn(UNKNOWN, r.stdout + r.stderr)

    def test_이름을_바꾸기_전_이름으로_연_이_작업의_PR_은_섞인_것으로_치지_않는다(self):
        # job.py pr 로 기록하지 않은 PR. 이름을 바꾼 뒤 기록을 저장하기 전에도 기록의 옛 이름으로 이 작업의 PR 을 알아본다
        b = self.own()
        env = self.env({b: pulls("feat/b", 2)})
        self.assertEqual(job(self.cwd, "start", "--base=main", "B", env=env).returncode, 0)
        git(self.cwd, "branch", "-m", "feat/b2")
        r = job(self.cwd, "check", env=env)
        self.assertEqual(r.returncode, 1, r.stderr)  # fill 하지 않아 병합 조건이 비었다
        self.assertNotIn(UNKNOWN, r.stdout + r.stderr)
        self.assertNotIn(STACKED, r.stdout)

    def test_이미_열린_이_작업의_PR_은_섞인_것으로_치지_않는다(self):
        b = self.own()
        env = self.env({b: pulls("feat/b", 2)})
        self.assertEqual(job(self.cwd, "start", "--base=main", "B", env=env).returncode, 0)
        self.fill(env)
        self.assertEqual(job(self.cwd, "check", env=env).returncode, 0)

    def test_이_브랜치_위에_다른_PR_이_쌓여도_아래_브랜치의_check_는_통과한다(self):
        # GitHub 은 default 브랜치에 없는 커밋이면 그 커밋이 든 열린 PR 을 모두 돌려준다. 위에 쌓은 PR 의 base 는 이 브랜치다
        b = self.own()
        env = self.env({b: (0, json.dumps([
            {"head": {"ref": "feat/b"}, "base": {"ref": "main"}, "html_url": "https://github.com/o/r/pull/2"},
            {"head": {"ref": "feat/c"}, "base": {"ref": "feat/b"}, "html_url": "https://github.com/o/r/pull/3"}]), "")})
        self.assertEqual(job(self.cwd, "start", "--base=main", "B", env=env).returncode, 0)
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
        r = job(self.cwd, "start", "--base=main", "B", env=self.env({a: pulls("feat/a", 1)}))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn(STACKED, r.stderr)

    def test_PR_하나의_커밋이_여럿이어도_주소는_한_번만_적는다(self):
        a = self.stack()
        commit_file(self.cwd, "a2.txt", "a\n", "A 작업 2")
        a2 = git(self.cwd, "rev-parse", "HEAD")
        r = job(self.cwd, "start", "--base=main", "B", env=self.env({a: pulls("feat/a", 1), a2: pulls("feat/a", 1)}))
        self.assertEqual(r.stderr.count("https://github.com/o/r/pull/1"), 1, r.stderr)
        self.assertIn("커밋 2개", r.stderr)

    def test_head_ref_가_달라도_기록한_PR_주소와_같으면_이_작업의_PR_이다(self):
        b = self.own()
        job(self.cwd, "start", "--base=main", "B", env=self.env({}))
        job(self.cwd, "pr", "https://github.com/o/r/pull/2", env=self.env({}))
        env = self.env({b: pulls("old-name", 2)})
        self.fill(env)
        self.assertEqual(job(self.cwd, "check", env=env).returncode, 0)

    def test_이름을_바꾸기_전_브랜치의_PR_도_이_작업의_PR_이다(self):
        b = self.own("feat/old")
        job(self.cwd, "start", "--base=main", "B", env=self.env({}))
        git(self.cwd, "branch", "-m", "feat/b")
        env = self.env({b: pulls("feat/old", 2)})
        self.fill(env)  # 기록할 때 앞 이름이 branches 에 남는다
        self.assertEqual(job(self.cwd, "check", env=env).returncode, 0)


class UnknownTest(Base):
    """판정하지 못하면 알림 한 줄만 남기고 막지 않는다."""

    def passes_with_notice(self, env):
        r = job(self.cwd, "start", "--base=main", "B", env=env)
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

    def test_시작한_뒤_origin_의_base_브랜치가_사라지면_판정_못_함이다(self):
        self.own()
        env = self.env({})
        self.assertEqual(job(self.cwd, "start", "--base=main", "B", env=env).returncode, 0)
        git(self.cwd, "update-ref", "-d", "refs/remotes/origin/main")
        self.fill(env)
        r = job(self.cwd, "check", env=env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn(UNKNOWN, r.stderr)
        self.assertIn("origin/main", r.stderr)


class BaseOptionTest(Base):
    """base 는 작업마다 start 의 --base 로 받는다. 워커는 짐작하지 않는다."""

    def test_base_없이_start_하면_시작하지_않고_ask_stop_으로_물으라고_알린다(self):
        self.own()
        for args in (("B",), ("B", "--base="), ("B", "--base"), ("B", "--base=  ")):
            with self.subTest(args=args):
                r = job(self.cwd, "start", *args, env=self.env({}))
                self.assertNotEqual(r.returncode, 0)
                self.assertIn("--base=<브랜치>", r.stderr)
                self.assertIn("짐작하지", r.stderr)
                self.assertIn("job.py ask --stop", r.stderr)
                self.assertIn("작업 기록이 없다", job(self.cwd, "show").stderr)

    def test_base_를_기록하고_show_에_낸다(self):
        self.own()
        self.assertEqual(job(self.cwd, "start", "B", "--base=main", env=self.env({})).returncode, 0)
        self.assertIn("- base: main", job(self.cwd, "show").stdout)

    def test_원격에_없는_base_를_주면_무엇이_없는지_알리고_멈춘다(self):
        self.own()
        git(self.cwd, "branch", "-q", "develop", "main")  # 로컬에만 있는 브랜치는 원격이 있는 레포의 base 가 아니다
        r = job(self.cwd, "start", "B", "--base=develop", env=self.env({}))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("origin/develop 이 없다", r.stderr)
        self.assertIn("git fetch origin develop", r.stderr)
        self.assertIn("작업 기록이 없다", job(self.cwd, "show").stderr)

    def test_원격이_없는_레포는_로컬_브랜치로_확인한다(self):
        git(self.cwd, "remote", "remove", "origin")
        self.own()
        r = job(self.cwd, "start", "B", "--base=develop", env=self.env({}))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("로컬 브랜치 develop 이 없다", r.stderr)
        r = job(self.cwd, "start", "B", "--base=main", env=self.env({}))
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_base_가_없는_옛_기록은_병합을_막고_start_로_base_만_적는다(self):
        self.own()
        env = self.env({})
        job(self.cwd, "start", "B", "--base=main", env=env)
        path = os.path.join(git(self.cwd, "rev-parse", "--absolute-git-dir"), "fade-job.json")
        with open(path, encoding="utf-8") as f:
            state = json.load(f)
        del state["base"]
        with open(path, "w", encoding="utf-8") as f:
            json.dump(state, f)
        self.fill(env)
        r = job(self.cwd, "check", env=env)
        self.assertEqual(r.returncode, 1)
        self.assertIn("base: 기록에 없다", r.stdout)
        self.assertNotIn(UNKNOWN, r.stderr)  # base 를 모르면 쌓기를 GitHub 기본 브랜치로 짐작해 보지 않는다
        r = job(self.cwd, "start", "B", "--base=main", env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("base 만 적었다", r.stdout)
        self.assertEqual(job(self.cwd, "check", env=env).returncode, 0)
        self.assertIn("- 리뷰(", job(self.cwd, "show").stdout)  # 다른 기록은 그대로다


class OldRecordStackTest(Base):
    def test_base_가_없는_기록은_쌓기를_GitHub_기본_브랜치로_짐작해_보지_않는다(self):
        a = self.stack()
        env = self.env({a: pulls("feat/a", 1)})
        job(self.cwd, "ask", "--stop", "base 를 모른다", env=env)  # 시작하지 못한 기록: base 가 없다
        r = job(self.cwd, "check", env=env)
        self.assertEqual(r.returncode, 1)
        self.assertIn("base: 기록에 없다", r.stdout)
        self.assertNotIn(STACKED, r.stdout)  # origin/main 으로 짐작했다면 feat/a 의 PR 1 이 나온다
        self.assertNotIn(UNKNOWN, r.stderr)


class DevelopTest(Base):
    """GitHub 기본 브랜치는 main 이고 PR 은 develop 으로 보내는 레포. develop 에는 main 에 없는, 이미 병합된 PR 13 의 커밋이
    있다. 로컬 origin/HEAD 는 GitHub 기본 브랜치인 main 을 가리킨다."""

    def setUp(self):
        super().setUp()
        git(self.cwd, "switch", "-q", "-c", "develop")
        commit_file(self.cwd, "merged.txt", "m\n", "병합된 PR 13")
        self.merged = git(self.cwd, "rev-parse", "HEAD")
        git(self.cwd, "update-ref", "refs/remotes/origin/develop", "HEAD")
        git(self.cwd, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")
        self.api = {self.merged: pulls("feat/merged", 13, state="closed", merged_at="2026-12-01T00:00:00Z")}

    def branch(self, name, start, text):
        git(self.cwd, "switch", "-q", "-c", name, start)
        commit_file(self.cwd, name.replace("/", "_") + ".txt", text, name)
        return git(self.cwd, "rev-parse", "HEAD")

    def test_develop_에서_딴_브랜치는_base_develop_으로_시작하고_병합된_PR_을_쌓기로_보지_않는다(self):
        b = self.branch("feat/b", "develop", "b\n")
        env = self.env(dict(self.api, **{b: (0, "[]", "")}))
        r = job(self.cwd, "start", "B", "--base=develop", env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stderr, "")
        self.assertEqual(git(self.cwd, "symbolic-ref", "refs/remotes/origin/HEAD"), "refs/remotes/origin/main")
        self.fill(env)
        r = job(self.cwd, "check", env=env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_main_으로_가는_작업과_develop_으로_가는_작업이_각자_기록의_base_로_판정된다(self):
        # main 에도 develop 에 없는, 이미 병합된 PR 20 의 커밋이 있다. 핫픽스를 develop 기준으로 보면 이것이 쌓기로 보인다
        git(self.cwd, "switch", "-q", "main")
        commit_file(self.cwd, "hotfixed.txt", "h\n", "병합된 PR 20")
        merged_main = git(self.cwd, "rev-parse", "HEAD")
        git(self.cwd, "update-ref", "refs/remotes/origin/main", "HEAD")
        self.api[merged_main] = pulls("hotfix/merged", 20, state="closed", merged_at="2026-12-02T00:00:00Z")
        hotfix = self.branch("hotfix/x", "main", "h\n")
        wt = tempfile.TemporaryDirectory()
        self.addCleanup(wt.cleanup)
        feature = os.path.join(wt.name, "feature")
        git(self.cwd, "worktree", "add", "-q", "-b", "feat/b", feature, "develop")
        commit_file(feature, "b.txt", "b\n", "B 작업")
        b = git(feature, "rev-parse", "HEAD")
        env = self.env(dict(self.api, **{hotfix: (0, "[]", ""), b: (0, "[]", "")}))
        self.assertIn("pull/20", job(self.cwd, "start", "핫픽스", "--base=develop", env=env).stderr)
        self.assertEqual(job(self.cwd, "start", "핫픽스", "--base=main", env=env).returncode, 0)
        # develop 으로 가는 작업을 main 기준으로 보면 develop 의 병합된 PR 13 이 쌓기로 보인다
        r = job(feature, "start", "기능", "--base=main", env=env)
        self.assertIn(STACKED, r.stderr)
        self.assertIn("pull/13", r.stderr)
        r = job(feature, "start", "기능", "--base=develop", env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        for cwd in (self.cwd, feature):
            self.cwd = cwd
            self.fill(env)
            r = job(cwd, "check", env=env)
            self.assertEqual(r.returncode, 0, (cwd, r.stdout + r.stderr))

    def test_기록의_base_기준으로_다른_PR_의_커밋이_끼어_있으면_start_와_check_가_막는다(self):
        a = self.branch("feat/a", "develop", "a\n")
        git(self.cwd, "switch", "-q", "-c", "feat/b")
        env = self.env(dict(self.api, **{a: pulls("feat/a", 1)}))
        r = job(self.cwd, "start", "B", "--base=develop", env=env)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn(STACKED, r.stderr)
        self.assertIn("origin/develop 에서 브랜치를 다시 따라", r.stderr)
        self.assertNotIn("pull/13", r.stderr)
        git(self.cwd, "reset", "-q", "--hard", "origin/develop")
        self.assertEqual(job(self.cwd, "start", "B", "--base=develop", env=env).returncode, 0)
        git(self.cwd, "merge", "-q", "--ff-only", "feat/a")
        self.fill(env)
        r = job(self.cwd, "check", env=env)
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn(STACKED, r.stdout)
        self.assertIn("origin/develop", r.stdout)


class PrBaseTest(Base):
    """job.py pr 은 PR 의 대상 브랜치(base.ref)를 기록의 base 와 대조한다. gh pr create 는 --base 를 빼면 GitHub 기본
    브랜치로 PR 을 연다."""

    URL = "https://github.com/o/r/pull/2"

    def setUp(self):
        super().setUp()
        git(self.cwd, "update-ref", "refs/remotes/origin/develop", "HEAD")
        git(self.cwd, "switch", "-q", "-c", "feat/b", "main")
        self.assertEqual(job(self.cwd, "start", "B", "--base=develop", env=self.env({})).returncode, 0)

    def pr(self, base):
        fake_gh(self.bin.name, base=base, api={"repos/o/r/commits/*/pulls": (0, "[]", "")})
        return job(self.cwd, "pr", self.URL, env=dict(os.environ, PATH=self.bin.name + os.pathsep + os.environ["PATH"]))

    def test_PR_의_대상_브랜치가_기록의_base_와_다르면_기록하지_않고_gh_pr_edit_를_안내한다(self):
        r = self.pr("main")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("gh pr edit %s --base develop" % self.URL, r.stderr)
        self.assertIn("main", r.stderr)
        self.assertNotIn("- PR:", job(self.cwd, "show").stdout)

    def test_PR_의_대상_브랜치가_기록의_base_와_같으면_기록한다(self):
        r = self.pr("develop")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stderr, "")
        self.assertIn("- PR: " + self.URL, job(self.cwd, "show").stdout)

    def test_PR_의_대상_브랜치를_읽지_못하면_알림_한_줄만_내고_기록한다(self):
        r = self.pr(None)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(len(r.stderr.strip().split("\n")), 1, r.stderr)
        self.assertIn("대조하지 못했다", r.stderr)
        self.assertIn("- PR: " + self.URL, job(self.cwd, "show").stdout)


if __name__ == "__main__":
    unittest.main()
