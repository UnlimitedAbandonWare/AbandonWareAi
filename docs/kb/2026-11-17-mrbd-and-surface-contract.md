# 18180 Primary Surface 및 Smart Glasses MRBD HUD 연동 계약 규격

> **기준 일시**: 2026-11-17 KST  
> **SSOT 근거**: `docs/PRIMARY_SURFACE.md`, `receiver.js`, `meta-ui.css`  
> **상태**: ACTIVE

---

## 1. 18180 Primary Surface (/chat)

- **공개 주소**: `https://abandonwareai.kro.kr/chat`
- **로컬 주소**: `http://127.0.0.1:18180/chat`
- **역할 및 판정 기준**: 모든 기능 동작 및 채팅 응답의 최종 합격 판정은 오직 이 주 표면에서 이루어져야 합니다.
- **포트 재기동 자유**: 18180 포트 및 프로세스 재기동은 모든 에이전트에게 100% 허용되며 어떠한 사전 승인도 요구하지 않습니다.

---

## 2. 스마트 안경 (Meta Ray-Ban Display, MRBD) 연동 규격

- **표시 영역 (HUD Geometry)**: `600x600` 단안 HUD 뷰포트
- **URL 0개 원칙 (Zero-URL Rule)**: 안경 화면에는 어떤 경우에도 URL 링크를 노출하지 않으며, 핵심 요약 텍스트만 표시합니다.
- **줄예산 및 레이아웃**: `meta-ui.css`의 줄예산 한도를 준수하며 화면 밖 오버플로우를 엄격히 금지합니다.
- **TTS Fail-Soft**:
  - 음성 합성 요청 시 `401`, `403`, `429` 에러 발생 시 재시도하지 않고 음소거 상태로 정상 텍스트만 출력합니다.
  - 음성 오류로 인해 전체 챗 파이프라인이 중단되어서는 안 됩니다.
