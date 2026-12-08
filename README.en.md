# fade

[한국어](README.md)

A plugin for Claude Code only. It holds the way a single job works on its own, from test-first through merge, and the record script and hooks that guard that way of working. It was not built to gain features; it was built to shrink.

The goal is to delete prose as models get smarter until no lines are left, hence the name fade. What shrinks is the prose. The structure that guards the process (scripts, hooks, tests) stays.

## Why it exists

### The ultimate goal

> Ultimately, I hope for the day this skill is no longer needed. The whole point of minimizing is to wait for the day AI is smart enough that nothing needs explaining, and on the premise that AI has become smart, we are practicing the art of taking things away.

### What trusting AI means

> What it means to trust AI changes every day, with every new model. But trusting AI means keeping explanations to it minimal; it does not mean skipping static checks, hooks, lint, or tests. Those are essential, and on top of them, whether the agent goes forward or back, turns right or left, we trust it.

### Where this tool sits

> If we can't build something properly, let's not build it for them; let the developers build it. We are a tool for steering AI on top of what those developers have built. We stay out of the static-check layer.

### The road not taken

> Trying to control agents with prose. That is the heart of it.

## Where it is used

| | |
|---|---|
| Agent | Claude Code only. If you use another agent, read the skills and adapt them |
| App | Not fixed. Terminal or app, it is the same wherever Claude Code runs |
| Install | Once, into a person's Claude Code. A repo holds no files for fade |
| Run | Local only. Cloud sessions do not load plugins, so job does not run there |
| OS | macOS and Linux. On Windows the hooks and `job.py` do not run |
| Checked with | Workers were run and checked on Claude Opus 5.5. On a lower model, mistakes that deleted lines used to prevent may come back |

## Overview

```mermaid
flowchart TD
    person([Person])
    subgraph prose["Prose: skills · trimmed over time"]
        lead["Lead · take"]
        workers[["Worker · job<br/>one per repo"]]
    end
    subgraph structure["Structure · stays"]
        record[("job record")]
        hook{{"Hooks"}}
    end
    merged([Merged into base])
    person -->|hands off| lead
    lead -->|launches| workers
    workers -.->|reports| lead
    workers -->|job.py at every step| record
    record -->|before merge| hook
    hook -->|passes| merged
```

The upper group is prose in skills, so it shrinks as models improve. The lower group is the `job.py` record and the hooks, so it stays. The hooks block the merge when the record is incomplete, CI failed, or a question is still unanswered.

An explainer page that spells out the same structure is at [docs/overview.html](docs/overview.html). GitHub shows its source, so download it and open it in a browser.

## How it is built

- Guarding a repo (static checks, hooks, lint, tests) is that repo's job. fade holds only how a job works on top of it.
- That way of working is also guarded by structure rather than prose. `job.py` records only what it confirmed by running the command itself, and right before a merge a hook checks that record and CI.
- A rule that a check can enforce is taken out of the skills and sent to a check. The repo's checks come first, and what differs per person belongs to that person's settings.
- Values that differ per repo or per person (base branch, merge method, branch names, model) are not written down. The repo's rules and the person's settings decide them. The one model written down is `hardener`'s.
- Adding a line requires a failure it prevents, confirmed in a real session. The same goes for hooks.
- The hooks are a guardrail against mistakes, not a security boundary. They do not catch commands hidden in `bash -c` or a script, and do not try to.
- It only works properly in a repo that has its checks in place.

## Where it is going

- With every new model, try deleting one line. If the model manages without it, the line does not come back.
- Lines are added only when a failure has been confirmed. An added line is still a candidate for deletion someday.
- Structure is deleted too once it is no longer used. But a check is never deleted just because models got better.
- When the last line is gone, that is when this plugin is finished.

## Skills

| Skill | What it does |
|---|---|
| `job` | The smallest unit of work. Takes one plan and carries it through test-first, implementation, evidence, trying it by hand, code review, PR, check proposals, merge, the cross-repo check, and report, on its own. It settles open choices with the recommended option and records them in the PR body, and leaves a question only when it stops. If you narrow the scope ("up to the PR only"), it does only that much |
| `take` | Takes anything (a ticket, an error, a conversation, a planning doc), files an issue in each affected repo, reads the code to split it into one plan per repo, and starts a job session (a worker) in a worktree of each repo that runs through to merge. The job that merges last checks the whole cross-repo result |
| `try` | Uses the result the way a user would and leaves screens and logs |
| `harden` | Blocks a mistake the AI made with a check (lint, test, hook, permission setting) instead of prose in the instructions |
| `debug` | Starts from one failing command and diagnoses a bug in a fixed order |
| `grill` | Asks every remaining decision before execution |
| `hooklog` | Collects, from the session transcripts on that PC, the times since the last upload that a fade hook blocked needlessly or died with an error, and files only the ones the user confirms as issues in the fade repo. Fix-worthy items from every PC end up in one place |

The detailed order is in each skill's `SKILL.md`.

## Agents

Subagents the skills launch. Only `hardener` fixes its model: choosing which check blocks a mistake is a judgment call, so it runs on Opus even when the session model is lower. The rest follow the session model.

| Agent | What it does |
|---|---|
| `reviewer` | Does not trust the implementer's report; checks the plan against the diff. Read-only |
| `bug-reviewer` | Reads the diff under review to its last line and looks only for correctness bugs. Read-only |
| `tester` | Uses the result like a user and only reports. Does not fix |
| `hardener` | Before the merge, asks which check in that repo could have caught each late-caught problem earlier, and proposes only the checks it ran and confirmed. Skips anything already in the latest base branch or in an open proposal issue. Proposes only |

## Structure

| File | What it guards |
|---|---|
| `skills/job/job.py` | The work record. Test failure and pass are recorded only when confirmed by running the command itself. The record lives in the worktree's git folder, so it is never committed. Evidence files and logs go to the job folder (`job.py folder`), which outlives the worktree. In the output of commands it runs and in the record it prints (`show`), anything shaped like a token (a JWT, the value after `Bearer`) is masked |
| `hooks/merge_gate.py` | Right before a merge, checks that work's record and CI. Blocks if anything is missing. Right before a PR is opened (`gh pr create`), fetches the base and checks whether HEAD conflicts with it; if so, it blocks and names the conflicting files and the way out: merge the base. CI does not run on a conflicting PR. If the base cannot be fetched or git cannot tell, it does not block |
| `hooks/review_gate.py` | Right before a review is recorded, finds the `bug-reviewer` subagent transcript and checks that it really read the diff to the end. Right before check proposals are recorded, checks that `hardener` was launched |
| `hooks/agent_report.py` | Saves the final report of `reviewer`, `bug-reviewer` and `tester` in that work's job folder (`job.py folder reports`, which outlives the worktree), as written except that anything shaped like a token is masked. Never blocks |
| `hooks/permission_gate.py` | When the work touches a worktree with a `job` record, or the session was started in one (even after `cd` to another folder), refuses an approval prompt instead of waiting on it. If the blocked step is needed, the job stops with `job.py ask --stop`. When it refuses a rebase, it adds the way out: merge the base to resolve the conflict |
| `hooks/stash_gate.py` | In a worktree with a running `job`, blocks commands that create a new stash (`git stash`, `git stash push`, `git stash save`). The stash list is shared by every worktree of the repository, so a leftover entry cannot be traced to a session. Viewing and restoring, a finished job (recorded as merged, or PR-only with its PR opened), and commands a person types in their own terminal are not blocked |
| `hooks/ask_gate.py` | Matches the Bash rules in the settings' `permissions.ask` and `permissions.deny` again with git's global options (`-c`, `-C`, `--no-pager` and the like) removed and option order ignored, so commands that slip past the plain prefix match, such as `git -c user.name=x rebase` or `git reset -q --hard`, still ask for confirmation or get refused. A command caught by both is refused. The rules are read from the user and project settings files (shared and local) where Claude Code reads them, not listed separately. Managed settings are not read. For deny rules, a global option written verbatim in a settings rule (allow, ask or deny) is kept as part of the command, so with settings that deny `git push:*` and allow only `git -c credential.helper='!gh auth git-credential' push`, that push goes through while `git -c user.name=x push` is refused. A command carrying any written global option does not match a deny rule without that option, so adding an unwritten option alongside it (`git -c credential.helper=… -c user.name=x push`) or putting it on another subcommand (`git -c credential.helper=… add -A`) is not refused. When the command touches a worktree with a `job` record, or the session was started in one, it refuses instead of asking, and a refused rebase comes with the way out: merge the base |
| `hooks/destructive_gate.py` | Blocks a few irreversible commands, such as deleting the home folder or force-pushing to the default branch, and any command that deletes the worktree holding the session's current folder |
| `hooks/stdin_gate.py` | Blocks a `cat > file` that has no file to read, no input redirect and no pipe, so it reads only standard input, and says to write with a heredoc or the Write tool. The Bash tool cannot feed that input, so the command either hangs until the timeout or leaves an empty file. Commands with parentheses, braces or backticks outside heredoc bodies, and everything after a loop or an if starts, are not judged |
| `bin/` | The entry points that let `job.py` and `hooklog.py` be called without a path |
| `tests/` | Tests for all of the above. Run on every PR. `python3 tests/run.py` runs each module in its own process, in parallel (`-v` for verbose output) |

- `merge_gate`, `review_gate`, `stash_gate`, `permission_gate` and `agent_report` act only in a worktree that has a `job` record. Where `job` is not used, they do nothing.
- When a person merges a PR-only work on GitHub, the record gets no merge. When that record would block something (`job.py start`, `merge_gate`, `permission_gate`, `ask_gate`), its PR is checked with gh; if it was merged, the merge is written to the record and nothing is blocked. If the PR is still open, closed without merging, or gh cannot tell, it blocks as before.
- **Three hooks apply to every session with fade installed: `ask_gate`, `destructive_gate` and `stdin_gate`.**
- If a hook crashes, it does not block and hands over to the normal permission flow. When the merge hook cannot parse a command line that has `gh pr merge` in command position, it blocks and asks for the merge to be run on its own.
- What each hook blocks and cannot block is in the header comment of its file. Calling `job.py` with no arguments lists its commands.
- Mistakes pile up in `~/.claude/fade/mistakes.jsonl`. A line is added when `merge_gate`, `review_gate`, `permission_gate` or `ask_gate` blocks and for each finding fixed in review, and `hardener` reads the lines of that work.

## Install

```bash
claude plugin marketplace add Hwan3434/fade
```

```bash
claude plugin install fade@fade
```

To turn it off, disable the plugin. A single hook cannot be turned off on its own.

## Credits

- [mattpocock/skills](https://github.com/mattpocock/skills): `grill`, `debug`, the `reviewer` criteria, `hardener`, and whether a change can be undone (`job.py door`).
- [obra/superpowers](https://github.com/obra/superpowers): the reviewer that does not trust reports, the blank-spot check on plans.
- [garrytan/gstack](https://github.com/garrytan/gstack): the destructive-command hook, `tester`, checking the PR commit before merge.
- [cursor/plugins](https://github.com/cursor/plugins)' `pstack`, [poteto/verification-skill-example](https://github.com/poteto/verification-skill-example).

## License

[MIT](LICENSE)
