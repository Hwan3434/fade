"""표준 입력을 기다리는 cat 차단 훅의 판정만 본다. 명령은 어느 것도 실행하지 않고, 훅에 JSON 입력만 넣는다."""
import json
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

    def test_heredoc_본문의_백틱과_괄호는_판정을_끄지_않는다(self):
        # PR 55 사고 꼴: 입력 없는 cat 과, 백틱과 괄호가 든 마크다운 본문 heredoc 이 한 Bash 호출에 있다
        self.assertBlocked("cat > \"$TMPDIR/../pr-body.md\" 2>/dev/null; B=/tmp/pr-body.md; cat > $B <<'EOF'\n"
                           "- `job.py review` 가 줄었을 때(`--dropped` 를 빼고 계산) {x}\nEOF\n"
                           "gh pr create --base main --title \"fix: x\" --body-file $B")

    def test_덧붙이기와_감싸는_명령과_맨_cat_도_막는다(self):
        for command in ("cat >> f", "timeout 5 cat > f", "cat", "/bin/cat > f", "env LC_ALL=C cat > f",
                        "command cat > f", "command -p cat > f"):
            self.assertBlocked(command)

    def test_옵션과_대시는_읽을_파일이_아니다(self):
        for command in ("cat -n", "cat -n > f", "cat - > f", "cat -- - > f"):
            self.assertBlocked(command)

    def test_파이프가_아닌_연결_뒤의_cat_은_막는다(self):
        for command in ("false || cat > f", "true && cat > f", "echo x; cat > f", "echo x | cat > f; cat > g"):
            self.assertBlocked(command)

    def test_반복문이_뒤에_있어도_그_앞의_cat_은_막는다(self):
        self.assertBlocked("cat > f; for x in a; do echo; done")

    def test_막아도_실수_기록에_남기지_않는다(self):
        before = len(mistakes())
        self.assertBlocked("cat > f")
        self.assertEqual(len(mistakes()), before)

    # 넘기는 것

    def test_heredoc_과_here_string_과_입력_리다이렉트는_넘긴다(self):
        for command in ("cat <<'EOF' > f\n본문\nEOF", "cat > f <<EOF\n본문\nEOF", "cat <<-EOF > f\n\t본문\n\tEOF",
                        "cat <<< x > f", "cat > f < a.md", "< a.md cat > f", "cat 0< a.md > f"):
            self.assertAllowed(command)

    def test_파이프의_받는_쪽은_넘긴다(self):
        for command in ("echo x | cat > f", "echo x |& cat > f", "echo x|cat>f", "echo x |\ncat > f",
                        "git log | cat", "ls | xargs cat"):
            self.assertAllowed(command)

    def test_읽을_파일이_있으면_넘긴다(self):
        for command in ("cat a.md > f", "cat -n a.md", "cat -- a.md > f", "cat -- -n > f"):
            self.assertAllowed(command)

    def test_괄호나_중괄호나_명령_치환이_있으면_판정하지_않고_넘긴다(self):
        # 셸을 손으로 해석하면 이런 꼴에서 드문 경우가 끝없이 나와, heredoc 본문 밖 어디에든(따옴표 안이어도) 있으면
        # 판정하지 않는다
        for command in ("echo x | (cat > f)", "{ cat; } < f", "cat <(echo x) > f", "x=$(date) cat > f",
                        "cat > $(mktemp)", "cat > `date +%s`.md", "f() { cat; }", 'echo "(" ; cat > f',
                        "git commit -m \"$(cat <<'EOF'\n본문\nEOF\n)\""):
            self.assertAllowed(command)

    def test_반복문과_if_가_든_줄은_판정하지_않고_넘긴다(self):
        for command in ("while read l; do cat; done < f", "for x in a; do cat; done < f", "if true; then cat; fi < f"):
            self.assertAllowed(command)

    def test_따옴표와_heredoc_본문과_주석_안의_cat_글자는_명령이_아니다(self):
        for command in ("echo ';' cat > f", "echo 'cat > f'", "gh pr create --body-file - <<'EOF'\ncat > f\nEOF",
                        "echo x # a; cat > f"):
            self.assertAllowed(command)

    def test_cat_이_아닌_명령은_넘긴다(self):
        for command in ("echo x > f", "concat > f", "ls -la", "catalog", "printf '%s' x > f"):
            self.assertAllowed(command)

    def test_표준_입력을_읽지_않는_cat_은_넘긴다(self):
        for command in ("command -v cat", "command -V cat", "command -pv cat", "command -p -v cat", "cat --help",
                        "cat --version"):
            self.assertAllowed(command)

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
