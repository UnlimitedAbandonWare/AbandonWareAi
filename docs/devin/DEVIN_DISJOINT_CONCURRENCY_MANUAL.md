# Devin 무제한 동시성 및 파일 비중복(Lease-Disjoint) 분할 매뉴얼

- **문서 식별자**: `DEVIN-CONCURRENCY-DISJOINT-v1`
- **적용 대상**: demo-1 Devin 동시 실행 함대 (동시 6~10개 이상 출격 시)
- **우선순위**: P1 (동시성 제어 및 충돌 방지)
- **기준**: `__patch_drop__/source_edit_lease_contract.ps1` 및 2026-11-16 12:00 pt1u 무제한 동시성 결정

---

## 1. 목적 및 핵심 원칙

Devin의 동시 실행 한도가 999로 설정되어 자원(RAM/CPU)이 허용하는 한 무제한 출격이 가능하지만, 두 개 이상의 Devin이 동일한 소스 파일이나 설정 파일을 동시에 수정하면 **스플릿 브레인(Split-Brain)**과 **빌드 레이스 컨디션(Race Condition)**이 발생합니다.

본 매뉴얼은 6개 이상의 Devin을 동시 가동할 때 파일 충돌 없이 안전하게 독립 작업을 완수하기 위한 **배타적 파일 범위(Lease-Disjoint Partitioning)** 표준을 규정합니다.

---

## 2. 파일 비중복(Disjoint) 분할 매트릭스 (6개 함대 기준)

| 슬롯 | 인스턴스 명칭 | 전담 작업 영역 | 배타적 수정 허용 경로 (Pinned Files) | 읽기 허용 경로 |
|---|---|---|---|---|
| **Devin 1** | `devin-pipe-arch` | 2단 파이프라인 아키텍처 및 런타임 최적화 | `docs/devin/DEVIN_SWE2_MAX_FLASH_*.md` | `scripts/`, `data/` |
| **Devin 2** | `devin-friction-guard` | 세션 마찰 자율 복구 및 하네스 방어 | `docs/devin/CODEX_SESSION_FRICTION_*.md`, `var/friction/` | `scripts/codex_session_*.py` |
| **Devin 3** | `devin-concurrency-mgr` | 동시성 매뉴얼 및 Lease 계약 보강 | `docs/devin/DEVIN_DISJOINT_*.md`, `data/agent-handoff/leases/` | `__patch_drop__/` |
| **Devin 4** | `devin-flash-prefilter` | Flash 사전 스크리닝 및 경량 필터링 | `docs/devin/FLASH_PREFILTER_*.md`, `var/prefilter/` | `data/agent-handoff/` |
| **Devin 5** | `devin-doc-refresh` | 지속적 문서 현행화 및 정합성 검사 | `docs/devin/CONTINUOUS_DOC_*.md`, `docs/wiki/` | `docs/agents-rules/` |
| **Devin 6** | `devin-40m-observability`| 40분 지속 관제 및 상태 동기화 | `docs/devin/DEVIN_40MIN_*.md`, `data/agent-handoff/orchestra/`| `var/log/`, `LIVE_STATE.md` |

> [!IMPORTANT]
> 각 Devin 브리프(`PASTE_DEVIN_*.txt`)의 첫머리에는 반드시 위 표의 **배타적 수정 허용 경로**가 단일 세트로 선언되어야 하며, 타 슬롯의 파일 수정을 시도할 경우 디스패처 게이트(`source_edit_lease_contract.ps1`)에 의해 기동이 즉시 거부됩니다.

---

## 3. 동시 실행 시 자원 점검 프로토콜

1. **여유 RAM 사전 확인**:
   - 공식: `Available_RAM >= (Active_Runs + New_Runs) * 4.0 GB`
   - 현재 25.78 GB 여유 메모리가 확보되어 있어 6개 신규 실행(24 GB 요구) 즉시 투입 가능.
2. **독립 캐시 및 빌드 디렉터리 분리**:
   - `buildHostId` 파라미터를 통해 각 실행마다 독립된 `gradle-project-cache`, `gradle-user-home`, `build/<buildHostId>`를 자동 프로비저닝.
3. **SOL 6.1 검수 레인 연계**:
   - 각 Devin이 완료되면 `conversation.export`와 생성 파일의 SHA-256 해시를 `data/agent-handoff/orchestra/`에 기록.
   - SOL 6.1 검수 워커(최대 2레인)가 해시 불일치 여부를 검사하고 통합 판정 승인.
