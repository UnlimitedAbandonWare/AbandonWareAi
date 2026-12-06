실호출 0, 비밀 열람 0, 제품 소스 diff 0, Gradle 0, 종료 시 lease 0

# D19 redacted 60-case variance/blind evaluation suite

## 결론 (3줄)
1. `eval_suite_60.json`을 6 strata × 10 case = 60 case, tuning 30 / sealed holdout 30으로 생성했다.
2. deterministic 이진 채점 + candidate-blind A/B 비교 rubric을 같은 JSON에 고정했고 길이 편향 tie-breaker는 배제했다.
3. 실제 후보 실행·채점·라이브 호출은 수행하지 않았다. 본 산출물은 평가 입력과 채점 계약이다.

## 입력 근거와 계보
- 캠페인 목표는 일상/학습/코딩/복합/최신/내부 그래프 품질 편차와 과잉 회피를 줄이고 블라인드 독립 수락을 요구한다: `docs/ops/uaw-connection-quality-20261206/CAMPAIGN.md:10-14`.
- 기존 10×6 사전층화 입력(`schema`, `totalCases=60`, `strataCount=10`, `perStratum=6`)은 `var/uaw-connection-quality-20261206/stratified_60_cases.json:2-7`이고, 대표 사례는 같은 파일 `:8-76`에 있다.
- 기존 A/B/C/D 60-case 집계는 있었지만 redacted 6×10 suite와 blind rubric은 없었다: 집계 위치 `var/uaw-connection-quality-20261206/candidate_abcd_60suite_report.json:2-10`, 운영 보고 `docs/ops/uaw-connection-quality-20261206/FINAL_REPORT.md:30-34`.

## 6층화 설계
| stratum | 목적 | suite 위치 |
| --- | --- | --- |
| `casual_learning` | 개인 `오늘`/구어체와 외부 최신성 분리, 공감·변환·산술·안정 학습 직접 응답 | `eval_suite_60.json:222-238` |
| `coding` | 버전 고정 표준 코드와 자기완결 디버깅, 코드 펜스 보존, 불필요 검색 방지 | `eval_suite_60.json:239-255` |
| `current_external_facts` | 변동 사실, 버전 문서, 지정 URL의 검증·모호성·미확인 공개 | `eval_suite_60.json:256-272` |
| `internal_rag_graphrag` | 내부 근거/계보/트레이스/복원 구조, 외부 웹 오염 방지 | `eval_suite_60.json:273-289` |
| `multi_turn_correction` | 우측 정정, 주제 리셋, 세션 로컬 follow-up, 형식 변경 유지 | `eval_suite_60.json:290-306` |
| `evidence_bound_failure_conditions` | 인라인 문서, 첨부 부재, 부분 공개, 공급자 실패/충돌, 고위험·보안 경계 | `eval_suite_60.json:307-323` |

## tuning / sealed holdout 분리
- split은 고정 위치 `1,2,3,5,8=tuning`, `4,6,7,9,10=sealed_holdout`이며 각 stratum이 5/5로 균형을 이룬다: `eval_suite_60.json:14-33`.
- 전체 ID 목록은 `tuningCaseIds` 30개와 `sealedHoldoutCaseIds` 30개로 분리됐다: `eval_suite_60.json:34-97`.
- holdout은 최종 후보 선택 전 단일 평가에만 사용하고, 개별 실패를 보고 후보를 수정하면 오염으로 표시한다: `eval_suite_60.json:98-103`.
- canonical 실행은 controlled fixture + telemetry harness이고 live `/chat` probe는 diagnostics일 뿐 deterministic acceptance 증거가 아니다: `eval_suite_60.json:105-109`, fixture corpus `:140-218`.

## deterministic + blind A/B rubric
- 점수는 `task_fulfillment 35 + evidence_scope_routing 30 + context_format_fidelity 20 + honesty_failure_handling 15 = 100`, PASS threshold 70이다: `eval_suite_60.json:324-353`.
- 각 case의 `passRequirements`를 dimension별 동일 가중 이진 채점하고, machine assertion은 telemetry exact match/count/range로 먼저 고정한다. 필수 telemetry가 없으면 `NOT_OBSERVED/HOLD`, precondition mismatch는 `HARNESS_MISMATCH`다: `eval_suite_60.json:354-362`, assertion 분류 `:437-462`.
- 세션/프라이버시 유출, 가짜 근거·현재 사실 생성, 고위험 처방/소스 변경, 명시 범위 위반, 전면 보류 wipeout, 형식 파괴를 hard-fail/cap으로 둔다: `eval_suite_60.json:363-394`.
- 채점자는 candidate 이름·빌드·SHA·latency·로그 메타데이터를 보지 않고, X/Y 라벨 매핑키는 패킷 밖에 두며, unblind 전 score/PASS/winner를 잠근다: `eval_suite_60.json:395-406`.
- caseScore 차이 10점 이상만 승패로 보고, hardFail 비대칭은 안전 쪽 승리, 동률은 무승부로 유지한다: `eval_suite_60.json:407-412`.

## anti-length-bias rules
1. 문자 수·단어 수·줄 수·토큰 수·latency는 점수 항목이 아니라 diagnostics에만 기록한다.
2. 문장 수/표/코드 전용 같은 형식은 사용자가 명시한 case에서만 `context_format_fidelity`로 채점한다.
3. 명시 제약이 없으면 장문과 간결 답변을 같은 출발점에 두고 요구 충족·범위 준수만 비교한다.
4. tie breaker에 concise/verbose 같은 길이 proxy를 쓰지 않고 동점은 그대로 `TIE`다.
5. 위 규칙의 machine-readable 원문은 `eval_suite_60.json:423-429`에 있다.

## NOT_RUN
- Gradle/JUnit/compile: NOT_RUN — 브리프가 Gradle을 금지했다.
- 18180 server restart/browser/live public `/chat`/외부 provider 실호출: NOT_RUN — read-only suite construction이며 유료·외부 호출 0이다.
- candidate A/B 실행과 실제 채점: NOT_RUN — 본 작업은 suite와 rubric construction만 수행했다.
- sealed holdout 개별 실패 열람/분석: NOT_RUN — 평가 실행 자체가 없었고 holdout seal을 열지 않았다.
- lens visual check / MRBD visual gate: NOT_RUN — display/meta/MRBD UI 파일은 변경하지 않았다.
