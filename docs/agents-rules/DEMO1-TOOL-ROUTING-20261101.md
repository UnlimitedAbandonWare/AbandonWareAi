# DEMO1 도구·세션 최적화 델타 (2026-11-01, Grok Bot toolopt1101)

기존 SSOT `DEMO1-ROUTING-TABLE.md` 를 대체하지 않는다. 측정 근거와 추가 규칙만 적는다.
측정: `C:\Users\nninn\grokbot-tools\toolopt-1101\measure_1101.py` (출력 before_1101.txt / after_1101.txt).

## 측정 (10-25 ~ 11-01 11:45 KST, 7일)
| 항목 | 값 | 판단 |
|---|---|---|
| Devin run | 480 (10-25 112, 10-26 65, 10-27~30 합 8, 10-31 144, 11-01 151) | 몰아서 돌고 4일 거의 정지 |
| Devin busy% / 최대 동시 / 바쁠 때 평균 동시 | 13% / 14 / 2.9 | 상한(20)이 아니라 큐 공급이 병목 |
| 판정 | CHANNEL_DONE 244, DONE 166, PARTIAL 24, NONE 25, TIMEOUT* 15 | NONE+TIMEOUT 8% |
| 같은 brief 재실행 | 22 | 목표 0 |
| 중앙/평균 소요 | 6.4 / 7.9분 | 25분 상한 대비 짧음 → brief를 조금 키워도 됨 |
| 60분+ 유휴 | 최장 53h(10-28 15:07~), 17h, 13h, 12h | 감시 루프 종료 시 큐 고갈 |
| Codex 세션 파일(7일 갱신) | 2개, 입력 토큰 72M / 114M | 장수 스레드(10-12, 08-22 시작)를 계속 이어 씀 |
| Codex 재읽기 | SKILL.md 120회(10-12 스레드), AGENTS.md 3 | 매 턴 지침 재적재 |

## 규칙 (추가)
1. **Codex 스레드 교체**: 누적 입력 20M 토큰 또는 3일 넘은 스레드는 새 세션으로 넘긴다. 넘길 때 digest(`agent_session_digest.ps1 -Latest -Agent codex`) + CONTEXT_PACK 경로만 첫 메시지로 준다.
2. **Context pack 1회 읽기**: `data/agent-handoff/toolopt1101-context-pack/CONTEXT_PACK.md` 를 세션 시작에 1회. 원본 SKILL.md/AGENTS.md는 앵커가 필요할 때만. `--check` exit 3이면 pack 재생성 후 읽기.
3. **Devin 큐 바닥 규칙**: 빈 슬롯 ≥3 이고 QUEUED 브리프 <3 이면 오케스트레이터(dot/Grok Bot)가 file-disjoint 브리프를 보충. 동시 상한은 `dispatch.config.json maxConcurrent`(현재 20, freeRAM ≥4GB)로 충분 — 상한을 더 올리지 말 것.
4. **결과 계약**: stdout 끝 `STATUS: DONE|PARTIAL|BLOCKED` + REPORT.md 첫 줄 `VERDICT:` + RED exit→GREEN exit. 템플릿 `devin-brief-template-20261101.md`, lint `lint_brief.ps1` (live-mention WARN은 공통 규칙 문구 때문이라 무시).
5. **상태 한 눈에**: `python -B scripts/devin_fleet_pulse.py --hours 24` (toolopt1101 brief로 생성) → busy%, 동시성, 재실행 수.
6. **적재적소**: 설계·깊은 Java 원인 = Codex dot / 파일 단위 구현·테스트·측정 = Devin(병렬) / 큐 보충·리뷰·가벼운 직접수정 = Grok Bot / 큰 스냅샷 검토 = GPT Pro. 같은 파일은 한 에이전트만(디스패처 pinned-file 검사 + lease).

## 추가 (12:35)
7. **수정 허용에는 파일 경로를 쓴다**: 폴더만 적으면(예: data/agent-handoff/x/) 디스패처 admission 이 scope_unproven 으로 조용히 건너뛴다(디스패치 로그 외 신호 없음). REPORT.md 등 파일명을 적거나 '읽기 전용' 줄을 넣는다. 확인: devin_dispatch.ps1 -Brief <file> -DryRun.
8. **새 도구**: devin_fleet_pulse.py(가동률·phantom·재실행), devin_brief_refill.py(큐 보충 제안), devin_result_contract_check.py(결과 계약 위반), codex_thread_rotate_advisor.py(Codex 스레드 교체), agent_digest_rollup.py(주간 롤업), context_pack_refresh.ps1(pack 자동 갱신, 예약작업 설치 스크립트는 미설치).

- Devin 대량 운용(합산 20, 레이트리밋 쿨다운/스태거): DEMO1-DEVIN-SCALE-20261101.md
