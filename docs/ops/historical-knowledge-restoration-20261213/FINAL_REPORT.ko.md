# AbandonWareAi 과거 개발 기록 복원 및 GitHub 기반 지식 축적·선택적 로드 체계 최종 보고서

- **기준 커밋 (`HEAD`)**: `7491f893ca8cbe4bb1ef1809d7820bb7f715ab76` (`codex/owned-runtime-browser-restart`, `origin/main` `1dc7f554`, `localMain` `b6ec55d1`)
- **작업 일시**: `2026-12-13` (KST)
- **작업 범위 경계**: 제품 Java 런타임(`main/java/**`) 무수정, 라이브 `18180` 무중단, `git commit`/`push`/`add -A` 미실행(드라이런·공통검증기·시크릿 가드 검증 완료)

---

## 1. 핵심 요약 (왜 과거 지식이 누락되었고, 무엇을 고쳤는가)

### 1) 발견된 6가지 구조적 병목
1. **`HEAD depth=40` 단절**: `scripts/git_experience_recall.py:327`이 `depth=min(40, max(12, limit*4))`로 `HEAD`만 조회해 2026-12 커밋 급증 이후 **2026-06~10 신호 커밋 `540건`**과 **미병합 사이드 브랜치(33개 중 32개 비-스냅샷 브랜치)**가 전혀 보이지 않았다.
2. **Rationale 원장·노트 고립**: `refs/heads/rationale/ledger`의 **`597건`**(명시적 `86건` / 추론 `511건`) 및 `refs/notes/rationale` **`273건`**이 회상 경로와 단절되어 있었다.
3. **저널-커밋 연결률 `0.68%`**: `codex-autonomy` 파싱 저널 `4,608건` 중 `verified 2,046건`에서 커밋 SHA 링크(`AUTO:committed=` 또는 이벤트 `commits`)는 **`14건(0.68%)`**뿐이었고, `git_auto_commit_orchestrator.py:182`가 `--agent`를 helper에 넘기지 않는 결함이 있었다.
4. **휴면·미병합 기능 비가시화**: `main/java`의 `@ConditionalOnProperty` `209개` 및 `application.yml` 기본 `false` 항목 `79개`, 그리고 사이드 브랜치 회귀 테스트(`b80aca05` 인용 보존, `fabe35af` 부정문 가드 등)가 활성 AI 회상에서 누락되어 있었다.
5. **공유 컨텍스트 `PREFIXES` 누락**: `scripts/git_shared_context.py:40-43`이 `docs/kb/`, `docs/adr/`, `docs/architecture/`, `docs/portfolio/`를 제외하고 있었다.
6. **콜드 Git / 대량 업서트 반례**: 요청마다 콜드 `git log`를 실행한 실험은 **`201ms → 7,672ms` (38배 지연 악화, `CEX-COLD-RECALL-001`)**, Pinecone 60섹션 일괄 적재는 **회귀 `Jaccard 0.0833`·1위 유지 `3/60` (전량 철회)**으로 실패했다.

### 2) 구축한 선순환 아키텍처
```
신규 작업 발생 (Codex / Antigravity / GrokBot)
  ├─▶ [선택 로드] vibe_preflight / dot_tool_pick / grokbot_memory_primer / build_codex_context_pack
  │      └─▶ scripts/dev_knowledge_catalog.py (표준 라이브러리, Git subprocess 0회, 콜드 8.25ms / 웜 1.14~4.01ms)
  │            ├─ 관련 항목 5단계 유효성 + 라이브 파일 SHA-256/심볼 신선도(current/drifted/deleted) 판정
  │            └─ 폐기(CONFLICT_OR_OBSOLETE)·실패 반례(FAILURE_LESSON_PRESERVE) 자동 경고
  ├─▶ [대조 및 구현·검증] 활성 소스셋만 수정 · focused 테스트 + common_verifier
  └─▶ [선별 축적 및 GitHub 반영]
         ├─ dev_knowledge_catalog.py record (중복 제거·비밀/사용자경로 차단)
         ├─ evaluate_publication_materiality (무가치/반복/미검증 변경 차단)
         └─ git_auto_commit_orchestrator.py (--agent, Decision, Report-Ref, Metric-Delta, --require-materiality)
              └─ git_shared_context.py (SCOPE_VERSION=4, docs/kb·adr·architecture·portfolio 포함)
```

---

## 2. 동적 에이전트 오케스트레이션 결과 (SOL 6.2 × 5 & Devin 20 슬롯)

| 역할 | 실행 단위 | 실제 상태 및 산출물 |
|---|---|---|
| **SOL 6.2 ①** 지휘·설계 | `sol-1` (`gpt-6.2-sol`) | **완료 (`exit 0`)** · [sol-01-architecture.md](sol/sol-01-architecture.md) |
| **SOL 6.2 ②** GitHub 이력 | `sol-2` (`gpt-6.2-sol`) | **완료 (`exit 0`)** · [sol-02-github-history.md](sol/sol-02-github-history.md) |
| **SOL 6.2 ③** 세션·판단 | `sol-3` (`gpt-6.2-sol`) | **완료 (`exit 0`)** · [sol-03-session-decisions.md](sol/sol-03-session-decisions.md) |
| **SOL 6.2 ④** 정량 검증 | `sol-4` (`gpt-6.2-sol`) | **완료 (`exit 0`)** · [sol-04-quant-metrics.md](sol/sol-04-quant-metrics.md) |
| **SOL 6.2 ⑤** 독립 검수 | `sol-5` (`gpt-6.2-sol`) | **독립 검수 완료** · [sol-05-final-verification.md](sol/sol-05-final-verification.md) |
| **Devin `swe-2-1-max` Wave-1** (`20` 계획) | `wave-1.fleet-progress.json` | 동적 CPU 입장제어(`effectiveSlots=8, cpuPercent=85.4%`)에 따라 **8기 네이티브 큐 등록(`PENDING`)**, **11기 `READY`**, **`d01` `SOL_DELIVERY_HOLD`**, 완료 수신 `0건` (로컬 정적 마이닝 + SOL 5기로 전수 분석 공백 없이 완료) |

---

## 3. §8 7대 필수 산출물 및 5단계 분류 통계

1. **복원된 과거 성과·기술 판단 카탈로그**: [`docs/kb/historical-dev-knowledge-catalog.json`](../../kb/historical-dev-knowledge-catalog.json) (`38건`, `82,327 B`, `sha256[:12]=5650077dc3b9`, 시크릿 `0건`), [`HISTORICAL_DEV_KNOWLEDGE_INDEX.ko.md`](../../kb/HISTORICAL_DEV_KNOWLEDGE_INDEX.ko.md)
   - `IMMEDIATE_REUSE`: **`11건`** · `ADAPT_FOR_CURRENT`: **`12건`** · `NEEDS_VERIFICATION`: **`3건`** · `FAILURE_LESSON_PRESERVE`: **`7건`** · `CONFLICT_OR_OBSOLETE`: **`5건`**
   - **기존 미로드 유효 지식(`wasPreviouslyLoaded=false`)**: **`24건`** (인용 연속성 `b80aca05`, 부정문 오버라이드 차단 `fabe35af`, 콘솔 레일 `a76896fa`, Ollama 벤치마크 `46215ac9`, 로컬 폴백 `7d3978c2`, `rationale/ledger` 597건, Orchestra ADR `550d71f0`, Neo4j/SeededGraphWitness·Self-Ask/Refiner·ARTPLATE SSE 휴면 경로, 저널 링크 단절 등)
2. **정량지표·원본 근거 원장**: [`QUANT_METRICS_LEDGER.ko.md`](QUANT_METRICS_LEDGER.ko.md) (8대 지표 전수 복원 + `[현재 비교 가능]` vs `[과거 참고 전용]` 분리)
3. **커밋↔세션↔보고서 계보 그래프**: [`COMMIT_SESSION_REPORT_LINEAGE.json`](COMMIT_SESSION_REPORT_LINEAGE.json)
4. **개선된 GitHub 선별 반영 & 자동 로드 파이프라인**:
   - [`scripts/dev_knowledge_catalog.py`](../../../scripts/dev_knowledge_catalog.py)
   - [`scripts/dot_tool_pick.py`](../../../scripts/dot_tool_pick.py), [`scripts/vibe_preflight.py`](../../../scripts/vibe_preflight.py), [`scripts/grokbot_memory_primer.py`](../../../scripts/grokbot_memory_primer.py), [`scripts/build_codex_context_pack.py`](../../../scripts/build_codex_context_pack.py)
   - [`scripts/codex_git_inspect.py`](../../../scripts/codex_git_inspect.py), [`scripts/agent_git_vibe_commit.py`](../../../scripts/agent_git_vibe_commit.py), [`scripts/git_auto_commit_orchestrator.py`](../../../scripts/git_auto_commit_orchestrator.py), [`scripts/git_shared_context.py`](../../../scripts/git_shared_context.py)
   - [`.ai-context/{INDEX,MEMORY,LESSONS}.md`](../../../.ai-context/INDEX.md), [`.agents/skills/{demo1-session-preflight-cockpit,github-portfolio-evidence-sync}/SKILL.md`](../../../.agents/skills/demo1-session-preflight-cockpit/SKILL.md)

---

## 4. 신규 작업 E2E 선택적 검색·로드 실측 검증 (6개 시나리오)

`var/hist-know-restore-20261213/e2e_recall_bench.json` 실측 (`max_bytes=1400`, Git subprocess `0회`):

| 시나리오 | 모드 | 지연 (ms) | 크기 (B) | 적중 ID / 경고 | 신선도 · 미로드 여부 |
|---|---|---:|---:|---|---|
| **TC1** `/chat` 인용 복구 버그 (`ChatWorkflow.java`) | cold | **`8.25`** | `1,127` | `HK-202607-CITATION-CONTINUITY-RESCUE` | `current` · **기존 미로드** |
| **TC2** Neo4j 그래프 검색·압축 (`Neo4jKnowledgeGraphClient.java`) | warm | **`3.93`** | `1,020` | `HK-DORMANT-NEO4J-KG-ANCHOR` | `current` · **기존 미로드** |
| **TC3** 퇴역 검색/API 복원 시도 (`duckduckgo groq`) | warm | **`1.14`** | `609` | 경고 2건 (`GROQ`, `DUCKDUCKGO`), 추천 `0건` | 퇴역 방어 동작 |
| **TC4** KB 대량 적재 (`AUTONOMOUS_KNOWLEDGE...md`) | warm | **`2.48`** | `987` | 경고+항목 `HK-202612-KB-60-BULK-UPSERT-RETRACTION` | `current` · `Jaccard 0.0833` 경고 |
| **TC5** Git 회상·팩 지연 (`build_codex_context_pack.py`) | warm | **`4.01`** | `968` | 경고 `COLD-GIT-38X`, 항목 `RULE-SLIMMING-CONTEXT-PACK` | `current` · 38× 재발 차단 |
| **TC6** Even G2/MRBD 포맷 (`DeviceSurfaceAdapter.java`) | warm | **`2.74`** | `1,068` | `HK-SURFACE-EVEN-G2-8SEC-ADAPTER` | `current` · 8초컷/0 URL |

---

## 5. 접근 불가 · 근거 부족 · 추가 검증 필요 항목 (정직한 한계)

1. **2026년 5월 커밋 기록 부재**: 로컬 저장소 전체 참조(`refs/*`)에 2026년 5월 커밋이 `0건`(2025-08·2026-01 이후 공백을 거쳐 2026-06부터 연속 재개)이므로 5월 개발 내역은 로컬 Git/아카이브에서 복원 불가.
2. **외부 세션 라이브 리스 보류(`codex-harmony-amp-20261213-44e80348`)**: 해당 병렬 세션이 종료 대기(`finishing`) 중이지만 만료(`01:19:55Z`) 전이므로 `git_experience_recall.py`, `orch/know.py`, `codex_turn_start_cli.py`, `agy_fleet_mcp_core.py` 4개 파일은 당 세션에서 일절 편집·스테이징하지 않았다(`preimages.json`에 초기 해시가 기록된 `git_experience_recall.py`·`orch/know.py` 2개 파일은 외부 해시 변화를 관측했으며, 나머지 2개 파일은 리스/저널 충돌 확인 단계에서부터 수정 대상에서 제외했다). 해제 후 병합 가능한 설계 메모를 `var/hist-know-restore-20261213/deferred_lease_bridge_note.md`에 보존했고, 비겹침 진입점 4종(`dot_tool_pick`, `vibe_preflight`, `grokbot_memory_primer`, `build_codex_context_pack`)에서 동일 카탈로그를 즉시 자동 로드하도록 연결했다.
3. **Devin Wave-1 큐 대기 8건·READY 11건**: CPU 소프트 스로틀로 즉시 실행 완료되지 않았으며(0/20 완료), 실제 조사는 로컬 정적 마이닝과 SOL 6.2 5기를 통해 완결했다.
4. **미실행 라이브 검증**: 사이드 브랜치 부재 Java 테스트(`b80aca05`, `fabe35af`, `4150b282`)의 현행 JDK 17 이식 컴파일, 휴면 기능(`RETRIEVAL_KG_NEO4J_ENABLED`, `ONNX_ENABLED`) 실벤치마크, `refs/notes/rationale`(273건) vs `rationale/ledger`(597건) 전체 정합성 검사, 실제 `git commit` 및 `git push` 반영은 별도 사용자 승인 및 후속 Java 검증 범위로 남긴다.
