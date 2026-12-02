"""표준 입력을 기다리는 cat 차단 훅의 판정만 본다. 명령은 어느 것도 실행하지 않고, 훅에 JSON 입력만 넣는다."""
import json
import os
import tempfile
import unittest

from helpers import STDIN, hook, mistakes


class StdinGateTest(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.cwd = work.name

    def gate(self, command, tool="Bash", crash=False):
        payload = {"hook_event_name": "PreToolUse", "tool_name": tool, "cwd": self.cwd,
                   "tool_input": {"command": command}}
        r = hook(STDIN, json.dumps(payload), crash=crash)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)["hookSpecificOutput"] if r.stdout.strip() else None

    def assertBlocked(self, command):
        out = self.gate(command)
        self.assertIsNotNone(out, command)
        self.assertEqual(out["hookEventName"], "PreToolUse")
        self.assertEqual(out["permissionDecision"], "deny", command)
        return out["permissionDecisionReason"]

    def assertAllowed(self, command):
        self.assertIsNone(self.gate(command), command)

    # 막는 것

    def test_PR_본문을_쓰려던_입력_없는_cat_을_막고_heredoc_이나_Write_로_쓰라고_알린다(self):
        reason = self.assertBlocked("cat > /tmp/body.md\ngh pr create --title t --body-file /tmp/body.md")
        self.assertIn("heredoc", reason)
        self.assertIn("Write", reason)

    def test_덧붙이기와_감싸는_명령과_맨_cat_도_막는다(self):
        for command in ("cat >> f", "timeout 5 cat > f", "cat", "/bin/cat > f", "env LC_ALL=C cat > f"):
            self.assertBlocked(command)

    def test_옵션과_대시는_읽을_파일이_아니다(self):
        for command in ("cat -n", "cat -n > f", "cat - > f", "cat -- - > f"):
            self.assertBlocked(command)

    def test_파이프가_아닌_연결_뒤의_cat_은_막는다(self):
        for command in ("false || cat > f", "true && cat > f", "echo x; cat > f", "echo $(date); cat > f",
                        "echo x | (cat > g); cat > f"):
            self.assertBlocked(command)

    def test_괄호_바로_뒤에_리다이렉트가_붙어도_괄호가_닫혀_뒤의_cat_을_막는다(self):
        # shlex 는 `)>` 를 한 토큰으로 내어, 가르지 않으면 `)` 를 못 봐 뒤의 조각을 모두 괄호 안으로 친다
        for command in ("(echo a)>out; cat > g", "echo $(date)>>log; cat > g", "(make)2>err; cat > g",
                        "cat <(echo x)>f; cat > g", "(cd sub && make)>build.log 2>&1\ncat > notes.md"):
            self.assertBlocked(command)

    def test_명령_치환이_닫힌_뒤는_같은_명령이다(self):
        # $(...), $((...)) 가 닫힌 뒤의 낱말과 리다이렉트는 새 명령이 아니라 그 명령의 것이다
        for command in ("x=$(date) cat > f", "timeout $(echo 5) cat > f", "sudo -u $(whoami) cat > f",
                        "env A=$(date +%s) cat > f", 'cat > "$(mktemp)"'):
            self.assertBlocked(command)

    def test_리다이렉트_대상에_명령_치환이_들어도_입력이_없으면_막고_있으면_넘긴다(self):
        for target in ("$(mktemp)", "/tmp/pr-$(date +%s).md", "part-$((n+1)).txt", "out/$(whoami).conf"):
            self.assertBlocked("cat > " + target)
            self.assertAllowed("cat > %s <<'EOF'\n본문\nEOF" % target)
            self.assertAllowed("cat -n > %s < in.txt" % target)
            self.assertAllowed("cat > %s <<< x" % target)

    def test_묶음이_닫힌_뒤의_cat_은_막는다(self):
        for command in ("for d in a b; do (cd $d && make) done; cat > f", "if true; then (x) fi; cat > f",
                        "{ (cd x && make) }; cat > f", "case $x in a) esac; cat > f", "{ echo a; } > log; cat > f",
                        "while read l; do echo; done < f; cat > g", "if true; then echo; fi\ncat > f"):
            self.assertBlocked(command)

    def test_막아도_실수_기록에_남기지_않는다(self):
        self.assertBlocked("cat > f")
        self.assertEqual(mistakes(), [])

    # 넘기는 것

    def test_heredoc_과_here_string_과_입력_리다이렉트는_넘긴다(self):
        for command in ("cat <<'EOF' > f\n본문\nEOF", "cat > f <<EOF\n본문\nEOF", "cat <<-EOF > f\n\t본문\n\tEOF",
                        "cat <<< x > f", "cat > f < a.md", "< a.md cat > f", "cat 0< a.md > f"):
            self.assertAllowed(command)

    def test_파이프의_받는_쪽은_넘긴다(self):
        for command in ("echo x | cat > f", "echo x |& cat > f", "echo x|cat>f", "echo x |\ncat > f",
                        "(echo x) | cat > f", "echo $(date) | cat > f", "git log | cat", "ls | xargs cat"):
            self.assertAllowed(command)

    def test_읽을_파일이_있으면_넘긴다(self):
        for command in ("cat a.md > f", "cat -n a.md", "cat -- a.md > f", "cat -- -n > f", "cat <(echo x) > f",
                        "cat $(ls) > f"):
            self.assertAllowed(command)

    def test_괄호와_중괄호와_반복문_안의_cat_은_바깥에서_입력이_올_수_있어_넘긴다(self):
        for command in ("echo x | (cat > f)", "{ cat; } < f", "{ echo a; cat; } < f",
                        "while read l; do cat; done < f", "for x in a; do cat; done < f",
                        "if true; then cat; fi < f", "case x in a) cat;; esac < f", "x=$(cat)",
                        "tee >(cat > f) < a.md", "(diff <(sort a) <(sort b); cat > g) < f",
                        "(diff $(pwd)/a <(sort b); cat) < f",
                        "case x in x) case y in y) echo;; esac; cat > g;; esac < f"):
            self.assertAllowed(command)

    def test_cat_이라는_함수를_정의하는_것은_넘긴다(self):
        self.assertAllowed("cat() { command cat \"$@\"; }")

    def test_따옴표와_heredoc_본문과_주석_안의_cat_글자는_명령이_아니다(self):
        for command in ('echo "cat > f"', "echo 'cat > f'", "gh pr create --body-file - <<'EOF'\ncat > f\nEOF",
                        "echo x  # cat > f", "git commit -m \"$(cat <<'EOF'\n본문\nEOF\n)\""):
            self.assertAllowed(command)

    def test_cat_이_아닌_명령은_넘긴다(self):
        for command in ("echo x > f", "concat > f", "ls -la", "catalog", "printf '%s' x > f",
                        "ls $(pwd)/cat", "echo $(dirname x)/cat > f"):  # ) 뒤에 붙은 낱말은 새 명령이 아니다
            self.assertAllowed(command)

    def test_알려진_한계(self):
        # 해석기가 바르게 가르지 못하는 꼴. 고치면 이 목록에서 맞는 쪽 테스트로 옮긴다
        # 리다이렉트 대상 안의 명령 치환 뒤 낱말은 대상에 붙은 것으로 본다(pr-$(date).md). 띄어 쓴 파일 인자도 그렇게 읽혀 막는다
        self.assertBlocked("cat > $(mktemp) a.md")

    def test_표준_입력을_읽지_않는_cat_은_넘긴다(self):
        for command in ("command -v cat", "command -V cat", "command -pv cat", "command -p -v cat", "cat --help",
                        "cat --version", "(cat)<f"):
            self.assertAllowed(command)

    def test_command_로_돌리는_cat_은_막는다(self):
        for command in ("command cat > f", "command -p cat > f", "command -- cat > f"):
            self.assertBlocked(command)

    # 모든 세션, 깨진 입력

    def test_Bash_가_아니거나_명령이_없으면_말하지_않는다(self):
        self.assertIsNone(self.gate("cat > f", tool="Read"))
        payload = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "cwd": self.cwd, "tool_input": {}}
        r = hook(STDIN, json.dumps(payload))
        self.assertEqual((r.returncode, r.stdout.strip()), (0, ""))

    def test_입력이_깨지거나_명령을_해석하지_못하면_판정하지_않는다(self):
        r = hook(STDIN, "{깨진", crash=True)
        self.assertEqual((r.returncode, r.stdout.strip()), (0, ""))
        self.assertIn("fade stdin_gate:", r.stderr)
        self.assertIsNone(self.gate('cat > "f', crash=True))  # 닫히지 않은 따옴표


if __name__ == "__main__":
    unittest.main()
