<!-- T1 Rule: Token Saturation & Output Compression SSOT (referenced by GEMINI.md) -->
# DEMO1-MAX-TOKEN-SATURATION (Codex Token Diet & Devin Output Compression)

> **목적**: Codex Desktop(`gpt-6.2-sol`)의 컨텍스트 오염·중복 읽기·직렬 폴링·대형 로그 소비를 억제하고, Devin 20기 오케스트레이션 처리량을 최대화하는 SSOT 규약.

## 1. 핵심 5대 전개 규칙 (Zero Token Waste)
1. **컨텍스트 사전 팩(`CONTEXT_PACK.md`) 우선**: `AGENTS.md`, `docs/PROJECT_STATUS.md`, `.agents/skills/*/SKILL.md`를 매 세션 반복 재독하지 말고 시작 1회 `python -B scripts/codex_turn_start_cli.py --ask "<요청>" --for-codemode`로 점검한다. STALE 시 `python -B scripts/build_codex_context_pack.py --write`로 갱신한다.
2. **N회 읽기 → 1회 배치 실행**: 다수 파일 슬라이스·존재·해시 확인은 순차 `Get-Content` 루프 대신 `python -B scripts/codex_batch_exec.py --slice ... --max-bytes 14000` 1회로 통합한다. 대량 검색(`rg`)은 `python -B scripts/codex_safe_search.py --summary`로 트리아지한다.
3. **직렬 `wait` 금지 → 배치 대기 + 압축 결과**: Devin/SOL 대기 시 단건 `wait` 루프를 금지하고 `devin_sub_wait(run_ids=[...], wait_mode="all", poll_sec=15)` + `devin_sub_results_batch(run_ids=[...], compact=True)` 또는 `python -B scripts/devin_fleet_orchestrate.py status --delta`를 사용한다.
4. **워커 결과 압축 (`< 3 KB` SOL 패킷)**: Codex는 20기 `result.md`/전체 로그를 직접 열지 않고 `scripts/devin_sol_evidence_packet.py` 및 `scripts/devin_fleet_orchestrate.py finalize --rollup --sol-digest <path.md>`가 생성한 `SOL_DIGEST`와 SHA-256 검증 요약만 판정에 사용한다.
5. **모호한 출력 절단 방지**: `--max-bytes`, `--compact`, `--summary`, `--json`을 기본 적용해 stdout 절단(`truncated output`) 및 불필요한 재호출을 차단한다.

## 2. 문서·보고서 상한 예외 (GEMINI.md §4-1 연계)
- 일상 상태/조회 보고서는 **핵심 결론 우선 30줄 이내**를 기본으로 유지한다.
- 사용자 요청에 **"깊게 / 자세히 / 교차검증 / 전체 분석 / 오케스트레이션 리포트"**가 명시된 최종 종합 답변 및 설계 아티팩트에 한해 30줄 상한을 자동 해제하고 표·파일 경로·검증 수치 중심으로 전개한다(추측·미확인 내용 생성 금지).
