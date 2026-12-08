# fade

[English](README.en.md)

Claude Code 전용 플러그인이다. job 하나가 테스트 먼저부터 병합까지 혼자 일하는 방식과, 그 방식을 지키는 기록 스크립트와 훅을 담는다. 기능을 늘리려고 만든 도구가 아니라, 줄어들려고 만든 도구다.

모델이 똑똑해질수록 글을 지워 결국 0줄이 되는 것이 목표라 이름이 fade 다. 줄어드는 것은 글이다. 과정을 지키는 구조(스크립트, 훅, 테스트)는 남는다.

## 왜 만들었나

### 궁극적인 목표

> 궁극적으로는 이 스킬이 필요 없어질 때를 바란다. 최소화하는 목적 자체가 AI 가 똑똑해져서 굳이 설명하지 않아도 될 때를 바라는 것이고, AI 가 똑똑해졌다는 전제하에 우리는 덜어냄의 미학을 진행하고 있다.

### AI 를 믿는다는 것

> AI 를 믿는다는 것은 매일 바뀐다. 새 모델이 나올 때마다. 다만 AI 를 믿는 것은 AI 에게 설명을 최소화한다는 것이지 정적 검사, 훅, 린트, 테스트를 하지 않는다는 것이 아니다. 이것들은 필수이고, 그 위에서 에이전트가 앞으로 가든 뒤로 가든 우회전하든 좌회전하든 그것을 믿는다는 것이다.

### 이 도구의 자리

> 제대로 못 만들면 만들어 주지 말고 개발자들이 만들라고 하자. 우리는 그렇게 개발자들이 만든 것 위에서 AI 를 통제하기 위한 도구다. 정적 검사 레이어 쪽은 관여하지 않는다.

### 버린 길

> 글로써 에이전트를 통제하려고 하는 것. 핵심은 이것이다.

## 어디서 쓰나

| | |
|---|---|
| 에이전트 | Claude Code 전용이다. 다른 에이전트를 쓰는 사람은 스킬을 읽고 고쳐 쓴다 |
| 앱 | 정하지 않는다. Claude Code 가 도는 곳이면 터미널이든 앱이든 같다 |
| 설치 | 사람의 Claude Code 에 한 번 깐다. 레포에는 fade 를 위한 파일을 두지 않는다 |
| 실행 | 로컬에서만 돈다. 클라우드 세션은 플러그인을 읽지 않아 job 이 돌지 않는다 |
| 운영체제 | macOS 와 Linux. Windows 에서는 훅과 `job.py` 가 돌지 않는다 |
| 확인한 모델 | 워커는 Claude Opus 5.5 로 돌려 확인했다. 그보다 낮은 모델에서는 지운 줄이 막던 실수가 다시 날 수 있다 |

## 한눈에 보기

```mermaid
flowchart TD
    person([사람])
    subgraph prose["글: 스킬 · 줄여 간다"]
        lead["리드 · take"]
        workers[["워커 · job<br/>레포마다 하나"]]
    end
    subgraph structure["구조 · 남는다"]
        record[("job 기록")]
        hook{{"훅"}}
    end
    merged([base 에 병합])
    person -->|맡긴다| lead
    lead -->|띄운다| workers
    workers -.->|보고| lead
    workers -->|단계마다 job.py| record
    record -->|병합 직전| hook
    hook -->|통과| merged
```

위 묶음은 글로 된 스킬이라 모델이 좋아질수록 줄이고, 아래 묶음은 `job.py` 기록과 훅이라 남는다. 훅은 기록이 모자라거나 CI 가 실패했거나 답을 받지 못한 질문이 남으면 병합을 막는다.

같은 구조를 풀어 쓴 설명 페이지가 [docs/overview.html](docs/overview.html) 에 있다. GitHub 에서는 소스가 보이니 내려받아 브라우저로 연다.

## 어떻게 만들었나

- 레포를 지키는 일(정적 검사, 훅, 린트, 테스트)은 그 레포가 맡는다. fade 는 그 위에서 job 이 일하는 방식만 담는다.
- 일하는 방식도 글보다 구조로 지킨다. `job.py` 는 명령을 직접 돌려 확인한 것만 기록하고, 병합 직전에 훅이 그 기록과 CI 를 본다.
- 검사로 막을 수 있는 규칙은 스킬에서 빼고 검사로 보낸다. 그 레포의 검사가 먼저이고, 사람마다 다른 것은 그 사람의 설정이다.
- 레포마다, 사람마다 다른 값(base 브랜치, 병합 방식, 브랜치 이름, 모델)은 적지 않는다. 그 레포의 규칙과 그 사람의 설정이 정한다. 모델은 `hardener` 하나만 적는다.
- 줄을 더하려면 그 줄이 막는 실패가 실제 세션에서 확인되어야 한다. 훅도 같다.
- 훅은 실수를 막는 난간이지 보안 경계가 아니다. `bash -c` 나 스크립트로 감춘 명령은 잡지 못하고, 잡으려 하지도 않는다.
- 검사가 갖춰진 레포에서만 제대로 돈다.

## 어디로 가나

- 새 모델이 나올 때마다 줄을 하나씩 지워 본다. 모델이 그 줄 없이도 해내면 그 줄은 돌아오지 않는다.
- 줄이 늘어나는 것은 실패가 확인되었을 때뿐이다. 늘어난 줄도 언젠가 지울 후보다.
- 구조도 쓰지 않게 되면 지운다. 다만 모델이 좋아졌다는 이유만으로 검사를 지우지는 않는다.
- 마지막 줄까지 지워지면, 그때가 이 플러그인이 완성되는 때다.

## 스킬

| 스킬 | 하는 일 |
|---|---|
| `job` | 업무의 최소 단위. 계획서 하나를 받아 테스트 먼저, 구현, 증거, 직접 써 보기, 코드 리뷰, PR, 검사 제안, 병합, 여러 레포 대조, 보고까지 혼자 끝낸다. 정할 것은 권장안으로 정해 PR 본문에 남기고, 멈출 때만 질문을 남긴다. 「PR 까지만」처럼 범위를 줄이면 그만큼만 한다 |
| `take` | 무엇이 들어와도(티켓, 에러, 대화, 기획 문서) 받아 영향 레포마다 이슈로 접수하고, 코드를 읽어 레포별 계획서로 가르고, 레포마다 워크트리에 job 세션(워커)을 띄워 병합까지 보낸다. 여러 레포의 대조는 마지막으로 병합한 job 이 한다 |
| `try` | 결과물을 사용자가 쓰는 방식 그대로 써 보고 화면과 로그를 남긴다 |
| `harden` | AI 가 한 실수를 지침의 글이 아니라 검사(린트, 테스트, 훅, 권한 설정)로 막는다 |
| `debug` | 실패하는 명령 하나부터 만들고 정해진 순서로 버그를 진단한다 |
| `grill` | 실행 전에 남은 결정을 끝까지 묻는다 |
| `hooklog` | 그 PC 에서 마지막으로 올린 뒤에 fade 훅이 불필요하게 막거나 오류로 죽은 일을 세션 기록 파일에서 모아, 사용자가 확인한 것만 fade 레포 이슈로 올린다. 여러 PC 의 고칠 거리가 한곳에 쌓인다 |

자세한 순서는 각 스킬의 `SKILL.md` 에 있다.

## 에이전트

스킬이 띄우는 서브에이전트다. 모델은 `hardener` 만 정한다. 실수를 어느 검사로 막을지 고르는 판단이라 세션 모델이 낮아도 Opus 로 돈다. 나머지는 세션 모델을 따른다.

| 에이전트 | 하는 일 |
|---|---|
| `reviewer` | 구현자의 보고를 믿지 않고 계획서와 diff 를 대조한다. 읽기만 한다 |
| `bug-reviewer` | 리뷰할 diff 를 끝 줄까지 읽고 정확성 버그만 찾는다. 읽기만 한다 |
| `tester` | 결과물을 사용자처럼 써 보고 보고만 한다. 고치지 않는다 |
| `hardener` | 병합 앞에서, 늦게 잡힌 것마다 그 레포의 어느 검사가 더 앞에서 잡을 수 있었는지 찾아 돌려서 확인한 것만 제안한다. 최신 base 의 검사와 열린 제안 이슈에 이미 있는 것은 다시 내지 않는다. 제안만 한다 |

## 구조

| 파일 | 지키는 것 |
|---|---|
| `skills/job/job.py` | 작업 기록. 테스트의 실패와 통과는 명령을 직접 돌려 확인한 것만 남긴다. 기록은 워크트리의 git 폴더에 있어 커밋되지 않는다. 증거 파일과 로그는 워크트리가 지워져도 남는 작업 폴더(`job.py folder`)에 둔다. 돌린 명령의 출력과 내보내는 기록(`show`)에서는 토큰으로 보이는 꼴(JWT, `Bearer` 뒤의 값)을 가린다 |
| `hooks/merge_gate.py` | 병합 직전에 그 작업의 기록과 CI 를 본다. 빠진 것이 있으면 막는다. PR 을 열기(`gh pr create`) 직전에는 base 를 받아 와 HEAD 가 base 와 충돌하는지 보고, 충돌하면 막고 충돌한 파일과 base 를 merge 해 푸는 길을 알린다. 충돌한 PR 에서는 CI 가 돌지 않아서다. base 를 받아 오지 못하거나 git 이 판정하지 못하면 막지 않는다 |
| `hooks/review_gate.py` | 리뷰를 기록하기 직전에 `bug-reviewer` 의 하위 에이전트 기록을 찾아 diff 를 실제로 끝까지 읽었는지 본다. 검사 제안을 기록하기 직전에는 `hardener` 를 띄웠는지 본다 |
| `hooks/agent_report.py` | `reviewer`, `bug-reviewer`, `tester` 가 끝나며 낸 보고 글을 그 작업의 작업 폴더(`job.py folder reports`. 워크트리가 지워져도 남는다)에 남긴다. 토큰으로 보이는 꼴만 가리고 나머지는 그대로다. 막지 않는다 |
| `hooks/permission_gate.py` | `job` 기록이 있는 워크트리에 닿는 일이나 그 워크트리에서 띄운 세션(`cd` 로 다른 폴더에 가 있어도)에서 승인 창이 뜨면 기다리지 않고 거부한다. 막힌 일이 꼭 필요하면 `job.py ask --stop` 으로 멈춘다. rebase 를 거부할 때는 base 를 merge 해 충돌을 푸는 길을 덧붙인다 |
| `hooks/stash_gate.py` | `job` 이 도는 워크트리에서 stash 를 새로 만드는 명령(`git stash`, `git stash push`, `git stash save`)을 막는다. stash 목록은 레포의 모든 워크트리가 함께 써서, 남으면 어느 세션 것인지 가릴 수 없다. 보기와 꺼내기, 끝난 작업(병합을 기록했거나, PR 까지만인데 PR 을 올린 것), 사람이 터미널에서 직접 치는 명령은 막지 않는다 |
| `hooks/ask_gate.py` | 설정의 `permissions.ask` 와 `permissions.deny` 에 있는 Bash 규칙을 git 전역 옵션(`-c`, `-C`, `--no-pager` 등)을 떼고 옵션 순서와 상관없이 다시 견줘, `git -c user.name=x rebase` 나 `git reset -q --hard` 처럼 글자 앞부분 비교를 비켜 간 명령에도 확인(ask)이나 거부(deny)를 낸다. 둘 다 걸리면 거부다. 규칙은 Claude Code 가 읽는 자리의 사용자 설정과 프로젝트 설정(공유, local)에서 읽고 따로 적지 않는다. 관리자 설정은 읽지 않는다. deny 규칙에서는 설정 규칙(allow, ask, deny)에 글자로 적힌 전역 옵션은 떼지 않는다. 그래서 `git push:*` 를 거부하고 `git -c credential.helper='!gh auth git-credential' push` 만 쓰게 하는 설정에서 그 push 는 지나가고 `git -c user.name=x push` 는 거부된다. 적힌 전역 옵션이 하나라도 붙은 명령은 그 옵션이 없는 deny 규칙에 걸리지 않아, 적히지 않은 옵션을 함께 붙이거나(`git -c credential.helper=… -c user.name=x push`) 다른 하위 명령에 붙인 꼴(`git -c credential.helper=… add -A`)은 거부되지 않는다. `job` 기록이 있는 워크트리에 닿거나 그 워크트리에서 띄운 세션에서는 ask 대신 거부하고, rebase 거부에는 base 를 merge 하는 길을 덧붙인다 |
| `hooks/destructive_gate.py` | 홈 폴더 삭제, 기본 브랜치 force push 같은 되돌릴 수 없는 명령 몇 가지와, 세션의 현재 폴더가 든 워크트리를 지우는 명령을 막는다 |
| `hooks/stdin_gate.py` | 읽을 파일도 입력 리다이렉트도 파이프도 없어 표준 입력만 읽는 `cat > 파일` 을 막고, heredoc 이나 Write 도구로 쓰라고 알린다. Bash 도구에서는 그 입력을 줄 수 없어 시간 초과까지 멈추거나 빈 파일만 남는다. heredoc 본문 밖에 괄호, 중괄호, 백틱이 든 명령과, 반복문이나 if 가 시작된 뒤는 판정하지 않는다 |
| `bin/` | `job.py` 와 `hooklog.py` 를 경로 없이 부르게 하는 입구 |
| `tests/` | 위 전부의 테스트. PR 마다 돈다. `python3 tests/run.py` 가 모듈마다 따로 프로세스를 띄워 나눠 돌린다(`-v` 는 자세한 출력) |

- `merge_gate`, `review_gate`, `stash_gate`, `permission_gate`, `agent_report` 는 `job` 기록이 있는 워크트리에서만 판정한다. `job` 을 쓰지 않는 곳에서는 아무것도 하지 않는다.
- PR 까지만인 작업을 사람이 GitHub 에서 병합하면 기록에 병합이 남지 않는다. 그 기록 때문에 막으려 할 때(`job.py start`, `merge_gate`, `permission_gate`, `ask_gate`) gh 로 PR 을 보아 병합됐으면 기록에 병합을 적고 막지 않는다. 열려 있거나 병합 없이 닫혔거나 gh 로 보지 못하면 지금처럼 막는다.
- **fade 를 깐 모든 세션에 걸리는 훅은 `ask_gate`, `destructive_gate`, `stdin_gate` 셋이다.**
- 훅이 오류로 죽으면 막지 않고 평소 권한 흐름으로 넘긴다. 병합 훅이 명령 줄을 해석하지 못했는데 그 줄에 `gh pr merge` 가 명령으로 있으면, 따로 부르라고 막는다.
- 무엇을 막고 무엇을 못 막는지는 각 훅 파일의 머리 설명에 있다. `job.py` 의 명령은 `job.py` 를 인자 없이 부르면 나온다.
- 실수는 `~/.claude/fade/mistakes.jsonl` 에 쌓인다. `merge_gate`, `review_gate`, `permission_gate`, `ask_gate` 가 막을 때와 리뷰에서 고친 지적이 한 줄씩 남고, `hardener` 가 그 작업의 줄을 읽는다.

## 설치

```bash
claude plugin marketplace add Hwan3434/fade
```

```bash
claude plugin install fade@fade
```

끄려면 플러그인을 끈다. 훅을 하나만 골라 끌 수는 없다.

## 참고한 곳

- [mattpocock/skills](https://github.com/mattpocock/skills): `grill`, `debug`, `reviewer` 의 기준, `hardener`, 되돌릴 수 있는가(`job.py door`).
- [obra/superpowers](https://github.com/obra/superpowers): 보고를 믿지 않는 리뷰어, 계획서 빈칸 검사.
- [garrytan/gstack](https://github.com/garrytan/gstack): 파괴적 명령 차단 훅, `tester`, 병합 전 PR 커밋 대조.
- [cursor/plugins](https://github.com/cursor/plugins) 의 `pstack`, [poteto/verification-skill-example](https://github.com/poteto/verification-skill-example).

## 라이선스

[MIT](LICENSE)
