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
- The behavior of code is guarded by tests. `job.py` records only what it confirmed by running the command itself, and right before a merge a hook checks that record and CI.
- Claude's behavior is blocked by hooks only where it cannot be undone (merge conditions, deletion, force-pushing the default branch). Everything else is written in the skills as prose, together with what to do when it fails or is blocked.
- The hooks do not try to read a command line the way bash does. They only split it into words with shlex, and a line they cannot read, or a hook that crashes, is handled by one rule (below).
- Values that differ per repo or per person (base branch, merge method, branch names, model) are not written down. The repo's rules and the person's settings decide them. No model is written down.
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
| `job` | The smallest unit of work. Takes one plan and carries it through test-first, implementation, evidence, trying it by hand, code review, PR, merge, the cross-repo check, and report, on its own. It settles open choices with the recommended option and records them in the PR body, and leaves a question only when it stops. If you narrow the scope ("up to the PR only"), it does only that much |
| `take` | Takes anything (a ticket, an error, a conversation, a planning doc), files an issue in each affected repo, reads the code to split it into one plan per repo, and starts a job session (a worker) in a worktree of each repo that runs through to merge. The job that merges last checks the whole cross-repo result |
| `try` | Uses the result the way a user would and leaves screens and logs |
| `harden` | Picks where to stop a mistake the AI made. Rules for the repo's code go to its tests, lint and CI. Of Claude's behavior, only what cannot be undone is blocked with a hook or permission; the rest becomes one line of instructions, together with what to do when it fails |
| `debug` | Starts from one failing command and diagnoses a bug in a fixed order |
| `grill` | Asks every remaining decision before execution |
| `hooklog` | Collects, from the session transcripts on that PC, the times since the last upload that a fade hook blocked needlessly or died with an error, and files only the ones the user confirms as issues in the fade repo. Fix-worthy items from every PC end up in one place |

The detailed order is in each skill's `SKILL.md`.

## Agents

Subagents the skills launch. None fixes its model; they follow the session model.

| Agent | What it does |
|---|---|
| `reviewer` | Does not trust the implementer's report; checks the plan against the diff. Read-only |
| `bug-reviewer` | Reads the diff under review to its last line and looks only for correctness bugs. Read-only |
| `tester` | Uses the result like a user and only reports. Does not fix |

## Structure

| File | What it guards |
|---|---|
| `skills/job/job.py` | The work record. Test failure and pass are recorded only when confirmed by running the command itself. The record lives in the worktree's git folder, so it is never committed. Evidence files and logs go to the job folder (`job.py folder`), which outlives the worktree. In the output of commands it runs and in the record it prints (`show`), anything shaped like a token (a JWT, the value after `Bearer`) is masked |
| `hooks/merge_gate.py` | Right before a merge (`gh pr merge`, or `git merge <work branch>` where the base is checked out), checks that work's record, CI, and the PR's latest commit and target branch. Blocks if anything is missing |
| `hooks/agent_report.py` | Saves the final report of `reviewer`, `bug-reviewer` and `tester` in that work's job folder (`job.py folder reports`, which outlives the worktree), as written except that anything shaped like a token is masked. Never blocks |
| `hooks/permission_gate.py` | When the work touches a worktree with a `job` record, or the session was started in one (even after `cd` to another folder), refuses an approval prompt instead of waiting on it. If the blocked step is needed, the job stops with `job.py ask --stop`. When it refuses a rebase, it adds the way out: merge the base to resolve the conflict |
| `hooks/destructive_gate.py` | Blocks a few irreversible commands, such as deleting the home folder or force-pushing to the default branch, and folder deletions that would break the session or lose a job record: deleting the folder the session was launched in (`CLAUDE_PROJECT_DIR`) or a folder containing it, and deleting the worktree holding the session's current folder when that worktree has a job record. A scratch repo without a job record can be deleted even when it is the current folder. Without `CLAUDE_PROJECT_DIR`, any deletion of the worktree holding the current folder is blocked |
| `bin/` | The entry points that let `job.py` and `hooklog.py` be called without a path |
| `tests/` | Tests for all of the above. Run on every PR. `python3 tests/run.py` runs each module in its own process, in parallel (`-v` for verbose output) |

- The merge conditions of `merge_gate`, `permission_gate` and `agent_report` act only in a worktree that has a `job` record. Where `job` is not used, they do nothing.
- When a person merges a PR-only work on GitHub, the record gets no merge. When that record would block something (`job.py start`, `merge_gate`, `permission_gate`), its PR is checked with gh; if it was merged, the merge is written to the record and nothing is blocked. If the PR is still open, closed without merging, or gh cannot tell, it blocks as before.
- **What applies to every session with fade installed is `destructive_gate` and the unreadable-line rule of the two Bash hooks (`merge_gate`, `destructive_gate`).**
- When either Bash hook cannot read a command line (an unclosed quote and the like) or crashes, it blocks with "could not read" only if a word it watches is on the line, and says to split the command and write it again. The merge hook watches `gh pr merge`; the deletion hook watches recursive `rm`, `worktree remove`, force push, `dd` and `mkfs`. Without such a word it makes no decision.
- Heredoc bodies are read as commands too, so a body line that starts with a dangerous command is blocked. The refusal says to write that text to a file with the Write tool and pass the file.
- What each hook blocks and cannot block is in the header comment of its file. Calling `job.py` with no arguments lists its commands.

## Install

```bash
claude plugin marketplace add Hwan3434/fade
```

```bash
claude plugin install fade@fade
```

To turn it off, disable the plugin. A single hook cannot be turned off on its own.

## Credits

- [mattpocock/skills](https://github.com/mattpocock/skills): `grill`, `debug`, the `reviewer` criteria, and whether a change can be undone (`job.py door`).
- [obra/superpowers](https://github.com/obra/superpowers): the reviewer that does not trust reports, the blank-spot check on plans.
- [garrytan/gstack](https://github.com/garrytan/gstack): the destructive-command hook, `tester`, checking the PR commit before merge.
- [cursor/plugins](https://github.com/cursor/plugins)' `pstack`, [poteto/verification-skill-example](https://github.com/poteto/verification-skill-example).

## License

[MIT](LICENSE)
