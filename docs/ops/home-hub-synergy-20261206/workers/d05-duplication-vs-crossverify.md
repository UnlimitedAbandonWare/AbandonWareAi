# d05 — Codex Desktop · Antigravity Desktop · CLI · Devin 중복 작업 vs 정상 교차 검증 분류 보고서

- **감사 기준 시각**: `2026-12-06T08:09Z`
- **근거 자료**:
  - `var/home-hub-synergy-20261206/baseline/codex_friction.json` (Codex 최근 3일 `529`개 명령 실행 로그)
  - `var/home-hub-synergy-20261206/baseline/codex_efficiency.json` (`AGENTS.md` `30`회·`SKILL.md` `40`회 반복 열람 통계)
  - `var/home-hub-synergy-20261206/baseline/agy_patterns.json` (Antigravity Desktop 세션 도구 패턴)
  - `var/home-hub-synergy-20261206/sol/sol-2.md` (SOL 6.2 제2세션 심층 비교)
  - `var/home-hub-synergy-20261206/sol/sol-5.md` & `sol-5-r2.md` (SOL 6.2 제5세션 실제 반례 적발 사례)

## 1. 비효율적 중복 작업 vs 정상·필수 교차 검증 구분표

| 구분 | 관측된 현상 (실측 수치) | 판정 | 근거 및 조치 |
|---|---|---|---|
| `codex exec` 단발 호출마다 `AGENTS.md`·스킬 재열람 | 세션당 평균 180초 소비 (`agentsMdReads=30`, `skillMdReads=40`) | **비효율 중복 (개선)** | 동일 스레드 `exec-resume --session-id` 재사용 및 검증 프롬프트에 대상 파일·영수증 경로만 핀 고정하여 토큰 캐시 재사용 |
| PowerShell 인코딩·인자 분해 재시도 루프 | `529`회 명령 중 `15.34%` 실패 (`rg` 미설치/경로 오류 `47/176`, `-Pawx.splitBuildOutputs=true` 점 분리, `>` UTF-16LE BOM `23`건) | **비효율 중복 (개선)** | Gradle `-P` 인자 따옴표 필수화(`"-Pawx.splitBuildOutputs=true"`), 파일 기록 시 Python UTF-8 직기록 사용 |
| 24시간 초과 미종료 저널로 인한 리스 재시도·승격 보류 | `256`개 `in_progress` 중 `251`개가 24시간 초과 방치되어 후속 `--strict` 검사 반복 실패 | **구조적 병목 (패치 완료)** | `scripts/agent_scope_lease.py` 패치로 미청구 노후 저널만 비차단 분류, 활성·최근·claim 보유 저널은 엄격 차단 유지 |
| Antigravity 구현 후 SOL 6.2 제5세션(`sol-verifier`) 반례 검증 | 1차에서 `--root X status` 버그·`골절 진단` 절 혼합 누락·`Alt+G` 모달 충돌 적발, 2차에서 `서버에서 비염 진단` 적발 | **정상·필수 교차 검증 (유지·강화)** | 동일 에이전트 자가 판정으로는 놓친 실제 엣지 케이스 4건을 배포 JAR `jshell` 로드 검증으로 적발해 패치 완성도를 높임 |
| `chat_patch_verify_cycle.py` 빌드 게이트 + 실브라우저 검증 | JUnit `442+` 테스트 통과 후에도 모바일 `390×844`에서 `scrollWidth=432`(`42px` 넘침) 실측 발견 | **정상·필수 교차 검증 (유지)** | 단위 테스트와 실브라우저 렌더링 검증은 계층이 다르며 중복이 아님 (`chat-signature-layer.css` `auto` 보정으로 해결) |
| 동시 가동 중인 동료 세션(`agy-ctx-opt-20261206`)과 본 캠페인 | `BOARD.md` 의도 선언 및 `agent_scope_lease.py` 파일 비겹침 리스로 동시 진행 | **정상 병렬 분담 (보존)** | 동료 세션 소유 `scripts/agy_*.py` 11개 파일 무접촉 보존, 본 캠페인은 제품 UI·분류기·리스 스크립트만 수정 |

## 2. 정착된 최적 지휘·협업 프로토콜

1. **사전 분석 → 즉시 소규모 리스 패치 연결**: 분석 보고서만 누적하지 않고, 확인된 병목(`subagent_router.py`, `agent_scope_lease.py`, `QueryRiskClassifier.java`, `/chat` 기기 허브)을 파일 비겹침 리스 단위로 즉시 패치·검증·리스 해제(`done`)까지 한 호흡에 완결.
2. **구현자(Antigravity/Devin) ≠ 검증자(SOL-5 read-only)**: SOL-5는 제품 소스를 절대 직접 수정하지 않고 읽기 전용 샌드박스에서 배포 JAR과 브라우저 영수증을 반례 공격하며, 발견된 반례만 짧은 리스로 재교정.
