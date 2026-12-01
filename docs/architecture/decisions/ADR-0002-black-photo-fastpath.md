---
id: ADR-0002
title: Drop black/worthless camera snapshots via pixel-stats fastpath before model call
status: ACCEPTED
date: 2026-10-13
approvedBy: user
tech: llm-only-snapshot-verdict
context: 듀얼 카메라(Fold6+M99) 스냅샷의 검은/주머니 속 사진이 vision LLM 마커 판정까지 비용·지연을 소비
decision: 2단 구조 — client+server 픽셀 통계 fastpath가 앞단에서 즉시 드롭하고, 애매한 사진만 기존 SNAPSHOT_USABLE/UNUSABLE 마커로 최종 판정
alternatives: LLM 단독 판정 / ML 분류기 / 히스토그램 단독 — 기각 이유는 본문
revisitWhen: 사용자가 fixture 근거 없는 임계값 변경을 명시하거나 판정 파이프라인을 재설계할 때
---

## Context and evidence

- 기존 클라이언트 검사(`main/resources/static/assets/display/display-snapshot.js:114-124`)는
  9지점×4px 패치만 보고 R/G/B 중 하나라도 >8이면 통과 — 주머니 천 빛샘·센서 노이즈(값 9~30)가
  통과해 업로드 + vision 호출까지 소비한다.
- 서버는 사용 판정을 vision LLM 마커(`NovaFocusService.java:snapshotInstruction`,
  `SNAPSHOT_USABLE/UNUSABLE`)에만 맡기고, 마커 누락 시 `VERDICT_REMINDER`로 최대 1회 재호출 —
  판정만을 위한 모델 호출이 최대 2회 발생한다.
- 사용자 요구(2026-10-13 지시서): "느리면 안 됨" — 판정 전용 모델 호출은 허용되지 않는다.

## Decision and alternatives

2단 구조:

1. **fastpath (삭제/통합 금지 — 이 ADR이 근거)**
   - 클라이언트: 캡처 프레임을 64px 롱엣지 프로브로 다운스케일 → `getImageData` 1회 →
     Rec.601 휘도(Y=0.299R+0.587G+0.114B) 평균·표준편차. `mean<18 || std<6` 이면
     `camera_black_frame`으로 즉시 드롭(업로드 바이트 0). 목표 <15ms/장(Fold6·M99).
   - 서버: 업로드 이미지를 ImageIO 디코드 → 64px 썸네일 → 동일 mean/std 기준.
     드롭된 장은 모델에 보내지 않고 `focus.snapshot.droppedFast` trace에 source를 남긴다.
     남은 장이 0이면 모델 호출 없이 `snapshot_unusable`, 1장 이상이면 생존 장만 첨부해
     `imagesUsed`/`sourcesSubmitted`를 계속 기록한다.
2. **LLM 마커 (유지)** — fastpath를 통과한 애매한 사진의 최종 판정. 경로·형식 불변.

기각된 대안:

- **LLM 단독 판정**: 지연(호출 1~2회, 마커 누락 시 재호출)과 비용. 사용자가 거절.
- **ML 분류기**: 새 모델·배포·런타임 비용이 들고, 2통계량으로 덮이는 문제에 과하다.
- **히스토그램/밝기 단독**: uniform 저노이즈(주머니 천, 덮인 렌즈)와 야간 정상 장면의
  구분이 표준편차 없이 불안정 — fixture 검증에서 폐기.

임계값 변경 절차: `mean<18`/`std<6`은 "어두운 야간 정상 장면은 살린다"를 기준으로
fixture(black / pocket-dark / night-valid / normal)에서 고른 값. 올리거나 내리려면
fixture 갱신 + 본 ADR SUPERSEDED 또는 개정이 필요하다. 설정 키
`awx.snapshot.blackMean`/`awx.snapshot.blackStd`(localStorage·JVM property)는
운영 튜닝용이며 fixture 근거 없이 기본값을 바꾸지 않는다.

듀얼 카메라 계약 유지: 둘 다 버려지면 `snapshot_unusable`(모델 호출 0), 하나만 살면
그 하나로 진행, 3초 미촬영 카메라 스킵(`display-focus-controls.js` `dual?3000:15000`,
`NovaFocusState.DUAL_CLAIM_WINDOW_MS=4000`)은 건드리지 않는다.

## Verification and recovery

- fixture 테스트 4종: black·pocket-dark 드롭, night-valid·normal 유지.
- 서버 가드 단위 테스트 + 서비스 통합 테스트(전량 드롭 시 어댑터 호출 0, 1장 생존 시
  `imagesUsed=[생존 source]`).
- 임계값 상수 변경 시 ADR 링크 메시지로 실패하는 가드 테스트.
- 되돌리기: fastpath 미배선 상태로 원복하면 기존 LLM 마커 경로만으로 동작한다.
  코드 상의 `DO NOT REMOVE/MERGE INTO LLM` 주석이 본 ADR을 가리킨다.
- 라이브 onGlasses 검증은 별도 — not_observed 항목으로 보고한다.
