# 실행 준비 메타데이터 판정 (준비 R 목록)

이 문서는 기존 A1~A10 통합 목록과 별도입니다. `scripts/engine_preparation.py`는 기존 `dot_tool_pick.pick`에 얇게 연결한 선택 실행 도구입니다. 기존 디스패처·OAuth·검증 실행기를 변경하지 않습니다.

입력받은 메타데이터의 준비 상태와 다음 행동만 돌려줍니다. `READY`도 `readinessScope=SUPPLIED_METADATA_ONLY`, `runtimeState=UNKNOWN`, `executionAuthorized=false`, `executionStatus=NOT_RUN`을 유지합니다. 실제 세션 검증기가 연결되지 않았으므로 이 결과로 인증·실행 승인을 대신하면 안 됩니다. 입력 JSON의 `session_validated` 문자열이나 해시는 자체 인증 수단이 아닙니다.

## 입력과 판정

표준 입력 JSON은 `items` 배열(1~64개)입니다. 각 항목은 `request`와 `evidence` 두 필드만 받습니다. 비밀값, 자유 오류문, 헤더, 환경변수, credential 경로는 받지 않습니다. 입력은 65,536 문자로 제한합니다.

`request` 필드는 `tool`, `provider`, `account`, `session`, `generation`, `scopes`, `model`, `mode`입니다. account/session/generation은 64자리 소문자 SHA256 식별자이며 토큰이 아닙니다. mode는 chat/context/rag/focus 중 하나입니다. 이 도구는 현재 UI의 모델이나 요청 모드를 수집하거나 변경하지 않습니다. 신뢰할 수 있는 호출자가 각각의 실제 선택값을 제공해야 합니다.

`evidence`는 없으면 null입니다. 있으면 `binding`(동일 request), `status`, `proofKind`, `checkedAt`, `expiresAt`, `httpStatus`만 받습니다. 시간은 UTC epoch 정수입니다. 메타데이터는 300초 이내여야 하고, 세션은 30초보다 오래 유효해야 합니다. scopes는 순서만 정규화하며 서로 다른 권한을 합치지 않습니다.

| 상태 | 근거 | 다음 행동 코드 |
|---|---|---|
| READY | 정확히 같은 연결·선택·소스 세대, 신선한 session_validated 메타데이터, 설치된 기존 경로 | reuse_existing_session |
| EXPIRED | 만료 또는 30초 이내 만료 | await_authorized_renewal |
| NEEDS_CONSENT | 신선한 기존 검증기가 동의 필요를 명시 | await_explicit_consent |
| BLOCKED | 401/403/429 및 다른 HTTP 오류, 명시된 차단, 도구 경로 없음 | stop_no_retry / repair_existing_route |
| UNKNOWN | 증거 없음·오래됨·미래 시각·형식 오류·계정/모델/모드/소스 불일치·리다이렉트 | collect_current_metadata |

어떤 상태에서도 login, refresh, 토큰 공유, scope 확장, 실제 모델 호출을 실행하지 않습니다. 반환된 다음 행동도 실행 명령이 아닙니다.

## 기존 경로 재사용

현재 선택기는 oauth-check, devin-dispatch, db-check, lease-scope, coop-verify만 연결합니다. OAuth/DB/lease/coop의 generation은 현재 `scripts/dot_tool_pick.py` bytes와 해당 기존 Python 스크립트 bytes를 순서대로 이어 붙인 SHA256입니다. 실제 계정과 권한 검증은 기존 소유 검증기의 책임입니다.

외부 Devin 디스패처는 읽거나 수정하지 않습니다. 따라서 기본 어댑터는 그 소스 세대를 확인하지 못해 READY로 판정하지 않습니다. A3의 공유 파일과 A9 체크포인트 파일을 이번 준비 개선의 통합 대상으로 삼지 않습니다.

중복 결과 재사용은 한 호출의 정확히 같은 입력에 한정합니다. 영구 캐시나 새 서버가 없으며, 다음 호출에서는 시간과 증거를 다시 확인합니다. 소스나 세션이 바뀌면 호출자가 새 generation/session을 전달해야 합니다. 실제 실행 직전의 기존 lease·승인·인증 확인도 유지합니다.

## 격리 시험

`python -B -m unittest discover -s scripts -p test_engine_preparation.py -v`

합성 표준입력 예와 실행 결과는 `data/agent-handoff/codex-autonomy/engine-prep-20261026-sol61-336f58bf/SYNTHETIC-INPUT.json` 및 `CLI-RESULT.json`에 있습니다. 다음 명령은 그 합성 자료만 판정합니다.

```powershell
Get-Content -Raw data/agent-handoff/codex-autonomy/engine-prep-20261026-sol61-336f58bf/SYNTHETIC-INPUT.json | python -B scripts/engine_preparation.py --now 1800000000
```

CLI 종료 코드는 전 항목 메타데이터 READY=0, 입력 오류=2, 나머지 준비 상태=3입니다. exit 0은 실제 엔진 성공이나 18180 제품 검증이 아닙니다. 실제 검증기 연결, 라이브 인증 질문 감소, 운영 준비 시간은 NOT_RUN입니다.


## 통합된 준비 안내 R1~R9

`userSummary`는 짧은 상태 안내이고 `nextActionKo`는 다음 행동입니다. 두 필드는 하나의 고정 한국어 안내 구조를 사용하며 입력값을 복사하지 않습니다. READY도 실제 연결 미확인·실행 승인 아님을 표시합니다.

결속 불일치의 `checkFields`에는 다른 필드 이름만 담습니다. Python API는 불변 tuple, JSON은 배열이며 scope 순서만 정규화합니다. 미래 증거는 `proof_from_future/check_clock_and_metadata`, 300초 초과 증거는 `proof_stale/collect_current_metadata`입니다.

소스 세대가 다르면 `recheck_selected_route_metadata`와 선택한 도구만 안내합니다. `changedSource=UNDETERMINED`이며 어떤 파일이 바뀌었다고 단정하지 않습니다. tuple/list·정수 하위 타입은 같은 캐시를 공유하지 않습니다. 잘못된 CLI 인자는 원시값 없이 UNKNOWN/input_invalid와 exit2를 반환합니다.

실제 CLI 종료 코드는 전부 메타데이터 READY=0, 입력 오류=2, 그 밖의 준비 상태=3입니다. 별도 suggestedExitCode 필드는 없습니다. 자동 로그인·갱신·동의·재시도는 실행하지 않습니다.

`prepare_session_metadata(request, report, now, route_lookup)`는 정확한 `{"schemaVersion":"awx.engine-session-metadata.v1","evidence": ...}` 봉투만 기존 판정기로 전달합니다. OAuth status/smoke를 검증 증거로 승격하거나 누락값을 보충하지 않습니다.

`--dispatch-dry-run`은 선택 실행이며 `dispatchDryRun.metadataReadyIndices/heldIndices/nonDispatchIndices`에 원래 배치의 0-based 위치만 추가합니다. devin-dispatch 외의 READY는 dispatch 대상으로 삼지 않습니다. 기본 경로는 외부 dispatcher 소스 세대를 확인하지 못하므로 계속 보류됩니다. 명령·credential 경로를 복사하거나 실제 dispatch를 실행하지 않습니다.


## 바로 복사해서 실행하는 합성 예제

프로젝트 루트의 PowerShell에서 실행합니다. 예제의 계정·세션 값은 가짜 식별자입니다. 실제 키, 토큰, credential 경로는 넣지 마세요.

증거가 없는 입력부터 확인할 수 있습니다. 이 명령은 `UNKNOWN / proof_missing`, 종료 코드 3을 반환하며 OAuth를 실행하지 않습니다.

```powershell
@'
{"items":[{"request":{"tool":"oauth-check","provider":"chatgpt_oauth","account":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","session":"bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb","generation":"0000000000000000000000000000000000000000000000000000000000000000","scopes":["resource.invoke"],"model":"gpt-6.1-sol","mode":"chat"},"evidence":null}]}
'@ | python -B scripts/engine_preparation.py --now 1800000000
$LASTEXITCODE
```

`reproduce_engine_preparation.py --input`은 현재 selector·OAuth 스크립트의 소스 SHA로 generation을 계산하고, 동일한 가짜 입력 20개를 만듭니다. 테스트 모듈이나 과거 실행 폴더에 의존하지 않습니다.

```powershell
python -B scripts/reproduce_engine_preparation.py --input | python -B scripts/engine_preparation.py --now 1800000000
$LASTEXITCODE
```

기대값은 `evaluationCount=1`, `reusedDecisions=19`, 결정 20개의 `state=READY`, 종료 코드 0입니다. **이 READY는 만들어 낸 메타데이터의 형식·일치·시간 검사 결과입니다.** 실제 인증 성공이나 실행 허가가 아닙니다. `executionAuthorized=false`, `runtimeState=UNKNOWN`, `executionStatus=NOT_RUN`이 유지됩니다. `httpStatus=null`도 실제 HTTP 성공을 뜻하지 않습니다. `--now 1800000000`은 예제 전용 고정 시계이며 실제 증거의 시간을 맞추는 데 사용하면 안 됩니다.

## 같은 합성 측정 다시 실행하기

```powershell
python -B scripts/reproduce_engine_preparation.py > engine-preparation-measurement.json
```

기존 측정과 같이 같은 프로세스에서 입력 20개를 30회 측정하고, 매 회 두 측정의 순서를 바꿉니다. before는 기존 selector 20회, after는 메타데이터 batch 1회입니다. import·입력 생성 시간은 제외합니다. 출력에는 새 중앙값(ms), 30회 원시 시간(ns), 실제 route 조회 수, 소스 SHA가 있습니다. 측정 중 소스가 바뀌면 결과를 내지 않습니다.

이 결과는 합성 준비 작업의 비용만 보여 줍니다. 실제 OAuth·모델·외부 dispatcher·네트워크 호출이나 18180 제품 검증을 수행하지 않습니다. 과거 보고서의 시간이나 운영 성능 향상으로 바꿔 읽지 마세요. 현재 실행의 원시 값과 소스 SHA를 함께 보관하세요.
