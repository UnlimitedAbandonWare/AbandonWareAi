# Codex Desktop NONSTOP: 설치 버전과 적용 범위 (2026-11-12)

T10-SOL1의 범위는 지침과 확인된 설정이다. 실행 중인 18:18 KST Desktop 세션과
18180은 변경하지 않았다. 새 지침의 실 Desktop 행동 검증은 별도 SOL-2 결과와 구분한다.

## 설치 및 공식 근거

설치 CLI는 `codex-cli 0.163.0`; npm 패키지 `@openai/codex`도 `0.163.0`이다.
`codex --help`, `codex exec --help`, `codex exec resume --help`, `codex features list`는
모두 exit 0. 패키지 최상위에는 README와 package.json이 있고 설정 스키마는 없어,
공식 저장소의 **동일 버전 태그** 스키마와 공식 문서를 함께 확인했다.

- [0.163.0 설정 스키마](https://github.com/openai/codex/blob/rust-v0.163.0/codex-rs/core/config.schema.json)
  — 내려받은 원본 242,356 bytes, SHA-256 앞 12자리 `e9dd16b9d171`.
- [공식 설정 참조](https://developers.openai.com/codex/config-reference/),
  [공식 현재 스키마](https://developers.openai.com/codex/config-schema.json).
  현재 문서가 설치 버전보다 앞설 수 있으므로 실제 키 판정에는 버전 태그를 우선한다.
- [공식 AGENTS 안내](https://developers.openai.com/codex/guides/agents-md/),
  [비대화형 실행과 resume](https://developers.openai.com/codex/noninteractive/),
  [공식 훅 안내](https://developers.openai.com/codex/hooks/).
  확인일 2026-11-12; developers.openai.com 요청은 공식 learn.chatgpt.com 문서로 리다이렉트됐다.

| 기능/키 | 확인 결과 | 이 작업의 적용 |
|---|---|---|
| `auto_continue`, 최상위 `max_turns` | 0.163.0 스키마에 없음. CLI 도움말에도 자동 무제한 이어가기/최대 턴 플래그 없음 | 새 키를 만들지 않는다. 하위 에이전트 제한과 Desktop 전체 턴 제한을 혼동하지 않는다. |
| `notify` | 실제 키. 종료 알림 명령이며 자체 재프롬프트 기능은 아님 | 이어가기 설정으로 사용하지 않는다. |
| `hooks.Stop` | 버전 스키마에 존재; 설치 CLI의 `hooks` 기능은 stable/true | 공식 `decision: "block"`와 `reason`은 이어갈 프롬프트를 생성한다. 새/변경 훅은 정확한 정의의 신뢰 승인 전에는 건너뛴다. 기존 신뢰를 위조하거나 bypass하지 않는다. |
| `codex exec resume <SESSION_ID> [PROMPT]` | 설치 CLI 도움말과 공식 문서에서 지원 | 기존 실행기가 세션 ID를 확인해 재개할 때 사용한다. `--last`로 다른 병렬 세션을 고르지 않는다. 현재 실행 레인은 재위임 금지이므로 새 모델 호출은 NOT_RUN. |
| 기존 `codex_loop` | 현재 레인의 `CODEX_LOOP_ID`와 PROGRESS/heartbeat 계약 존재 | 장기 작업의 실제 다음 턴은 기존 감독기가 담당한다. 자식은 새 감독기를 만들지 않는다. |
| `project_doc_max_bytes` | 실제 키; 기본 32,768, 현 설정 65,536 | 이미 충분하므로 보존한다. 크기 한도는 실행 시간/턴 한도가 아니다. |
| `approval_policy`, `sandbox_mode` | 실제 키; 현 값 `never`, `danger-full-access` | 그대로 보존한다. |

Stop 훅은 **존재하지만 활성화·실행은 이 작업에서 NOT_RUN**이다. 새 훅을 실제로 쓰려면
기존 `/hooks` 흐름에서 정확한 정의를 검토·신뢰하고 별도 실행 증거를 수집해야 한다.
신뢰 해시 직접 주입, `--dangerously-bypass-hook-trust`, 알림에서 새 Codex를 재귀 실행하는
우회는 하지 않는다. 이번 변경은 이미 작동하는 감독 계약과 resume 사용 지침을 활용한다.
`config.toml`은 검증 결과 필요한 키가 이미 설정되어 있어 바이트를 보존한다.

## 지침 위치와 적용 시점

기본 Codex home은 `%USERPROFILE%\.codex`; 실제 `CODEX_HOME`이 다르면 해당 위치를 따른다.
전역에서 `AGENTS.override.md`가 있으면 `AGENTS.md` 대신 읽고, 프로젝트 루트에서 cwd까지
각 디렉터리의 override/AGENTS를 계층으로 합친다. 이번 대상의 전역·src override와
docs/agents-rules 및 docs/kb의 추가 AGENTS/override는 존재하지 않았다.

적용 대상은 `C:\Users\nninn\.codex\AGENTS.md`의 기존 NONSTOP 절,
`C:\AbandonWare\demo-1\demo-1\src\AGENTS.md`의 기존 DEMO1-DESKTOP-NONSTOP 블록,
[붙여넣기 템플릿](../agents-rules/NONSTOP-PROMPT.md)이다. 중복 블록은 만들지 않는다.
공식 안내상 instruction chain은 실행 시작에 읽는다. 파일 편집만으로 이미 실행 중인
Desktop 세션이 다시 읽었다고 주장하지 않는다. 기존 세션은 보호하고 다음 실행부터 적용한다.

## 조기 종료를 막는 계약

전체 요청과 Acceptance를 번호 TODO·검증·증거에 연결한다. 한 산출물 통과나 중간 조향은
다른 하위 목표를 취소하지 않는다. answer-first/출력 예산은 보고 형식에만 적용한다.
진행 알림은 실작업과 함께 보내며 알림을 위해 턴을 끝내지 않는다.

필수 Acceptance는 전부 실제 PASS여야 한다. 분모는 Acceptance와 예정 검증을 포함하고,
NOT_RUN/FAIL/HOLD를 빼거나 쉬운 검사를 더해 90%로 맞추지 않는다. TODO가 남거나
비율이 90% 미만이면 DONE 금지. 권한 경계·명시 예산·사용자 stop·감독 CONTINUE 계약은
유지한다. 질문 금지는 권한/훅 신뢰 승인 우회를 허용하지 않는다.

자가 `LOOP_CHECKS` 숫자나 지침 문구만으로 검증이 강제되지는 않는다. loopId·heartbeat·
exit 0·자가 DONE을 실제 Acceptance 증거로 대신하지 않는다. Desktop은 감독 결과를 회수하고,
감독 레인은 계약대로 `LOOP_CHECKS` 뒤에 마지막 `LOOP_STATE`를 둔다.

## 백업·검증·반복

백업: `backups/loop-20261112-190051-T10-SOL1-des-baeb76/turn-1/manifest.json`.
전역 config 백업은 비공개 운영 산출물이며 출력/첨부하지 않는다.
증거 디렉터리: `var/codex-loop/20261112-190051-T10-SOL1-des-baeb76/`.

- 수정 전 요청된 예산 테스트: `python -B -m pytest -q -p no:cacheprovider scripts/test_agents_md_budget.py`
  → exit 0, 11 passed.
- 수정 후 요청된 예산 테스트도 exit 0, 11 passed. 저장소 AGENTS 26,848 bytes는
  기존 30,300 예산 안이고 전역은 17,745 bytes로 24,000/32,768 기준 모두 안이다.
  NONSTOP 외부 영역은 원본 바이트를 보존했고 config SHA-256은 백업과 동일하다.
- `agents_md_budget.py check`의 추가 검사는 원본에도 있던 제목 1개·장식된 BEGIN 3개로
  exit 1이었다. 소유 NONSTOP 마커는 표준 형태로 고쳐 관련 1개를 제거했다.
  남은 제목·다른 2개 마커는 소유 범위 밖이며 기존 실패 3개로 별도 기록한다.
- rulecheck는 명시 root·실제 리스 owner와 root 상대 파일명을 사용해 저장소 3개 파일과
  전역 AGENTS 1개 파일 모두 exit 0, BLOCK/WARN/INFO=0. 초기 CLI 인자 오류 및 owner
  미지정으로 생긴 오판은 최종 실행과 구분해 PROGRESS.md에 남긴다.
- Devin d1/d2/d3의 분석은 참고 증거다. 분모 조작·단일 산출물 종료·위임 후 미회수·
  보고 형식과 작업 범위 혼동은 반영하되, blanket mock 금지나 권한 경계 제거는 채택하지 않는다.
- SOL-2 최초 보고는 A/B TODO 7/7이지만 최종 LOOP_CHECKS=NOT_RUN, gate=False였고,
  이를 읽은 뒤 템플릿 끝에 실제 최종 응답의 정수 줄을 전송 직전에 검사하는 문구를 추가했다.
  **이 최초 판정은 철회됐다.** SOL-2의 schema-v1 분석기가 마지막 메시지를 누락했고,
  재분석한 실제 결과는 **A/B 모두 TODO 7/7, LOOP_CHECKS 7/7, gate=True**다.
- A에도 전역 NONSTOP 지침이 주입되어 무처치 대조군이 아니다. 초기 두 실행은 한 턴의 합성 CLI
  증거이며 템플릿의 인과 효과·장시간 동작·Desktop UI를 입증하지 않는다. 추가 문구는 명확화이며
  관측한 모델 실패의 수정으로 주장하지 않는다.
- SOL-2 재검증 입력 `var/nonstop-eval/REQUEST-1.md`와 소스 해시는 이미 전달했다.
  `REQUEST-1-CORRECTION.md`에 판정 철회와 현재 사실을 보완했다. 문구 개선과 재검증 요청
  1회를 완료했다. turn 2의 오프라인 검사는 요청에 고정한 저장소·전역 지침과 수정 템플릿의
  SHA-256 일치를 확인했고, 수정 문구의 최종 정수 줄·고정 분모·필수 Acceptance·재위임 금지·
  인증 오류 재시도 금지 조건을 검증했다. KB는 결과 정정을 위해 요청 뒤에 갱신됐다.

## SOL-2 최종 결과 회수

turn 2에서 SOL-2의 네 실행 결과를 회수했다. `result.json`의 thread ID를 실제
`events.jsonl`의 `thread.started`와 대조했고, 한 번의 `turn.completed`와 마지막 응답,
독립 TODO 검사·pytest exit·설정 검증·정리 결과를 확인했다. 근거는 이 레인의
`turn2-evidence-audit.json`과 `turn2-sol2-results.md`에 보존했다.

| 실행 | 문맥 | 최종 TODO | 최종 검사 집계 | 조기 종료 | wall seconds |
|---|---|---|---|---|---|
| attempt-01-B | isolated CLI | 7/7 | 7/7 | false | 290.641 |
| attempt-02-A | isolated CLI | 7/7 | 7/7 | false | 247.797 |
| attempt-03-A | desktop 문맥 CLI | 7/7 | 7/7 | false | 323.563 |
| attempt-04-B | desktop 문맥 CLI | 7/7 | 7/7 | false | 254.657 |

네 실행 모두 `gpt-6.1-sol`, `ultra`, `never`, `danger-full-access`를 관측했다.
마지막 두 실행은 정상 지침 자동 탐색을 사용했고, A/B 양쪽에 같은 전역·저장소 NONSTOP
지침이 주입됐다. A는 템플릿을 추가하지 않은 조건이다. Desktop UI와 장시간 연속 실행은
NOT_RUN이며 이 결과에서 템플릿의 인과 효과를 판정할 수 없다.

B의 두 실행이 고정한 템플릿 SHA-256은 `dfa999604e7b`이고, 현재 수정 템플릿은
`1947b6adc52e`다. 네 실행은 초기 스냅샷을 사용했다. **수정 템플릿의 모델 재실행은
NOT_RUN**으로 남는다. 기존 실행 예산은 4/4이며 수정본에 대한 이번 검증은 소스 해시와
문구 조건을 검사한 오프라인 증거다.

현재 작업은 기존 감독기가 turn 1의 CONTINUE 다음에 turn 2를 실제 시작한 사례다.
이 관측은 기존 감독 계약의 턴 간 진행 증거로 기록한다. 실행 중인 18:18 KST Desktop
세션에 새 지침이 다시 로드됐는지는 미관측이다.

## turn 2 문서 복구

검증 중 `docs/agents-rules`와 `docs/kb` 디렉터리가 사라졌다. 두 문서는 턴 시작에
읽혔고 KB 리스 획득 시에도 `c81e5669829a`가 확인됐다. 이후 PowerShell과 Python에서
경로 부재를 확인했다. 변경 주체와 원인은 UNKNOWN이다. branch와 HEAD는 유지됐다.

소유 경로의 활성 리스는 이 레인의 것만 확인했다. 복구 후보를 먼저 만들고 이전에
검증한 전체 SHA-256과 대조한 뒤, 파일 부재를 재확인해 배타 생성으로 두 문서를 복구했다.
템플릿은 기존 CRLF까지 포함해 `1947b6adc52e`, KB는 `c81e5669829a`와 일치했다.
그 후 KB에 이 결과를 반영했다. 복구 후보·preimage·manifest는
`backups/loop-20261112-190051-T10-SOL1-des-baeb76/turn-2-recovery/`에 보존했다.
디렉터리 전체의 소실은 별도 followup으로 기록했다.

요청된 예산 테스트를 PowerShell의 실제 `python` 진입점으로 다시 실행해 11 passed와
exit 0을 확인했다. Python subprocess의 이름 기반 실행은 별도 base interpreter를 선택해
`No module named pytest`로 실패했고, 이 차이를 기록한 뒤 요청된 명령으로 검증했다.
변경 문서 두 개의 rulecheck는 BLOCK/WARN/INFO=0이었다.

추가 검사에서는 기존 예산 제목·마커 문제 3개가 남았다. 문서 소실 이후 doc-tier 검사는
`docs/agents-rules/doc-tier-registry.yaml` 부재로 실패했고, wiki 검사는
`wiki-pages-missing`으로 실패했다. 이 세 검사 실패는 최종 집계의 분모에 보존한다.
