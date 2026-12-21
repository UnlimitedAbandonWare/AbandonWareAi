# 현재 대화의 작업 상태

현재 대화에 유일하게 연결된 기존 로컬 demo-1 `taskId`와 정확한 프로젝트 루트만 사용한다. 연결이 확인되지 않으면 작업 ID만 요청한다. 프로젝트와 현재 지시의 리비전을 대조하고 다른 위치나 이전 리비전의 기록은 현재 상태에 합치지 않는다.

`$workerScopeRequested`는 워커 범위 확인, `$nextRequested`는 사용자가 다음 단계 조회를 요청한 경우에만 설정한다. 문맥 검증 시 `task_context.locations(root, task)[3]`이 저널과 정확히 같은 작업 디렉터리로 확인돼야 `$taskLocationMatches`를 설정하고 그 아래 `context/current.json`을 `$pointer`로 쓴다. 위치가 다르거나 미확인이면 문맥 검증과 귀속을 생략한다.

```powershell
$idPattern = '\A[A-Za-z0-9][A-Za-z0-9_.-]{0,119}\z'
if ($task -isnot [string] -or $task -cnotmatch $idPattern) { return }
$summary = python -X utf8 -B scripts/work_journal.py status --root $root --task $task --compact
if ($LASTEXITCODE -ne 0) { return }
if ($workerScopeRequested) {
    $worker = python -X utf8 -B scripts/work_journal.py status --root $root --task $task --json
    if ($LASTEXITCODE -ne 0) { return }
}
if ($nextRequested) {
    $plan = python -X utf8 -B scripts/work_journal.py resume --root $root --task $task
    if ($LASTEXITCODE -ne 0) { return }
}
if ($taskLocationMatches -and $pointer -and (Test-Path -LiteralPath $pointer -PathType Leaf)) {
    $context = python -X utf8 -B scripts/task_context.py verify --root $root --task $task --json
    $verifyExit = $LASTEXITCODE
    if ($verifyExit -ne 0) { return }
}
```

저널 조회 성공은 `0`, 인수나 조회 오류는 `2`다. 워커 JSON은 해당 워커의 상태, 정확히 일치하는 `events[].step.runId`, 필요한 영수증 메타데이터만 골라 답한다. `runId`에도 같은 정규식을 쓴다. `resume`의 `ready`는 실행 여부 확인 후보다. 원문은 출력하지 않는다.
문맥 `0 FRESH`는 저장 리비전과 기록된 대상·입력의 일치다. `10 STALE`은 불일치 또는 근거 부족, `20 CORRUPT`는 무결성이나 읽기 실패다. `$verifyExit`가 `0`이 아니면 의존 조회를 중단한다. 포인터가 없으면 문맥 미확인으로 표시한다. 손상 판단에는 별도의 무결성 근거가 필요하다. 최신 지시와 완료 여부는 별도 근거로 확인한다. 재검증이 필요하면 변경된 범위만 재검증해야 한다고 안내한다.
같은 작업·리비전·실행의 로컬 수신 영수증만 확인한다. 원격 결과와 초안은 로컬 수신을 증명하지 않는다. 중복은 한 번만 세고 뒤늦은 이전 리비전은 이력으로, 같은 리비전의 불일치는 충돌로 표시한다. 늦게 도착한 영수증은 재실행을 승인하지 않는다. 파일을 쓰거나 변경하지 않는다.

상태 답변에는 상태, 확인한 근거, 다음 확인 한 가지를 적는다. 작업 개정 번호를 확인했으면 함께 적고, 근거가 없는 항목은 `미확인`으로 표시한다. 워커의 마지막 기록 상태는 그대로 적고, 실행 결과는 수신하지 않았음이 확인된 경우 `미수신`으로, 수신 여부를 확인할 수 없는 경우 `미확인`으로 별도 표시한다. 실행 결과 수신과 수락의 근거가 모두 없으면 다음 확인은 해당 실행 결과의 로컬 수신 여부 한 가지다. 확인 범위는 사용자 요청에 따른다. 사용자가 항목을 줄여 달라고 명시하면 그 범위를 따른다. 다음 확인을 안내할 때도 `resume` 조회는 다음 단계 조회를 요청받은 경우에만 실행한다. 연결이나 초안 단계에는 별도 요약을 덧붙이지 않는다. 예시로 “작업 개정 r3에서 D05의 마지막 기록은 실행 중입니다. 실행 결과 수신과 수락은 미확인입니다. 다음 확인은 D05 실행 결과의 로컬 수신 여부입니다.”라고 답한다.
