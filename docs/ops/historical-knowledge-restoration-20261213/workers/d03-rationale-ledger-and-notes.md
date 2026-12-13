# D03 — rationale ledger와 notes 감사

상태: DONE  
기준 커밋: `7491f893ca8cbe4bb1ef1809d7820bb7f715ab76` (`HEAD`와 동일)  
감사 대상: `refs/heads/rationale/ledger` (`ff18bde3a4e2241e9ca26f7ca2ccb33553a7fb07`), `refs/notes/rationale` (`f5d5cab8e937130ce7a6b313a392307505db0339`)  
증거 묶음: `data/agent-handoff/devin-sub/20261213-083136-audit-rationale-ledger-597-json-44bebe/`

## 1. 구조 검증

- 원장은 `records/**` 597개 JSON과 `md/**` 597개 Markdown으로 구성된다. `scripts/rationale_hub/ledger_verify.py --repo . --json`은 exit 0, `ok=true`, `violations=0`, 로컬 store 597건, notes 273건을 보고했다. (`ledger_verify.json:2-17`)
- 별도 배치 감사에서도 JSON 파싱 실패 0건, notes JSON 파싱 실패 0건, notes 스키마 `awx.rationale.v1` 273/273, notes가 가리키는 객체 타입 `commit` 273/273, note ID와 원장 레코드 ID 대응 273/273이었다. (`audit_summary.json:459-489`)
- 구조상 양방향 대응은 성립하지만 내용 동기화는 1건 어긋난다. `RAT-C85ed343017c3`의 note는 `why`가 비어 있고 `inferred=false`인데, 원장 레코드는 non-empty `commit-subject` 추정 rationale과 `inferred=true`다. 검증기는 ID/커밋 대응만 보므로 이 stale note를 잡지 못했다. (`audit_summary.json:463-480`, `scripts/rationale_hub/ledger_verify.py:217-247`)

## 2. explicit vs inferred 실제 분해

요청 문구의 “explicit non-backup 86 / inferred filename-tag backup 511”은 실제 원장과 정확히 일치하지 않는다. 실제로는 `inferred=false`가 86건, `inferred=true`가 511건이다. (`audit_summary.json:6-12`)

| 분해 | 건수 | 해석 |
|---|---:|---|
| 전체 레코드 | 597 | backup 318, commit 273, dispatch 4, edit 1, config 1 (`audit_summary.json:13-18`) |
| `inferred=false` 전체 | 86 | 비추정 전체. 그러나 non-backup만은 아니다. |
| `inferred=false`이면서 non-backup | 82 | commit 76 + dispatch 4 + edit 1 + config 1 |
| substantive non-backup rationale | 9 | `why_source=explicit` non-backup 6 + commit-message에서 추출한 non-inferred rationale 3 (`audit_summary.json:244`, `audit_summary.json:281-282`) |
| non-backup이지만 빈 rationale | 73 | commit message에 명시 이유가 없어 `why_source=none` (`audit_summary.json:213-217`, `audit_summary.json:277-282`) |
| `inferred=false` backup | 4 | 명시적 pre-edit backup rationale (`audit_summary.json:20-25`) |
| `inferred=true` 전체 | 511 | backup 314 + commit-subject 197 |
| inferred backup | 314 | filename-tag 199 + config-note 112 + empty/none 3 (`audit_summary.json:3-5`, `audit_summary.json:12`) |
| inferred filename-tag backup | 199 | “상세 이유 미기록, 태그로만 추정” 계열 (`audit_summary.json:12`, `audit_summary.json:277-279`) |
| inferred config-note backup | 112 | 28개 고유 config note가 112개 backup 레코드에 복사됨 (`audit_summary.json:5`, `audit_summary.json:245`) |

생성 규칙상 commit rationale은 명시 `Why`가 있을 때만 `commit-message`이고, 없으면 백필 모드에서는 제목을 `(추정)`으로 복사하거나, 비백필 모드에서는 빈 값으로 남는다. backup rationale도 config note가 맞을 때만 그 텍스트를 복사하고, 없으면 filename tag로만 추정한다. 따라서 `inferred=false`를 곧바로 “명시적 non-backup rationale”로 읽으면 안 된다. (`scripts/rationale_hub/rat_core.py:331-356`, `scripts/rationale_hub/rat_core.py:396-408`)

## 3. refs/notes/rationale 감사

- notes 273건은 모두 유효한 JSON이며 원장 commit 레코드와 ID 기준 1:1로 연결된다. (`audit_summary.json:459-489`)
- 내용 기준으로는 non-empty `why` 199건, empty `why` 74건이다. 원장의 empty `why`는 총 76건이지만 그중 3건은 backup 레코드라 notes가 없다. (`audit_summary.json:451-456`, `audit_summary.json:3`)
- note의 `inferred` 분포는 false 77 / true 196으로, 원장 commit 레코드의 false 76 / true 197과 1건 다르다. 차이는 위의 `RAT-C85ed343017c3` stale note다. (`audit_summary.json:451-456`, `audit_summary.json:463-480`)
- 결론적으로 notes는 원장의 독립된 지식 원천이라기보다 commit에 붙은 포인터/요약 mirror다. 복원 카탈로그에서는 원장 JSON을 정본으로 쓰고, notes는 commit 연결 증거로만 써야 한다. 단, `RAT-C85ed343017c3`은 note와 원장 중 어느 쪽도 정정하지 않은 채 “동기화 완료”라고 부르면 안 된다.

## 4. 현재 codebase 기준 가치 평가

평가 방법: 현재 `HEAD` tree에 레코드가 참조하는 repo-internal path가 남아 있는지, commit note가 현재 `HEAD`에 도달 가능한지, rationale이 independent reason인지 메타데이터 반복인지를 함께 봤다. path 존재는 “현재도 동일 내용”이라는 뜻이 아니라 “현재 코드베이스와 연결 가능한 앵커가 있다”는 뜻이다.

현재성 분포는 repo-internal 참조가 모두 HEAD에 있는 레코드 311건, 일부만 있는 레코드 55건, 내부 참조가 HEAD에 없는 레코드 37건, external-only 190건, 파일 미기록 4건이다. commit 유형 273건은 모두 현재 `HEAD`에 도달 가능했다. (`audit_summary.json:284-355`)

| 가치 tier | 건수 | 현재 codebase 판정 |
|---|---:|---|
| `retain-current-decision` | 7 | 복원 가치가 높은 non-inferred rationale. non-backup 4건 + backup 3건. (`audit_summary.json:491-501`, `audit_summary.json:534-548`) |
| `retain-operational-history` | 6 | explicit하지만 대상이 external dispatch/config이거나 파일 미기록 dispatch라서 제품 코드 rationale이 아니라 운영 이력. (`audit_summary.json:549-563`) |
| `limited-operational-context-current-path` | 25 | config-note 복사 추정이지만 참조 repo path가 현재 HEAD에 있음. 캠페인 맥락으로만 제한 사용. |
| `limited-operational-context-external-or-missing` | 87 | config-note 복사 추정이며 external/missing 대상. 현재 코드 지식으로는 제외. |
| `index-only-inferred-commit` | 197 | 전부 현재 HEAD에 도달 가능하지만 `why`가 commit subject의 반복이라 independent rationale이 아니다. 인덱스로는 쓸 수 있으나 지식 카탈로그의 “이유”로는 제외. |
| `backup-tag-only-low` | 199 | 생성 텍스트 자체가 상세 이유 미기록이라고 말한다. backup provenance 외 가치가 낮다. |
| `empty-no-rationale` | 76 | rationale 없음. 지식 복원 대상에서 제외. (`audit_summary.json:494-501`, `audit_summary.json:565-572`) |

### 유지 후보 7건

현재 코드 연결성이 있는 최상위 후보는 다음과 같다.

1. `RAT-C5ae88915c509` — publish-review allow 43건 등록의 이유를 commit message가 직접 설명; `configs/git-guard-allow.json`이 HEAD에 있다. (`substantive_noninferred_records.json:2-15`)
2. `RAT-C32aab7a59e39` — 작업트리 위생과 빌드 산출물 노이즈 방지; `.gitignore`가 HEAD에 있다. (`substantive_noninferred_records.json:161-174`)
3. `RAT-Cb9db651bed9e` — OAuth keepalive 판정 진실성과 빠른 auth_check 추가; 참조 스크립트 4개가 HEAD에 있다. (`substantive_noninferred_records.json:176-193`)
4. `RAT-20261110-115015-310761a4` — rationale-hub v1 도입과 index.lock로 인한 commit deferred 사유. `scripts/rationale_hub`와 `.githooks/post-commit`은 남아 있으나 `docs/rationale-hub`는 없으므로 some-internal로 본다. (`substantive_noninferred_records.json:62-77`)
5. `RAT-20261110-114421-b126e416` — `rat_core.py` promotion cache ref-race/redaction repair 전 preimage 보존. (`substantive_noninferred_records.json:32-45`)
6. `RAT-20261110-114705-a384b683` — `collect.py`의 `0x800710E0` 처리와 index.lock age metric 추가 이유. (`substantive_noninferred_records.json:47-60`)
7. `RAT-20261110-115232-ac153738` — `rat_cli.py` stage-isolation/exit-code/dedup repair 전 preimage 보존. (`substantive_noninferred_records.json:120-133`)

### 운영 이력으로 분리할 6건

`dispatch.config.json` external backup 1건, dispatch config 변경 1건, rationale-hub 배치 dispatch 4건은 명시적이지만 현재 제품 소스 rationale이 아니다. 에이전트 운영 복원 범위에서는 보존하고, 제품 아키텍처/코드 지식 카탈로그에는 넣지 않는 것이 맞다. (`substantive_noninferred_records.json:17-31`, `substantive_noninferred_records.json:79-119`, `substantive_noninferred_records.json:134-160`)

## 5. 복원 카탈로그 반영 권고

1. **현재 지식 후보는 7건만 승격**하되 backup 3건은 “preimage preservation rationale”로 표시하고, 실제 설계 결정처럼 과대 해석하지 않는다.
2. **운영 이력 6건은 별도 도메인**(`agent-ops`/`dispatch-history`)로 분리한다.
3. **config-note backup 112건은 28개 note 단위로 dedupe**한다. 동일 문장을 112개 파일 각각의 독립 이유로 취급하면 false precision이 생긴다.
4. **commit-subject 197건과 filename-tag 199건은 rationale이 아니라 provenance/index 메타데이터**로만 유지한다.
5. **empty 76건은 복원 지식에서 제외**한다.
6. notes를 mirror로 사용하기 전에 `RAT-C85ed343017c3`의 stale 내용 1건을 교정하거나, 최소한 카탈로그에 `note-content-mismatch` 경고를 남겨야 한다. 이번 작업은 읽기 전용 감사이므로 원장/notes를 수정하지 않았다.

## 6. 한계

- backup 파일 자체의 바이트 복원 가능성이나 외부 `C:\Users\nninn\grokbot-tools` 대상의 현재 존재 여부는 현재 codebase 기준 평가에 포함하지 않았다.
- `HEAD` path 존재 여부는 current-linkage의 하한 증거다. 동일 path의 내용이 rationale 작성 시점과 동일한지까지는 이번 범위에서 검증하지 않았다.
- `ledger_verify`의 `scan_clean` 위반 0건은 도구가 정의한 secret pattern 기준의 결과이며, 모든 민감정보 유형에 대한 절대 보증은 아니다. (`scripts/rationale_hub/ledger_verify.py:10-19`, `ledger_verify.json:2-17`)
