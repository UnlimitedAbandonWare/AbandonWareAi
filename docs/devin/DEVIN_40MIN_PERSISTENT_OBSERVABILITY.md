# 40분 지속형 Devin 관제 및 상태 동기화 프로토콜

- **문서 식별자**: `DEVIN-OBSERVE-40MIN-v1`
- **적용 대상**: demo-1 40분 지속형 다중 Devin 함대 운영
- **우선순위**: P2 (장기 세션 관제 및 수합)
- **주요 인터페이스**: `devin_dispatch.ps1 -Status`, `data/agent-handoff/LIVE_STATE.md`, `schedule` 도구

---

## 1. 목적 및 배경

사용자의 "40분가량정도, 40분간 지속적으로" 요청에 따라, 단발성 디스패치에 그치지 않고 40분의 전체 라이프사이클 동안 Devin 인스턴스들의 상태 변화, 자원 소모, 완료 영수증 수합, 이상 징후 감지 및 복구를 체계적으로 유지하기 위한 관제 프로토콜입니다.

---

## 2. 40분 라이프사이클 타임라인

```mermaid
flowchart TD
    T0["T+00m: 6개 함대 브리프 디스패치 및 초기화"] --> T10["T+10m: 1차 헬스체크 (기동 여부, RAM 점검)"]
    T10 --> T20["T+20m: 2차 중간 진척 점검 및 가상 터미널 로그 수합"]
    T20 --> T30["T+30m: 3차 산출물 생성 확인 및 예외 복구"]
    T30 --> T40["T+40m: 최종 수합, SOL 6.1 검수 영수증 검증 및 결과 리포트"]
```

---

## 3. 관제 체크포인트 상세 규약

### 3.1 T+10m (초기 기동 및 자원 점검)
- 실행 대상: `devin_dispatch.ps1 -Status`
- 확인 항목:
  - 6개 인스턴스가 모두 `runs/` 디렉터리에 정상 등록되었는가?
  - `devin.exe` 프로세스가 점유 중이며, 시스템 여유 RAM이 4GB 이상 유지되고 있는가?
  - 파일 lease 충돌(`lease-conflict`)로 인해 `HOLD`된 인스턴스가 없는가?

### 3.2 T+20m ~ T+30m (중간 진척 및 이상 감지)
- 실행 대상: 각 인스턴스별 `stdout.txt` 및 `conversation.export` 중간 크기 확인.
- 판정 기준:
  - 10분 이상 `stdout.txt` 크기에 변화가 없고 CPU 점유율이 0%인 경우: 프로세스 무응답(Hung) 여부 진단.
  - 타임아웃 발생 시 즉시 해당 슬롯을 격리하고 부분 산출물을 보존.

### 3.3 T+40m (최종 수합 및 판정)
- 실행 대상: `data/agent-handoff/orchestra/`의 최종 결과 영수증 집계.
- 판정 기준:
  - 각 슬롯의 최종 상태가 `STATUS: DONE` 또는 `CHANNEL_DONE`인가?
  - 생성된 산출물 파일의 SHA-256 해시가 확정되었는가?
  - SOL 6.1 판정 레인에 최종 보고서 전달 완료.

---

## 4. 최종 검수 기록 (Final Review)

- **검수 일시/레인**: 2026-11-18 11:39 KST, devin-6x-unlimited-d6-40m-observability (run `20261118-113546_..._a92431c9`).
- **검수 결과**: PASS — §2 타임라인(T+00/10/20-30/40)과 §3 체크포인트 항목이 상태 카드 스키마 `data/agent-handoff/devin-orchestrator/40min_fleet_status_card.json`(`awx.fleet-status-card-40min.v1`)과 1:1 대응함을 확인.
- **앵커 실재 확인**: `data/agent-handoff/orchestra/` 디렉터리 존재(`DEVIN_7X_EXECUTION_LEDGER.json` 수합 실적 있음), `devin_dispatch.ps1 -Status` 및 `data/agent-handoff/LIVE_STATE.md` 인터페이스 경로 유효.
- **적용 보정 메모**: 6x-unlimited 함대(11:10 기준)는 디스패처 스태거로 실기동이 11:25-11:35에 분산됨 — 체크포인트 판정 시 T+NN 앵커는 브리프 스탬프 기준으로 해석하고 슬롯별 실기동 시차를 slotStates에 반영하는 것을 상태 카드 스키마에 명문화함.
- **후속**: T+40 체크포인트는 상태 카드 `finalReceiptSpec` 규약대로 슬롯별 최종 상태·SHA-256·채널 라인을 집계한다.
