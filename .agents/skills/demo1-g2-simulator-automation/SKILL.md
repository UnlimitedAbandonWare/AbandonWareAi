---
name: demo1-g2-simulator-automation
description: "Use when driving the official Even Hub Simulator automation API (port 9898) for headless visual verification, frame captures, or input simulation · G2 시뮬레이터 자동화"
status: "active (agy research & reference 2026-11-03)"
---

# G2 Simulator Automation API 연동 및 검증 가이드

공식 Even Hub 시뮬레이터(`@evenrealities/evenhub-simulator` v0.7.0+)의 Automation API를 활용하여, 헤드리스 CI/스크립트 환경에서 실기기 없이 렌즈 화면 캡처, 입력 주입, 콘솔 로깅 검증을 수행할 때 사용합니다.

---

## 1. 전제 조건 및 포트 아키텍처

- **G2 로컬 프리뷰 웹앱 포트**: 기본 `18790` (demo-1 G2 포트 SSOT, `var/g2-display`)
- **Automation Control 포트**: 기본 `9898` (`--automation-port 9898`)
- **베이스 URL**: `http://127.0.0.1:9898`

### 시뮬레이터 기동 명령
```bash
# 공식 CLI 실행
evenhub-simulator http://localhost:18790 --automation-port 9898

# 또는 npx / node_modules 직접 호출
npx @evenrealities/evenhub-simulator http://localhost:18790 --automation-port 9898
```

---

## 2. API 엔드포인트 명세 및 활용 절차

### 1) 헬스체크 (`GET /api/ping`)
- 시뮬레이터가 정상적으로 기동되어 명령을 받을 수 있는지 확인합니다.
- 반환값: `pong` (HTTP 200)

```powershell
# PowerShell 예시
Invoke-RestMethod -Uri "http://127.0.0.1:9898/api/ping"
```

### 2) 렌즈 프레임버퍼 캡처 (`GET /api/screenshot/glasses`)
- **목적**: 576×288 RGBA PNG 포맷으로 현재 안경에 투사되는 최종 화면을 캡처합니다.
- **활용**: MRBD visual gate와 동등한 **G2 Visual Gate**의 핵심 증거(`results.json` + `glasses.png`)로 채택.
- **규격 검증**:
  - 캔버스 해상도가 정확히 **576 × 288**이어야 함.
  - 색상이 4-bit 모노 그린 레벨(0~15 단계) 규칙을 준수하는지 확인.

```powershell
# 프레임버퍼 PNG 다운로드 예시
$outputPath = "var\g2-display\screenshot_glasses.png"
Invoke-WebRequest -Uri "http://127.0.0.1:9898/api/screenshot/glasses" -OutFile $outputPath
```

### 3) 제스처 입력 시뮬레이션 (`POST /api/input`)
- 사용자의 템플 터치패드/링 조작을 시뮬레이터에 주입하여 UI 반응을 검증합니다.
- **Content-Type**: `application/json`
- **Body**: `{"action": "<ACTION>"}`

지원되는 액션:
- `"click"` : 기본 클릭 / 탭
- `"double_click"` : 더블 클릭
- `"up"` : 위로 스크롤
- `"down"` : 아래로 스크롤
- `"long_press"` : 길게 누르기 시작
- `"long_press_release"` : 길게 누르기 종료
- `"context_menu"` : 메뉴 열기

```powershell
# 클릭 이벤트 전송 예시
$body = @{ action = "click" } | ConvertTo-Json
Invoke-RestMethod -Uri "http://127.0.0.1:9898/api/input" -Method Post -ContentType "application/json" -Body $body
```

### 4) 웹뷰 콘솔 로그 및 런타임 오류 수집 (`GET /api/console`)
- 시뮬레이터 내에서 실행 중인 웹앱의 `console.log`, `console.error`, 미처리 예외를 수집합니다.
- 파라미터: `?since_id=<ID>` (이전 조회 이후의 로그만 폴링)

```powershell
Invoke-RestMethod -Uri "http://127.0.0.1:9898/api/console"
```

### 5) 콘솔 버퍼 초기화 (`DELETE /api/console`)
- 테스트 케이스 간 콘솔 버퍼를 비워 독립적인 에러 검증을 보장합니다.

```powershell
Invoke-RestMethod -Uri "http://127.0.0.1:9898/api/console" -Method Delete
```

---

## 3. 검증 규칙 및 주의사항

1. **Meta Display 검증 자산 오염 금지**:
   - Meta Display(600×600)의 스크린샷이나 테스트 결과를 G2 캔버스로 혼용하지 않습니다.
   - G2 캡처는 항상 576×288 규격을 증거로 보존합니다.
2. **이벤트 리스너 선언 필수**:
   - `POST /api/input`은 웹앱 내에 `isEventCapture: true`인 컨테이너가 1개 선언되어 있어야 정상 수신됩니다.
3. **오프라인/시뮬레이터 상태 분류**:
   - 시뮬레이터 프로세스가 부재하거나 포트 9898이 닫혀 있으면 전체 실패로 처리하지 않고 `simulator-unavailable` 상태로 분리 기록합니다.
