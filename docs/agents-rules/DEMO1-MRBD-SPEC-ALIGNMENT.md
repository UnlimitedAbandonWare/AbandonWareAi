# DEMO1-MRBD-SPEC-ALIGNMENT: Meta Ray-Ban Display 규격 및 T0 계약 정합화 규칙
(2026-11-13 SSOT: 웹서치 팩트 정합화 및 스프링 백엔드 불변 앵커 수호)

## 1. 목적
본 규칙은 메타 레이벤 디스플레이(Meta Ray-Ban Display, 이하 MRBD)와 관련된 모든 프론트엔드/백엔드/문서화 작업 시, 외부 웹 검색 정보의 오류나 타 기기 규격의 혼입을 방지하고 사용자가 완성한 스프링 백엔드 로직과의 완전한 정합성을 유지하기 위해 제정됨.

## 2. 4대 절대 원칙 (T0 Invariable Anchors)

### 원칙 1: 600×600 해상도 격리 및 변형 금지
- MRBD 렌즈 UI는 오직 `width: 600px, height: 600px` 규격으로 고정됨.
- G2(1920x1080 등), Fold6, 데스크톱 등의 화면 비율을 MRBD 렌즈 파일(`main/resources/static/assets/display/meta/*`, `lens.html`)에 주입하거나 역방향으로 전파하는 행위를 엄격히 금지함.

### 원칙 2: HUD 화면 0 URL 원칙
- 스마트 글래스 HUD에는 어떠한 원시 URL(`http://`, `https://`)이나 클릭 가능한 마크다운 링크를 출력할 수 없음.
- 렌즈 화면에 전송되는 텍스트는 오직 핵심 요약 문장과 최대 2개의 짧은 출처 명칭(`sourceTitles`)만 허용됨.

### 원칙 3: 글자 수 예산 (280자) 및 고대비 색상 계약
- `conversate.display.lens-conversation-chars`: 최대 280자.
- `conversate.focus.lens-answer-chars`: 최대 280자.
- 배경색: `#000000` (투명 도파관 특성상 완전 검정이어야 배경이 투과됨).
- 전경색: 힌트 `#ffffff` (고대비 백색), 전사/자막 `#a8adb3` (쿨 그레이).

### 원칙 4: 기기 라인업 혼동 금지 (Orion vs MRBD)
- 70도 광시야각, 양안 3D 홀로그램, 외장 무선 연산 퍽, 마이크로LED는 **Project Orion(개발용 프로토타입)**의 스펙이므로, MRBD 작업 시 이를 참조하거나 요구사항으로 추가하지 않음.
- MRBD는 **우안 단안 600×600 LCOS 반사형 도파관**과 **Meta Neural Band(sEMG)** 기반 상용 HUD 글래스임.

## 3. 검증 절차
- MRBD 렌즈 관련 UI 변경 시:
  `powershell -ExecutionPolicy Bypass -File scripts/debug_rag_stack.ps1 -Role wear -Action verify`
- 렌즈 레이아웃 변경 시 `tools/lens_visual_check` 실렌더 결과를 확인해야 하며, 미확인 시 최대 PARTIAL로 평가함.

## 4. 답변 생성의 AUTH 전환 기준 (2026-11-14)

- 일반 Conversate 큐와 Nova Focus의 기본 답변 및 웹 근거 답변에는 등록된 ChatGPT OAuth 모델을 사용한다. 웹 근거는 제품의 기존 검색 경로에서 확보하며, 렌즈 출력에는 0 URL 원칙을 적용한다.
- 이 세 경로에서 OAuth 모델이 사용 불가하거나 한도에 도달하면 해당 상태를 표시한다. 무료 요금제 여부로 Groq를 기본 생성 모델이나 자동 대체 모델에 편입하지 않는다.
- 기존에 저장된 모델 선택의 호환성을 검증한다. Gemini 전용 웹검색 모드(`GEMINI_WEBSEARCH_ONLY`)는 사용자가 명시적으로 선택한 경우에만 해당 계약에 따라 실행한다. 전사·자막은 기능을 검증한 음성 인식 경로로 처리하며, 음성 공급자 변경에는 별도의 전사 회귀 검증이 필요하다.
- 전환 완료는 18180의 일반 큐, 기본 Focus, 웹 근거 Focus 요청별로 실제 생성 공급자와 모델을 확인하고, OAuth 사용 불가 시 자동 대체가 발생하지 않는 것을 확인한 뒤 기록한다.
