"""job 의 증거, 명령 로그, 에이전트 보고는 워크트리가 지워져도 남는 작업 폴더(<공통 git 폴더>/fade-jobs/<작업 id>/)에 둔다."""
import json
import os
import subprocess
import tempfile
import unittest

from helpers import ROOT, commit_and_switch, git_repo, hook, job, must

AGENT_REPORT = os.path.join(ROOT, "hooks", "agent_report.py")


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()


def real(path):
    return os.path.realpath(path)


def inside(path, folder):
    return real(path).startswith(real(folder) + os.sep)


class JobFolderTest(unittest.TestCase):
    def setUp(self):
        self.repo = git_repo()
        self.addCleanup(self.repo.cleanup)
        self.main = self.repo.name
        commit_and_switch(self.main, "base")
        self.jobs = os.path.join(self.main, ".git", "fade-jobs")

    def folder(self, cwd, *kind):
        r = job(cwd, "folder", *kind)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(len(r.stdout.splitlines()), 1, r.stdout)
        path = r.stdout.strip()
        self.assertTrue(os.path.isabs(path), path)
        self.assertTrue(os.path.isdir(path), path)
        return path

    def state(self, cwd):
        with open(os.path.join(git(cwd, "rev-parse", "--absolute-git-dir"), "fade-job.json"), encoding="utf-8") as f:
            return json.load(f)

    def recorded(self, cwd):
        """기록이 가리키는 파일들(증거, 로그, 써 보기)."""
        s = self.state(cwd)
        return [f for r in s["evidence"] + s["tried"] for f in r["files"]]

    def report(self, cwd, agent_id="a1b2c3"):
        hook(AGENT_REPORT, json.dumps({"hook_event_name": "PostToolUse", "tool_name": "SubagentHandback", "cwd": cwd,
                                       "agent_type": "fade:tester", "agent_id": agent_id,
                                       "tool_input": {"message": "써 본 결과"}}, ensure_ascii=False))

    def test_워크트리를_지워도_증거_로그_보고_저장한_기록이_남는다(self):
        wt = os.path.join(self.main, "wt")
        git(self.main, "worktree", "add", "-q", "-b", "feat/x", wt)
        must(job(wt, "start", "--base=main", "작업"))
        shot = os.path.join(self.folder(wt, "try"), "shot.png")  # tester 가 남기는 자리
        open(shot, "w").close()
        snapshot = os.path.join(wt, "snap.txt")  # 워크트리 안의 파일(테스트 스냅샷 같은 것)
        with open(snapshot, "w", encoding="utf-8") as f:
            f.write("스냅샷\n")
        must(job(wt, "evidence", "기준", snapshot))
        must(job(wt, "tried", "써 봄", shot))
        must(job(wt, "log", "기준", "echo 실제=1"))
        self.report(wt)
        saved = job(wt, "show", "--save").stdout.strip().split(": ", 1)[1]
        files = self.recorded(wt)
        reports = self.folder(wt, "reports")
        self.assertEqual(len(os.listdir(reports)), 1)
        kept = files + [saved, os.path.join(reports, os.listdir(reports)[0])]
        work = self.folder(wt)
        for path in kept:
            self.assertTrue(inside(path, work), path)
            self.assertTrue(inside(path, self.jobs), path)
        git(self.main, "worktree", "remove", "--force", wt)
        self.assertFalse(os.path.exists(wt))
        for path in kept:
            self.assertTrue(os.path.isfile(path), path)
        with open([f for f in files if os.path.basename(f).endswith("snap.txt")][0], encoding="utf-8") as f:
            self.assertEqual(f.read(), "스냅샷\n")

    def test_브랜치_이름을_바꿔도_같은_폴더를_쓴다(self):
        git(self.main, "switch", "-q", "-c", "feat/x")
        must(job(self.main, "start", "--base=main", "작업"))
        before = self.folder(self.main)
        must(job(self.main, "log", "기준 1", "echo 1"))
        git(self.main, "branch", "-m", "feat/y")
        self.assertEqual(self.folder(self.main), before)
        must(job(self.main, "log", "기준 2", "echo 2"))
        self.report(self.main)
        for path in self.recorded(self.main):
            self.assertTrue(inside(path, before), path)
        self.assertEqual(len(os.listdir(self.folder(self.main, "reports"))), 1)
        self.assertTrue(inside(self.folder(self.main, "reports"), before))

    def test_메인_체크아웃의_job_도_공통_git_폴더의_작업_폴더에_남긴다(self):
        git(self.main, "switch", "-q", "-c", "feat/x")
        must(job(self.main, "start", "--base=main", "작업"))
        work = self.folder(self.main)
        self.assertTrue(inside(work, self.jobs), work)
        shot = os.path.join(self.folder(self.main, "try"), "shot.png")
        open(shot, "w").close()
        must(job(self.main, "tried", "써 봄", shot))
        must(job(self.main, "log", "기준", "echo 1"))
        saved = job(self.main, "show", "--save").stdout.strip().split(": ", 1)[1]
        for path in self.recorded(self.main) + [saved]:
            self.assertTrue(inside(path, work), path)

    def test_같은_파일을_다시_붙이면_앞의_복사본을_바꾸고_이름이_같은_다른_파일은_따로_둔다(self):
        git(self.main, "switch", "-q", "-c", "feat/x")
        must(job(self.main, "start", "--base=main", "작업"))
        a, b = os.path.join(self.main, "a", "x.txt"), os.path.join(self.main, "b", "x.txt")
        for path, text in ((a, "a1"), (b, "b1")):
            os.makedirs(os.path.dirname(path))
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)
        must(job(self.main, "evidence", "기준", a))
        must(job(self.main, "evidence", "기준", b))
        with open(a, "w", encoding="utf-8") as f:
            f.write("a2")
        must(job(self.main, "evidence", "기준", a))
        files = self.recorded(self.main)
        self.assertEqual(len(files), 2, files)
        self.assertEqual(len(set(files)), 2, files)
        texts = []
        for path in files:
            self.assertTrue(inside(path, self.folder(self.main)), path)  # 원본이 아니라 작업 폴더의 복사본이다
            with open(path, encoding="utf-8") as f:
                texts.append(f.read())
        self.assertEqual(sorted(texts), ["a2", "b1"])

    def test_같은_경로의_파일을_다른_기준이나_써_보기에_붙여도_앞_기준의_복사본은_그대로다(self):
        git(self.main, "switch", "-q", "-c", "feat/x")
        must(job(self.main, "start", "--base=main", "작업"))
        shot = os.path.join(self.main, "out", "shot.png")
        os.makedirs(os.path.dirname(shot))
        for criterion, text in (("기준 1", "화면 1"), ("기준 2", "화면 2")):
            with open(shot, "w", encoding="utf-8") as f:
                f.write(text)
            must(job(self.main, "evidence", criterion, shot))
        with open(shot, "w", encoding="utf-8") as f:
            f.write("써 본 화면")
        must(job(self.main, "tried", "써 봄", shot))
        s = self.state(self.main)
        got = {}
        for r in s["evidence"] + s["tried"]:
            with open(r["files"][0], encoding="utf-8") as f:
                got[r.get("criterion") or r["what"]] = f.read()
        self.assertEqual(got, {"기준 1": "화면 1", "기준 2": "화면 2", "써 봄": "써 본 화면"})

    def test_레포_밖_임시_폴더의_파일은_받지_않고_옮길_폴더의_절대_경로를_알린다(self):
        git(self.main, "switch", "-q", "-c", "feat/x")
        must(job(self.main, "start", "--base=main", "작업"))
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        path = os.path.join(d.name, "shot.png")
        open(path, "w").close()
        target = self.folder(self.main, "try")
        for args in (("tried", "써 봄", path), ("evidence", "기준", path)):
            r = job(self.main, *args)
            self.assertNotEqual(r.returncode, 0, args)
            self.assertIn(target, r.stderr, args)
        self.assertEqual(self.recorded(self.main), [])

    def test_작업_id_가_없는_옛_기록에서도_명령이_죽지_않고_폴더가_바뀌지_않는다(self):
        git(self.main, "switch", "-q", "-c", "feat/x")
        must(job(self.main, "start", "--base=main", "작업"))
        path = os.path.join(self.main, ".git", "fade-job.json")
        with open(path, encoding="utf-8") as f:
            state = json.load(f)
        state.pop("id", None)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(state, f)
        before = self.folder(self.main)
        self.assertTrue(inside(before, self.jobs), before)
        must(job(self.main, "log", "기준 1", "echo 1"))
        git(self.main, "branch", "-m", "feat/y")
        must(job(self.main, "log", "기준 2", "echo 2"))
        self.report(self.main)
        self.assertEqual(self.folder(self.main), before)
        for path in self.recorded(self.main):
            self.assertTrue(inside(path, before), path)
        reports = self.folder(self.main, "reports")
        self.assertTrue(inside(reports, before), reports)
        self.assertEqual(len(os.listdir(reports)), 1)
        r = job(self.main, "show", "--save")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(inside(r.stdout.strip().split(": ", 1)[1], before))
        r = job(self.main, "check")  # 빠진 것은 있지만 죽지 않는다. 죽어도 종료 코드는 1 이라 출력으로 가른다
        self.assertEqual(r.returncode, 1)
        self.assertNotIn("Traceback", r.stderr)
        self.assertTrue(r.stdout.startswith("- "), r.stdout)

    def test_원본_경로가_없는_옛_증거도_같은_파일로_다시_붙이면_바뀐다(self):
        git(self.main, "switch", "-q", "-c", "feat/x")
        must(job(self.main, "start", "--base=main", "작업"))
        shot = os.path.join(self.main, "shot.png")
        open(shot, "w").close()
        path = os.path.join(self.main, ".git", "fade-job.json")
        with open(path, encoding="utf-8") as f:
            state = json.load(f)
        state["evidence"] = [{"criterion": "기준", "files": [shot], "paths": [], "head": "0" * 40, "dirty": False}]
        with open(path, "w", encoding="utf-8") as f:
            json.dump(state, f)
        must(job(self.main, "evidence", "기준", shot))
        [record] = self.state(self.main)["evidence"]
        self.assertTrue(inside(record["files"][0], self.folder(self.main)), record)
        self.assertEqual(record["sources"], [os.path.realpath(shot)])

    def test_작업_기록이_없어도_폴더를_찍는다(self):
        work = self.folder(self.main)
        self.assertTrue(inside(work, self.jobs), work)
        self.assertTrue(inside(self.folder(self.main, "try"), work))


if __name__ == "__main__":
    unittest.main()
