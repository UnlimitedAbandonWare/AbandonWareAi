# Meta Ray-Ban Display (MRBD) 하드웨어 스펙 및 스프링 백엔드 정합성 SSOT
(2026-11-13 기준 웹서치·공식 팩트 검증 및 demo-1 스프링 로직 정합화 단일 진실 소스)

---

## 1. 개요 및 배경 (Background & User Context)

### 1.1 사용자 구축 스프링 로직의 존재와 본 문서의 필요성
- **사용자 구축 현황**: 본 프로젝트(`demo-1`)의 메타 레이벤 디스플레이 렌즈 HUD 백엔드 로직(`application-meta-display.yml`, Netty 18182 포트, Spring Boot 18180 포트, `lens.html` / `meta/index.html`, Nova Focus 힌트/큐 엔진, Soniox/Deepgram STT 파이프라인)은 사용자가 직접 설계 및 구현을 완료하여 실가동 중임.
- **그렇다면 본 정합성 문서가 왜 필요한가?**:
  1. **멀티 에이전트(Devin, Codex, Grok, Agy)의 외부 웹 환각 차단**: 웹 검색이나 외부 지식베이스에는 Meta의 서로 다른 웨어러블 라인업(Ray-Ban Meta Gen 2, Meta Ray-Ban Display, Project Orion)이 뒤섞여 있어, 에이전트들이 잘못된 해상도나 지원하지 않는 기능(예: 클릭 가능한 웹 링크, 70도 광시야각 등)을 가정하여 코드를 오염시키는 사고를 방지함.
  2. **T0 앵커(MRBD 600×600 불변 규격) 수호**: 사용자가 정의한 600×600 뷰포트와 렌즈 글자 수 예산(280자), URL 0개 원칙을 프로젝트 전역의 불변 규칙으로 수호함.

---

## 2. 웹서치 팩트 교차 검증: 메타 웨어러블 3대 라인업 비교 매트릭스

| 구분 | **Ray-Ban Meta (Gen 2)** | **Meta Ray-Ban Display (MRBD)** *(본 시스템 타겟)* | **Project Orion (Prototype)** |
|---|---|---|---|
| **제품 성격** | 스마트 오디오/카메라 안경 (상용) | **HUD 내장 스마트 안경 (상용)** | **풀 홀로그래픽 AR 글래스 (개발용 프로토타입)** |
| **디스플레이 유무** | **없음 (Display-less)** | **우안 단안 (Monocular Right Lens) HUD** | **양안 (Binocular) 풀 3D 홀로그램** |
| **디스플레이 기술** | N/A | **LCOS + 반사형 도파관 (Reflective Waveguide)** | 마이크로LED + SiC(탄화규소) 도파관 |
| **해상도** | N/A | **600 × 600 픽셀 (Full-Color)** | 미공개 고해상도 (시각적 광각 시야각) |
| **시야각 (FOV)** | N/A | **약 20° 대각 (가로 14° × 세로 14°)** | **약 70° 초광시야각** |
| **화소 밀도 (PPD)**| N/A | **약 42 PPD** | 고밀도 홀로그래픽 PPD |
| **최대 밝기** | N/A | **최대 5,000 nits (자동 조도 조절)** | 고휘도 실외 대응 마이크로LED |
| **주사율** | N/A | **최대 90Hz (정적 텍스트/이미지 시 30Hz 저전력 다운)** | 고주사율 저지연 |
| **주요 입력 수단** | 음성 AI, 프레임 터치패드 | **Meta Neural Band (sEMG 근전도 손목밴드) + 음성** | Neural Band + Eye Tracking + 핸드 트래킹 |
| **연산 장치** | 안경 내부 칩셋 | **안경 내부 칩셋 (스마트폰 연동)** | **외장 무선 연산 퍽 (Wireless Compute Puck)** |
| **무게** | 약 48 ~ 50g | **약 69g (처방 렌즈 대응)** | 약 98g |

> [!IMPORTANT]
> **모순 해소 핵심**: 일부 블로그나 해외 기사에서 Meta Ray-Ban Display에 "70도 FOV"나 "별도 연산 퍽", "마이크로LED"가 탑재되어 있다고 서술하는 것은 **Project Orion(오리온)의 스펙을 혼동한 명백한 오류**임. 본 시스템의 타겟은 오직 **우안 단안 600×600 LCOS HUD인 MRBD**임.

---

## 3. 웹서치 모순점 5대 해소 및 우선순위 팩트

### 모순점 1: 웹 검색의 하이퍼링크/URL vs 스마트 안경 HUD의 'URL 0개 원칙'
- **모순**: 웹 검색 LLM 답변은 `[1] https://...` 형태의 긴 URL 링크를 기본 출력함.
- **해소 (SSOT)**: 
  * 스마트 글래스 HUD에는 마우스 커서나 터치 브라우징이 불가하며, 600×600의 한정된 화면에 긴 영문 URL은 치명적인 시각 방해를 초래함.
  * 따라서 `AGENTS.md`의 원칙대로 **`display text = core points only, 0 URLs`**를 강제함.
  * 출처 표기는 `(hint.sourceTitles||[]).slice(0,2).join(' · ')`와 같이 짧은 사이트명/제목 1~2개로만 한정하여 렌더링함 (`main/resources/static/assets/display/lens.js:12`).

### 모순점 2: 디스플레이 해상도 규격 (600×600 불변)
- **모순**: 모바일 웹뷰(1080p, 720p)나 일반 웹 반응형 규격이 렌즈 UI에 유입되는 현상.
- **해소 (SSOT)**:
  * `main/resources/static/assets/display/meta/index.html:5`
    `<meta name="viewport" content="width=600, height=600, initial-scale=1.0, user-scalable=no">`
  * `html, body { width: 600px; height: 600px; margin: 0; overflow: hidden; background: #000; color: #fff; }`
  * T0 앵커로서 600×600 이외의 변형이나 타 기기(G2, Fold6)로의 지오메트리 전파를 전면 금지함.

### 모순점 3: 고휘도(5,000 nits) 대비 렌즈 UI 컬러 팔레트
- **모순**: 다크모드/라이트모드 동적 전환이나 반투명 배경 시도.
- **해소 (SSOT)**:
  * 실외 5,000 nits 반사형 도파관 특성상 투명 렌즈 뒤로 외부 풍경이 투과되므로, 배경은 반드시 완전 블랙(`#000`)이어야 투명하게 처리되고 빛이 투사되지 않음.
  * 텍스트는 최고 대비 화이트(`#fff`)와 보조 텍스트 쿨 그레이(`#a8adb3`) 2종만 고정 사용함.

### 모순점 4: 입력 인터페이스 (Meta Neural Band sEMG 손목밴드)
- **모순**: 안경 프레임 터치만 지원한다는 구형 문서 내용.
- **해소 (SSOT)**:
  * 최신 MRBD는 미세 손가락 움직임을 감지하는 표면 근전도(sEMG) '메타 뉴럴 밴드'가 핵심 컨트롤러임.
  * demo-1 시스템의 `display-input-arbiter.js` 및 `display-remote-input.js`는 이러한 원격 미세 입력 신호와 로컬 STT 음성 명령의 우선순위를 중재함.

### 모순점 5: 동적 주사율(90Hz / 30Hz)과 백엔드 렌더링 라이프사이클
- **모순**: 60Hz 고정 렌더링 가정.
- **해소 (SSOT)**:
  * 렌즈 하드웨어는 UI 상호작용 시 90Hz로 부드럽게 구동되다가, 텍스트가 표시되고 멈추면 배터리 절약을 위해 즉각 30Hz로 강하함.
  * 프론트엔드 `lens.js:17`의 `requestAnimationFrame` 2중 체인은 이 주사율 전환에 최적화되어 불필요한 재렌더링과 프레임 드롭을 방지함.

---

## 4. 사용자 구현 Spring Boot 백엔드 파라미터와의 1:1 매핑

`main/resources/application-meta-display.yml`의 주요 설정값과 하드웨어 정합성:

```yaml
conversate:
  display:
    enabled: true
    # 렌즈 화면에 전송되는 실시간 대화 전사 버퍼 (최신 꼬리 280자 유지)
    lens-conversation-chars: 280
  focus:
    # 렌즈 답변 코드포인트 예산 (600x600 우안 렌즈 가독성 최적화)
    lens-answer-chars: 280
    lens-source-suffix: true
    # 노바 포커스 질의응답 타임아웃 10초
    timeout-ms: 10000
  display-ttl-ms: 20000    # 화면 표시 TTL 20초 후 자동 소거
  context-ttl-ms: 120000   # 대화 컨텍스트 유지 2분
  cue:
    cooldown-ms: 10000     # 큐 발생 쿨다운 10초
    hint-timeout-ms: 6500  # 힌트 생성 타임아웃 6.5초
    max-output-tokens: 1536
```

---

## 5. 결론 및 에이전트 작업 지침
사용자가 완성한 스프링 로직은 하드웨어 규격(600×600, 280자, 0 URL, 고대비)에 완벽하게 부합하도록 설계되었음.
이후 데빈, 코덱스 등 모든 자동화 에이전트는 본 문서를 단일 진실 소스(SSOT)로 삼아, 어떠한 상황에서도 600×600 해상도 파괴, 긴 URL 삽입, 오리온(Orion) 규격 혼입을 범하지 않아야 함.
