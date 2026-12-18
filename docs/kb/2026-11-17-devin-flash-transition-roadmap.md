# 2026-12-05 데빈 플래시(Devin Flash) 모델 전환 로드맵

> **기준 일시**: 2026-11-17 KST  
> **관련 사용자 지시**: 2026-11-17 KST (SWE-2Max 만료 대비 12/5 플래시 모델 자동 전환 설정)  
> **문서 상태**: SSOT / 디스패처 전환 표준
> **[2026-12-16 HISTORICAL/POST-CUTOFF CLARIFICATION]** 아래 2026-12-05 `devin-flash` 전환 계획과 `swe-2-max` 무료 기간 가정은 만료·대체된 기록입니다. 현재 기본 모델로 사용하지 마세요. 현재 managed Devin 표준은 `swe-2-1-max` (`reasoningEffort=max`)이며, 실행 시점 공식 Free terms와 `data/agent-handoff/LIVE_STATE.md`의 live admission을 확인합니다.

---

## 1. 전환 배경 및 타임라인

- **현재 ~ 2026-11-30**: Devin `swe-2-max` 전면 무료 이용권 활성 상태. 최대 물량 동시 실행(관리형 큐 999 슬롯, RAM 4GB 게이트).
- **2026-12-01 ~ 2026-12-04**: 버퍼 구간. 유료 과금 방지를 위한 `_note_dec1` 스펜드 가드 발효, 1순위 ChatGPT OAuth(Luna/Terra), 2순위 Codex SOL 6.1 집중 운용.
- **2026-12-05 ~**: **Devin Flash (`devin-flash`)** 모델로 기본 전환 완료. 경량·초고속 추론 특성에 최적화된 마이크로 브리프 자동 생성.

---

## 2. 모델별 특성 및 운용 방침 비교

| 구분 | SWE-2Max (현재) | Devin Flash (12/5 전환) |
|---|---|---|
| **역할** | 대규모 아키텍처 재설계, 멀티파일 복합 수정 | 단일 파일 신속 패치, 단위 테스트, 문서 감사 |
| **토큰 버짓** | 대규모 컨텍스트 (최대 128k+) | 최적화된 마이크로 컨텍스트 (32k~64k 권장) |
| **지시서 형식** | 18개 스킬 프리셋 표준 브리프 | 경량화된 스텝(3단계 이내), 단일 타깃 핀 브리프 |
| **동시 실행** | RAM 4GB 당 1인스턴스 동시 구동 | 자원 소모 대폭 감소로 다중 동시 실행 용이 |

---

## 3. 디스패처 자동 전환 설정 규격

`C:\Users\nninn\grokbot-tools\devin-dispatch\dispatch.config.json`의 전환 파라미터:
```json
{
  "activeModel": "swe-2-max",
  "scheduledTransition": {
    "targetDate": "2026-12-05T00:00:00+09:00",
    "fallbackModel": "devin-flash",
    "spendGuardEnabled": true
  },
  "minFreeRamGB": 4,
  "maxStartsPerTick": 999
}
```

디스패처(`devin_dispatch.ps1`)는 12월 5일 00:00 KST 도달 시 `Model` 파라미터를 자동으로 `devin-flash`로 해석하여 과금 위험 없이 무중단 연속 운영을 유지합니다.
