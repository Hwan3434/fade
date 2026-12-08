#!/usr/bin/env python3
"""job 의 단계 기록. 병합 직전에 fade 훅(hooks/merge_gate.py)이 이 기록을 본다.

플러그인의 bin/job.py 가 이 파일을 부르고, Claude Code 가 bin/ 을 Bash 도구의 PATH 에 두니 경로 없이 `job.py <명령>` 으로 부른다.
기록 명령은 무엇을 기록했는지 한두 줄만 찍는다(red 는 실패 출력의 끝을, log 는 실패했을 때 출력의 끝을 더 붙인다).
기록 전체는 show, 병합 전에 빠진 것은 check 에서만 나온다.
답을 받지 못한 질문이 있으면 기록 명령 뒤에도 그 사실을 한 줄 덧붙인다.

기록은 작업 중인 워크트리의 git 폴더 안 fade-job.json 한 파일이다. 커밋되지 않고 워크트리와 함께 사라진다(훅이 워크트리로
작업을 찾는다). 증거 파일, log 의 로그, 리뷰어와 테스터의 보고, show --save 의 파일은 워크트리가 지워져도 남도록 작업 폴더에
둔다. 작업 폴더는 워크트리들이 함께 쓰는 git 폴더 아래 fade-jobs/<작업 id>/ 이고 folder 가 찍는다. 작업 id 는 start 때
정해 기록에 적으니, 도중에 브랜치 이름이 바뀌어도 같은 폴더다. 쌓인 작업 폴더는 지우지 않는다.
병합 조건의 green 과 리뷰는 지금 커밋에서 찍힌 것만 친다. 증거와 써 보기는 지금 커밋에서 찍혔거나,
기대는 경로(--paths)를 적었고 찍은 커밋 뒤로 그 경로가 바뀌지 않았으면 친다. 낡은 것이 하나라도 남으면 막는다.
실수 기록은 작업과 레포를 넘어 모이는 한 파일(~/.claude/fade/mistakes.jsonl, 환경 변수 FADE_MISTAKES 로 바꾼다)이다.
써 보기로 띄운 세션에는 FADE_TRY_REPO 에 써 볼 레포를 준다. 그 세션의 job.py 는 그 레포 밖의 작업 기록을 건드리지 않고,
FADE_MISTAKES 를 정하지 않았으면 기본 실수 기록에도 쓰지 않는다.
ask --stop(패치를 넘긴 질문은 빼고)과 slip, 그리고 병합 훅과 승인 창 훅이 막을 때 한 줄씩 붙는다. 레포가 OS 임시 폴더 아래나 다른 레포의 .git 안에
있으면(테스트, 써 보기) FADE_MISTAKES 를 정하지 않은 동안 쓰지 않는다. PR 을 기록하면 이 작업에서 붙인 줄의 빈 pr 칸을 채운다.
돌린 명령의 출력(red, green, log), 로그 파일, show 가 내는 글, 실수 기록에 남기는 글에서는 토큰으로 보이는 꼴(eyJ 로 시작하는
JWT, Bearer 뒤의 값)을 `[토큰 가림]` 으로 바꾼다. 세션이 기록 파일에 적어 넣는 글(명령, 완료 기준, 써 본 것, 질문)과
작업 폴더에 붙인 파일은 고치지 않고,
show 로 내보낼 때와 기록 명령이 확인 줄에 찍을 때만 가린다(사용자 이름이 든 홈 경로도 이때 ~ 로 줄인다). 이 두 꼴이 아닌 값(다른 이름의 헤더, --token 뒤의 값)은 가리지 못한다.

  job.py start   <제목> --base=<브랜치> [--pr-only]
                                         작업을 시작한다. base 는 이 작업의 PR 이 들어갈 브랜치로, 계획서에 적힌 값을 그대로 준다.
                                         GitHub 기본 브랜치로 짐작하지 않는다. 없으면 시작하지 않는다. 계획서에 base 가 없으면
                                         ask --stop 으로 묻는다. 원격 origin 이 있으면 origin/<base>, 없으면 로컬 브랜치 <base> 가
                                         있어야 한다(fetch 하지 않는다). 쌓기 검사, pr, 병합 훅이 모두 기록한 base 를 본다.
                                         PR 까지만이면 --pr-only. 기록은 워크트리마다 하나다. 병합이 기록되지 않은 기록이 있는 워크트리에서는
                                         브랜치 이름을 바꿨거나 다른 브랜치로 옮겼어도 시작하지 않는다. 다만 PR 이 기록된 「PR 까지만」 기록은
                                         gh 로 그 PR 을 보아 GitHub 에서 병합(MERGED)됐으면 그 기록에 병합을 적고 새로 시작한다. 열려 있거나
                                         병합 없이 닫혔거나 gh 로 보지 못하면 시작하지 않고, 그 상태와 merged 로 병합을 적어 빠져나가는 길을 알린다.
                                         base 가 없는 옛 기록이면 기록은 두고 base 만 적는다.
                                         origin/<base>..HEAD 에 이 작업이 아닌 PR 의 커밋이 있으면(다른 작업 브랜치 위에 땄다)
                                         시작하지 않는다(check 와 같은 검사). 판정하지 못하면(원격 없음, gh 실패) 알림 한 줄만 낸다.
                                         옵션은 다른 인자의 앞뒤 어디에 써도 읽는다(--paths 는 뒤의 인자를 모두 경로로 받으니 맨 끝에 쓴다). 모르는 옵션(-- 로 시작하고 띄어쓰기가 없는 인자)은
                                         어느 명령에서든 받지 않는다. 띄어쓰기가 든 인자의 첫 낱말(= 앞까지)이 그 명령의 옵션 이름이면
                                         옵션과 값이 뭉쳐 들어온 것으로 보고 받지 않는다(zsh 의 따옴표 없는 변수). -- 로 시작하는 한 단어나
                                         그 명령의 옵션 이름으로 시작하는 글을 제목, 요약, 이유 같은 값으로 넣으려면
                                         그 앞에 -- 를 따로 둔다. 그 뒤의 인자는 모두 값이다 (job.py ask -- --x)
                                         값 인자가 그 명령이 받는 수보다 많으면 버리지 않고 거부한다(evidence, tried 의 파일은 수가 없다)
  job.py scope   merge|pr                범위를 바꾼다 (사용자가 범위를 바꿨을 때)
  job.py red     <테스트 명령> [--at=<커밋> --paths <테스트 파일>...]
                                         명령을 돌려 실패할 때만 기록하고 실패 출력의 끝을 찍는다 (구현 전).
                                         그때 커밋 전 변경이 있던 파일(쓰는 중인 테스트)과 그 내용도 적는다
                                         구현이 이미 있으면(커밋했거나 테스트와 한 커밋이어도) --at 에 구현이 없는 커밋(보통 base 에서
                                         갈라진 커밋이나 앞 리뷰의 커밋)을, --paths 에 지금 커밋의 테스트 파일(폴더는 받지 않는다)을 준다. 추적하는 파일에 커밋 전 변경이
                                         없을 때만 받는다. 같은 워크트리에서 그 커밋으로 잠깐 옮겨(detached HEAD) 지금 커밋의 테스트
                                         파일을 얹어 명령을 돌리고, 얹은 것과 명령이 고친 추적 파일을 버리고 원래 브랜치로 돌아온다.
                                         stash 도 커밋도 만들지 않는다. 기록의 커밋은 --at 의 커밋, 커밋 전 변경은 얹은 테스트 파일과
                                         그 내용이다. 도는 동안은 기록 잠금을 쥐어 다른 job.py 가 기다리고(show, check 는 도는
                                         중이라고 알린다), 신호(SIGINT, SIGTERM, SIGHUP)로 끝나도 돌아온다. 정리할 틈 없이
                                         죽었으면(SIGKILL) 다음 job.py 가 git 폴더 안 fade-red-at.json 으로 알아채, 그 커밋에 얹은
                                         것 말고 바뀐 것이 없으면 되돌리고, 있으면 되돌리는 법을 알리고 멈춘다
  job.py green                           red 의 명령을 다시 돌려 통과할 때만 기록한다 (구현 후). red 뒤에 내용이 바뀐
                                         파일이 없으면 받지 않는다(구현이 red 전에 이미 있었거나 레포 밖이 바뀌었다).
                                         구현이 red 전에 커밋돼 있었거나 테스트만 고쳐 통과시킨 것은 어느 파일이 테스트인지
                                         레포마다 달라 가르지 못한다
  job.py no-test <이유>                  레포에 테스트 실행 장치가 없을 때 red·green 대신 이유를 적는다.
                                         빈 이유(공백만 든 것도)는 받지 않는다
  job.py evidence <완료 기준> <파일>... [--paths <경로>...]
                                         스크린샷, 로그 같은 증거 파일을 기준에 붙인다. 이 레포 밖의 OS 임시 폴더에 있는
                                         파일은 지워질 수 있어 받지 않는다(tried 도 같다). `job.py folder try` 가 찍는 폴더에 둔다.
                                         작업 폴더 밖의 파일(워크트리 안의 스냅샷 등)은 작업 폴더의 evidence/ 로 복사해 복사본을
                                         가리킨다. 복사본 이름은 내용마다 달라 앞 기준의 복사본을 덮지 않고, 같은 원본 경로로
                                         다시 붙이면 그 기준의 앞 증거를 바꾼다
  job.py log     <완료 기준> <명령> [--paths <경로>...]
                                         명령을 돌려 출력 전체를 파일로 남기고 증거로 붙인다. 출력은 종료 코드가 0 이 아닐 때만
                                         끝 40줄을 찍는다. 전체는 로그 파일에 있다. log 와 red 는 파이프(|, |&)가 든 명령
                                         (뒤 명령의 종료 코드가 남는다)와 레포 밖 OS 임시 폴더의 스크립트를 받지 않는다
  job.py tried   <무엇을 어떻게> <파일>... [--paths <경로>...]
                                         직접 써 본 기록과 그 화면·출력 파일. 써 볼 수 없어 사람에게 써 봐 달라고 물었으면
                                         파일 없이 --from=<질문 번호> 로 그 답을 가리킨다(답을 적은 질문만 받는다)
                                         --paths 는 그 증거나 써 보기가 기대는 레포 안의 파일과 폴더다. 적으면 그 경로가
                                         바뀌지 않는 동안 뒤 커밋에서도 유효하고, 적지 않으면 찍은 커밋에서만 유효하다.
                                         같은 기준의 같은 명령(evidence 는 같은 파일, tried 는 같은 글)으로 다시 남기면 앞의 것을 바꾼다
  job.py drop    <완료 기준> | --tried    그 기준에 붙인 증거를, --tried 면 써 보기를 모두 지운다
  job.py try-na  <이유>                  써 볼 화면도 명령도 없는 작업일 때. 빈 이유(공백만 든 것도)는 받지 않는다
  job.py review-files <base>             버그 축이 볼 bug.patch(앞 리뷰가 없으면 base 와의 전체, 있으면 그 리뷰의
                                         커밋 뒤)를 쓰고, 명세 리뷰어를 띄울지 판단할 재료를 알린다. 첫 줄은 base 와의 diff 의 파일 수와 줄 수
                                         (더한 줄 + 뺀 줄), 셋째 줄부터는 파일마다 더한 줄, 뺀 줄, 경로다. 명세 리뷰어에게 줄 show
                                         출력과 diff 를 워크트리 안 .fade-review/ (git 이 무시하는 폴더)에 쓴다. 명세 리뷰어가 본
                                         커밋이 있으면 그 뒤에 고친 부분만, 없으면 base 와의 전체를 쓴다(둘째 줄이 어느 쪽인지 알린다).
                                         계획서 원문은 부르는 쪽이 plan.md 로 쓴다. 레포가 .gitattributes 에 linguist-generated,
                                         -diff, binary 로 표시한 파일은 두 diff 에서 빼고 이름과 줄 수를 알린다. 표시는
                                         base 의 .gitattributes 에서만 읽는다(이 브랜치가 더한 표시는 병합 뒤부터 듣는다). bug.patch 가
                                         20000바이트를 넘으면 파일 경계에서 나눈 조각을 .fade-review/parts/ 에도 쓴다.
                                         <base> 가 브랜치 이름이고 원격 origin 이 있으면 git fetch 로 origin/<base> 를 받아 와
                                         그것과 견주고 첫 줄에 「(origin/<base> 과 견줌)」을 붙인다(로컬 base 브랜치는 낡기 쉽다).
                                         받아 오지 못하면 이미 있는 origin/<base> 와, 그것도 없으면 로컬 브랜치와 견주고 한 줄
                                         알린다. 원격 추적 이름(origin/main, upstream/main), refs/ 로 시작하는 이름(로컬 브랜치를
                                         꼭 쓰려면 refs/heads/<base>), 커밋, main~1 같은 식은 받은 그대로 견준다. 로컬에도
                                         origin/<base> 로도 없는 이름은 받아 오지 않는다.
                                         앞서 본 커밋 뒤에 base 를 merge 했으면 두 diff 는 그 커밋에 merge 가 들인 base 쪽
                                         부모를 git merge-tree --write-tree 로 합친 트리와 HEAD 의 차이다. base 쪽 다른 PR 의
                                         변경은 들지 않고, 충돌을 푼 줄은 더한 줄로, 충돌 표시(<<<<<<< 등)는 지운 줄로 나온다.
                                         merge 만 하고 고친 것이 없으면 「merge 만 했고 입력이 비었다」고 알리고, 그 리뷰는 버그
                                         축 리뷰어 없이 받는다. git 이 --write-tree 를 모르면(2.38 전) base 와의 전체를 담고 알린다.
                                         리뷰 입력은 커밋 하나다. 추적하는 파일에 커밋 전 변경(워크트리, 인덱스, 서브모듈이
                                         가리키는 커밋, 서브모듈 안의 추적 파일)이 있으면 아무것도 쓰지 않고 거부하며 그 경로를
                                         앞 10개까지 알린다. 먼저 커밋한다. 추적하지 않는 새 파일은 막지 않는다.
                                         직접 써 보기 기록(tried, try-na)이 없으면 「직접 써 보기 기록이 없다」로 시작하는 한
                                         줄을 알린다(거부하지 않는다). tried(써 볼 것이 없으면 try-na)를 남기고 다시 돈 뒤에 명세 리뷰어를 띄운다
  job.py review  <남은 막는 지적 수> [<요약>] [--spec | --minor] [--dropped=<수>]
                                         코드 리뷰 결과. 지금 커밋에서 남은 막는 지적이 0 이어야 병합한다.
                                         review-files 뒤에 워크트리 파일(추적하지 않는 새 파일 포함)의 내용이 바뀌었거나, 지금
                                         추적하는 파일에 커밋 전 변경(인덱스에만 든 것, 서브모듈 포함)이 있으면 받지 않는다.
                                         앞 리뷰보다 수가 줄었으면 그 사이 slip 이나 새 red 가 있어야 받는다. 그때 앞 리뷰의
                                         커밋 뒤로 테스트 파일(이 job 의 red 들이 pending 에 적은 파일)의 내용이 바뀌었으면
                                         slip 만으로는 받지 않고 앞 리뷰 뒤의 새 red 가 있어야 한다(구현을 뺀 채 바꾼 테스트로
                                         red 를 다시 찍는다. 구현이 이미 있으면 red --at). 어느 red 에도 적히지 않은 새 테스트 파일은 가르지 못하고, 앞 리뷰
                                         커밋의 객체가 지워졌으면 이 검사는 하지 않는다. 오탐이나
                                         계획서의 결정과 어긋나 고치지 않고 수에서 뺀 막는 지적은 --dropped=<수> 로 적는다
                                         (줄어든 수가 뺀 수 이하면 흔적이 없어도 받는다). fade 훅(review_gate)은 버그 축이
                                         diff 를 실제로 읽었는지 세션 기록에서 본다
                                         --spec 은 이 커밋에서 만든 review-files 의 입력으로 명세 리뷰어도 봤다는 뜻이다.
                                         --spec 도 --minor 도 없으면 명세 리뷰어를 띄우지 않은 이유를 요약에 적어야 받는다
                                         --minor 는 막는 지적이 0 이 된 뒤 사소한 지적을 한 커밋으로 고치고, 그 커밋의 diff 만
                                         버그 축으로 본 리뷰다. 앞 리뷰가 막는 지적 0 이고 그 뒤의 커밋이 하나일 때만 받는다
  job.py door    one-way|two-way <이유와 영향 범위>
                                         되돌릴 수 있는가. 기록이 없으면 병합을 막는다. one-way(한쪽 문)는 「병합해도 되는가」
                                         질문을 스스로 남겨, 답을 적기 전까지 병합을 막는다. 뒤에 two-way 로 바꾸면 그 질문은 닫힌다
  job.py ask     <질문> [--stop]         사람에게 묻는 것을 남긴다. 답을 적기 전까지 병합을 막고, show 의 상태 줄 바로 아래에
                                         번호째 나온다. 보고에는 첫 줄인 기록 주소 다음에 번호째 다시 적는다. 멈추는 질문이면
                                         --stop 을 붙인다: 상태가 멈춤이 되고 실수 기록에 남는다. start 가 거부해 기록이 없으면
                                         멈춘 기록을 새로 만든다. base 위로 다시 딴 뒤의 start 가 그것을 덮는다
                                         --patch <레포 경로> <초안 파일> [...] 는 레포 가드가 사람 확인을 요구하는 경로(보호 경로)의
                                         변경을 넘긴다(--stop 과 함께, 질문 자리에는 바뀌는 내용 요약). 지금 워크트리의 내용에서
                                         초안으로 가는 패치를 작업 폴더의 patches/<질문 번호>.patch 에 쓰고(워크트리에는 쓰지
                                         않는다), 바뀌는 파일, 패치 경로, 사람이 돌릴 명령(! git -C <워크트리> apply <패치>)을 담은
                                         멈추는 질문을 남긴다. 실수 기록에는 남기지 않는다. 바뀌는 것이 없거나 지금 워크트리에
                                         적용되지 않는 패치면 남기지 않는다. 답이 없는 앞 패치 질문이 지금 내용과 맞지 않고(base
                                         병합 등이 패치의 바뀐 줄이나 문맥을 바꿔 적용도 되돌림도 판정되지 않는다) 새 패치가 그와
                                         같은 파일을 바꾸면, 앞 질문을 「새 질문 <번호>번으로 바뀜」으로 닫는다
  job.py answered <번호> <답> [--declined]
                                         받은 답을 적는다. 누가 적었는지는 보지 않는다. 답을 적은 세션이 답대로 이어 간다
                                         패치를 넘긴 질문은 그 패치가 워크트리에 그대로 적용돼 있을 때(되돌리는 패치가 걸릴 때)만
                                         받는다. 사람이 적용하지 않기로 했으면 --declined 를 붙인다. 받지 않을 때는 지금 상태
                                         (일부 적용, 적용 안 됨, 패치가 지금 내용과 안 맞음)를 파일마다 갈라 그 상태에서 통하는
                                         명령이나 다시 묻는 길을 알린다
  job.py hooks   <레포> <경로>...         작업을 띄우기 전에 확인 요구에 걸리는 경로를 본다
                                         그 레포의 .claude/settings.json, .claude/settings.local.json,
                                         사용자 ~/.claude/settings.json 의 PreToolUse 훅과
                                         permissions.ask·deny 규칙에 경로마다 Edit·Write 입력을 넣어 보고, ask·deny 가 나오는
                                         경로와 이유를 찍는다. 경로가 폴더면 그 안의 가짜 파일로 넣는다. 켜진 플러그인의
                                         hooks.json 은 보지 않는다. 종료 코드: 걸리는 것 없음 0, ask·deny 있음 1, 훅 실패
                                         (0·2 아닌 종료 코드, 시간 초과, 읽을 수 없는 JSON, 돌리지 못하는 훅)나 경로 없음 2.
                                         job 기록이 없는 폴더(git 레포가 아니어도)에서 돈다
  job.py slip    review|ci|try|user <무엇을 잘못했나>
                                         리뷰에서 고친 막는 지적, CI 실패, 써 보기(tester)가 찾은 버그, 사용자 지적을 실수 기록에
                                         남긴다
  job.py mark    <줄 번호> <처리>         실수 기록 한 줄의 처리(handled)를 적는다. git 레포 밖에서도 돈다
  job.py pr      <PR 주소>               PR 의 대상 브랜치(baseRefName)가 기록의 base 와 다르면 기록하지 않는다(gh pr edit --base 로
                                         바꾼다). 대상 브랜치를 읽지 못하면(gh 실패, GitHub 이 아닌 원격) 알림 한 줄만 내고 기록한다
  job.py proposed <제안 수> <요약이나 남긴 이슈 주소>
                                         병합 앞에서 `fade:hardener` 가 낸 검사 제안의 수와 요약을 남긴다. 제안이 없으면 0 과
                                         그 이유를 적는다. 이슈와 댓글 주소(…/issues/<번호>, …#issuecomment-<번호>)는 몇 개든
                                         공백으로 잇는다. 제안이 1개 이상이면 주소마다 올린 글을 gh 로 읽어(댓글 주소는 그 댓글만) OS 임시 폴더
                                         경로(/tmp, /private/tmp, /var/folders, 이 기계의 임시 폴더 아래)가 있거나 읽지 못하면
                                         기록하지 않는다. 기록이 없으면 병합을 막는다. fade 플러그인 자신의 레포(레포 루트의
                                         .claude-plugin/plugin.json 의 name 이 fade)에서는 병합 조건이 아니다. fade 훅
                                         (review_gate)은 이 작업을 시작한 뒤 `fade:hardener` 를 띄웠는지 세션 기록에서 본다
  job.py check                           병합 조건을 본다. 빠진 것을 모두 찍고, 있으면 종료 코드 1. 병합 조건에 더해,
                                         start 와 같이 다른 PR 의 커밋이 섞였는지 본다(병합 훅은 이것을 보지 않는다).
                                         이 작업의 PR 은 head 브랜치가 지금 브랜치나 앞 이름이거나 주소가 기록한 PR 인 것이다
  job.py merged  <병합 커밋> [<base CI 결과>]
                                         병합을 적는다. 기록의 branch 칸은 지금 브랜치로 바꾸지 않는다
  job.py show [--save]                   기록의 요약. 첫 줄은 상태다. 완료 기준마다 한 줄(이름, 무엇으로 확인했는지, 종료 코드,
                                         커밋)이고 명령 출력과 파일 경로는 내지 않는다. PR 의 기록 댓글에는 이것만 단다.
                                         --save 는 명령 전문, 파일 경로, 로그 내용까지 붙인 기록 전문을 찍지 않고 작업 폴더의
                                         report.md(워크트리가 지워져도 남는다)에 쓰고 그 절대 경로만 찍는다. 보고가 이 파일을 가리킨다
  job.py folder  [try|reports]           작업 폴더의 절대 경로를 찍는다(없으면 만든다). try 면 써 보기의 화면과 출력 파일을 둘
                                         try/<짧은 HEAD>/, reports 면 리뷰어와 테스터의 보고가 남는 agent-reports/ 다.
                                         작업 기록이 없으면 fade-jobs/no-job/ 이다. 기록은 바꾸지 않는다
"""
import codecs
import contextlib
import datetime
import errno
import fcntl
import hashlib
import json
import os
import re
import select
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time

TAIL = 40
SHOWN = 3  # show 요약이 기준마다 이름을 보이는 증거 수. 나머지는 「외 N개」로 줄여 증거가 수십 개여도 한 줄이 짧다
# 명령마다 받는 옵션. 여기 없는 명령은 옵션을 받지 않는다. --paths 는 뒤에 경로들을 받는다
OPTIONS = {"start": ("--pr-only", "--base"), "red": ("--at", "--paths"), "review": ("--minor", "--spec", "--dropped"), "show": ("--save",),
           "evidence": ("--paths",), "log": ("--paths",), "tried": ("--paths", "--from"), "drop": ("--tried",),
           "ask": ("--stop", "--patch"), "answered": ("--declined",)}
TRAILING = ("--paths", "--patch")  # 뒤의 인자를 모두 경로로 받는 옵션
VALUED = ("--dropped", "--from", "--base", "--at")  # --이름=값 꼴로 값을 받는 옵션. 나머지 옵션에 = 이 붙으면 모르는 옵션이다
# 명령마다 받는 값 인자 수의 상한. 넘치면 말없이 버리지 않고 거부한다. 파일을 여러 개 받는 evidence, tried 와
# parse 를 거치지 않는 hooks 는 상한이 없다(그 명령의 옵션으로 시작하지 않는 뭉친 인자는 「없는 파일」로 드러난다)
MOST = {"start": 1, "scope": 1, "red": 1, "green": 0, "no-test": 1, "log": 2, "drop": 1, "try-na": 1,
        "review-files": 1, "review": 2, "door": 2, "ask": 1, "answered": 2, "slip": 2, "mark": 2, "pr": 1,
        "proposed": 2, "check": 0, "merged": 2, "show": 0, "folder": 1}
# 띄어쓰기가 든 글은 옵션이 아니다. 그 명령의 옵션 이름으로 시작하면 parse 가 뭉친 옵션으로 보고 거부한다(clumped)
OPTION = re.compile(r"--\S+")
COMMANDS = re.findall(r"^  job\.py (\S+)", __doc__, re.M)


def is_number(s):
    """0 이상의 정수 글자인가. str.isdigit 은 ² 같은 글자도 받아 int 가 죽는다."""
    return s.isascii() and s.isdigit()


def usage(cmd):
    """사용법에서 그 명령의 블록 전체(다음 명령의 줄 전까지)를 공백을 줄여 한 줄로. 첫 줄만 보이면 문장 중간에서 끊긴다."""
    block = re.search(r"^  job\.py %s(?: .*)?$(?:\n(?!  job\.py ).*)*" % re.escape(cmd), __doc__, re.M).group(0)
    return " ".join(block.split())


def git_dir(cwd):
    r = subprocess.run(["git", "rev-parse", "--absolute-git-dir"], cwd=cwd, capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 else None


def common_dir(cwd):
    """워크트리들이 함께 쓰는 git 폴더(메인 체크아웃의 .git). 워크트리를 지워도 남는다."""
    r = subprocess.run(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"], cwd=cwd, capture_output=True,
                       text=True)
    return r.stdout.strip()


def job_id(started, name=None):
    """작업 폴더의 이름. 시작 시각(UTC)과 시작할 때의 브랜치(폴더 이름에 못 쓰는 글자는 -)다."""
    stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime(started))
    return stamp + ("-" + re.sub(r"[^A-Za-z0-9_.-]", "-", name) if name else "")


def work_folder(cwd, state, *parts):
    """작업 폴더(또는 그 안의 폴더)의 절대 경로. 없으면 만든다. 기록이 없으면 no-job 이다."""
    path = os.path.join(common_dir(cwd), "fade-jobs", state["id"] if state else "no-job", *parts)
    os.makedirs(path, exist_ok=True)
    return path


def try_folder(cwd, state):
    """써 보기의 화면과 출력 파일을 두는 폴더."""
    return work_folder(cwd, state, "try", short(head(cwd)))


def state_path(cwd):
    d = git_dir(cwd)
    return os.path.join(d, "fade-job.json") if d else None


def load(cwd):
    p = state_path(cwd)
    if not p or not os.path.exists(p):
        return None
    with open(p, encoding="utf-8") as f:
        return upgraded(json.load(f))


def upgraded(state):
    """옛 기록을 지금 꼴로 읽는다. 모르는 칸(사람 확인 기록 등)은 무시하고, 옛 멈춤(stopped)과 질문 없는 한쪽 문은
    답 없는 질문으로 바꾼다. 병합 훅과 승인 창 훅도 load 로 읽으니 같은 판정을 받는다."""
    state.setdefault("questions", [])
    state.setdefault("proposed", None)
    # 작업 id 가 없는 옛 기록은 시작 시각으로만 정한다. save 가 바꾸는 칸(branch)에 기대면 도중에 폴더가 바뀐다
    state.setdefault("id", job_id(state["started"]))
    for e in state.get("evidence", []):  # 원본 경로(sources)가 없는 옛 증거는 적힌 파일이 원본이다. 다시 붙이면 바뀌게 한다
        if "cmd" not in e:
            e.setdefault("sources", [os.path.realpath(f) for f in e["files"]])
    if state.get("stopped"):
        ask_question(state, state["stopped"], stop=True)
    state.pop("stopped", None)
    door = state.get("door")
    if door and door["kind"] == "one-way" and not door.get("question"):
        door["question"] = ask_question(state, merge_question(door["why"]))["id"]
    return state


def ask_question(state, question, stop=False):
    questions = state.setdefault("questions", [])
    q = {"id": len(questions) + 1, "question": question, "answer": None, "stop": stop}
    questions.append(q)
    return q


def merge_question(why):
    return "병합해도 되는가: 되돌릴 수 없는 변경이다(%s)" % why


def save(cwd, state):
    # 워크트리를 만든 뒤 레포 규칙대로 브랜치를 새로 따거나 이름을 바꾸는 일이 있어, 기록할 때마다 지금 브랜치로 맞춘다.
    # 앞 이름은 branches 에 남겨, 바꾸기 전에 찍힌 실수 기록의 줄도 이 작업의 줄로 본다
    now, old = branch(cwd), state.get("branch")
    # base 에서 시작해 브랜치를 딴 경우 base 이름은 남기지 않는다. base 의 다른 작업 줄까지 이 작업으로 보게 된다
    if old and old != now and old != state.get("base") and old not in state.setdefault("branches", []):
        state["branches"].append(old)
    state["branch"] = now
    write(cwd, state)


def write(cwd, state):
    """기록을 임시 파일에 쓰고 바꿔친다. branch 칸은 건드리지 않는다(병합을 적을 때는 이것만 쓴다. 메인 체크아웃에서 적어
    branch 가 main 이 되면 병합 뒤의 기록을 그 폴더의 job 으로 다시 잡는다)."""
    p = state_path(cwd)
    tmp = "%s.%d.tmp" % (p, os.getpid())  # 다른 job.py 와 이름이 겹치지 않게
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)
    os.replace(tmp, p)


LOCK = []  # 잡은 기록 잠금 파일. 다시 읽기, 고치기, 저장 사이에 다른 job.py 가 끼지 못하게 한다


def hold(cwd):
    """기록 잠금을 잡는다. 명령을 돌리는 동안(run)은 놓아, 오래 도는 테스트가 다른 기록 명령을 세우지 않게 한다."""
    f = open(state_path(cwd) + ".lock", "a")
    fcntl.flock(f, fcntl.LOCK_EX)
    LOCK.append(f)


def release():
    while LOCK:
        LOCK.pop().close()


LANDED = "GitHub 에서 병합됨, gh 로 확인"


def pr_landed(cwd, pr):
    """gh 로 본 PR 이 MERGED 면 (기록에 적을 병합, None), 아니면 (None, 지금 상태를 알리는 글). CLOSED 는 병합이 아니다."""
    try:
        r = subprocess.run(["gh", "pr", "view", pr, "--json", "state,mergeCommit"], cwd=cwd, capture_output=True,
                           text=True, timeout=30)
        data = json.loads(r.stdout) if r.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired, ValueError) as e:
        r, data = e, None
    if not isinstance(data, dict):
        why = r.stderr.strip() if isinstance(r, subprocess.CompletedProcess) else str(r)
        why = why.split("\n")[-1]
        return None, "PR %s 의 상태를 gh 로 보지 못했다%s" % (pr, "(%s)" % why if why else "")
    if data.get("state") == "MERGED":
        oid = (data.get("mergeCommit") or {}).get("oid")
        return {"commit": oid or "(GitHub 이 병합 커밋을 알려 주지 않았다)", "ci": LANDED}, None
    if data.get("state") == "OPEN":
        return None, "PR %s 은 아직 열려 있다(OPEN)" % pr
    if data.get("state") == "CLOSED":
        return None, "PR %s 은 병합 없이 닫혔다(CLOSED)" % pr
    return None, "PR %s 의 상태는 %s 이다" % (pr, data.get("state"))


def landed(cwd, state, locked=False):
    """「PR 까지만」 기록의 PR 이 GitHub 에서 병합됐는가. 이 기록이 끝났나를 가르는 한 곳으로, 그 기록 때문에 막으려는
    자리(start 의 거부, 병합 훅과 승인 창 훅, ask_gate 가 거부하기 직전)에서만 부른다. PR 이 있고 병합 기록이 없는 「PR 까지만」
    기록에서만 gh 를 부르고, 그 밖은 (False, None) 이다. MERGED 면 state 와 기록 파일에 병합을 적고 (True, None),
    아니면 (False, 지금 상태 글). 적힌 뒤로는 모든 훅이 gh 없이 병합이 기록된 작업으로 본다. branch 칸은 건드리지 않는다.
    locked 는 기록 잠금을 쥔 job.py 다. 훅은 잠금을 기다리지 않고(note_merged), 못 쓰면 그 판정에서만 끝난 것으로 본다."""
    if state.get("merged") or state.get("scope") != "pr" or not state.get("pr"):
        return False, None
    merged, note = pr_landed(cwd, state["pr"])
    if not merged:
        return False, note
    state["merged"] = merged
    if locked:
        write(cwd, state)
    else:
        note_merged(cwd, state["id"], merged)
    return True, None


def note_merged(cwd, sid, merged):
    """훅이 기록에 병합을 적는다. 잠금을 기다리지 않고 잡아(못 잡으면 쓰지 않는다), 기록을 다시 읽어 같은 작업이고 병합이
    아직 비어 있을 때만 쓴다. recover 는 부르지 않는다. 써 보기 세션은 써 볼 레포 밖의 기록에 쓰지 않는다.
    gh 를 기다리는 사이 워크트리가 지워졌거나 기록을 읽지 못하면 쓰지 않는다. 훅이 죽어 같은 줄의 다른 판정까지 잃지 않게 한다."""
    if outside_trial(cwd):
        return
    p = state_path(cwd)
    try:
        with open(p + ".lock", "a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return
            with open(p, encoding="utf-8") as f:
                now = json.load(f)
            if (now.get("id") or job_id(now["started"])) != sid or now.get("merged"):
                return
            now["merged"] = merged
            write(cwd, now)
    except (OSError, ValueError, KeyError, TypeError):
        return


def outside_trial(cwd):
    """써 보기로 띄운 세션(FADE_TRY_REPO)이고 cwd 가 써 볼 레포 밖이면 그 레포 경로. 아니면 None."""
    trial = os.environ.get("FADE_TRY_REPO")
    if not trial:
        return None
    here, root = (top_dir(cwd) if git_dir(cwd) else os.path.realpath(cwd)), os.path.realpath(trial)
    return None if here == root or here.startswith(root + os.sep) else trial


def has_ref(cwd, ref):
    return subprocess.run(["git", "rev-parse", "--verify", "-q", ref], cwd=cwd, capture_output=True).returncode == 0


def base_missing(cwd, base):
    """start 가 받은 base 가 이 레포에 없으면 그 이유. 원격 origin 이 있으면 origin/<base>, 없으면 로컬 브랜치로 본다.
    fetch 하지 않는다."""
    if subprocess.run(["git", "remote", "get-url", "origin"], cwd=cwd, capture_output=True).returncode == 0:
        if not has_ref(cwd, "refs/remotes/origin/" + base):
            return ("origin/%s 이 없다(원격 추적 브랜치). base 이름이 계획서와 같은지 보고, 같으면 git fetch origin %s 뒤 "
                    "start 를 다시 돌린다" % (base, base))
    elif not has_ref(cwd, "refs/heads/" + base):
        return "로컬 브랜치 %s 이 없다(원격 origin 이 없는 레포라 로컬 브랜치로 확인한다). base 이름이 계획서와 같은지 본다" % base
    return None


NO_BASE = ("base 가 없다. 계획서에 적힌 base 로 job.py start \"<제목>\" --base=<브랜치> 를 다시 돌린다. 계획서에 base 가 "
           "없으면 짐작하지 말고(GitHub 기본 브랜치도 짐작이다) job.py ask --stop \"<base 를 묻는 질문>\" 으로 사용자에게 묻고 끝낸다")


def branch(cwd):
    r = subprocess.run(["git", "branch", "--show-current"], cwd=cwd, capture_output=True, text=True)
    return r.stdout.strip()


def head(cwd):
    r = subprocess.run(["git", "rev-parse", "--verify", "-q", "HEAD"], cwd=cwd, capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 else "(커밋 없음)"


def short(sha):
    return sha[:7] if sha != "(커밋 없음)" else sha


def dirty(cwd):
    return bool(uncommitted(cwd)[0])


def uncommitted(cwd):
    """추적하는 파일에 커밋 전 변경(워크트리, 인덱스, 서브모듈이 가리키는 커밋, 서브모듈 안의 추적 파일)이 있는 경로(레포 기준)와,
    그 가운데 안의 추적 파일이 바뀐 서브모듈 경로. 스크린샷 같은 추적하지 않는 파일은 빼고, 서브모듈 안의 것도 보지 않는다."""
    # 레포가 .gitmodules 나 설정으로 서브모듈을 가려도(ignore=all 등) 본다. git 이 실패하면 변경이 없는 것으로 보지 않는다
    # -z 라 경로가 따옴표로 감싸이지 않는다. 경로는 알리기만 하니 UTF-8 이 아닌 이름은 U+FFFD 로 읽는다
    r = subprocess.run(["git", "status", "--porcelain=v2", "-z", "--untracked-files=no", "--ignore-submodules=none"],
                       cwd=cwd, capture_output=True, text=True, errors="replace")
    if r.returncode != 0:
        sys.exit("커밋 전 변경을 보지 못했다(git status 실패): " + r.stderr.strip())
    paths, inner, rows = [], [], iter(r.stdout.split("\0"))
    for row in rows:
        # 1: 바뀐 것, 2: 이름을 바꾼 것(다음 칸이 옛 경로), u: 병합 충돌. 경로 앞의 칸 수가 다르다
        fields = {"1": 8, "2": 9, "u": 10}.get(row[:1])
        if fields is None:
            continue
        sub, path = row.split(" ")[2], row.split(" ", fields)[fields]
        if row[0] == "2":
            next(rows, None)
        if sub == "S..U" and row[2:4] == ".M":  # 서브모듈 안에 추적하지 않는 파일만 있다. 지운 서브모듈(.D S...)은 잡는다
            continue
        paths.append(path)
        if sub.startswith("S") and sub[2] == "M":
            inner.append(path)
    return paths, inner


def refuse_uncommitted(cwd, then):
    """추적하는 파일에 커밋 전 변경이 있으면 그 경로(앞 10개까지)를 알리며 끝낸다. 리뷰어는 커밋된 내용만 보니, 커밋되지 않은
    변경은 리뷰가 보지 않은 채 커밋될 수 있다. then 은 커밋하거나 되돌린 뒤 할 일이다."""
    paths, inner = uncommitted(cwd)
    if not paths:
        return
    listed = ", ".join(paths[:10]) + (" 외 %d개" % (len(paths) - 10) if len(paths) > 10 else "")
    sys.exit("추적하는 파일에 커밋 전 변경(워크트리, 인덱스, 서브모듈)이 있다: %s. 리뷰어는 커밋된 내용만 본다. 커밋할 것은 "
             "커밋하고 남기지 않을 것은 되돌린 뒤 %s%s" % (listed, then, ". 서브모듈(%s) 안의 변경은 서브모듈에서 커밋하거나 "
                                                     "되돌린다" % ", ".join(inner) if inner else ""))


def run(cwd, command, mark=None):
    """명령을 돌린다. 도는 동안은 기록 잠금을 놓고, 끝나면 다시 잡는다. 부르는 쪽은 그 뒤 기록을 다시 읽는다.
    mark 는 red --at 이 HEAD 를 옮겨 둔 동안 돌아갈 자리다. 그때는 잠금을 놓지 않아 다른 job.py 가 옮겨 간 HEAD 로 기록을
    읽고 쓰지 않게 하고, 명령을 새 프로세스 그룹으로 띄워 끝나거나 job.py 가 신호, 예외로 끝나면 그룹째 죽인다. 셸만
    죽이면 셸이 띄운 테스트 러너가 남아, 원래 브랜치로 돌아온 작업 트리를 고친다. job.py 가 SIGKILL 로 죽어도 다음
    job.py 가 그 그룹을 죽이도록 그룹 번호와 그 셸이 뜬 시각을 mark 에 적고, 그룹을 죽인 뒤에는 지운다."""
    held = bool(LOCK) and not mark
    if held:
        release()
    top = top_dir(cwd) if mark else None  # mark 는 최상위 기준으로 쓴다. 명령이 부른 폴더를 지워도 쓸 수 있게
    # stderr 를 stdout 에 합쳐 터미널에 찍힌 순서를 지킨다. 실패한 log 는 그 끝만 보이니 원인이 순서째 끝에 있어야 한다
    # 명령 출력은 아무 바이트나 올 수 있다(bash 3.2 의 unbound variable 메시지는 한글을 바이트 중간에서 자른다).
    # 깨진 바이트 하나로 죽지 않고 U+FFFD 로 남긴다
    p = subprocess.Popen(command, shell=True, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                         errors="replace", start_new_session=bool(mark))
    try:
        if mark:
            write_mark(top, dict(mark, group=p.pid, started=started_at(p.pid)))
        with p.stdout:
            out = p.stdout.read()
        if mark:
            # 셸이 출력을 닫거나 돌리면(exec >log) 출력이 셸보다 먼저 끝난다. 셸이 끝날 때까지 기다리되 거두지는 않는다.
            # 거두기 전이라 그룹 번호가 아직 우리 것이다
            wait_unreaped(p.pid)
    except BaseException:
        if not mark:
            p.kill()
        raise
    finally:
        if mark:
            for s in SIGNALS:
                signal.signal(s, signal.SIG_IGN)  # 그룹을 죽이기 전에 또 온 신호가 죽이기를 건너뛰지 않게 한다
            kill_group(p.pid)  # 명령이 끝난 뒤 남긴 백그라운드 프로세스도 돌아온 브랜치를 고치지 못하게 한다
        p.wait()
        if mark:
            write_mark(top, mark)  # 거둔 셸의 번호는 곧 다른 프로세스가 이어받을 수 있다. 남기지 않는다
    if held:
        hold(cwd)
    return p.returncode, redact(out)  # 기록 파일, 로그 파일, 세션에 찍는 출력 끝이 모두 여기서 받은 글이다


def wait_unreaped(pid):
    """자식 pid 가 끝날 때까지 기다리되 거두지 않는다. os.waitid 는 macOS 에서 Python 3.13 부터 있어, 없으면 kqueue 로
    기다린다(macOS 기본 Python 3.9 에도 있다)."""
    if hasattr(os, "waitid"):
        os.waitid(os.P_PID, pid, os.WEXITED | os.WNOWAIT)
        return
    kq = select.kqueue()  # 3.9 의 kqueue 는 with 를 받지 않는다
    try:
        # 등록과 기다리기를 한 번에 한다. 이미 끝나 거두지 않은 셸(출력이 끝난 직후라 보통 이렇다)은 예외 없이 EV_ERROR 와
        # ESRCH 가 곧바로 온다. 등록만 따로 하면 ProcessLookupError 가 나고 그 뒤로 기다리면 알림이 오지 않는다
        [event] = kq.control([select.kevent(pid, select.KQ_FILTER_PROC, select.KQ_EV_ADD | select.KQ_EV_ONESHOT,
                                            select.KQ_NOTE_EXIT)], 1, None)
    finally:
        kq.close()
    # 다른 오류를 끝으로 보면 finally 가 살아 있는 셸을 죽이고, 그 종료 코드가 거짓 red 로 기록된다
    if event.flags & select.KQ_EV_ERROR and event.data != errno.ESRCH:
        raise OSError(event.data, os.strerror(event.data))


def red_at_mark(cwd):
    """red --at 이 돌아갈 자리를 적어 두는 파일. 돌아오면 지운다. 남아 있는데 잠금이 풀렸으면 그 job.py 는 죽었다."""
    return os.path.join(git_dir(cwd), "fade-red-at.json")


def write_mark(cwd, mark):
    path = red_at_mark(cwd)
    with open(path + ".tmp", "w", encoding="utf-8") as f:  # 쓰다 죽어도 깨진 파일이 다음 job.py 를 세우지 않게
        json.dump(mark, f, ensure_ascii=False)
    os.replace(path + ".tmp", path)


def started_at(pid):
    """그 프로세스가 뜬 시각(ps 의 lstart). 없으면 빈 글."""
    # 글이 시간대와 로캘에 따라 달라진다. 적을 때와 견줄 때의 환경이 달라도 같은 글이 나오게 고정한다
    r = subprocess.run(["ps", "-o", "lstart=", "-p", str(pid)], capture_output=True, text=True,
                       env=dict(os.environ, LC_ALL="C", TZ="UTC"))
    return r.stdout.strip()


def kill_group(group):
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(group, signal.SIGKILL)


def red_at_targets(cwd, at, paths):
    """red --at 의 입력을 옮기기 전에 모두 본다. (--at 의 전체 SHA, 레포 기준 테스트 파일 경로들)."""
    if dirty(cwd):
        sys.exit("추적하는 파일에 커밋 전 변경이 있다. red --at 은 커밋을 옮기니 커밋한 뒤 찍는다")
    r = subprocess.run(["git", "rev-parse", "--verify", "-q", at + "^{commit}"], cwd=cwd, capture_output=True, text=True)
    if r.returncode != 0:
        sys.exit("없는 커밋이다: " + at)
    sha = r.stdout.strip()
    if not is_ancestor(cwd, sha, "HEAD"):
        sys.exit("지금 커밋(HEAD)의 조상이 아니다: %s. 이 브랜치에서 구현이 없는 커밋(보통 base 에서 갈라진 커밋인 "
                 "`git merge-base HEAD origin/<base>` 나 앞 리뷰의 커밋)을 준다" % at)
    if not paths:
        sys.exit("--paths 뒤에 얹을 테스트 파일을 준다\n" + usage("red"))
    top, rels = top_dir(cwd), []
    for p in paths:
        rel = os.path.relpath(os.path.realpath(os.path.join(cwd, p)), top)
        kind = subprocess.run(["git", "cat-file", "-t", "HEAD:" + rel], cwd=top, capture_output=True, text=True)
        if rel == ".." or rel.startswith(".." + os.sep) or kind.stdout.strip() != "blob":
            sys.exit("「%s」는 지금 커밋(HEAD)의 파일이 아니다. 레포 안의 테스트 파일을 하나씩 주고(폴더는 받지 않는다), "
                     "새로 쓴 파일이면 커밋한 뒤 찍는다" % p)
        rels.append(rel)
    # 명령을 돌릴 폴더는 그 커밋에도 있어야 한다. 얹는 파일만 그 폴더를 만들면 옮기며 지웠다 다시 만들어, 부른 셸이 사라진
    # 폴더에 남는다
    here = os.path.relpath(os.path.realpath(cwd), top)
    if here != "." and subprocess.run(
            ["git", "cat-file", "-t", "%s:%s" % (sha, here)], cwd=top, capture_output=True, text=True).stdout.strip() != "tree":
        sys.exit("부른 폴더 「%s」가 구현 없는 커밋 %s 에 없어 그 커밋에서 명령을 돌릴 수 없다. 레포 최상위나 그 커밋에도 있는 "
                 "폴더에서 부른다" % (here, short(sha)))
    return sha, rels


def go_back(top, mark):
    """red --at 전의 자리로 돌아가고 적어 둔 파일을 지운다. 옮기기 전 추적하는 파일은 깨끗했으니, 얹은 테스트 파일과
    명령이 고친 추적 파일은 버린다(-f). 돌아가지 못하면 git 의 오류를 돌려준다. top 은 레포 최상위다. 부른 폴더는
    --at 커밋에 없어 사라졌을 수 있다."""
    r = subprocess.run(["git", "checkout", "-q", "-f", mark["branch"] or mark["head"]], cwd=top, capture_output=True,
                       text=True)
    if r.returncode != 0:
        return r.stderr.strip() or "git checkout 이 종료 코드 %d 로 끝났다" % r.returncode
    os.remove(red_at_mark(top))
    return None


def place(mark):
    return "브랜치 " + mark["branch"] if mark["branch"] else "커밋 " + short(mark["head"])


def stop_on_signal(signum, frame):
    raise SystemExit(128 + signum)  # finally 가 돌아 원래 자리로 돌아간다


SIGNALS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)


def red_at(cwd, command, at, paths):
    """구현이 없는 커밋(at)에 지금 커밋의 테스트 파일을 얹어 명령을 돌리고 원래 자리로 돌아온다.
    (종료 코드, 출력, at 의 SHA, 얹은 파일마다 내용의 해시, 원래 HEAD)."""
    sha, rels = red_at_targets(cwd, at, paths)
    top = top_dir(cwd)  # git 은 레포 최상위에서 부른다. rels 가 최상위 기준이다
    mark = {"branch": branch(cwd), "head": head(cwd), "at": sha, "paths": rels}
    write_mark(top, mark)
    before = {s: signal.signal(s, stop_on_signal) for s in SIGNALS}
    stopped = False
    try:
        # 무시되는 로컬 파일(.env 등)을 --at 커밋이 추적하면 git 은 말없이 덮고, 돌아올 때 지운다. 덮지 않고 거부하게 한다
        r = subprocess.run(["git", "checkout", "-q", "--no-overwrite-ignore", "--detach", sha], cwd=top, capture_output=True,
                           text=True)
        if r.returncode != 0:
            sys.exit("구현 없는 커밋 %s 에 테스트를 얹지 못해 옮기지 않았다: %s\n그 커밋이 추적하는 자리에 무시되거나 "
                     "추적하지 않는 파일(.env 같은)이 있으면, 지우지 말고 레포 밖으로 옮겨 둔 뒤 찍고 되돌려 놓는다"
                     % (short(sha), r.stderr.strip()))
        r = subprocess.run(["git", "checkout", "-q", mark["head"], "--", *rels], cwd=top, capture_output=True, text=True)
        if r.returncode != 0:  # 돌아가지 못하면 finally 가 이 글 대신 돌아가지 못했다고 알린다
            sys.exit("구현 없는 커밋 %s 로 옮겼으나 테스트 파일을 얹지 못해, 명령을 돌리지 않고 원래 자리(%s)로 돌아왔다. "
                     "red 는 기록하지 않았다: %s" % (short(sha), place(mark), r.stderr.strip()))
        laid = contents(top, rels)
        code, out = run(cwd, command, mark)
    except BaseException as e:
        stopped = not (isinstance(e, SystemExit) and isinstance(e.code, str))  # 스스로 낸 거부는 그 글이 까닭이다
        raise
    finally:
        for s in SIGNALS:
            signal.signal(s, signal.SIG_IGN)  # 돌아가는 동안 또 온 신호가 돌아가기를 끊지 않게 한다
        failed = go_back(top, mark)
        for s, h in before.items():
            signal.signal(s, h)
        if failed:
            sys.exit("원래 자리(%s)로 돌아가지 못했다: %s\n돌아갈 때까지 job.py 는 멈춘다. 남길 변경을 확인한 뒤 "
                     "`git checkout %s` 로 돌아가고 %s 를 지운다" % (place(mark), failed, mark["branch"] or mark["head"],
                                                         red_at_mark(top)))
        if stopped:
            print("원래 자리(%s)로 돌아왔다. red 는 기록하지 않았다" % place(mark), file=sys.stderr)
    return code, out, sha, laid, mark["head"]


def recover(cwd):
    """앞의 red --at 이 정리할 틈 없이 죽어(SIGKILL) 남긴 자리를 본다. 기록 잠금을 쥔 뒤에 부른다(도는 red --at 은 잠금을
    쥐고 있으니, 잠금을 얻었는데 적어 둔 파일이 있으면 그 job.py 는 죽었다). 그 커밋에 얹은 것 말고 바뀐 것이 없으면
    되돌리고, 사람이 이미 돌아와 있으면 적어 둔 파일만 지운다. 그 밖에는 바뀐 것을 지우지 않게 되돌리는 법을 알리고 멈춘다."""
    path = red_at_mark(cwd)
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as f:
        mark = json.load(f)
    # 죽은 job.py 가 띄운 테스트 명령이 아직 돌면, 되돌릴 작업 트리를 고치지 못하게 먼저 멈춘다. 그 셸이 살아 있으면 뜬
    # 시각이 적어 둔 것과 같을 때만 죽인다(그룹이 끝난 뒤 다른 프로세스가 그 번호를 이어받았을 수 있다). 셸이 없어도 그룹이
    # 남아 있으면 우리 것이다. 쓰이는 그룹 번호는 새 프로세스에 주지 않는다
    leader = started_at(mark["group"]) if mark.get("group") else None
    if leader is not None and leader in ("", mark.get("started")):
        kill_group(mark["group"])
    now = branch(cwd)
    if now == mark["branch"] and (now or head(cwd) == mark["head"]):  # 사람이 이미 돌아왔다(그 뒤 커밋을 더했어도)
        os.remove(path)
        return
    changed = set(names(cwd, "diff", "--name-only", "HEAD")) - {""}
    if not now and head(cwd) == mark["at"] and changed <= set(mark["paths"]):
        failed = go_back(top_dir(cwd), mark)
        if not failed:
            print("앞의 red --at 이 돌아오지 못하고 끝나, 구현 없는 커밋 %s 에서 원래 자리(%s)로 되돌렸다"
                  % (short(mark["at"]), place(mark)), file=sys.stderr)
            return
    sys.exit("앞의 red --at 이 돌아오지 못하고 끝났다(%s 에서 커밋 %s 로 옮겨 테스트를 얹은 채). 지금 자리가 그때와 달라 "
             "되돌리지 않았다. 남길 변경은 커밋하거나 레포 밖으로 옮겨 둔 뒤 `git checkout %s` 로 원래 자리로 돌아가고 %s 를 지운다"
             % (place(mark), short(mark["at"]), mark["branch"] or mark["head"], path))


def unquoted_pipe(command):
    """명령 줄 맨 위의 파이프(| 와 |&). || 와, 따옴표 안·명령 치환($(...), 백틱) 안의 파이프는 아니다. 명령 치환 안의
    파이프는 그 값만 정하고 명령 줄의 종료 코드를 가리지 않는다."""
    quote, depth, tick, i, n = None, 0, False, 0, len(command)
    while i < n:
        c = command[i]
        if c == "\\" and quote != "'":
            i += 2
            continue
        if quote is None and c == "#" and (i == 0 or command[i - 1].isspace() or command[i - 1] in ";&|("):  # 주석
            j = command.find("\n", i)
            i = n if j < 0 else j
            continue
        if c in "'\"" and quote in (None, c):
            quote = None if quote else c
        elif quote != "'" and command.startswith("$(", i):
            depth += 1
            i += 2
            continue
        elif quote != "'" and c == ")" and depth:
            depth -= 1
        elif quote != "'" and c == "`":
            tick = not tick
        elif quote is None and not depth and not tick and c == "|":
            if command.startswith("||", i):
                i += 2
                continue
            return True
        i += 1
    return False


OPERATORS = {";", "&", "&&", "|", "||", "|&", "(", ")", "\n"}
INTERPRETERS = re.compile(r"^(sh|bash|zsh|dash|python\S*|node|ruby|perl|source|\.)$")
# 명령을 감싸는 명령과 그 옵션 가운데 값을 따로 받는 것. 옵션(과 timeout 의 시간, nice 의 값)을 건너뛴 다음 낱말이
# 명령 자리다. 병합 훅도 이 표를 읽는다(삭제 훅은 병합 훅의 해석을 쓴다)
WRAPPERS = {"sudo": {"-u", "-g", "-p", "-C", "-D", "-h", "-R", "-T", "-U", "-r", "-t", "--user", "--group"},
            "env": {"-u", "-C", "-S", "--unset", "--chdir", "--split-string"}, "command": set(), "exec": {"-a"},
            "nohup": set(), "time": {"-f", "-o", "--format", "--output"}, "nice": {"-n", "--adjustment"},
            "timeout": {"-s", "-k", "--signal", "--kill-after"}, "ionice": {"-c", "-n", "-p"}, "stdbuf": {"-i", "-o", "-e"},
            "xargs": {"-n", "-I", "-L", "-P", "-d", "-s", "-E"}}
# 감싸는 명령과 해석기의 옵션 가운데 값을 따로 받는 것. 그 값은 명령 낱말이 아니다
VALUE_OPTIONS = dict(WRAPPERS, sh={"-o", "-O"}, bash={"-o", "-O"}, zsh={"-o"}, dash={"-o"}, python={"-W", "-X"})


def command_words(command):
    """명령 자리에 오는 낱말들: 줄 첫머리와 ; && || | ( 뒤의 첫 낱말, 그리고 sh·python 같은 해석기 뒤의 첫 낱말.
    환경 변수 지정은 건너뛴다. 해석하지 못하면 None."""
    try:
        lex = shlex.shlex(command, posix=True, punctuation_chars=";&|()\n")
        lex.whitespace = " \t\r"
        lex.whitespace_split = True
        tokens = list(lex)
    except ValueError:
        return None
    words, at_command, wrapped, owner, skip = [], True, False, "", False
    for tok in tokens:
        if tok in OPERATORS or set(tok) <= set(";&|()\n"):
            at_command, wrapped, owner, skip = True, False, "", False
            continue
        if not at_command:
            continue
        if skip:
            skip = False  # 앞 옵션의 값(sudo -u root 의 root)
            continue
        if "=" in tok and not tok.startswith("-"):
            continue  # 환경 변수 지정
        if tok.startswith("-"):
            skip = tok in VALUE_OPTIONS.get(owner, ())
            continue  # 해석기나 감싸는 명령의 옵션
        if wrapped and re.fullmatch(r"-?\d+(\.\d+)?[smhd]?", tok):
            continue  # timeout 의 시간, nice 의 값
        words.append(tok)
        name = os.path.basename(tok)
        wrapped = name in WRAPPERS
        at_command = wrapped or bool(INTERPRETERS.match(name))
        owner = "python" if name.startswith("python") else name
    return words, tokens


def refused(cwd, state, command):
    """log 와 red 가 받지 않는 명령이면 그 이유."""
    if unquoted_pipe(command):
        return ("파이프(| 나 |&)가 든 명령은 마지막 명령의 종료 코드만 남아 앞 명령의 실패를 가린다. 파이프 없이 명령을 "
                "그대로 준다(출력 전체는 로그 파일에 남는다)")
    parsed = command_words(command)
    if not parsed or under_temp(top_dir(cwd)):
        return None  # 레포 자신이 임시 폴더 아래면(테스트, 써 보기) 그 안의 스크립트를 부른다
    for w in parsed[0]:
        path = os.path.expanduser(w)
        if os.path.isabs(path) and os.path.isfile(path) and under_temp(path):
            return ("레포 밖 OS 임시 폴더의 스크립트(%s)는 지워질 수 있어 증거가 되지 못한다. 레포 안이나 작업 폴더(%s)에 "
                    "두고 부른다" % (w, work_folder(cwd, state)))
    return None


def tail_of(text):
    return "\n".join(text.rstrip("\n").split("\n")[-TAIL:])


def pending(cwd):
    """커밋 전 변경이 있거나 추적하지 않는 파일(레포 기준 경로)과 그 내용의 해시(지워졌으면 빈 글)."""
    return contents(cwd, sorted(set(names(cwd, "diff", "--name-only", "HEAD") + untracked(cwd)) - {""}))


def names(cwd, *args):
    """git 이 내는 파일 이름들. -z 로 받아 한글 같은 이름이 따옴표와 8진수로 감싸이지 않게 한다."""
    return subprocess.run(["git", *args, "-z"], cwd=top_dir(cwd), capture_output=True, text=True).stdout.split("\0")


def contents(cwd, rels):
    """파일마다 내용의 해시. 파일이 많아도 git 을 한 번만 부른다. 서브모듈은 그 서브모듈이 지금 가리키는 커밋이다. 없는 파일은
    빈 글이고, 안에 .git 이 없는 서브모듈 폴더도 빈 글이다(git worktree add 로 만든 워크트리는 서브모듈 폴더가 비어 있다.
    빈 폴더에서 git 을 부르면 바깥 레포의 HEAD 가 나온다)."""
    top = top_dir(cwd)
    there = [r for r in rels if os.path.isfile(os.path.join(top, r))]
    hashes = subprocess.run(["git", "hash-object", "--stdin-paths"], cwd=top, input="\n".join(there), capture_output=True,
                            text=True).stdout.split() if there else []
    found = dict(zip(there, hashes))
    for r in rels:
        if r not in found and os.path.exists(os.path.join(top, r, ".git")):
            found[r] = subprocess.run(["git", "rev-parse", "--verify", "-q", "HEAD"], cwd=os.path.join(top, r),
                                      capture_output=True, text=True).stdout.strip()
    return {r: found.get(r, "") for r in rels}


def untracked(cwd):
    return names(cwd, "ls-files", "--others", "--exclude-standard")


def worktree_contents(cwd):
    """커밋 전 변경이 있는 파일과 무시하지 않은 새 파일(.fade-review/ 는 빼고)마다 내용의 해시. 지운 파일은 빈 글.
    여기 없는 추적 파일은 HEAD 의 내용과 같다. review-files 와 review 사이에 리뷰를 맡긴 하위 에이전트가 파일을 고쳤는지
    본다. 수정 시각은 보지 않는다: 빌드 도구가 같은 내용으로 다시 쓴 파일은 리뷰가 본 것과 커밋될 것이 같다."""
    return {r: h for r, h in pending(cwd).items() if not r.startswith(".fade-review/")}


def changed_since(cwd, red):
    """red 를 찍은 뒤 내용이 바뀐 파일. red 때 커밋 전 변경이 있던 파일은 그때의 내용과 견준다(테스트와 구현이 한
    파일이어도 red 뒤에 더 고치면 바뀐 것이다). red 의 커밋이 사라졌으면 None(판정하지 않는다)."""
    if red["head"] == "(커밋 없음)" or not is_ancestor(cwd, red["head"], "HEAD"):
        return None
    before = red.get("pending") or {}
    now = contents(cwd, sorted(set(names(cwd, "diff", "--name-only", red["head"]) + untracked(cwd)) - {""}))
    return [p for p in now if p not in before or now[p] != before[p]]


def tests_changed(cwd, commit, rels, refs):
    """테스트 파일(red 들이 pending 에 적은 파일) 가운데 commit 때와 지금 작업 트리의 내용이 다른 것. commit 뒤에 base 를
    merge 했으면 bug.patch 처럼 commit 에 merge 가 들인 base 쪽 부모를 합친 트리와 견준다(base 쪽 PR 이 바꾼 테스트 파일은
    이 작업이 바꾼 것이 아니다). commit 이 HEAD 의 조상이 아니어도(amend, rebase) 그 커밋 객체가 남아 있으면 견준다.
    객체가 없으면 빈 목록(판정하지 않는다)."""
    top = top_dir(cwd)
    if not rels or subprocess.run(["git", "cat-file", "-e", commit + "^{commit}"], cwd=top,
                                  capture_output=True).returncode != 0:
        return []
    then = (merged_start(top, commit, refs)[0] if is_ancestor(top, commit, "HEAD") else None) or commit  # 합치지 못하면(옛 git) 앞 리뷰의 커밋과 견준다
    out = subprocess.run(["git", "cat-file", "--batch-check=%(objectname)"], cwd=top, capture_output=True, text=True,
                         input="".join("%s:%s\n" % (then, r) for r in rels)).stdout.split("\n")
    # 서브모듈(gitlink)은 「<커밋> submodule」로 나온다. 커밋 객체가 이 레포에 없어 옛 git 은 missing 으로 내니 ls-tree 로 읽는다
    old = {r: "" if " missing" in line else line.split(" ")[0] for r, line in zip(rels, out)}
    gone = [r for r in rels if not old[r]]
    if gone:
        for row in subprocess.run(["git", "ls-tree", "-z", then, "--", *gone], cwd=top, capture_output=True,
                                  text=True).stdout.split("\0"):
            if row.startswith("160000 commit "):
                old[row.split("\t", 1)[1]] = row.split("\t", 1)[0].split(" ")[2]
    now = contents(cwd, rels)
    return [r for r in rels if now[r] != old[r]]


def fenced(text):
    return ["", "  ```text"] + ["  " + line for line in text.rstrip("\n").split("\n")] + ["  ```", ""]


def at(record):
    return short(record["head"]) + (", 커밋 전 변경 있음" if record.get("dirty") else "")


def red_where(record):
    """red 를 찍은 자리. red --at 이면 어느 커밋에 어느 커밋의 테스트를 얹었는지."""
    if record.get("over"):
        return "%s 에 %s 의 테스트를 얹어" % (short(record["head"]), short(record["over"]))
    return at(record)


def where(cwd):
    return {"head": head(cwd), "dirty": dirty(cwd)}


def top_dir(cwd):
    r = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=cwd, capture_output=True, text=True)
    return os.path.realpath(r.stdout.strip())


def is_ancestor(cwd, old, new):
    """old 가 new 의 조상(또는 같은 커밋)인가. rebase 나 amend 로 사라진 커밋, 없는 SHA 는 아니다."""
    r = subprocess.run(["git", "merge-base", "--is-ancestor", old, new], cwd=cwd, capture_output=True, text=True)
    return r.returncode == 0


def clumped(cmd, a):
    """낱말이 둘 이상이고 첫 낱말(= 앞까지)이 그 명령의 옵션 이름인가. 따옴표 없는 zsh 변수로 옵션과 값이 뭉친 꼴이다."""
    words = a.split()
    return len(words) > 1 and words[0].split("=", 1)[0] in OPTIONS.get(cmd, ())


def refuse(cmd, names):
    """그 명령이 받지 않는 옵션 이름들을 알리는 글. 배열로 나눠 넘겨도 「모르는 옵션」으로 다시 거부되니 배열 예시를 내지 않는다."""
    return "".join(" job.py %s 에는 %s 옵션이 없다." % (cmd, n) for n in dict.fromkeys(names))


def clump_hint(cmd, clump):
    """뭉친 인자(clumped)에 붙일 안내. 낱말이 모두 그 명령의 옵션이나 옵션의 값(--paths·--patch 뒤의 경로, = 로 붙은 값,
    값을 받는 옵션 바로 뒤의 낱말)이면 배열로 넘기는 zsh 예시를 낸다. 값을 받는 옵션(VALUED)은 --이름=값 꼴로만 받으니 띄어
    쓴 값을 = 로 붙여 보인다(--dropped 2 를 그대로 나누면 맨 --dropped 로 다시 거부된다). 그 명령이 받지 않는 옵션 꼴이
    섞였으면 받지 않는다고 알린다. 글이 섞였으면 빈 글이다. 배열로 나누면 글이 값 인자로 흩어지니 -- 안내만 맞는다."""
    known, words, shown, refused = OPTIONS.get(cmd, ()), clump.split(), [], []
    while words:
        word = words.pop(0)
        name = word.split("=", 1)[0]
        if name not in known or ("=" in word and name not in VALUED):  # = 꼴은 값을 받는 옵션만 받는다
            if not word.startswith("--"):
                return ""
            refused.append(word if name in known else name)
            continue
        if name in TRAILING:
            shown += [word] + words
            break
        if name in VALUED and "=" not in word and words:
            word += "=" + words.pop(0)
        shown.append(word)
    if refused:
        return refuse(cmd, refused)
    return (" zsh 는 따옴표 없는 변수($P)를 낱말로 나누지 않아 옵션과 그 뒤의 값이 인자 하나로 들어온다. 배열로 넘긴다: "
            'P=(%s); job.py %s ... "${P[@]}"' % (shlex.join(shown), cmd))


def parse(cmd, args):
    """옵션 판정은 모든 명령이 여기 한 곳에서 한다. (값 인자, 옵션들, --paths·--patch 뒤의 경로 또는 None)을 돌려준다.
    맨 처음 나온 -- 뒤의 인자는 모두 값이다. -- 로 시작하는 한 단어나 그 명령의 옵션 이름으로 시작하는 글을
    제목, 요약, 이유로 넣는 자리다."""
    end = args.index("--") if "--" in args else len(args)
    head, tail = args[:end], args[end + 1:]
    known = OPTIONS.get(cmd, ())
    unknown = [a for a in head if OPTION.fullmatch(a) and a not in known
               and not (a.split("=", 1)[0] in VALUED and a.split("=", 1)[0] in known)]
    if unknown:
        sys.exit("모르는 옵션: %s\n%s" % (", ".join(unknown), usage(cmd)))
    paths = None
    trail = next((o for o in TRAILING if o in head), None)
    if trail:
        i = head.index(trail)
        head, paths = head[:i], head[i + 1:]
        if trail in paths:
            sys.exit("%s 는 한 번만 쓴다\n%s" % (trail, usage(cmd)))
    options = [a for a in head if OPTION.fullmatch(a)]
    values = [a for a in head if a not in options] + tail
    clump = next((a for a in head if a not in options and clumped(cmd, a)), None)
    if clump:
        hint = clump_hint(cmd, clump)
        sys.exit("%s: %s.%s\n값으로 넣으려는 글이면 -- 뒤에 둔다. 그 뒤의 인자는 모두 값이다: job.py %s ... -- %s\n%s" % (
            "옵션과 값이 인자 하나로 들어왔다" if hint else "옵션 이름으로 시작하는 글이 옵션으로 읽혔다", clump, hint, cmd,
            shlex.quote(clump), usage(cmd)))
    if cmd == "start" and any(a.startswith("--base=") and not a[len("--base="):].strip() for a in head):
        sys.exit(NO_BASE)  # 공백만 든 값(--base="  ")은 옵션 꼴이 아니라 값 인자로 읽힌다
    extra = values[MOST[cmd]:] if cmd in MOST else []
    if extra:
        # 남는 인자가 모두 띄어쓰기가 든 인자면 이미 하나씩 들어왔으니 따옴표로 묶으라고 하지 않는다(낱말 하나가 섞였으면
        # 따옴표 없이 나뉜 값이다). -- 앞에서 넘친 인자가 -- 로 시작하면 그 명령이 받지 않는 옵션이다(받는 옵션이면 clumped 가
        # 먼저 거부했다). -- 뒤의 인자는 값으로 준 글이다
        # 값을 받지 않는 명령(green 등)에는 묶을 값이 없다. 끝 공백이 붙은 받는 옵션("--pr-only ")은 받지 않는 옵션이 아니다
        spaced = all(len(a.split()) > 1 for a in extra) or not MOST[cmd]
        own = values[MOST[cmd]:len(values) - len(tail)]
        names = [a.split()[0].split("=", 1)[0] for a in own if a.startswith("--")]
        sys.exit("받는 값은 %d개까지다. 남는 인자: %s. %s%s\n%s" % (
            MOST[cmd], ", ".join(extra), "남는 인자를 빼거나 앞의 값과 합친다." if spaced else "띄어쓰기가 든 값은 따옴표로 묶어 하나로 준다.",
            refuse(cmd, [n for n in names if n not in OPTIONS.get(cmd, ())]), usage(cmd)))
    return values, options, paths


def repo_paths(cwd, paths):
    """--paths 의 경로를 레포 기준으로 바꾼다. 늘 「안 바뀜」으로 읽힐 경로와, 찍는 지금 커밋과 다른 경로는 받지 않는다."""
    if paths is None:
        return []
    if not paths:
        sys.exit("--paths 뒤에 경로가 없다")
    top, out = top_dir(cwd), []
    for p in paths:
        # 링크면 링크 자체와 링크가 가리키는 자리를 둘 다 적는다. 가리키는 곳이 바뀌는 것도, 그곳의 내용이 바뀌는 것도 변경이다
        real = os.path.relpath(os.path.realpath(os.path.join(cwd, p)), top)
        full = os.path.normpath(os.path.join(cwd, p))
        rel = os.path.relpath(os.path.join(os.path.realpath(os.path.dirname(full)), os.path.basename(full)), top)
        if any(r == ".." or r.startswith(".." + os.sep) for r in (real, rel)):
            sys.exit("레포 밖의 경로다: " + p)
        if "." in (rel, real) or not os.path.exists(os.path.join(top, rel)):
            sys.exit("없는 경로다(레포 전체는 받지 않는다): " + p)
        for one in dict.fromkeys((rel, real)):
            tracked = subprocess.run(["git", "ls-files", "--", one], cwd=top, capture_output=True, text=True).stdout
            if not tracked.strip():
                sys.exit("git 이 추적하는 파일이 없는 경로다: " + p + ("" if one == rel else " (링크가 가리키는 %s)" % one))
            out.append(one)
    need_clean(cwd, out)
    return out


def need_clean(cwd, rels):
    """레포 기준 경로들에 커밋 전 변경이나 추적하지 않는 파일이 있으면 받지 않는다. 찍은 내용이 지금 커밋과 달라서다."""
    if not rels:
        return
    changed = subprocess.run(["git", "status", "--porcelain", "--untracked-files=all", "--", *rels], cwd=top_dir(cwd), capture_output=True,
                             text=True).stdout
    if changed.strip():
        sys.exit("그 경로에 커밋 전 변경이나 추적하지 않는 파일이 있다. 커밋한 뒤 찍는다\n" + changed.rstrip())


def holds(cwd, record, now):
    """증거나 써 보기 하나가 지금 커밋에서 유효한가. 지금 커밋에서 찍혔거나, 기대는 경로를 적었고 찍은 커밋이
    지금 커밋의 조상이며 그 뒤로 그 경로가 바뀌지 않았을 때다."""
    if record.get("head") == now:
        return True
    if not record.get("paths") or not is_ancestor(cwd, record["head"], now):
        return False
    r = subprocess.run(["git", "diff", "--quiet", record["head"], now, "--", *record["paths"]], cwd=top_dir(cwd))
    return r.returncode == 0


def brief(text):
    """한 줄로 줄인 글. 여러 줄 명령이 빠진 것 목록의 한 항목이나 기록 명령의 한 줄을 여러 줄로 가르지 않게 한다."""
    text = " ".join(text.split())
    return text if len(text) <= 80 else text[:77] + "..."


def name_of(record):
    """낡은 증거나 써 보기, 요약의 증거를 가리킬 짧은 이름. 명령이면 명령, 파일이면 파일 이름(복사본 이름의 해시 대신
    원본 이름)이다."""
    name = (record.get("what") or record.get("cmd")
            or ", ".join(os.path.basename(f) for f in record.get("sources") or record["files"]))
    return "`%s`" % plain(name)


def plain(text):
    """사용자가 넣은 글(기준 이름, 명령, 제목, 이유, 요약)을 확인 줄과 요약에 찍는 꼴. 토큰과 홈 경로를 가린 뒤 한 줄로
    줄인다. 줄인 뒤에 가리면 잘린 토큰과 홈 경로가 가림 꼴에 맞지 않아 앞부분이 세션 화면과 PR 댓글에 남는다.
    fade 가 만든 경로(로그 파일, 작업 폴더)는 절대 경로 그대로 찍으니 여기 넣지 않는다."""
    return brief(redact(mask(text)))


def put(records, new, same):
    """같은 것을 다시 남기면 앞의 것을 그 자리에서 바꾸고, 아니면 끝에 붙인다."""
    for i, old in enumerate(records):
        if all(old.get(k) == new.get(k) for k in same):
            records[i] = new
            return
    records.append(new)


SOURCES = ("review", "ci", "try", "user")  # slip 이 받는 출처. gate, permission, stop 은 훅과 ask --stop 이 스스로 쓴다


def mistakes_path():
    return os.environ.get("FADE_MISTAKES") or os.path.expanduser("~/.claude/fade/mistakes.jsonl")


def under_temp(path):
    """OS 임시 폴더 아래인가. macOS 의 /tmp 와 /var/folders 는 /private 아래를 가리키는 링크라 realpath 로 견준다."""
    real = os.path.realpath(path)
    roots = {os.path.realpath(r) for r in (tempfile.gettempdir(), "/tmp", "/var/folders") if os.path.isdir(r)}
    return any(real == r or real.startswith(r + os.sep) for r in roots)


ISSUE_URL = re.compile(r"https?://(?:www\.)?github\.com/([\w.-]+)/([\w.-]+)/issues/(\d+)(?:#issuecomment-(\d+))?")


def temp_paths(text):
    """글에 든 OS 임시 폴더 경로. 레포 밖 파일은 세션이 끝나면 지워지니 이슈에 남겨도 읽을 수 없다.
    글자 그대로 찾는다(이슈는 다른 기계에서도 읽으니 이 기계에 그 폴더가 있는지는 보지 않는다).
    `repo/tmp`, `https://host/tmp`, `~/tmp` 처럼 앞에 경로 글자가 붙은 것과 `/tmpl` 은 아니다. 한글 조사(`/tmp에`)나
    쌍점(`초안:/tmp`)이 붙은 것은 경로다. 경로는 ASCII 경로 글자까지이고 끝의 구두점은 넣지 않는다."""
    temp = tempfile.gettempdir()
    roots = {"/tmp", "/private/tmp", "/var/folders", "/private/var/folders", temp, os.path.realpath(temp)}
    alts = "|".join(re.escape(r.rstrip("/")) for r in sorted(roots, key=len, reverse=True))
    found = re.findall(r"(?<![A-Za-z0-9_.~/])(?:%s)(?![A-Za-z0-9_-]|\.[A-Za-z0-9_])[A-Za-z0-9_./~+@=,:-]*" % alts, text)
    return [p.rstrip(".,;:!?") for p in found]


def posted_temp_paths(note):
    """proposed 의 글에 든 이슈와 댓글 주소마다 올린 글을 gh 로 읽어 (주소, 임시 경로들)을 낸다. 댓글 주소는 그 댓글만
    읽는다: 「다시 일어남」 댓글을 단 옛 이슈 본문은 이번에 올린 것이 아니다. 읽지 못하면 그 까닭으로 끝낸다."""
    found = []
    for m in ISSUE_URL.finditer(note):
        owner, name, number, comment = m.groups()
        path = "repos/%s/%s/issues/%s" % (owner, name, "comments/" + comment if comment else number)
        try:
            r = subprocess.run(["gh", "api", path], capture_output=True, text=True, timeout=30)
        except (OSError, subprocess.TimeoutExpired) as e:
            sys.exit("%s 를 읽지 못했다: gh 를 부르지 못했다(%s)" % (m.group(0), type(e).__name__))
        body = None
        if r.returncode == 0:
            try:
                body = json.loads(r.stdout).get("body") or ""  # 빈 본문은 null 로 온다
            except (ValueError, AttributeError):
                pass
        if body is None:
            sys.exit("%s 를 읽지 못했다: %s" % (m.group(0), (r.stderr.strip() or r.stdout.strip() or "gh api 실패")))
        paths = temp_paths(body)
        if paths:
            found.append((m.group(0), paths))
    return found


@contextlib.contextmanager
def mistakes_lock(path):
    """실수 기록은 여러 세션(워커, 훅)이 함께 쓴다. 붙이기와 다시 쓰기(pr, mark)가 같은 잠금을 잡아,
    다시 쓰는 사이 붙은 줄을 잃지 않게 한다."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def mistake_rows():
    path = mistakes_path()
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return [row for row in map(loads, f) if isinstance(row, dict)]


def loads(line):
    """실수 기록 한 줄. 손으로 고치다 깨진 줄은 None 이다. 깨진 줄 하나로 slip 과 pr 이 죽지 않게 한다."""
    try:
        return json.loads(line) if line.strip() else None
    except ValueError:
        return None


def mask(text):
    """공개 PR 에도 붙는 글에서 사용자 이름이 든 홈 경로를 줄인다. Claude 가 경로로 만드는 폴더 이름
    (세션 임시 폴더, 세션 기록 폴더)은 영숫자가 아닌 글자를 모두 - 로 바꾼 꼴(-Users-<이름>-)이라 그것도 가린다."""
    home = os.path.expanduser("~").rstrip("/")
    if not home:  # 홈이 / 면 가릴 이름이 없다
        return text
    dashed = re.sub(r"[^A-Za-z0-9]", "-", home)
    # 이름 뒤가 이름에 쓰이는 글자면 다른(더 긴 이름의) 사용자다. 점은 뒤에 글자가 이어질 때만 이름이다(문장 끝 마침표)
    text = re.sub(re.escape(home) + r"(?![A-Za-z0-9_-]|\.[A-Za-z0-9])", "~", text)
    return re.sub(re.escape(dashed) + r"(?![A-Za-z0-9])", "-~", text)


# 토큰으로 보는 꼴 둘: Bearer 뒤에 같은 줄로 붙은 16자 이상의 값, 그리고 eyJ 로 시작하는 JWT(점으로 이은 세 조각까지).
# Bearer 는 문장(Bearer token is missing)을 치지 않게 길이를 보고, JWT 는 낱말 가운데의 eyJ 를 치지 않게 앞 글자를 본다
TOKEN = re.compile(r"(\b(?i:bearer)[ \t]+)[A-Za-z0-9._~+/=-]{16,}|(?<![A-Za-z0-9])eyJ[A-Za-z0-9_-]{10,}(?:\.[A-Za-z0-9_-]*){0,2}")
HIDDEN = "[토큰 가림]"  # 꺾쇠로 싼 표시는 GitHub 댓글의 코드 블록 밖에서 태그로 읽혀 사라진다


def redact(text):
    """fade 가 파일에 쓰거나 내보내는 글에서 토큰을 가린다. 훅(agent_report)도 이 함수로 가린다."""
    return TOKEN.sub(lambda m: (m.group(1) or "") + HIDDEN, text)


def main_checkout(cwd):
    """워크트리는 작업이 끝나면 사라지니, 실수 기록에는 메인 체크아웃 경로를 레포로 남긴다.
    서브모듈의 git 폴더(<바깥>/.git/modules/<이름>)는 core.worktree 가 서브모듈의 작업 폴더를 가리킨다(git 폴더 기준
    상대 경로). 서브모듈의 워크트리에서도 같다. 작업 폴더를 알 수 없으면(bare 레포 등) git 폴더를 돌려준다."""
    r = subprocess.run(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"], cwd=cwd,
                       capture_output=True, text=True)
    common = r.stdout.strip()
    if r.returncode != 0:
        return common
    if os.path.basename(common) == ".git":
        return os.path.dirname(common)
    # --work-tree 를 주지 않으면 git 이 core.worktree 의 폴더로 옮겨 가려다, 그 폴더가 지워졌으면(워크트리만 남은
    # 서브모듈) 죽어 값을 읽지 못한다. --file <공통>/config 는 sparse-checkout 이 옮긴 config.worktree 를 읽지 못한다
    w = subprocess.run(["git", "--git-dir=" + common, "--work-tree=" + common, "config", "core.worktree"], cwd=cwd,
                       capture_output=True, text=True).stdout.strip()
    return os.path.normpath(os.path.join(common, w)) if w else common


def throwaway(cwd):
    """써 보기나 테스트로 만든 버릴 레포인가: OS 임시 폴더 아래이거나, 다른 레포의 git 폴더 안이다.
    써 보기 레포를 `$(git rev-parse --absolute-git-dir)/try-x` 에 만들어 진짜 실수 기록에 쌓인 일이 있다."""
    inside = lambda path: (os.sep + ".git" + os.sep) in os.path.realpath(path) + os.sep
    return under_temp(main_checkout(cwd)) or inside(top_dir(cwd)) or inside(main_checkout(cwd))


def skips_default(cwd):
    """버릴 레포(throwaway)나 써 보기 세션(FADE_TRY_REPO)에서 FADE_MISTAKES 를 정하지 않았으면 기본 실수
    기록에 손대지 않는다. 붙이기(add_mistake)와 채우기(fill_pr)가 이것을 본다. mark 는 전역 기록을 고치는 명령이라
    git 레포 안에서 부를 때만 버릴 레포인지 본다."""
    return not os.environ.get("FADE_MISTAKES") and bool(os.environ.get("FADE_TRY_REPO") or throwaway(cwd))


def add_mistake(cwd, state, source, what):
    """실수 기록에 한 줄을 붙인다. 파일과 폴더가 없으면 만든다. 쓴 파일의 경로를 돌려준다.
    임시 폴더나 다른 레포의 .git 안의 레포에서 FADE_MISTAKES 를 정하지 않았으면 쓰지 않고 None 을 돌려준다. 훅도 이 함수로 쓴다."""
    repo = main_checkout(cwd)
    if skips_default(cwd):
        return None
    row = {"time": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "repo": repo, "branch": branch(cwd),
           "pr": state.get("pr") or "", "source": source, "what": redact(what), "handled": ""}
    path = mistakes_path()
    with mistakes_lock(path), open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
    return path


def own_names(cwd, state):
    """이 작업의 브랜치 이름들: 지금 브랜치, 기록의 앞 이름들, 기록의 branch 칸. branch 칸은 이름을 바꾼 뒤 저장하기 전이면
    옛 이름이다. base 이름은 넣지 않는다(save 가 앞 이름에 남기지 않는 것과 같다)."""
    return {branch(cwd), *state.get("branches", []), *({state.get("branch")} - {None, "", state.get("base")})}


def fill_pr(cwd, state):
    """리뷰 slip 과 승인 창 훅의 줄은 PR 을 열기 전에 찍혀 pr 칸이 빈다. 이 작업(같은 레포, 같은 브랜치,
    작업을 시작한 뒤)의 줄 가운데 pr 이 빈 것에 PR 을 채운다. 같은 브랜치 이름을 다시 쓴 예전 작업의 줄은 건드리지 않는다."""
    path, repo, since = mistakes_path(), main_checkout(cwd), int(state.get("started") or 0)
    names = own_names(cwd, state)
    if skips_default(cwd) or not os.path.exists(path):
        return
    with mistakes_lock(path):
        rewrite(path, lambda lines: fill_lines(lines, state["pr"], repo, names, since))


def rewrite(path, change):
    """잠금을 잡은 채로 부른다. 줄 목록을 change 로 고쳐 바뀌었으면 통째로 바꿔 쓴다."""
    with open(path, encoding="utf-8") as f:
        # splitlines 는 U+2028 같은 글자에서도 끊는다. 기록의 줄은 줄바꿈으로만 나뉜다
        lines = f.read().split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    if change(lines):
        with open(path + ".tmp", "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        os.replace(path + ".tmp", path)


def seconds(stamp):
    """실수 기록의 시각. 시간대 오프셋이 있으면 그것으로 읽는다(다른 시간대에서 찍힌 줄). 없으면 이 컴퓨터의 시간대다."""
    try:
        return datetime.datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%S%z").timestamp()
    except ValueError:
        return time.mktime(time.strptime(stamp[:19], "%Y-%m-%dT%H:%M:%S"))


def fill_lines(lines, pr, repo, names, since):
    changed = False
    for i, line in enumerate(lines):
        row = loads(line)
        if not isinstance(row, dict):
            continue
        try:
            at_ = seconds(row["time"])
        except (KeyError, TypeError, ValueError):
            continue
        if row.get("pr") or row.get("repo") != repo or row.get("branch") not in names or at_ < since:
            continue
        row["pr"] = pr
        lines[i] = json.dumps(row, ensure_ascii=False)
        changed = True
    return changed


def mark(args):
    if len(args) != 2 or not args[1].strip():
        sys.exit(usage("mark"))
    # 고치는 것은 전역 기록이라, 버릴 레포 판정은 git 레포 안에서 부를 때만 한다(hardener 는 레포 밖에서도 부른다)
    if not os.environ.get("FADE_MISTAKES") and (os.environ.get("FADE_TRY_REPO") or
                                                (git_dir(os.getcwd()) and throwaway(os.getcwd()))):
        sys.exit("써 보기 세션이나 임시 폴더, 다른 레포의 .git 안의 레포에서는 FADE_MISTAKES 를 정하지 않으면 "
                 "기본 실수 기록을 고치지 않는다")
    path = mistakes_path()
    if not os.path.exists(path):
        sys.exit("실수 기록에 없는 줄이다: %s (0줄)" % args[0])
    done = []

    def change(lines):
        if not is_number(args[0]) or not 1 <= int(args[0]) <= len(lines):
            sys.exit("실수 기록에 없는 줄이다: %s (%d줄)" % (args[0], len(lines)))
        n = int(args[0]) - 1
        row = loads(lines[n])
        if not isinstance(row, dict):
            sys.exit("실수 기록 %d번 줄은 기록 한 줄(객체)로 읽히지 않는다: %s" % (n + 1, lines[n][:80]))
        row["handled"] = args[1]
        lines[n] = json.dumps(row, ensure_ascii=False)
        done.append("%d: %s" % (n + 1, lines[n]))
        return True

    with mistakes_lock(path):
        rewrite(path, change)
    print(done[0])


def status(state):
    if state["merged"]:
        return "병합됨"
    left = open_questions(state)
    if any(q.get("stop") for q in left):
        return "멈춤(답을 기다리는 질문 %s번)" % ", ".join(str(q["id"]) for q in left)
    if state["scope"] == "pr" and state["pr"]:
        return "PR 까지"
    return "진행 중"


def missing(state, cwd):
    """병합을 막는 빠진 것들. 비어 있으면 병합해도 된다. green 과 리뷰는 지금 커밋 것만 치고,
    증거와 써 보기는 하나하나가 holds() 여야 한다. 유효한 것이 낡은 것을 가리지 않는다."""
    now = head(cwd)
    s = short(now)
    out = []
    for q in open_questions(state):
        text = question_text(cwd, q)
        # 패치 질문에 돌릴 명령이 없으면(다 적용, 지금 내용과 안 맞음) 지금 상태 줄이 다음 길을 알린다. 맞지 않음에서
        # answered 는 거부되니 덧붙이지 않는다
        tail = "" if q.get("patch") and "돌릴 명령: !" not in text else ". 답을 받으면 job.py answered %d \"<답>\" 으로 적는다" % q["id"]
        out.append("답을 받지 못한 질문 %d: %s%s" % (q["id"], text, tail))
    if not state.get("base"):
        out.append("base: 기록에 없다(base 를 받기 전에 시작했거나 시작하지 못한 작업). 계획서의 base 로 job.py start "
                   "\"<제목>\" --base=<브랜치> 를 돌려 적는다. 계획서에 base 가 없으면 짐작하지 말고 ask --stop 으로 묻는다")
    if state["scope"] == "pr":
        out.append("이번 작업은 PR 까지만이다. 병합하지 않는다")
    if not state["no_test"]:
        if not (state["red"] and state["green"]):
            out.append("테스트: 구현 전 실패(red)와 구현 후 통과(green)가 없다. 장치가 없으면 no-test 로 이유를 적는다")
        elif state["green"]["head"] != now or state["green"].get("dirty"):
            out.append("테스트: green 을 마지막 커밋(%s)에서 커밋 전 변경 없이 다시 돌리지 않았다" % s)
    criteria = list(dict.fromkeys(e["criterion"] for e in state["evidence"]))
    if not criteria:
        out.append("증거: 완료 기준에 붙인 로그나 스크린샷이 없다")
    stale = "%s. 찍은 뒤 기대는 경로가 바뀌었거나, 경로를 적지 않았는데 커밋이 바뀌었다. 마지막 커밋(%s)에서 같은 %s 다시 남긴다"
    for c in criteria:
        old = [name_of(e) for e in state["evidence"] if e["criterion"] == c and not holds(cwd, e, now)]
        if old:
            out.append("증거: 「%s」의 낡은 증거 " % c + stale % (", ".join(old), s, "명령이나 파일로"))
    if not state["try_na"]:
        old = [name_of(t) for t in state["tried"] if not holds(cwd, t, now)]
        if not state["tried"]:
            out.append("직접 써 보기: 기록이 없다. 써 볼 것이 없는 작업이면 try-na, 써 볼 수 없으면 사람에게 써 봐 달라고 "
                       "ask --stop 으로 묻고 답을 tried --from=<질문 번호> 로 남긴다")
        elif old:
            out.append("직접 써 보기: 낡은 기록 " + stale % (", ".join(old), s, "글로") + ". 더 하지 않을 것은 drop --tried 로 지운다")
    door = state.get("door")
    if not door:
        out.append("되돌릴 수 있는가: 기록이 없다. job.py door one-way|two-way \"<이유와 영향 범위>\" 로 남긴다")
    review = state.get("review")
    if not review:
        out.append("리뷰: 기록이 없다. 코드 리뷰를 돌리고 job.py review <남은 막는 지적 수> <요약> [--spec] 으로 남긴다")
    elif review["head"] != now or review.get("dirty"):
        out.append("리뷰: 마지막 커밋(%s)에서 커밋 전 변경 없이 다시 하지 않았다" % s)
    elif review["left"]:
        out.append("리뷰: 남은 막는 지적 %d개" % review["left"])
    if not state["proposed"] and not is_fade(cwd):
        out.append("검사 제안: 기록이 없다. PR 을 올린 뒤 `fade:hardener` 를 띄워 늦게 잡힌 것을 앞에서 잡을 검사를 받고 "
                   "job.py proposed <제안 수> \"<요약이나 남긴 이슈 주소>\" 로 남긴다. 띄울 수 없으면 ask --stop 으로 묻는다")
    return out


def is_fade(cwd):
    """이 레포가 fade 플러그인 자신인가. fade 가 스스로 돌린 hardener 의 제안으로 자기를 고치지 않게, 여기서는 요구하지 않는다."""
    try:
        with open(os.path.join(top_dir(cwd), ".claude-plugin", "plugin.json"), encoding="utf-8") as f:
            return json.load(f).get("name") == "fade"
    except (OSError, ValueError, AttributeError):
        return False


GITHUB = re.compile(r"github\.com[:/]([^/]+)/([^/]+?)(?:\.git)?/?$")


def other_prs(cwd, base, mine, pr):
    """origin/<base>..HEAD 의 커밋 가운데 이 작업이 아닌 PR 에 든 것. base 는 기록의 base 다. fetch 하지 않는다.
    (origin/<base>, [(커밋, PR 주소)], 판정 못 한 이유) 를 돌려준다.
    이 작업의 PR 은 head.ref 가 mine(지금 브랜치와 앞 이름들)에 들거나 주소가 pr 과 같은 것이다. base.ref 가 mine 에 드는
    PR 은 이 브랜치 위에 쌓인 것이라 치지 않는다. 닫혔거나 병합된 PR 도 다른 PR 이다. 아직 push 하지 않은 커밋은 GitHub 이 422 로 답하니 PR 이 없는 커밋이다."""
    url = subprocess.run(["git", "remote", "get-url", "origin"], cwd=cwd, capture_output=True, text=True)
    if url.returncode != 0:
        return None, [], "원격 origin 이 없다"
    repo = GITHUB.search(url.stdout.strip())
    if not repo:
        return None, [], "origin 이 GitHub 레포가 아니다: " + url.stdout.strip()
    base = "origin/" + base
    if not has_ref(cwd, "refs/remotes/" + base):
        return base, [], base + " 이 없다"
    shas = subprocess.run(["git", "rev-list", base + "..HEAD"], cwd=cwd, capture_output=True, text=True)
    if shas.returncode != 0:
        return base, [], "git rev-list %s..HEAD 실패: %s" % (base, shas.stderr.strip())
    found = []
    for sha in shas.stdout.split():
        try:
            r = subprocess.run(["gh", "api", "repos/%s/%s/commits/%s/pulls" % (repo.group(1), repo.group(2), sha)],
                               cwd=cwd, capture_output=True, text=True, timeout=30)
        except (OSError, subprocess.TimeoutExpired) as e:
            return base, found, "gh 를 부르지 못했다(%s)" % type(e).__name__
        if r.returncode != 0:
            if "HTTP 422" in r.stderr:
                continue
            return base, found, "gh api 실패: " + (r.stderr.strip().split("\n") or [""])[-1]
        try:
            prs = json.loads(r.stdout)
            # 이 브랜치 위에 쌓인 PR(base 가 이 브랜치)도 이 커밋을 담지만, 쌓은 쪽은 그 PR 이다
            others = [p["html_url"] for p in prs if p["head"]["ref"] not in mine and p["html_url"] != pr
                      and (p.get("base") or {}).get("ref") not in mine - {base[len("origin/"):]}]
        except (ValueError, TypeError, KeyError) as e:
            return base, found, "gh api 의 답을 읽지 못했다(%s)" % type(e).__name__
        if others:
            found.append((sha, others[0]))
    return base, found, None


def stacked(cwd, base, mine, pr):
    """다른 PR 위에 쌓은 브랜치면 (막는 글, origin/<base>) 를 돌려준다. 판정하지 못하면 stderr 에 알림 한 줄만 남기고 막지 않는다."""
    base, found, unknown = other_prs(cwd, base, mine, pr)
    if unknown:
        print("다른 PR 위에 쌓은 브랜치인지 판정 못 함(%s). 막지 않는다" % unknown, file=sys.stderr)
    if not found:
        return None
    urls = {}
    for sha, url in found:
        urls.setdefault(url, []).append(short(sha))
    return ("base 위로 옮겨야 한다: %s..HEAD 에 이 작업이 아닌 PR 의 커밋이 있다(%s). 그 PR 이 squash 로 병합되면 "
            "(이미 병합됐어도) 이 PR 이 base 와 충돌한다"
            % (base, ", ".join("%s 의 커밋 %d개: %s" % (url, len(s), " ".join(s[:3]) + (" …" if len(s) > 3 else ""))
                               for url, s in urls.items())), base)


def pr_base(cwd, pr):
    """PR 의 대상 브랜치(baseRefName). (값, None) 이나 읽지 못했으면 (None, 이유)."""
    try:
        r = subprocess.run(["gh", "pr", "view", pr, "--json", "baseRefName", "-q", ".baseRefName"], cwd=cwd,
                           capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as e:
        return None, "gh 를 부르지 못했다(%s)" % type(e).__name__
    if r.returncode != 0 or not r.stdout.strip():
        return None, "gh pr view 실패: " + ((r.stderr.strip().split("\n") or [""])[-1] or "빈 답")
    return r.stdout.strip(), None


def file_lines(files):
    out = []
    for f in files:
        out.append("    - " + f)
        if f.endswith(".log") and os.path.isfile(f):
            with open(f, encoding="utf-8", errors="replace") as fh:
                out += ["", "      ```text"] + ["      " + line for line in fh.read().rstrip("\n").split("\n")] + ["      ```", ""]
    return out


def taken(record):
    """기록 명령의 한 줄에 붙이는, 찍은 커밋과 기대는 경로 수."""
    return "커밋 %s%s" % (at(record), ", 기대는 경로 %d개" % len(record["paths"]) if record.get("paths") else "")


def commits(records):
    return ", ".join(dict.fromkeys(at(r) for r in records if r.get("head"))) or "모름"


def detail(record):
    """기록 전문에서 증거나 써 보기 하나에 붙이는 괄호들."""
    return ((" (명령 `%s`, 종료 코드 %d)" % (record["cmd"], record["code"]) if record.get("cmd") else "")
            + (" (커밋 %s)" % at(record) if record.get("head") else "")
            + (" (기대는 경로 %s)" % ", ".join(record["paths"]) if record.get("paths") else ""))


def open_questions(state):
    return [q for q in state.get("questions", []) if q["answer"] is None and not q.get("closed")]


def show(state, cwd, full=False):
    questions = state.get("questions", [])
    open_ = ["%d. %s" % (q["id"], question_text(cwd, q)) for q in open_questions(state)]
    lines = ["상태: " + status(state)]
    if open_:
        lines += ["답을 받지 못한 질문 (보고의 첫 줄인 기록 주소 다음에 번호째 다시 적는다):"] + open_
    lines += ["", "## 작업 기록 (fade job)", "", "- 작업: " + state["title"],
              "- 범위: " + ("PR 까지" if state["scope"] == "pr" else "병합까지"), "- base: " + (state.get("base") or "기록에 없다")]
    for q in questions:
        if q["answer"] is not None:
            mark_ = " (패치 적용 확인)" if q.get("applied") else " (패치 적용하지 않음)" if q.get("declined") else ""
            lines.append("- 물은 것: %d. %s → %s%s" % (q["id"], question_text(cwd, q), q["answer"], mark_))
        elif q.get("closed"):
            lines.append("- 닫은 질문: %d. %s → %s" % (q["id"], question_text(cwd, q), q["closed"]))
    if state["no_test"]:
        lines.append("- 테스트: 없음 — " + state["no_test"])
    for old in state.get("red_history", []):
        lines.append("- 앞서 기록한 실패(red, %s): `%s` → 종료 코드 %d" % (red_where(old), old["cmd"], old["code"]))
        lines += fenced(old.get("tail", "")) if full and old.get("tail") else []
    if state["red"]:
        lines.append("- 구현 전 실패(red, %s): `%s` → 종료 코드 %d" % (red_where(state["red"]), state["red"]["cmd"],
                                                                     state["red"]["code"]))
        lines += fenced(state["red"].get("tail", "")) if full and state["red"].get("tail") else []
    if state["green"]:
        lines.append("- 구현 후 통과(green, %s): `%s`" % (at(state["green"]), state["red"]["cmd"]))
    if state["evidence"]:
        lines.append("- 증거:")
        for e in state["evidence"] if full else []:
            lines.append("  - " + e["criterion"] + detail(e))
            lines += file_lines(e["files"])
        for c in [] if full else dict.fromkeys(e["criterion"] for e in state["evidence"]):
            group = [e for e in state["evidence"] if e["criterion"] == c]
            codes = ", ".join(dict.fromkeys(str(e["code"]) for e in group if e.get("cmd")))
            failed_first = sorted(group, key=lambda e: not (e.get("cmd") and e["code"]))  # 실패가 「외 N개」에 숨지 않게
            names = ", ".join(name_of(e) for e in failed_first[:SHOWN]) + (" 외 %d개" % (len(group) - SHOWN) if len(group) > SHOWN else "")
            lines.append("  - %s — %s (증거 %d개%s, 커밋 %s)" % (c, names, len(group), ", 종료 코드 " + codes if codes else "",
                                                          commits(group)))
    if state["tried"]:
        lines.append("- 직접 써 보기:")
        for t in state["tried"]:
            asked = " (질문 %d번의 답)" % t["from"] if t.get("from") else ""
            lines.append("  - " + t["what"] + asked + (detail(t) if full else " (커밋 %s)" % commits([t])))
            lines += file_lines(t["files"]) if full else []
    if state["try_na"]:
        lines.append("- 직접 써 보기: 해당 없음 — " + state["try_na"])
    door = state.get("door")
    if door:
        lines.append("- 되돌릴 수 있는가: %s — %s" % ("한쪽 문" if door["kind"] == "one-way" else "양쪽 문", door["why"]))
    skipped = (state.get("review_files") or {}).get("excluded")
    if skipped:
        lines.append("- 리뷰에서 뺀 파일(base 의 .gitattributes 표시): " + ", ".join(excluded_text(skipped)))
    review = state.get("review")
    if review:
        lines.append("- 리뷰(%s%s): 남은 막는 지적 %d개%s%s" % (
            at(review), ", 사소한 지적을 모아 고친 커밋의 버그 축" if review.get("minor") else
            ", 명세 리뷰어도 봄" if review.get("spec") else "", review["left"],
            ", 뺀 막는 지적 %d개" % review["dropped"] if review.get("dropped") else "",
            " — " + review["note"] if review["note"] else ""))
    if state["pr"]:
        lines.append("- PR: " + state["pr"])
    if state["proposed"]:
        lines.append("- 검사 제안: %d개 — %s" % (state["proposed"]["count"], state["proposed"]["note"]))
    if state["merged"]:
        lines.append("- 병합: " + state["merged"]["commit"] + (" · " + state["merged"]["ci"] if state["merged"]["ci"] else ""))
    return redact(mask("\n".join(lines)))  # 기록에 적힌 명령 글과 작업 폴더의 로그는 여기서 처음 가려진다


# hooks: 워커를 띄우기 전에 그 작업이 대상 레포의 확인 요구(PreToolUse 훅의 ask·deny, permissions.ask·deny)에 걸리는가.
# 형식은 Claude Code 문서(hooks, permissions)를 따른다.
HOOK_TIMEOUT = 60  # 훅에 timeout 이 없을 때 기다리는 초. Claude Code 의 기본(600초)보다 짧게 끊고 훅 실패로 알린다
PROBE = "fade-hooks-probe"  # 경로가 폴더일 때 그 안에 있다고 치는 가짜 파일
TOOL_NAMES = re.compile(r"[A-Za-z0-9_\- ,|]*")  # matcher 가 이 글자뿐이면 도구 이름 목록이다(정확히 맞춘다)
RULE = re.compile(r"(\w+)(?:\((.*)\))?$")


def rule_tools(kind, name, spec):
    """규칙이 걸리는 편집 도구들. Edit 규칙은 파일을 고치는 도구 모두에 걸리고, Read deny 는 같은 경로의 편집도 막는다.
    Write(path) 는 경로에 맞추지 않지만, 괄호 없는 Write 는 Write 도구 전부다."""
    if name == "Edit" or (name == "Read" and kind == "deny"):
        return ("Edit", "Write")
    return ("Write",) if name == "Write" and spec is None else ()


def matcher_hits(matcher, tool):
    if matcher in (None, "", "*"):
        return True
    if TOOL_NAMES.fullmatch(matcher):
        return tool in [n.strip() for n in re.split(r"[|,]", matcher)]
    return re.search(matcher, tool) is not None


def glob_re(pattern):
    """gitignore 식 글롭을 정규식으로: ** 는 / 를 넘고, * 와 ? 는 넘지 않는다."""
    out, i = "", 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out, i = out + "(?:.*/)?", i + 3
        elif pattern.startswith("**", i):
            out, i = out + ".*", i + 2
        else:
            out += {"*": "[^/]*", "?": "[^/]"}.get(pattern[i], re.escape(pattern[i]))
            i += 1
    return out


def rule_hits(spec, path, repo, base):
    """규칙의 괄호 안(spec)이 편집할 절대 경로에 맞는가. // 는 절대 경로, ~/ 는 홈, / 는 설정의 기준 폴더(base),
    그 밖은 레포 아래 어느 깊이에서든이다. 폴더에 맞으면 그 안의 파일에도 맞는다."""
    if spec is None or spec in ("*", "**"):
        return True
    spec = spec.rstrip("/")
    if spec.startswith("//"):
        full = spec[1:]
    elif spec.startswith("~/"):
        full = os.path.join(os.path.expanduser("~"), spec[2:])
    elif spec.startswith("/"):
        full = base + spec
    else:
        rel = os.path.relpath(path, repo)
        spec = spec[2:] if spec.startswith("./") else spec
        return not rel.startswith("..") and re.fullmatch("(?:.*/)?" + glob_re(spec) + "(?:/.*)?", rel) is not None
    return re.fullmatch(glob_re(full) + "(?:/.*)?", path) is not None


def run_hook(command, timeout, repo, payload):
    """훅 명령을 돌린 판정: (ask|deny|훅 실패, 이유) 또는 None(통과)."""
    p = subprocess.Popen(command, shell=True, cwd=repo, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, text=True, errors="replace", start_new_session=True,
                         env=dict(os.environ, CLAUDE_PROJECT_DIR=repo))
    try:
        out, err = p.communicate(json.dumps(payload), timeout=timeout)
    except subprocess.TimeoutExpired:
        os.killpg(p.pid, signal.SIGKILL)  # 셸이 띄운 자식까지 죽여야 파이프가 닫힌다
        p.communicate()
        return "훅 실패", "%s초 안에 끝나지 않았다" % timeout
    if p.returncode == 2:
        return "deny", err.strip() or "종료 코드 2"
    if p.returncode != 0:
        return "훅 실패", "종료 코드 %d %s" % (p.returncode, err.strip()[-300:])
    if not out.strip().startswith("{"):
        return None  # 빈 출력이나 JSON 이 아닌 글은 결정이 없다
    try:
        data = json.loads(out)
    except ValueError:
        return "훅 실패", "읽을 수 없는 JSON: " + out.strip()[:200]
    decision = (data.get("hookSpecificOutput") or {}).get("permissionDecision")
    if decision in ("ask", "deny"):
        return decision, (data["hookSpecificOutput"].get("permissionDecisionReason") or "")
    if data.get("decision") == "block":  # 옛 형식. 아직 deny 로 받는다
        return "deny", data.get("reason") or ""
    return None


def settings_check(settings, file, base, repo, targets, note):
    """설정 파일 하나의 permissions.ask·deny 규칙과 PreToolUse 훅을 경로마다 견줘 note 로 적는다."""
    for kind in ("ask", "deny"):
        for rule in (settings.get("permissions") or {}).get(kind) or []:
            m = RULE.match(rule.strip())
            tools = rule_tools(kind, m.group(1), m.group(2)) if m else ()
            for shown, path in targets:
                if tools and rule_hits(m.group(2), path, repo, base):
                    for tool in tools:
                        note(kind, shown, tool, "%s permissions.%s `%s`" % (file, kind, rule), "")
    for group in (settings.get("hooks") or {}).get("PreToolUse") or []:
        for tool in ("Edit", "Write"):
            try:
                hit = matcher_hits(group.get("matcher"), tool)
            except re.error as e:
                note("훅 실패", "-", tool, file, "읽을 수 없는 matcher `%s`: %s" % (group.get("matcher"), e))
                continue
            if not hit:
                continue
            for h in group.get("hooks") or []:
                where_ = "%s PreToolUse 훅 `%s`" % (file, h.get("command") or h.get("type"))
                for shown, path in targets:
                    if h.get("type") != "command":
                        note("훅 실패", shown, tool, where_, "type 이 %s 인 훅은 이 검사가 돌리지 못한다" % h.get("type"))
                        continue
                    tool_input = ({"file_path": path, "old_string": "", "new_string": "", "replace_all": False}
                                  if tool == "Edit" else {"file_path": path, "content": ""})
                    payload = {"session_id": "fade-hooks-check", "transcript_path": "", "cwd": repo,
                               "permission_mode": "default", "hook_event_name": "PreToolUse", "tool_name": tool,
                               "tool_input": tool_input, "tool_use_id": "fade-hooks-check"}
                    verdict = run_hook(h["command"], h.get("timeout") or HOOK_TIMEOUT, repo, payload)
                    if verdict:
                        note(verdict[0], shown, tool, where_, verdict[1])


def hooks_check(args):
    if len(args) < 2:
        print("레포와 고칠 경로를 하나 이상 준다\n" + usage("hooks"))
        sys.exit(2)
    repo = os.path.abspath(args[0])
    if not os.path.isdir(repo):
        print("레포 폴더가 없다: " + repo)
        sys.exit(2)
    home = os.path.expanduser("~")
    sources = [(os.path.join(repo, ".claude", "settings.json"), repo),
               (os.path.join(repo, ".claude", "settings.local.json"), repo),
               (os.path.join(home, ".claude", "settings.json"), os.path.join(home, ".claude"))]
    found, read = {}, []  # (판정, 경로, 출처, 이유) → 도구들

    def note(verdict, shown, tool, where_, why):
        found.setdefault((verdict, shown, where_, " ".join(why.split())), []).append(tool)

    targets = []
    for shown in args[1:]:
        path = os.path.normpath(os.path.join(repo, shown))
        targets.append((shown, os.path.join(path, PROBE) if os.path.isdir(path) or shown.endswith("/") else path))
    for file, base in sources:
        if not os.path.isfile(file):
            continue
        read.append(file)
        try:
            with open(file, encoding="utf-8") as f:
                settings_check(json.load(f), file, base, repo, targets, note)
        except Exception as e:  # 예외로 죽으면 종료 코드 1 이 「걸림」과 겹친다. 그 설정을 판정하지 못한 것으로 적는다
            note("훅 실패", "-", "-", file, "설정을 읽지 못했다(%s: %s)" % (type(e).__name__, e))
    print("본 설정: %s. 켜진 플러그인의 hooks.json 은 보지 않았다" % (", ".join(read) or "없음"))
    for (verdict, shown, where_, why), tools in found.items():
        print("%s: %s (%s) — %s%s" % (verdict, shown, ", ".join(dict.fromkeys(tools)), where_, ": " + why if why else ""))
    verdicts = {k[0] for k in found}
    if "훅 실패" in verdicts:
        print("결과: 훅 실패 — 판정하지 못한 것이 있다. 워커를 띄우지 않고 사용자에게 알린다")
        sys.exit(2)
    if verdicts:
        print("결과: 걸림 — ask·deny 가 나오는 경로가 있다. job 기록이 있는 워크트리에서는 승인 창이 거부되니, 띄우면 이 자리에서 멈춘다. "
              "ask 만 나온 경로는 워커가 변경을 패치로 넘기고(job.py ask --stop --patch) 사람이 적용해 이어 갈 수 있다. "
              "deny 가 나온 경로는 범위를 바꿔야 한다")
        sys.exit(1)
    print("결과: 통과 — 걸리는 경로가 없다")
    sys.exit(0)


# bug.patch 를 조각으로 나누는 크기(UTF-8 바이트). Bash 도구가 출력을 통째로 보여 주는 한도(약 30000바이트) 아래다.
# 한도는 글자가 아니라 바이트라, 한글이 많으면 글자로 재서는 넘는다
PART_BYTES = 20000


def changed(cwd, *revs):
    r = subprocess.run(["git", "diff", "--name-only", "-z", "--no-renames", *revs], cwd=cwd, capture_output=True, text=True)
    return {n for n in r.stdout.split("\0") if n}


def patch_file(header):
    """`diff --git a/<옛 경로> b/<새 경로>` 머리의 새 경로. 리뷰 훅도 이것으로 bug.patch 의 줄이 든 파일을 가른다."""
    rest = header[len("diff --git "):]
    if rest.endswith('"') and ' "b/' in rest:  # git 이 따옴표로 싼 경로(탭, 따옴표, 백슬래시가 든 이름)
        quoted = rest[rest.rindex(' "b/') + 2:-1]
        return codecs.escape_decode(quoted.encode("utf-8"))[0].decode("utf-8", "replace")[len("b/"):]
    return rest.split(" b/", 1)[1] if " b/" in rest else rest


def unreviewed(cwd, names, source):
    """레포가 .gitattributes 로 읽을 대상이 아니라고 표시한 파일: linguist-generated(GitHub 가 diff 에서 접는 생성 파일),
    -diff 와 binary(git 이 글로 비교하지 않는 파일). 표시는 source(base)의 .gitattributes 에서 읽는다.
    fade 는 파일 이름이나 확장자 목록을 갖지 않는다. 표시가 없으면 빼지 않는다. 읽지 못하면 git 의 오류 글을 돌려준다."""
    if not names:
        return {}
    r = subprocess.run(["git", "check-attr", "-z", "--source=" + source, "--stdin", "linguist-generated", "diff", "binary"],
                       cwd=cwd, input="\0".join(sorted(names)) + "\0", capture_output=True, text=True)
    if r.returncode != 0:
        return r.stderr.strip() or "git check-attr 가 종료 코드 %d 로 끝났다" % r.returncode
    out, marked = r.stdout.split("\0"), {}
    for path, attr, value in zip(out[0::3], out[1::3], out[2::3]):
        mark = {("linguist-generated", "set"): "linguist-generated", ("linguist-generated", "true"): "linguist-generated",
                ("diff", "unset"): "-diff", ("binary", "set"): "binary"}.get((attr, value))
        if mark:
            marked.setdefault(path, []).append(mark)
    for path in [p for p, marks in marked.items() if "binary" in marks and "-diff" in marks]:  # binary 는 -diff 를 품는다
        marked[path].remove("-diff")
    return marked


def line_counts(cwd, revs, paths):
    """뺀 파일마다 더한 줄 + 뺀 줄. numstat 은 -diff 로 표시된 글 파일을 -a 로도 세지 않아, -a 로 만든 diff 본문을
    센다. 이름 바꿈은 따지지 않아(--no-renames) 경로로 맞춘다."""
    if not paths:
        return {}
    # 경로를 인자로 넘기면 뺄 파일이 아주 많을 때 인자 한도를 넘는다. 전체를 만들고 그 파일만 센다
    r = subprocess.run(["git", *DIFF_CONFIG, "diff", *DIFF_OPTIONS, "-a", *revs, "--"], cwd=cwd,
                       capture_output=True, text=True, errors="replace")
    if r.returncode != 0:
        return {}  # 줄 수 없이 이름과 표시만 알린다
    wanted = set(paths)
    counts, name = {}, None
    for line in r.stdout.split("\n"):
        if line.startswith("diff --git "):
            name = patch_file(line)
            name = name if name in wanted else None
            if name:
                counts.setdefault(name, 0)
        elif name and line[:1] in ("+", "-") and not line.startswith(("+++ ", "--- ")):
            counts[name] += 1
    return counts


# 리뷰용 diff 는 사용자의 git 설정에 흔들리지 않게 만든다. 이름 바꿈을 끄는 것은 경로로 거르기 때문이다(켜 두면 표시된
# 폴더로 옮긴 파일의 지움이나 빼낸 파일의 새 내용이 새 경로 하나로 걸러져 빠진다)
DIFF_CONFIG = ["-c", "core.quotePath=false", "-c", "diff.noprefix=false", "-c", "diff.mnemonicPrefix=false"]
DIFF_OPTIONS = ["--no-renames", "--src-prefix=a/", "--dst-prefix=b/"]


def review_diff(top, base, revs, skip):
    """리뷰용 diff. git 도 base 의 .gitattributes 로 만든다(브랜치가 더한 -diff, binary 로 내용을 숨기지 못하게).
    뺄 파일은 만든 뒤 걸러 낸다. 경로를 인자로 넘기면 아주 많을 때 인자 한도를 넘는다. (diff, 알림)."""
    note = ""
    cmd = ["git", *DIFF_CONFIG, "--attr-source=" + base, "diff", *DIFF_OPTIONS, *revs, "--"]
    r = subprocess.run(cmd, cwd=top, capture_output=True, text=True, errors="replace")
    if r.returncode != 0 and "attr-source" in r.stderr:
        note = ("이 git 은 --attr-source 를 몰라(git 2.42 전) diff 를 작업 트리의 .gitattributes 로 만들었다. 이 브랜치가 "
                ".gitattributes 에 더한 -diff·binary 표시로 그 파일의 내용이 bug.patch 에서 숨겨질 수 있다")
        cmd.remove("--attr-source=" + base)
        r = subprocess.run(cmd, cwd=top, capture_output=True, text=True, errors="replace")
    if r.returncode != 0:
        sys.exit("리뷰용 diff 를 만들지 못했다: " + r.stderr.strip())
    chunks = re.split(r"(?m)^(?=diff --git )", r.stdout)
    return "".join(c for c in chunks if not (c.startswith("diff --git ") and
                                              patch_file(c.split("\n", 1)[0]) in skip)), note


def split_patch(text):
    """bug.patch 를 파일 경계에서 나눠 조각마다 PART_BYTES 를 넘지 않게 묶는다. 한 파일이 그보다 크면 그 파일 하나가 한 조각이다."""
    files, parts = re.split(r"(?m)^(?=diff --git )", text), []
    for chunk in (f for f in files if f):
        if parts and len((parts[-1] + chunk).encode("utf-8")) <= PART_BYTES:
            parts[-1] += chunk
        else:
            parts.append(chunk)
    return parts


def base_refs(cwd, base, recorded):
    """merge 한 부모가 base 쪽인지 가를 base 들: review-files 의 인자(낡은 로컬 브랜치일 수 있다)와 기록된 base 의
    origin/<base>, 로컬 브랜치 가운데 있는 것."""
    refs = ([base] if base else []) + (["refs/remotes/origin/" + recorded, "refs/heads/" + recorded] if recorded else [])
    return [r for r in refs if has_ref(cwd, r)]


def merged_start(cwd, since, refs):
    """다시 하는 리뷰의 diff 가 시작할 곳. since(앞서 본 커밋) 뒤 이 브랜치의 첫 부모 줄에 있는 merge 커밋들이 들인 부모
    가운데 base 쪽(refs 어느 하나의 조상)이고 since 에 아직 없던 것의 가장 새 것(조상 관계로 고른다)을 since 에 합친 트리다.
    그 트리와 HEAD 의 차이에는 base 쪽 변경이 없고, 이 작업이 고친 것과 충돌을 푼 부분만 남는다. 충돌이 나면 merge-tree 가
    충돌 표시째 쓴 트리라, 푼 줄은 더한 줄로, 충돌 표시는 지운 줄로 나온다. 표시 방식은 사용자 설정(diff3 등)에 흔들리지
    않게 merge 로 고정한다. modify/delete 충돌로 트리에 남은 파일도 그대로 견준다(HEAD 에서 지웠으면 지운 파일로 나온다).
    트리에 남은 판 그대로 풀어 diff 에서 사라진 충돌 파일은 부르는 쪽이 앞서 본 커밋이나 base 쪽 부모와의 차이로 담는다
    (hidden_conflicts).
    base 가 아닌 브랜치를 merge 한 커밋은 치지 않는다. merge 한 origin/<base> 의 끝이 아니라 merge 가 들인 부모를 쓰는 것은
    merge 뒤에 base 가 더 나아가도 그 사이 변경이 지운 줄로 들지 않게 하려는 것이다.
    (시작할 곳, 합친 base 쪽 부모, 알림, 충돌한 파일들). base 쪽 merge 가 없으면 (since, None, "", []). merge-tree 로 합치지
    못하면(git 2.38 전은 --write-tree 를 모른다) (None, 부모, 알림, []) 이라, 부르는 쪽이 base 와의 전체를 담는다."""
    r = subprocess.run(["git", "rev-list", "--first-parent", "--merges", "--parents", since + "..HEAD"], cwd=cwd,
                       capture_output=True, text=True)
    found = []
    for line in r.stdout.split("\n"):
        for parent in line.split()[2:]:  # merge 커밋, 첫 부모(이 브랜치), 그 뒤가 merge 가 들인 부모들
            if parent not in found and not is_ancestor(cwd, parent, since) \
                    and any(is_ancestor(cwd, parent, ref) for ref in refs):
                found.append(parent)
    if not found:
        return since, None, "", []
    side = max(found, key=lambda c: sum(is_ancestor(cwd, o, c) for o in found))
    m = subprocess.run(["git", "-c", "merge.conflictStyle=merge", "merge-tree", "--write-tree", "-z", since, side],
                       cwd=cwd, capture_output=True, text=True)
    # -z 꼴: 트리 \0, 충돌한 파일마다 「<모드> <객체> <단계>\t<경로>」 \0, 빈 칸 \0, 알림들
    out = m.stdout.split("\0")
    tree = out[0].strip()
    if m.returncode in (0, 1) and re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", tree):  # 1 은 충돌. 첫 칸은 그래도 트리다
        conflicts = []
        for entry in out[1:]:
            if "\t" not in entry:
                break
            path = entry.split("\t", 1)[1]
            if path not in conflicts:
                conflicts.append(path)
        return tree, side, "", conflicts
    why = (m.stderr.strip().split("\n") or [""])[0] or "종료 코드 %d" % m.returncode
    return None, side, ("git merge-tree --write-tree 로 앞서 본 %s 에 merge 한 base 쪽 %s 를 합치지 못해(%s. git 2.38 전은 이 "
                        "옵션이 없다) base 와의 전체를 담았다" % (short(since), short(side), why)), []


def hidden_conflicts(cwd, since, side, rng, conflicts):
    """충돌한 파일 가운데 합친 트리와 HEAD 가 같아 diff 에서 사라진 것과, 그 풀이를 보일 견줄 커밋. 충돌 표시 없이 한쪽 판을
    트리에 남기는 충돌(modify/delete, 바이너리)을 그 판으로 풀면 생긴다. 앞서 본 커밋(since)과 다르면 이 작업이 앞서 본
    것을 되돌린 풀이(이 작업이 지운 파일을 base 판으로 살림)라 since 와 견준다. since 와 같으면 base 쪽 변경을 버린 풀이
    (base 가 지운 파일을 이 작업의 판으로 남김)라 base 쪽 부모(side)와 견준다. 둘 다와 같으면 보일 것이 없다. {경로: 커밋}."""
    if not conflicts:
        return {}
    hidden = set(conflicts) - changed(cwd, *rng)
    mine, theirs = changed(cwd, since, "HEAD"), changed(cwd, side, "HEAD")
    return {p: since if p in mine else side for p in sorted(hidden) if p in mine or p in theirs}


def only_files(patch, paths):
    """diff 에서 paths 의 파일 덩어리만."""
    return "".join(c for c in re.split(r"(?m)^(?=diff --git )", patch)
                   if c.startswith("diff --git ") and patch_file(c.split("\n", 1)[0]) in paths)


def compared_base(cwd, base):
    """review-files 가 견줄 ref. 워커는 워크트리에서 돌고 메인 체크아웃의 로컬 base 브랜치는 거의 갱신되지 않아, 로컬
    브랜치와 견주면 원격 base 에 이미 든 다른 PR 의 파일까지 섞인다. 그래서 받은 것이 브랜치 이름이고 원격 origin 이
    있으면 origin/<base> 를 받아 와 그것과 견준다. 원격 추적 이름(origin/main, upstream/main)과 refs/ 로 시작하는 이름
    (로컬 브랜치를 꼭 쓰려면 refs/heads/<base>)은 받은 그대로, SHA, HEAD~1, 태그, 없는 이름도 받은 그대로 둔다.
    (견줄 ref, 출력에 붙일 이름(받은 그대로면 None), 받아 오지 못한 알림)."""
    as_given = (base, None, "")
    if base.startswith("refs/") or has_ref(cwd, "refs/remotes/" + base):
        return as_given
    remote = "refs/remotes/origin/" + base
    # 브랜치인지는 ref 이름 그대로 가린다. rev-parse 는 refs/heads/main~1 도 main 의 부모로 풀어 식을 브랜치로 잘못 본다
    exact = subprocess.run(["git", "show-ref", "--verify", "-q", "refs/heads/" + base], cwd=cwd).returncode == 0 or \
        subprocess.run(["git", "show-ref", "--verify", "-q", remote], cwd=cwd).returncode == 0
    if not exact:
        return as_given
    if subprocess.run(["git", "remote", "get-url", "origin"], cwd=cwd, capture_output=True).returncode != 0:
        return as_given
    # 병합 훅의 PR 열기 충돌 검사와 같게 받는다. 묻는 창 없이, 시간 제한을 두고, 한 브랜치만 받는 clone 에서도 맞게 refspec 을 적는다
    try:
        fetched = subprocess.run(["git", "fetch", "-q", "origin", "+refs/heads/%s:%s" % (base, remote)], cwd=cwd,
                                 capture_output=True, text=True, timeout=30, env=dict(os.environ, GIT_TERMINAL_PROMPT="0"))
        why = "" if fetched.returncode == 0 else \
            (fetched.stderr.strip().split("\n") or [""])[0] or "종료 코드 %d" % fetched.returncode
    except subprocess.TimeoutExpired:
        why = "30초 안에 끝나지 않았다"
    if has_ref(cwd, remote):
        note = "origin/%s 을 받아 오지 못했다(%s). 이미 있는 origin/%s 과 견준다" % (base, why, base) if why else ""
        return remote, "origin/" + base, note
    return base, None, "origin/%s 을 받아 오지 못했다(%s). 로컬 %s 과 견준다" % (base, why, base)


def review_files(cwd, state, given):
    """리뷰어는 읽기 도구만 있어 작업 폴더 밖을 읽으려면 승인이 필요하고, 데스크톱 앱은 파일 도구로 git 폴더에
    쓰는 것을 막는다. 그래서 워크트리 안에 두되, 안의 .gitignore 가 폴더째 git 에서 빼게 한다.
    명세 리뷰어를 띄울지는 정하지 않는다. 부르는 쪽이 판단하도록 크기와 바뀐 파일만 알린다."""
    refuse_uncommitted(cwd, "review-files 를 다시 돈다")
    top = top_dir(cwd)
    # 이 안에서 base 를 쓰는 곳(diff, 바뀐 파일, .gitattributes 표시, 줄 수, merge 한 base 쪽 부모 판정)은 모두 이 ref 를 쓴다
    base, label, fetch_note = compared_base(top, given)
    # 줄 수도 base 의 표시로 센다(이 브랜치가 더한 -diff 로 줄 수에서 빠지지 않게). 옛 git 이면 작업 트리의 표시로 센다
    numstat = ["git", "-c", "core.quotePath=false", "--attr-source=" + base, "diff", "--numstat", base + "...HEAD", "--"]
    # quotePath=false 라 경로가 날것으로 온다. 줄 수만 세니 UTF-8 이 아닌 이름은 U+FFFD 로 읽는다
    stat = subprocess.run(numstat, cwd=top, capture_output=True, text=True, errors="replace")
    if stat.returncode != 0 and "attr-source" in stat.stderr:
        stat = subprocess.run(numstat[:3] + numstat[4:], cwd=top, capture_output=True, text=True, errors="replace")
    if stat.returncode != 0:
        sys.exit("base 와의 diff 를 만들지 못했다: " + stat.stderr.strip())
    rows = [row.split("\t", 2) for row in stat.stdout.split("\n") if row]
    # 바이너리 파일은 줄 수가 - 로 나온다. 세지 않는다
    added, removed = (sum(int(row[i]) for row in rows if row[i].isdigit()) for i in (0, 1))
    now, review = head(cwd), state.get("review") or {}
    # 고친 부분만 주는 것은 명세 리뷰어가 실제로 본 커밋이 남아 있는 경우뿐이다
    since = review.get("spec_head")
    since = since if since and is_ancestor(cwd, since, now) else None
    # 버그 축은 앞 리뷰(받은 것)가 본 커밋 뒤를, 앞 리뷰가 없거나 그 커밋이 사라졌으면 base 와의 전체를 본다.
    # 앞 리뷰와 같은 커밋이면(리뷰를 다시 남기는 경우) 앞 리뷰의 bug.patch 와 같은 범위다
    last = review.get("bug_from") if review.get("head") == now else review.get("head")
    last = last if last and is_ancestor(cwd, last, now) else None
    # 두 축 모두 앞서 본 커밋 뒤에 base 를 merge 했으면 그 커밋에 merge 가 들인 base 쪽 부모를 합친 트리에서 시작한다
    refs = base_refs(top, base, state.get("base"))
    spec_from, spec_side, spec_note, spec_conflicts = merged_start(top, since, refs) if since else (None, None, "", [])
    bug_from, bug_side, bug_note, bug_conflicts = merged_start(top, last, refs) if last else (None, None, "", [])
    spec_range = [spec_from, "HEAD"] if spec_from else [base + "...HEAD"]
    bug_range = [bug_from, "HEAD"] if bug_from else [base + "...HEAD"]
    # 합친 트리와 HEAD 가 같아 사라진 충돌 파일은 앞서 본 커밋과 HEAD 의 차이로 보인다
    spec_hidden = hidden_conflicts(top, since, spec_side, spec_range, spec_conflicts)
    bug_hidden = hidden_conflicts(top, last, bug_side, bug_range, bug_conflicts)
    bug_names = changed(top, *bug_range) | set(bug_hidden)
    # 표시는 base 의 .gitattributes 에서만 읽는다. 브랜치가 스스로 표시를 더해 자기 파일을 리뷰에서 빼지 못하게 한다.
    # 이 브랜치가 더한 표시는 병합된 뒤의 작업부터 듣는다. base 의 표시를 읽지 못하면(옛 git) 아무것도 빼지 않는다
    whole = changed(top, base + "...HEAD")
    skip = unreviewed(top, whole | changed(top, *spec_range) | set(spec_hidden) | bug_names, base)
    unread_marks = skip if isinstance(skip, str) else ""
    skip = {} if unread_marks else skip
    spec_diff, old_git = review_diff(top, base, spec_range, skip)
    bug, _ = review_diff(top, base, bug_range, skip)
    for source in dict.fromkeys(spec_hidden.values()):
        spec_diff += only_files(review_diff(top, base, [source, "HEAD"], skip)[0],
                                {p for p, c in spec_hidden.items() if c == source})
    for source in dict.fromkeys(bug_hidden.values()):
        bug += only_files(review_diff(top, base, [source, "HEAD"], skip)[0], {p for p, c in bug_hidden.items() if c == source})
    folder = os.path.join(top, ".fade-review")
    os.makedirs(folder, exist_ok=True)
    shutil.rmtree(os.path.join(folder, "parts"), ignore_errors=True)
    parts = []
    if len(bug.encode("utf-8")) > PART_BYTES:
        os.makedirs(os.path.join(folder, "parts"))
        for i, text in enumerate(split_patch(bug), 1):
            path = os.path.join(".fade-review", "parts", "%02d.patch" % i)
            with open(os.path.join(top, path), "w", encoding="utf-8") as f:
                f.write(text)
            parts.append({"path": path, "lines": text.count("\n"),
                          "files": [patch_file(l) for l in text.split("\n") if l.startswith("diff --git ")]})
    texts = [p for p in skip if "binary" not in skip[p]]  # binary 는 줄로 셀 수 없다
    counts = line_counts(top, [base + "...HEAD"], texts)
    counts = dict(line_counts(top, bug_range, [p for p in texts if p not in counts]), **counts)
    excluded = [[p, counts.get(p), skip[p]] for p in sorted(skip)]
    emptied = not bug.strip() and bool(bug_names & set(skip))
    # 앞 리뷰 뒤에 base 를 merge 한 것 말고 고친 것이 없다. 리뷰 훅이 리뷰어 없이 받는다
    merged_only = bool(bug_from and bug_side) and not bug_names
    # show.txt 가 이번에 뺀 파일을 보이도록 기록을 먼저 바꾼 뒤 쓴다
    state["review_files"] = {"head": now, "excluded": excluded, "emptied": emptied,
                             "merged_only": merged_only, "parts": parts}
    for name, text in ((".gitignore", "*\n"), ("show.txt", show(state, cwd) + "\n"), ("diff.patch", spec_diff),
                       ("bug.patch", bug)):
        with open(os.path.join(folder, name), "w", encoding="utf-8") as f:
            f.write(text)
    state["review_files"]["contents"] = worktree_contents(cwd)
    print("base 와의 diff%s: 파일 %d개, 더한 줄 %d + 뺀 줄 %d = %d줄"
          % ("(%s 과 견줌)" % label if label else "", len(rows), added, removed, added + removed))
    print("diff.patch: " + ("고친 부분만(명세 리뷰어가 본 %s%s 뒤의 diff)" % (short(since), merged_text(spec_side))
                            if spec_from else "전체(base 와의 diff)"))
    print(stat.stdout.rstrip("\n"))
    print("bug.patch: %d줄, %d바이트 (%s)" % (bug.count("\n"), len(bug.encode("utf-8")),
                                       "앞 리뷰가 본 %s%s 뒤" % (short(last), merged_text(bug_side)) if bug_from
                                       else "base 와의 전체"))
    for text in dict.fromkeys(n for n in (spec_note, bug_note) if n):
        print(text)
    hidden = dict(spec_hidden, **bug_hidden)
    if hidden:
        print("충돌 표시 없는 충돌(modify/delete, 바이너리)을 한쪽 판 그대로 풀어 diff 에서 사라진 파일 %d개를 담았다: %s"
              % (len(hidden), ", ".join("%s(%s)" % (p, "앞서 본 %s 와의 차이" % short(c) if c in (since, last) else
                                                  "base 쪽 %s 와의 차이. base 의 변경을 버린 풀이다" % short(c))
                                        for p, c in sorted(hidden.items()))))
    if merged_only:
        print("merge 만 했고 입력이 비었다: 앞 리뷰(%s) 뒤로 base 를 merge 한 것 말고 이 작업이 고친 것이 없다. 버그 축 "
              "리뷰어(`fade:bug-reviewer`)를 띄우지 않고 그 사실을 리뷰 요약에 적어 남긴다. %s"
              % (short(last), "diff.patch 도 비어 명세 리뷰어도 띄우지 않는다" if not spec_diff.strip() else
                 "diff.patch 에는 명세 리뷰어가 본 뒤에 고친 부분이 있으니 명세 리뷰어를 띄울지는 그것으로 정한다"))
    if skip:
        print("리뷰에서 뺀 파일(base 의 .gitattributes 표시) %d개: %s"
              % (len(skip), ", ".join(excluded_text(excluded))))
    if old_git:
        print(old_git)
    if unread_marks:
        print("base(%s)의 .gitattributes 표시를 읽지 못해 아무 파일도 빼지 않았다(git check-attr --source 는 git 2.40 부터): %s"
              % (label or base, unread_marks))
    if fetch_note:
        print(fetch_note)
    # check 의 「직접 써 보기: 기록이 없다」와 같은 판정이다(빈 이유의 try-na 도 기록이 없는 것으로 본다).
    # 낡은 tried 는 show.txt 에 드러나지 않으니 여기서 알리지 않고 check 가 잡는다
    if not state["tried"] and not state["try_na"]:
        print("직접 써 보기 기록이 없다. 명세 리뷰어는 show.txt 로 완료 기준을 대조하니, 지금 띄우면 이것을 막는 지적으로 낸다. "
              "tester 의 보고를 job.py tried 로 남기고(써 볼 것이 없으면 try-na) review-files 를 다시 돈다")
    if any(os.path.basename(n) == ".gitattributes" for n in whole):
        print("이 브랜치가 .gitattributes 를 바꿨다. 리뷰에서 뺄 파일은 base 의 표시로만 정하니, 이 브랜치에서 더한 표시는 "
              "병합된 뒤의 작업부터 듣는다. 그 변경 자체는 bug.patch 에 든다")
    if emptied:
        print("bug.patch 가 비었다: 바뀐 파일이 모두 읽을 대상이 아니라고 표시돼 있다. 버그 축은 읽을 것이 없으니 "
              "버그 축 리뷰어(`fade:bug-reviewer`)를 띄우지 않고 그 사실을 리뷰 요약에 적어 남긴다. 명세 리뷰어는 diff.patch 로 본다")
    if parts:
        print("bug.patch 가 %d바이트를 넘어 파일 단위 조각 %d개로도 썼다. 조각마다 `fade:bug-reviewer` 를 띄워 조각 경로를 준다:"
              % (PART_BYTES, len(parts)))
        for p in parts:
            print("  %s: %d줄, %s" % (p["path"], p["lines"], ", ".join(p["files"])))
    return folder


def merged_text(side):
    """review-files 의 범위 글에 붙일 「에 merge 한 base 쪽 <커밋> 을 합친 트리」. merge 가 없으면 빈 글."""
    return " 에 merge 한 base 쪽 %s 를 합친 트리" % short(side) if side else ""


def excluded_text(excluded):
    """뺀 파일마다 「경로(줄 수, 표시)」. 줄 수를 셀 수 없는 것(바이너리)은 줄 수를 빼고, 표시가 없던 옛 기록은 표시를 뺀다."""
    out = []
    for item in excluded:
        path, count, marks = (list(item) + [[]])[:3]
        what = (["%d줄" % count] if count is not None else []) + list(marks)
        out.append("%s(%s)" % (path, ", ".join(what)) if what else path)
    return out


def minor_spec_head(cwd, prev, now):
    """review --minor 를 받을 수 있으면 명세 리뷰어가 마지막으로 본 커밋(없으면 None)을 돌려주고, 아니면 이유를 내며 끝낸다.
    명세 리뷰어는 사소한 지적을 고친 커밋을 보지 않으니 앞 리뷰의 값을 그대로 넘긴다."""
    back = "원래 흐름대로 review-files 부터 다시 리뷰한다"
    if not prev or prev["left"] or prev.get("dirty"):
        sys.exit("--minor 는 앞 리뷰에서 커밋 전 변경 없이 남은 막는 지적이 0 이 된 뒤에만 쓴다. " + back)
    if prev.get("minor"):
        sys.exit("앞 리뷰가 이미 사소한 지적을 모아 고친 커밋의 리뷰다. 사소한 지적은 한 번에 모아 고친다. " + back)
    if not is_ancestor(cwd, prev["head"], now):
        sys.exit("앞 리뷰의 커밋(%s)이 사라졌다. %s" % (short(prev["head"]), back))
    count = subprocess.run(["git", "rev-list", "--count", prev["head"] + ".." + now], cwd=cwd, capture_output=True,
                           text=True).stdout.strip()
    if count != "1":
        sys.exit("앞 리뷰(%s) 뒤의 커밋이 하나가 아니다(%s개). 사소한 지적은 한 커밋으로 고친다. %s"
                 % (short(prev["head"]), count, back))
    return prev.get("spec_head")


def answered_question(state, options):
    """tried --from=<번호> 가 가리키는, 답을 적은 질문의 번호. --from 이 없으면 None."""
    given = [o.split("=", 1)[1] for o in options if o.startswith("--from=")]
    if "--from" in options or (given and not is_number(given[0])):
        sys.exit("--from=<질문 번호> 는 답을 적은 질문의 번호다\n" + usage("tried"))
    if not given:
        return None
    n, questions = int(given[0]), state.get("questions", [])
    if not 1 <= n <= len(questions):
        sys.exit("기록에 없는 질문 번호다: %d (%d개)" % (n, len(questions)))
    if questions[n - 1]["answer"] is None:
        sys.exit("질문 %d번에 아직 답이 없다. 사람이 알려 준 결과를 job.py answered %d \"<답>\" 으로 적은 뒤 남긴다" % (n, n))
    return n


def handoff_patch(cwd, state, pairs, qid):
    """보호 경로의 변경을 담은 패치를 작업 폴더의 patches/ 에 쓰고 (경로, 바뀌는 파일 목록)을 돌려준다.
    pairs 는 (레포 경로, 초안 파일)이 이어진 목록이다. 패치는 지금 워크트리의 내용에서 초안으로 가는 diff 다.
    워커는 보호 경로에 쓰지 않고, 이 프로세스도 워크트리에는 쓰지 않는다. 사람이 git apply 로 적용한다."""
    if not pairs or len(pairs) % 2:
        sys.exit("--patch 뒤에는 <레포 경로> <초안 파일> 을 짝으로 준다\n" + usage("ask"))
    top = top_dir(cwd)
    with tempfile.TemporaryDirectory() as tmp:
        os.makedirs(os.path.join(tmp, "a"))  # 모두 새 파일이어도 비교할 폴더는 있어야 한다
        seen = set()
        for given, draft in zip(pairs[::2], pairs[1::2]):
            # 위 폴더만 실제 경로로 푼다. /tmp 와 /private/tmp 처럼 링크를 거친 절대 경로도 레포 안으로 읽는다
            full = os.path.normpath(os.path.join(cwd, given))
            full = os.path.join(os.path.realpath(os.path.dirname(full)), os.path.basename(full))
            rel = os.path.relpath(full, top)
            if rel == "." or rel == ".." or rel.startswith(".." + os.sep) or os.path.isdir(full):
                sys.exit("레포 안의 파일 경로가 아니다: " + given)
            if rel in seen:
                sys.exit("같은 레포 경로를 두 번 줬다: %s. 한 파일의 변경은 초안 하나에 담는다" % given)
            if any(o.startswith(rel + os.sep) or rel.startswith(o + os.sep) for o in seen):
                sys.exit("한 경로가 다른 경로의 아래에 있다: " + given)
            if os.path.islink(full):  # git 은 링크 자체를 담는다. 링크가 가리키는 내용으로 만든 패치는 적용되지 않는다
                sys.exit("링크 파일은 넘기지 않는다. 링크가 가리키는 파일의 경로를 준다: " + given)
            seen.add(rel)
            if not os.path.isfile(draft):
                sys.exit("없는 초안 파일: " + draft)
            mode = os.stat(full if os.path.isfile(full) else draft).st_mode
            for side, src in (("a", full), ("b", draft)):
                dest = os.path.join(tmp, side, rel)
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                if os.path.isfile(src):
                    shutil.copyfile(src, dest)
                    os.chmod(dest, 0o755 if mode & 0o111 else 0o644)  # git 이 담는 모드는 이 둘뿐이다
        r = subprocess.run(["git", "diff", "--no-index", "--no-prefix", "--binary", "--no-color", "--no-ext-diff", "a", "b"],
                           cwd=tmp, capture_output=True)
        if r.returncode not in (0, 1):
            sys.exit("패치를 만들지 못했다: " + r.stderr.decode(errors="replace"))
    if not r.stdout.strip():
        sys.exit("초안이 지금 워크트리의 내용과 같다. 넘길 변경이 없다")
    path = os.path.join(work_folder(cwd, state, "patches"), "%d.patch" % qid)
    with open(path, "wb") as f:
        f.write(r.stdout)
    check = subprocess.run(["git", "apply", "--check", path], cwd=top, capture_output=True, text=True)
    stat = subprocess.run(["git", "apply", "--stat", path], cwd=top, capture_output=True, text=True)
    if check.returncode != 0 or stat.returncode != 0:
        os.remove(path)
        sys.exit("이 워크트리에 적용되지 않는 패치다: " + (check.stderr or stat.stderr).strip())
    return path, stat.stdout.rstrip()


def patch_applied(cwd, patch, reverse=True):
    """패치가 워크트리에 그대로 적용돼 있는가(되돌리는 패치가 걸린다). reverse=False 면 패치 전 그대로인가(패치가 걸린다)."""
    return subprocess.run(["git", "apply", "--check", *(["--reverse"] if reverse else []), patch], cwd=top_dir(cwd),
                          capture_output=True).returncode == 0


def include(path):
    """git apply --include 는 글로브 패턴을 받는다. 경로의 글로브 문자가 다른 파일을 잡거나 아무것도 못 잡지 않게 풀어 쓴다."""
    return "--include=" + re.sub(r"([\\*?\[])", r"\\\1", path)


def patch_files(cwd, patch):
    """패치가 바꾸는 레포 경로들. 패치를 읽지 못하면 빈 목록."""
    r = subprocess.run(["git", "apply", "--numstat", "-z", patch], cwd=top_dir(cwd), capture_output=True, text=True)
    return [line.split("\t", 2)[2] for line in r.stdout.split("\0") if line.count("\t") >= 2] if r.returncode == 0 else []


def patch_split(cwd, patch):
    """패치가 바꾸는 파일을 (적용된 것, 남은 것, 패치 전도 뒤도 아닌 것)으로 가른다. 패치를 읽지 못하면 None.
    적용 판정 자체는 patch_applied 가 패치 전체로 한다. 이것은 판정이 서지 않을 때 지금 상태에 맞는 길을 고르는 데만 쓴다."""
    top = top_dir(cwd)
    files = patch_files(cwd, patch)
    if not files:
        return None
    done, left, off = [], [], []
    for f in files:
        check = lambda *a: subprocess.run(["git", "apply", "--check", *a, include(f), patch], cwd=top,
                                          capture_output=True).returncode == 0
        (done if check("--reverse") else left if check() else off).append(f)
    return done, left, off


def apply_command(cwd, patch, reverse=False, files=()):
    """사람이 터미널에서 돌릴 git apply 명령. files 를 주면 그 파일만 적용하거나(reverse 면 되돌린다)."""
    return "git -C %s apply %s%s%s" % (shlex.quote(top_dir(cwd)), "-R " if reverse else "",
                                       "".join(shlex.quote(include(f)) + " " for f in files), shlex.quote(patch))


def question_text(cwd, q):
    """사람에게 보이는 질문의 글. 열린 패치 질문은 처음 물을 때의 「돌릴 명령」 줄을 지금 상태에서 통하는 줄로 바꿔 보이고,
    답을 받았거나 닫은 패치 질문은 그 줄을 빼고 보인다. 처음 명령은 base 병합이나 일부 적용 뒤에는 실패한다.
    기록의 질문 원문은 이력이라 바꾸지 않는다."""
    if not q.get("patch"):
        return q["question"]
    if q["answer"] is not None or q.get("closed"):  # 이력: 더 돌릴 명령이 없다. 패치 경로는 원문의 「패치:」 줄에 남는다
        return "\n".join(line for line in q["question"].split("\n") if not line.startswith("돌릴 명령: "))
    split = patch_split(cwd, q["patch"])
    if split is None:
        now = "지금 상태: 패치를 읽지 못했다. 돌릴 명령이 없다. 패치 파일이 그 자리에 있는지 본다"
    elif split[2]:
        now = ("지금 상태: 패치가 지금 워크트리 내용과 맞지 않는다(패치 전도 패치 뒤도 아닌 파일: %s). 돌릴 명령이 없다. 워커가 "
               "지금 내용에서 초안을 다시 따서 job.py ask --stop \"<요약>\" --patch <레포 경로> <초안 파일>... 로 다시 묻는다"
               % ", ".join(split[2]))
    elif not split[1]:
        now = "지금 상태: 패치가 적용돼 있다. 돌릴 명령이 없다. job.py answered %d \"<답>\" 으로 적는다" % q["id"]
    elif split[0]:
        now = "지금 상태: 일부만 적용됐다(적용된 파일: %s, 남은 파일: %s)\n돌릴 명령: ! %s" % (
            ", ".join(split[0]), ", ".join(split[1]), apply_command(cwd, q["patch"], files=split[1]))
    else:
        now = "돌릴 명령: ! " + apply_command(cwd, q["patch"])
    return "\n".join(now if line.startswith("돌릴 명령: ") else line for line in q["question"].split("\n"))


def patch_refusal(cwd, q, declined):
    """패치 질문의 답을 받지 않을 때 지금 상태(일부 적용, 다 적용, 적용 안 됨, 지금 내용과 안 맞음)에서 통하는 길을 알린다."""
    patch = q["patch"]
    split = patch_split(cwd, patch)
    if split is None:
        return "패치를 읽지 못했다: %s\n답을 적지 않았다. 패치 파일이 그 자리에 있는지 본다" % patch
    done, left, off = split
    apply = lambda reverse, files=(): "`%s`" % apply_command(cwd, patch, reverse, files)
    if off:
        return ("패치가 지금 워크트리 내용과 맞지 않는다: %s\n패치 전도 패치 뒤도 아닌 파일: %s\n답을 적지 않았다. base 병합이나 "
                "다른 고침이 패치의 바뀐 줄이나 그 문맥을 바꿔, 이 패치로는 적용했는지도 적용하지 않았는지도 판정할 수 없다. "
                "워커가 지금 워크트리 내용에서 초안을 다시 따서 `job.py ask --stop \"<요약>\" --patch <레포 경로> <초안 파일>...` "
                "로 다시 묻는다. 그 새 질문이 이 패치와 같은 파일을 바꾸면 이 질문(%d번)은 「새 질문 <번호>번으로 바뀜」으로 닫힌다. "
                "사람이 적용한 뒤 손으로 더 고쳐 맞지 않게 됐다면(다시 딸 초안이 지금 내용과 같다) 사람이 그 파일을 패치 전이나 "
                "패치 뒤 그대로로 맞춘 뒤 다시 적는다" % (patch, ", ".join(off), q["id"]))
    if declined:
        if left:  # 일부 적용: 적용된 파일만 되돌린다. 패치째 되돌리면 남은 파일에서 걸려 아무것도 되돌리지 못한다
            return ("패치가 일부만 적용돼 있다: %s\n적용된 파일: %s, 남은 파일: %s\n답을 적지 않았다. 적용하지 않기로 했으면 사람이 "
                    "적용된 파일만 되돌리는 %s 를 돌린 뒤 적는다" % (patch, ", ".join(done), ", ".join(left), apply(True, done)))
        return ("패치가 워크트리에 적용돼 있다: %s\n답을 적지 않았다. 적용하지 않기로 했으면 사람이 %s 로 되돌린 뒤 적는다. "
                "적용한 것이 맞으면 --declined 없이 적는다" % (patch, apply(True)))
    if done:  # 일부 적용: 남은 파일만 적용한다. 패치째 다시 적용하면 적용된 파일에서 걸려 실패한다
        return ("패치가 일부만 적용됐다: %s\n적용된 파일: %s, 남은 파일: %s\n답을 적지 않았다. 이어 가지 않는다. 사람이 남은 파일만 "
                "적용하는 %s 를 돌린 뒤 다시 적는다. 적용하지 않기로 했으면 --declined 를 붙여 적는다(적용된 파일을 되돌리는 명령을 "
                "그때 알린다)" % (patch, ", ".join(done), ", ".join(left), apply(False, left)))
    return ("패치가 워크트리에 적용되지 않았다: %s\n답을 적지 않았다. 이어 가지 않는다. 사람이 %s 를 돌린 뒤 다시 적는다. "
            "적용하지 않기로 했으면 --declined 를 붙여 적는다" % (patch, apply(False)))


def replace_patch_questions(cwd, state, new):
    """새 패치 질문이 같은 파일을 바꾸면, 지금 내용과 맞지 않아 답할 길이 없는 앞 패치 질문을 「새 질문으로 바뀜」으로 닫는다.
    아무 새 패치로나 닫으면 답 없이 닫는 길이 되니, 앞 패치의 어느 파일이 패치 전도 뒤도 아니고(정방향, 역방향 판정이 둘 다
    서지 않는다) 새 패치가 그 앞 패치와 같은 파일을 하나 이상 바꿀 때만 닫는다. 닫은 질문 번호들을 돌려준다."""
    changed = set(patch_files(cwd, new["patch"]))
    closed = []
    for q in state["questions"]:
        if q["id"] >= new["id"] or not q.get("patch") or q["answer"] is not None or q.get("closed"):
            continue
        split = patch_split(cwd, q["patch"])
        if split is None or not split[2] or not changed & set(split[0] + split[1] + split[2]):
            continue
        q["closed"] = "새 질문 %d번으로 바뀜(패치가 지금 내용과 맞지 않았다. 맞지 않던 파일: %s%s)" % (
            new["id"], ", ".join(split[2]), "; 이 패치에서 이미 적용돼 있던 파일: " + ", ".join(split[0]) if split[0] else "")
        closed.append(q["id"])
    return closed


def need_files(cwd, state, paths):
    """(기록할 파일들의 경로, 원본의 실제 경로들). 작업 폴더 밖의 파일은 워크트리와 함께 사라질 수 있어 작업 폴더의
    evidence/ 로 복사하고 복사본을 돌려준다. 복사본 이름은 내용의 해시와 파일 이름이라, 같은 경로에 새로 찍은 파일을
    다른 기준에 붙여도 앞 기준의 복사본을 덮지 않는다. 같은 증거인지는 원본 경로로 가른다(evidence 의 put)."""
    if not paths:
        sys.exit("파일이 하나도 없다. 화면이면 스크린샷, 명령이면 출력 파일의 경로를 준다")
    work = os.path.realpath(work_folder(cwd, state))
    mine = [top_dir(cwd), os.path.realpath(git_dir(cwd)), work]
    for p in paths:
        if not os.path.isfile(p):
            sys.exit("없는 파일: " + p)
        real = os.path.realpath(p)
        # 세션 임시 폴더는 지워질 수 있고 경로에 사용자 이름이 든다. 레포 자신이 임시 폴더에 있으면(테스트) 그 안은 받는다
        if under_temp(real) and not any(real.startswith(m + os.sep) for m in mine):
            sys.exit("레포 밖 임시 폴더의 파일이다(지워질 수 있다): %s\n이 폴더로 옮겨 붙인다: %s" % (p, try_folder(cwd, state)))
    kept, sources = [], [os.path.realpath(p) for p in paths]
    for real in sources:
        if real.startswith(work + os.sep):
            kept.append(real)
            continue
        with open(real, "rb") as f:
            data = f.read()  # 한 번 읽은 내용으로 이름을 정하고 그대로 쓴다. 사이에 원본이 바뀌어도 이름과 내용이 맞는다
        copy = os.path.join(work_folder(cwd, state, "evidence"),
                            "%s-%s" % (hashlib.sha1(data).hexdigest()[:12], os.path.basename(real)))
        with open(copy, "wb") as f:
            f.write(data)
        kept.append(copy)
    return kept, sources


NOT_WRITTEN = "임시 폴더나 다른 레포의 .git 안에 있는 레포라 실수 기록에 쓰지 않았다(FADE_MISTAKES 를 정하면 쓴다)"


def new_state(cwd, title, options, base=None):
    started = time.time()
    return {"id": job_id(started, branch(cwd) or "HEAD"), "title": title, "scope": "pr" if "--pr-only" in options else "merge",
            "base": base, "started": started,
            "branch": branch(cwd), "red": None, "green": None, "no_test": None, "evidence": [], "tried": [], "try_na": None,
            "questions": [], "review": None, "door": None, "pr": None, "proposed": None,
            "merged": None}


def main(argv):
    if len(argv) < 2:
        sys.exit(__doc__)
    cmd, cwd = argv[1], os.getcwd()
    if cmd not in COMMANDS:
        sys.exit("모르는 명령: %s\n%s" % (cmd, __doc__))
    if cmd == "hooks":  # 작업 기록을 건드리지 않으니 써 보기 세션 검사가 없다. 거부도 종료 코드 2 로만 끝낸다(1 은 걸림)
        rest = argv[2:]
        end = rest.index("--") if "--" in rest else len(rest)
        unknown = [a for a in rest[:end] if OPTION.fullmatch(a)]
        if unknown:
            print("모르는 옵션: %s\n%s" % (", ".join(unknown), usage(cmd)), file=sys.stderr)
            sys.exit(2)
        hooks_check(rest[:end] + rest[end + 1:])
    args, options, paths = parse(cmd, argv[2:])
    trial = cmd != "mark" and outside_trial(cwd)
    if trial:  # 써 보기로 띄운 세션이 지시에 나온 진짜 워크트리로 cd 해 그 기록을 바꾼 일이 있다
        sys.exit("써 보기 세션(FADE_TRY_REPO=%s)은 써 볼 레포 밖의 작업 기록을 건드리지 않는다: %s"
                 % (trial, top_dir(cwd) if git_dir(cwd) else os.path.realpath(cwd)))
    if cmd == "mark":
        mark(args)
        return
    if not git_dir(cwd):
        sys.exit("git 레포 안에서 돌린다")
    if cmd not in ("show", "check", "folder"):
        hold(cwd)  # 다시 읽기, 고치기, 저장 사이에 다른 job.py 가 끼지 못하게 한다(오래 도는 명령 동안은 run 이 놓는다)
        recover(cwd)
    elif os.path.exists(red_at_mark(cwd)):  # show, check 는 기다리지 않는다. 도는 red --at 이 HEAD 를 옮겨 두었다
        f = open(state_path(cwd) + ".lock", "a")
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            sys.exit("red --at 이 도는 중이다. HEAD 가 구현 없는 커밋에 가 있으니 끝난 뒤 다시 본다")
        LOCK.append(f)
        recover(cwd)
        release()
    state = load(cwd)
    if cmd == "start":
        # 시작을 거부당하고 stop 으로만 만든 기록(unstarted)은, base 위로 다시 딴 뒤의 start 가 덮는다.
        # 기록은 워크트리마다 하나라, 병합 전 기록은 브랜치 이름을 바꿨거나 다른 브랜치로 옮겼어도 이 워크트리의 작업이다
        started = state and not state["merged"] and not state.get("unstarted")
        # 사람이 GitHub 에서 병합한 「PR 까지만」 작업은 job.py merged 가 남지 않는다. 그 PR 이 MERGED 면 옛 기록에 병합을
        # 적어 저장한 뒤(뒤에서 start 가 실패해도 남는다) 새 기록을 시작한다
        done, note = landed(cwd, state, locked=True) if started else (False, None)
        if done:
            print("옛 작업 「%s」 은 GitHub 에서 병합돼 병합을 적었다: %s" % (plain(state["title"]), plain(state["merged"]["commit"])))
            started = False
        if started and state.get("base"):
            sys.exit("이 워크트리에는 이미 시작한 작업이 있다: " + plain(state["title"]) +
                     ("\n%s. 사람이 GitHub 에서 병합을 마쳤다면 이 폴더에서 `job.py merged <병합 커밋>` 으로 병합을 적은 뒤 "
                      "다시 시작한다" % note if note else ""))
        if not args or not args[0].strip():  # 둘 이상이면 parse 가 넘침으로 거부했다
            sys.exit("작업 제목이 없다\n" + usage("start"))
        base = next((o.split("=", 1)[1] for o in options if o.startswith("--base=")), "").strip()
        if not base:
            sys.exit(NO_BASE)
        if base_missing(cwd, base):
            sys.exit("%s\n시작하지 않았다" % base_missing(cwd, base))
        stack = stacked(cwd, base, own_names(cwd, state) if started else {branch(cwd)},
                        state["pr"] if started else None)
        if stack:
            sys.exit("%s\n시작하지 않았다. %s 에서 브랜치를 다시 따라. 다시 딸 수 없으면 `job.py ask --stop \"<이유와 물을 것>\"` "
                     "으로 남기고 끝내라" % stack)
        if started:  # base 를 받기 전에 시작한 작업. 다른 기록은 그대로 두고 base 만 적는다
            state["base"] = base
            save(cwd, state)
            print("base 가 없던 기록에 base 만 적었다: %s (작업 「%s」, 다른 기록은 그대로다)" % (base, plain(state["title"])))
            return
        state = new_state(cwd, args[0], options, base)
        save(cwd, state)
        print("작업을 시작했다: 「%s」 (범위: %s, base: %s)" % (plain(args[0]), "PR 까지" if state["scope"] == "pr" else "병합까지",
                                                        base))
        print("기록 전체는 `job.py show`, 병합 조건에서 빠진 것은 `job.py check` 로 본다")
        return
    if cmd == "folder":  # 기록이 없어도(try 스킬만 쓰는 tester) 폴더를 알린다
        if args[:1] not in ([], ["try"], ["reports"]):
            sys.exit(usage(cmd))
        print(try_folder(cwd, state) if args == ["try"] else work_folder(cwd, state, *(["agent-reports"] if args else [])))
        return
    if state is None and cmd == "ask" and "--stop" in options:  # start 가 거부한 작업도 멈춤을 남겨 병합을 막고 보고하게 한다
        state = dict(new_state(cwd, "(시작하지 못한 작업)", ()), unstarted=True)
    if state is None:
        sys.exit("작업 기록이 없다. job.py start 부터 한다")
    need = {"scope": 1, "red": 1, "no-test": 1, "evidence": 2, "log": 2, "tried": 1, "try-na": 1,
            "review": 1, "review-files": 1, "door": 2, "ask": 1, "answered": 2, "slip": 1, "pr": 1, "proposed": 2,
            "merged": 1}
    if len(args) < need.get(cmd, 0):
        sys.exit(usage(cmd))
    # 빈 이유를 받으면 「기록했다」고 알리면서 check 와 review-files 는 기록이 없는 것으로 봐 말이 어긋난다
    if cmd in ("try-na", "no-test") and not args[0].strip():
        sys.exit("이유를 적어 다시 부른다. 빈 이유(공백만 든 것도)는 받지 않는다\n" + usage(cmd))
    if cmd == "show":
        if "--save" in options:
            path = os.path.join(work_folder(cwd, state), "report.md")
            with open(path, "w", encoding="utf-8") as f:
                f.write(show(state, cwd, full=True) + "\n")
            print(path)  # 경로 한 줄만 찍어 $(job.py show --save) 로 받은 값을 그대로 경로로 쓴다
        else:
            print(show(state, cwd))
        return
    # 기록 명령은 무엇을 기록했는지(said)만 찍는다. 기록 전체는 show, 빠진 것은 check 가 낸다
    if cmd == "scope":
        if args[0] not in ("merge", "pr"):
            sys.exit("범위는 merge 나 pr 이다")
        state["scope"] = args[0]
        said = "범위를 바꿨다: " + ("PR 까지" if args[0] == "pr" else "병합까지")
    elif cmd == "red":
        if refused(cwd, state, args[0]):
            sys.exit(refused(cwd, state, args[0]))
        on = [o.split("=", 1)[1] for o in options if o.startswith("--at=")]
        if "--at" in options or (on and not on[0].strip()) or (paths is not None and not on):
            sys.exit("구현 없는 커밋에 테스트를 얹으려면 --at=<커밋> 과 --paths <테스트 파일>... 를 함께 준다\n" + usage("red"))
        if on:
            code, out, sha, laid, over = red_at(cwd, args[0], on[0], paths)
        else:
            code, out = run(cwd, args[0])
            sha, laid, over = head(cwd), pending(cwd), None
        state = load(cwd) or state  # 명령이 도는 동안 다른 job.py 가 남긴 기록을 덮어쓰지 않게 다시 읽는다
        if code == 0:
            sys.exit("테스트가 실패하지 않는다. 이번 변경을 판정하지 못하는 테스트다. 테스트를 고친다%s\n%s" % (
                ". --at 의 커밋에 구현이 이미 들어 있으면 구현이 없는 더 앞의 커밋을 준다" if on else "", tail_of(out)))
        if state["red"]:
            state.setdefault("red_history", []).append(state["red"])
        state["red"] = {"cmd": args[0], "code": code, "head": sha, "dirty": dirty(cwd), "tail": tail_of(out),
                        "pending": laid, "at": time.time()}
        if over:
            state["red"]["over"] = over  # 테스트 파일을 가져온 커밋(red --at 을 찍을 때의 HEAD)
        state["green"] = None
        said = "red 를 기록했다: %s → 종료 코드 %d (커밋 %s)" % (name_of(state["red"]), code, red_where(state["red"]))
        # 실패 이유가 아직 구현이 없어서인지 읽어야 커밋한다. 다시 돌리지 않아도 읽게 끝을 보인다
        said += ("\n실패 이유를 읽는다. 아직 구현이 없어서가 아니면(문법 오류, 환경) 고치고 다시 red 를 찍는다. 출력 끝(%d줄까지):\n%s"
                 % (TAIL, tail_of(out)) if out.strip() else "\n명령이 아무것도 찍지 않았다. 실패 이유를 읽을 수 없으니 이유가 보이게 명령을 고친다")
    elif cmd == "green":
        if not state["red"]:
            sys.exit("red 가 없다. 구현 전에 실패하는 테스트부터 기록한다")
        ran = state["red"]
        code, out = run(cwd, ran["cmd"])
        state = load(cwd) or state
        if state["red"] != ran:
            sys.exit("테스트가 도는 동안 다른 job.py 가 red 를 바꿨다. 돌린 것은 앞의 red(%s)다. green 을 다시 돌린다"
                     % name_of(ran))
        if code != 0:
            sys.exit("테스트가 아직 통과하지 않는다 (종료 코드 %d)\n%s" % (code, tail_of(out)))
        impl = changed_since(cwd, state["red"])
        if impl == []:
            sys.exit("red 뒤에 내용이 바뀐 파일이 없다(red 때 커밋 전 변경이 있던 파일 %s 도 그때 내용 그대로다). 구현이 red 전에 "
                     "이미 있었거나, 레포 밖의 무엇이 바뀌어 통과했다. 구현을 뺀 채 테스트만 둔 상태에서 red 를 다시 찍는다. "
                     "구현이 이미 커밋돼 있으면 red --at=<구현이 없는 커밋> --paths <테스트 파일>... 로 찍는다"
                     % (", ".join(state["red"].get("pending") or {}) or "없음"))
        state["green"] = {"head": head(cwd), "dirty": dirty(cwd), "tail": tail_of(out)}
        said = "green 을 기록했다: %s 통과 (커밋 %s)" % (name_of(state["red"]), at(state["green"]))
    elif cmd == "no-test":
        state["no_test"] = args[0]
        said = "테스트 없음을 기록했다: " + plain(args[0])
    elif cmd == "evidence":
        paths = repo_paths(cwd, paths)  # 거부될 명령이 파일부터 복사하지 않게 경로 검사를 먼저 한다
        files, sources = need_files(cwd, state, args[1:])
        record = {"criterion": args[0], "files": files, "sources": sources, "paths": paths, **where(cwd)}
        put(state["evidence"], record, ("criterion", "sources"))
        said = "증거를 기록했다: 「%s」 ← 파일 %d개 (%s)" % (plain(args[0]), len(record["files"]), taken(record))
    elif cmd == "drop":
        if len(args) != ("--tried" not in options):
            sys.exit(usage("drop"))
        if "--tried" in options:
            said = "지웠다: 써 보기 %d개" % len(state["tried"])
            state["tried"] = []
        else:
            kept = [e for e in state["evidence"] if e["criterion"] != args[0]]
            if len(kept) == len(state["evidence"]):
                sys.exit("그 기준에 붙인 증거가 없다: " + plain(args[0]))
            said = "지웠다: 「%s」의 증거 %d개" % (plain(args[0]), len(state["evidence"]) - len(kept))
            state["evidence"] = kept
    elif cmd == "log":
        if refused(cwd, state, args[1]):
            sys.exit(refused(cwd, state, args[1]))
        paths = repo_paths(cwd, paths)
        code, out = run(cwd, args[1])
        state = load(cwd) or state
        need_clean(cwd, paths)  # 명령이 그 경로를 고쳤으면 지금 커밋의 내용으로 찍힌 증거가 아니다
        logs = work_folder(cwd, state, "logs")
        path = os.path.join(logs, "%02d.log" % (len([f for f in os.listdir(logs) if f.endswith(".log")]) + 1))
        with open(path, "w", encoding="utf-8") as f:
            f.write("$ %s\n%s\n(종료 코드 %d)\n" % (redact(args[1]), out.rstrip("\n"), code))
        record = {"criterion": args[0], "files": [path], "cmd": args[1], "code": code, "paths": paths, **where(cwd)}
        put(state["evidence"], record, ("criterion", "cmd"))
        said = "증거를 기록했다: 「%s」 ← %s → 종료 코드 %d (%s, 로그 %s)" % (plain(args[0]), name_of(record), code,
                                                                  taken(record), path)
        if code:  # 실패한 명령은 원인을 알 만큼 끝을 보인다. 성공한 명령의 출력은 로그 파일에만 둔다
            said += ("\n종료 코드가 0 이 아니라 출력 끝(%d줄까지)을 붙인다. 전체는 로그 파일에 있다:\n%s" % (TAIL, tail_of(out))
                     if out.strip() else "\n종료 코드가 0 이 아니고, 명령이 아무것도 찍지 않았다")
    elif cmd == "tried":
        asked = answered_question(state, options)
        paths = repo_paths(cwd, paths)
        files = need_files(cwd, state, args[1:])[0] if args[1:] or not asked else []
        record = {"what": args[0], "files": files, "paths": paths, **where(cwd)}
        if asked:
            record["from"] = asked
        put(state["tried"], record, ("what",))
        said = "써 보기를 기록했다: %s (파일 %d개, %s)" % (name_of(record), len(record["files"]), taken(record))
    elif cmd == "try-na":
        state["try_na"] = args[0]
        said = "써 보기 해당 없음을 기록했다: " + plain(args[0])
    elif cmd == "review":
        if not is_number(args[0]):
            sys.exit("남은 막는 지적 수는 0 이상의 정수다")
        made, minor, spec, now = state.get("review_files") or {}, "--minor" in options, "--spec" in options, head(cwd)
        note, prev = " ".join(args[1:2]), state.get("review") or {}
        if made.get("head") == now and "files" in made and "contents" not in made:
            sys.exit("리뷰 입력 기록이 옛 모양(파일마다 수정 시각과 크기)이라 review-files 뒤에 내용이 바뀌었는지 볼 수 없다. "
                     "review-files 부터 다시 리뷰한다")
        if made.get("contents") is not None and made.get("head") == now:
            files = worktree_contents(cwd)
            moved = sorted(r for r in set(made["contents"]) | set(files) if made["contents"].get(r) != files.get(r))
            if moved:
                listed = ", ".join(moved[:10]) + (" 외 %d개" % (len(moved) - 10) if len(moved) > 10 else "")
                sys.exit("review-files 뒤에 워크트리 파일이 바뀌었다: %s. 리뷰는 바뀌기 전의 파일을 본 것이다. 누가 무엇을 "
                         "바꿨는지 확인하고(리뷰를 맡긴 에이전트는 읽기만 한다), 남길 것은 커밋한 뒤 review-files 부터 다시 "
                         "리뷰한다" % listed)
        refuse_uncommitted(cwd, "review-files 부터 다시 리뷰한다")
        if minor and spec:
            sys.exit("--spec 과 --minor 는 함께 쓰지 않는다. 사소한 지적을 고친 커밋은 명세 리뷰어를 다시 띄우지 않는다")
        if minor:
            spec_head = minor_spec_head(cwd, state.get("review"), now)
        elif spec:
            # 명세 리뷰어가 이 커밋까지 봤는가: 리뷰 입력을 이 커밋에서 만들었다. 커밋 전 변경은 위에서 거부했고, dirty 는
            # 커밋 전 변경을 둔 채 만든 옛 기록에만 있다
            if made.get("head") != now or made.get("dirty"):
                sys.exit("명세 리뷰어에게 준 입력이 이 커밋(%s)에서 커밋 전 변경 없이 만든 것이 아니다. "
                         "review-files 부터 다시 만들어 명세 리뷰어를 띄운다" % short(now))
            spec_head = now
        else:
            if not note.strip():
                sys.exit("명세 리뷰어를 띄우지 않았으면 띄우지 않은 이유를 요약에 적는다. 띄웠으면 --spec 을 붙인다\n"
                         + usage("review"))
            spec_head = prev.get("spec_head")  # 명세 리뷰어가 마지막으로 본 커밋은 그대로다
        dropped = [o.split("=", 1)[1] for o in options if o.startswith("--dropped=")]
        if "--dropped" in options or (dropped and not is_number(dropped[0])):
            sys.exit("--dropped=<수> 는 0 이상의 정수다\n" + usage("review"))
        dropped = int(dropped[0]) if dropped else 0
        fixed = (prev.get("left", 0) - int(args[0]) - dropped) if prev else 0
        since = prev.get("at")
        if fixed > 0 and since is not None:
            slips = [s for s in state.get("slips", []) if s.get("source") == "review" and s.get("at", 0) > since]
            all_reds = [r for r in [state.get("red")] + state.get("red_history", []) if r]
            reds = [r for r in all_reds if r.get("at", 0) > since]
            touched = [] if reds else tests_changed(cwd, prev["head"], sorted({p for r in all_reds for p in r.get("pending") or {}}),
                                                       base_refs(cwd, None, state.get("base")))
            if touched:
                sys.exit("남은 막는 지적이 앞 리뷰(%d개)보다 줄었고 앞 리뷰(%s) 뒤로 테스트 파일이 바뀌었는데(%s), 그 뒤에 "
                         "찍은 새 red 가 없다. 바꾼 테스트가 고치기 전 코드에서 실패하는지 아직 보지 않았다. 구현을 뺀 채 "
                         "바꾼 테스트로 red 를 다시 찍는다(slip review 만으로는 받지 않는다). 구현이 이미 커밋돼 있으면 "
                         "red --at=%s --paths <바꾼 테스트 파일>... 로 앞 리뷰의 커밋에 얹어 찍는다"
                         % (prev["left"], short(prev["head"]), ", ".join(touched), short(prev["head"])))
            if not slips and not reds:
                sys.exit("남은 막는 지적이 앞 리뷰(%d개)보다 줄었는데 그 사이 고친 흔적(slip review, 새 red)이 없다. 고쳤으면 "
                         "고친 막는 지적마다 slip review 로 남긴다. 오탐이나 계획서의 결정과 어긋나 수에서 뺐으면 "
                         "--dropped=<수> 로 적고 이유를 요약에 쓴다" % prev["left"])
        # spec_head 는 명세 리뷰어가 마지막으로 본 커밋이다. 다음 review-files 가 그 뒤의 diff 만 준다
        # after 는 이 리뷰의 버그 축을 판정한 세션 기록의 시작이다. 같은 커밋에서 다시 남기면 앞 리뷰의 것을 물려받아,
        # 리뷰 훅이 앞 리뷰가 본 리뷰어 기록으로 판정한다
        # bug_from 은 이 리뷰의 bug.patch 가 시작한 커밋(없으면 base 와의 전체)이다. 같은 커밋에서 다시 만든 bug.patch 가
        # 비지 않고 앞 리뷰가 본 것과 같게 한다
        same = bool(prev) and prev.get("head") == now
        after = prev.get("after", since) if same else since
        bug_from = prev.get("bug_from") if same else prev.get("head")
        state["review"] = {"left": int(args[0]), "note": note, "spec_head": spec_head, "minor": minor, "spec": spec,
                           "dropped": dropped, "at": time.time(), "after": after, "bug_from": bug_from, **where(cwd)}
        said = "리뷰를 기록했다: 남은 막는 지적 %d개 (커밋 %s%s)" % (
            int(args[0]), at(state["review"]), ", 사소한 지적을 모아 고친 커밋의 버그 축" if minor else
            ", 명세 리뷰어도 봄" if spec else "")
    elif cmd == "door":
        if args[0] not in ("one-way", "two-way") or not args[1].strip():
            sys.exit("job.py door one-way|two-way \"<이유와 영향 범위>\"")
        old = state.get("door") or {}
        for q in state["questions"]:  # 앞의 한쪽 문 질문은 답이 없으면 닫는다. 한쪽 문이면 새 이유로 다시 묻는다
            if q["id"] == old.get("question") and q["answer"] is None and not q.get("closed"):
                q["closed"] = "door 를 다시 기록해 닫았다"
        state["door"] = {"kind": args[0], "why": args[1]}
        if args[0] == "one-way":
            q = ask_question(state, merge_question(args[1]))
            state["door"]["question"] = q["id"]
            said = ("되돌릴 수 있는가를 기록했다: 한쪽 문. 질문 %d번(병합해도 되는가)의 답을 받기 전까지 병합을 막는다. "
                    "멈추고 묻는다" % q["id"])
        else:
            said = "되돌릴 수 있는가를 기록했다: 양쪽 문"
    elif cmd == "ask":
        if len(args) != 1 or not args[0].strip():
            sys.exit("질문은 따옴표로 묶어 하나로 준다\n" + usage("ask"))
        stop = "--stop" in options
        if paths is not None:  # 보호 경로의 변경을 패치로 넘긴다. 사람이 적용하기 전에는 이어 갈 수 없으니 멈추는 질문이다
            if not stop:
                sys.exit("--patch 는 멈추는 질문(--stop)에만 붙인다\n" + usage("ask"))
            qid = len(state.get("questions", [])) + 1
            patch, changes = handoff_patch(cwd, state, paths, qid)
            question = ("보호 경로를 고치는 변경을 패치로 넘긴다. 사람이 적용해야 이어 간다.\n바뀌는 것: %s\n%s\n패치: %s\n"
                        "돌릴 명령: ! git -C %s apply %s\n적용했는지, 적용하지 않기로 했는지 답한다"
                        % (args[0].strip(), changes, patch, shlex.quote(top_dir(cwd)), shlex.quote(patch)))
            q = ask_question(state, question, stop=True)
            q["patch"] = patch
            said = ("질문 %d번을 남기고 멈췄다. 패치: %s\n사람이 적용한 뒤 job.py answered %d \"<답>\" 으로 적는다. 적용하지 않기로 "
                    "했으면 --declined 를 붙인다. 예정된 멈춤이라 실수 기록에는 남기지 않았다" % (q["id"], patch, q["id"]))
            replaced = replace_patch_questions(cwd, state, q)
            if replaced:
                said += "\n지금 내용과 맞지 않던 앞 패치 질문 %s번을 「새 질문 %d번으로 바뀜」으로 닫았다" % (
                    ", ".join(map(str, replaced)), q["id"])
        else:
            q = ask_question(state, args[0], stop=stop)
            said = "질문 %d번을 남겼다. 답을 받기 전까지 병합을 막는다. 답을 받으면 job.py answered %d \"<답>\" 으로 적는다" % (
                q["id"], q["id"])
        if stop and not q.get("patch"):
            save(cwd, state)  # 멈춤 기록이 먼저다. 실수 기록이 실패해도 멈춤은 남는다
            written = add_mistake(cwd, state, "stop", args[0])
            said += ". 멈춤이라 %s" % ("실수 기록에 남겼다" if written else NOT_WRITTEN)
    elif cmd == "answered":
        questions = state.get("questions", [])
        if not is_number(args[0]) or not 1 <= int(args[0]) <= len(questions):
            sys.exit("기록에 없는 질문 번호다: %s (%d개)" % (args[0], len(questions)))
        if questions[int(args[0]) - 1].get("closed"):
            sys.exit("닫은 질문이다: %s" % args[0])
        if not args[1].strip():
            sys.exit("답이 비었다\n" + usage("answered"))
        q = questions[int(args[0]) - 1]
        if "--declined" in options:
            if not q.get("patch"):
                sys.exit("--declined 는 패치를 넘긴 질문(ask --patch)에만 붙인다")
            # 일부라도 적용된 채 「적용하지 않음」으로 적으면 보호 경로의 변경이 커밋에 섞인다. 패치가 걸리는(패치 전 그대로인) 때만 받는다
            if not patch_applied(cwd, q["patch"], reverse=False):
                sys.exit(patch_refusal(cwd, q, declined=True))
            q.pop("applied", None)
            q["declined"] = True
        elif q.get("patch"):
            if not patch_applied(cwd, q["patch"]):
                sys.exit(patch_refusal(cwd, q, declined=False))
            q.pop("declined", None)
            q["applied"] = head(cwd)
        q["answer"] = args[1]
        said = "질문 %d번의 답을 적었다" % int(args[0]) + (" (패치가 적용된 것을 확인했다)" if q.get("applied") else "")
    elif cmd == "slip":
        if len(args) != 2 or args[0] not in SOURCES or not args[1].strip():
            sys.exit("job.py slip %s \"<무엇을 잘못했나>\". 병합 훅·승인 창 훅·ask --stop 은 스스로 남긴다" % "|".join(SOURCES))
        source, what = args
        written = add_mistake(cwd, state, source, what)
        state.setdefault("slips", []).append({"source": source, "what": what, "at": time.time(), **where(cwd)})
        said = "%s(%s): %s" % ("실수 기록에 남겼다" if written else NOT_WRITTEN, source, plain(what))
    elif cmd == "proposed":
        if len(args) != 2 or not args[0].isascii() or not args[0].isdigit() or not args[1].strip():
            sys.exit("제안 수는 0 이상의 정수고 요약은 비지 않는다\n" + usage("proposed"))
        bad = posted_temp_paths(args[1]) if int(args[0]) else []  # 0개면 올린 글이 없다. 이유에 든 주소는 참고다
        if bad:
            sys.exit("올린 글에 OS 임시 폴더 경로가 있어 기록하지 않았다. 그 폴더는 세션이 끝나면 지워진다. 경로 대신 초안과 "
                     "재현 입력의 내용을 붙이고(길면 접기 블록), 초안 안의 것까지 임시 폴더 경로는 모두 `<임시 폴더>` 로 "
                     "바꾸고 무엇을 가리키는지 말로 적어 이슈를 고친 뒤 다시 기록한다\n" + "\n".join("- %s: %s" % (url, ", ".join(paths)) for url, paths in bad))
        state["proposed"] = {"count": int(args[0]), "note": args[1], "at": time.time(), **where(cwd)}
        said = "검사 제안을 기록했다: %d개" % int(args[0])
    elif cmd == "pr":
        target, unread = pr_base(cwd, args[0])
        if state.get("base") and target and target != state["base"]:
            sys.exit("PR 의 대상 브랜치는 %s 인데 이 작업의 base 는 %s 이다. 기록하지 않았다. gh pr edit %s --base %s 로 대상 "
                     "브랜치를 바꾼 뒤 job.py pr 을 다시 돌린다" % (target, state["base"], args[0], state["base"]))
        if state.get("base") and unread:
            print("PR 의 대상 브랜치를 읽지 못해 base(%s)와 대조하지 못했다(%s). 기록은 한다" % (state["base"], unread),
                  file=sys.stderr)
        state["pr"] = args[0]
        save(cwd, state)  # PR 기록이 먼저다. 실수 기록 채우기가 실패해도 PR 은 남는다
        said = "PR 을 기록했다: " + plain(args[0])
        try:
            fill_pr(cwd, state)
        except Exception as e:
            said += "\n실수 기록의 빈 pr 칸은 채우지 못했다(%s: %s). PR 기록에는 영향이 없다" % (type(e).__name__, e)
    elif cmd == "merged":
        state["merged"] = {"commit": args[0], "ci": args[1] if len(args) > 1 else ""}
        said = "병합을 기록했다: " + plain(args[0]) + (" · " + plain(args[1]) if len(args) > 1 else "")
    elif cmd == "review-files":
        folder = review_files(cwd, state, args[0])
        save(cwd, state)
        if state["review_files"]["merged_only"]:
            print("%s 에 빈 bug.patch, show.txt, diff.patch 를 썼다. 위 안내대로 리뷰를 남긴다" % folder)
            return
        print("%s 에 bug.patch(버그 축), show.txt, diff.patch(명세 리뷰어)를 썼다. 버그 축은 bug.patch 를 끝까지 읽는다. "
              "명세 리뷰어를 띄우면 계획서 원문을 %s 로 쓰고 세 경로를 준다" % (folder, os.path.join(folder, "plan.md")))
        return
    elif cmd == "check":
        left = missing(state, cwd)
        stack = state.get("base") and stacked(cwd, state["base"], own_names(cwd, state), state["pr"])
        if stack:
            left.append("%s. %s 에서 브랜치를 다시 따고 이 작업의 커밋만 옮긴다" % stack)
        print("\n".join("- " + m for m in left) if left else "병합 조건을 모두 채웠다")
        sys.exit(1 if left else 0)
    else:
        sys.exit(__doc__)
    # 병합을 적을 때는 branch 칸을 지금 브랜치로 바꾸지 않는다(write). 메인 체크아웃에서 적으면 main 이 돼 그 폴더의 job 으로 다시 잡힌다
    (write if cmd == "merged" else save)(cwd, state)
    print(said)
    left = open_questions(state)
    if left:  # 기록 명령만 부르다 보고에서 빠뜨리지 않게, 답 없는 질문이 있다는 것은 늘 알린다
        print("답을 받지 못한 질문 %d개(%s번)가 있다. 보고의 첫 줄인 기록 주소 다음에 번호째 다시 적는다(글은 job.py show)"
              % (len(left), ", ".join(str(q["id"]) for q in left)))


if __name__ == "__main__":
    main(sys.argv)
