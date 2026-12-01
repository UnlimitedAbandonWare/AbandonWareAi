# Even Realities G2 & Even Hub SDK 기술 사양 및 아키텍처 SSOT

> **문서 상태**: 공식 문서(hub.evenrealities.com) 및 검증된 리버스 엔지니어링 생태계 기반 기술 레퍼런스  
> **적용 대상**: demo-1 G2 전용 이식 세션 (Grok Bot, dot, Devin wave 261103g2c/g2d, agy)  
> **기본 방침**: Meta Display (600×600 RGB)와 완전 격리, 576×288 모노 녹색 16단계 전용 파이프라인 준수

---

## 1. 하드웨어 디스플레이 & 광학 스펙

| 항목 | 규격 | 비고 및 설계 규칙 |
| :--- | :--- | :--- |
| **해상도 (Canvas)** | **576 × 288 px (Per Eye)** | 단안 기준 576×288. `640×400`은 완전 폐기된 사양임 (관측 시 즉시 차단). |
| **색상 표현 (Color)** | **단색 녹색 (Monochrome Green), 4bpp / 16 레벨** | 0~15 그레이스케일/그린 레벨 (0=투명/오프, 15=최대 밝기). 컬러 팔레트/CSS 그라디언트 불가. |
| **화면 모델** | **Binocular Single-Page Model** | 양안 단일 페이지 구조. 좌/우안 개별 렌더 API 없음 (서버 측은 단안 576×288 예산으로 레이아웃). |
| **재생율 및 페이싱** | **100ms pacing, ~800ms 화면 갱신 주기** | 초 단위 실시간 고속 애니메이션 불가. SDK 0.0.12+부터 LZ4 압축 패킷 전송 지원. |

---

## 2. Even Hub SDK 컨테이너 및 레이아웃 제약

Even Realities의 OS(RTOS 기반)는 저수준 직접 픽셀 버퍼 조작 대신 **컨테이너 기반 선언형 구조**(`@evenrealities/even_hub_sdk`)를 사용합니다.

1. **컨테이너 상한 (Ceilings)**:
   - 최대 **4개 Image Container** + 최대 **8개 기타 Container (Text, List 등)** 허용.
   - 단 하나의 컨테이너만 `isEventCapture: true` (터치/제스처 이벤트 수신)를 선언할 수 있음.
   - 컨테이너 이름(`name` 속성)은 최대 16자 제한.
2. **텍스트 컨테이너 제약**:
   - 단일 페이지 권장 텍스트 채움: **400 ~ 500자** (가독성 한계).
   - 텍스트 상한: 최대 1,000자 ~ 2,000자.
   - 텍스트 컬러 레벨: `textColor: 0 ~ 4` (SDK 0.0.14+).
3. **리스트 컨테이너 제약**:
   - 최대 20행 × 64자.
4. **이미지 컨테이너 제약**:
   - 초기 레이아웃은 288×144 플레이스홀더 → 런타임에 `updateImageRawData`로 576×288 4-bit Raw 비트맵 주입.

---

## 3. 한글(Hangul) 및 다국어 렌더링 전략 (Text vs Bitmap)

현재 Even Realities G1/G2 펌웨어의 폰트 체계와 한글 지원 특성은 아래와 같습니다.

### (1) 텍스트 컨테이너 모드 (Text Mode - Fast)
- **원리**: 펌웨어 내장 CJK 폰트 셋을 사용하여 UTF-8 텍스트를 고정 래스터로 직접 표시.
- **장점**: BLE 전송 패킷이 텍스트 바이트 단위로 매우 작고 반응 속도가 빠름 (< 100ms).
- **한계 및 주의점**:
  - 임베디드 펌웨어 폰트 체계로 인해 **외부 커스텀 폰트(.ttf, .otf) 주입이 불가능**.
  - 폰트 크기/스타일 조절이 제한적이며, 펌웨어 폰트 테이블에 없는 특정 한글/특수문자는 **Silent Drop(글리프 누락)** 위험이 있음.
  - 줄바꿈과 여백은 SDK 내장 레이아웃 엔진 규칙을 강제받음.

### (2) 비트맵 이미지 모드 (Bitmap / Raw Mode - High Fidelity)
- **원리**: 스마트폰/PC(호스트)의 캔버스(Canvas/Node-Canvas)에서 원하는 폰트(Noto Sans KR 등)로 텍스트를 고화질 렌더링한 후, 이를 **576×288 4bpp (16-level green) 비트맵**으로 변환하여 `updateImageRawData`로 전송.
- **장점**: 한글 자모, 특수 기호, 폰트 굵기, 줄간격이 100% 보장되며 글리프 누락이 전혀 없음.
- **한계 및 주의점**:
  - BLE를 통한 비트맵 전송 지연 (수백 ms ~ 1초 이상, LZ4 압축 고려 필요).
  - 초 단위로 갱신되는 실시간 시계나 빠른 타이핑 스트리밍에는 부적합.

### (3) demo-1 권장 하이브리드 아키텍처
- **일반 빠른 응답 / 힌트**: 텍스트 컨테이너 기반으로 전송 (단문, 정제된 한글).
- **구조화된 카드 / 요약 / 비주얼 렌더**: `g2-mono-renderer`를 통해 576×288 4-bit 비트맵으로 렌더링 후 이미지 컨테이너로 푸시.

---

## 4. 공식 Even Hub Simulator Automation API (`127.0.0.1:9898`)

공식 시뮬레이터(`@evenrealities/evenhub-simulator` v0.7.0+)는 헤드리스 CI 및 자동화 테스트를 위한 HTTP API를 제공합니다.

### 시뮬레이터 기동
```bash
# Vite 또는 로컬 프리뷰 서버(예: 18790)와 자동화 포트 지정 기동
evenhub-simulator http://localhost:18790 --automation-port 9898
```

### Automation API 엔드포인트 명세
- **기본 URL**: `http://127.0.0.1:9898`

| 메서드 | 엔드포인트 | 반환 / 페이로드 | 목적 및 검증 활용 |
| :--- | :--- | :--- | :--- |
| **GET** | `/api/ping` | `pong` | 시뮬레이터 준비 완료 여부 헬스체크 |
| **GET** | `/api/screenshot/glasses` | **576 × 288 RGBA PNG** | **G2 Visual Gate 필수 근거**. 실기기 없이도 렌즈 프레임버퍼 캡처 |
| **GET** | `/api/console` | `[{"level": "log|error", "message": "..."}]` | 웹뷰 런타임 콘솔 에러 관측 (`?since_id=<N>`) |
| **DELETE** | `/api/console` | `{"ok": true}` | 콘솔 로그 버퍼 초기화 |
| **POST** | `/api/input` | `{"action": "<ACTION_NAME>"}` | 터치/제스처 입력 시뮬레이션 |

#### 지원 입력 액션 (`POST /api/input`)
- `"click"` : 기본 탭/클릭
- `"double_click"` : 더블 클릭
- `"up"` : 위로 스크롤 / 스와이프
- `"down"` : 아래로 스크롤 / 스와이프
- `"long_press"` : 롱 프레스 시작
- `"long_press_release"` : 롱 프레스 해제
- `"context_menu"` : 컨텍스트 메뉴 진입

---

## 5. 입력 및 오디오 인터페이스 사양

1. **제스처 이벤트 처리 (`@evenrealities/even_hub_sdk`)**:
   ```typescript
   import { bridge, OsEventTypeList } from '@evenrealities/even_hub_sdk';

   bridge.onEvenHubEvent(event => {
     const sysEvent = event.sysEvent?.eventType;
     if (sysEvent === OsEventTypeList.CLICK_EVENT) { /* ... */ }
     if (sysEvent === OsEventTypeList.LONG_PRESS_EVENT) { /* ... */ }
   });
   ```
2. **마이크 / 오디오 스트림**:
   - 오디오 포맷: **16kHz, Signed 16-bit PCM Little-Endian (s16le), 모노(Mono)**.
   - 패킷 단위: **100ms 단위 (3,200 bytes)** 청크 전송.
   - ASR(음성인식) 파이프라인 연동 시 별도 리샘플링 없이 16kHz PCM 바로 공급 가능.

---

## 6. 오픈소스 및 리버스 엔지니어링 생태계 참고

- **`even-realities/EvenDemoApp`**: 공식 템플릿 및 BLE 듀얼 아키텍처 레퍼런스.
- **`ithinkthisiscool/even-g2-protocol`**: Python 기반 G2 BLE 프로토콜, BlueZ 연동, LC3 오디오 스트리밍.
- **`ithinkthisiscool/open-g2-hub`**: 비공식 오픈소스 컴패니언 허브.
- **`rodrigofalvarez/g1-basis-android`**: Android 저수준 BLE 서비스 추상화 (Kotlin Flow/Coroutines).
- **`galfaroth/awesome-even-realities-g1`**: 커뮤니티 도구 및 툴체인 모음.
- **`hkust-spark/xg-glass-sdk`**: 스마트 글래스 통합 멀티플랫폼 SDK.
