# Devin Fleet 용량 및 동시성 규격 (Capacity Specs)

> **기준 일시**: 2026-11-17 KST  
> **SSOT 근거**: `LIVE_STATE.md` §0~1, `dispatch.config.json`  
> **상태**: ACTIVE

---

## 1. 하드웨어 게이트 및 자원 기준

Devin 인스턴스는 고정된 숫자로 제한되지 않고, 실제 머신 자원과 프로세스 상태에 따라 동적으로 수용됩니다.

- **최소 여유 RAM (MinFreeRamGB)**: `4.0 GB` (신규 인스턴스 1개당 4GB 여유 필요)
- **CPU 임계값 (CpuPegPercent)**: `101%` (CPU 포화 시 기동 대기)
- **프로세스 기동 간격 (startStaggerSec)**: `10초` (WMI 생성 폭주 방지)
- **관리형 단일 큐 (Single Managed Queue)**: `devin_dispatch.ps1` 단일 창구 통합

---

## 2. 동시성 상한 현황

- `maxConcurrent`: `999` (사용자 2026-11-16 14:47 KST 확정치 복구)
- `hardCapAbsolute`: `999`
- `softCap`: `999`
- `perOwnerMax`: `999`
- `capAfterRateLimit`: `999`

> [!NOTE]
> 메모리나 채널 헤더에 기록된 3, 5, 10, 15, 20 등의 숫자는 과거 기록이며 상한으로 취급하지 않습니다. 실제 게이트는 오직 여유 RAM >= 4GB 와 Pinned File 무충돌 여부입니다.
