# G2 시작 계약 (g2-startup-contract) — launcher/BAT spec

status: proposal-staged (devin-g2v-skillgap-261104g2v, 2026-11-04) — dot ratifies/applies. G2 전용이다: Meta 파일·포트·BAT·`awx.meta.*`를 어디에도 재사용하지 않는다.

## 1. 런처 세트 (G2-only names)

| 파일 | 역할 | 출처 |
|---|---|---|
| `g2_launcher.py` | 단일 엔트리 — `{check|serve|stop}` 동사 | 후보 `candidate-artifacts/g2-launcher-20261103-sol61-8c43-r2/`(dot 소유, ISOLATED_CANDIDATE_NOT_APPLIED; r1은 later P2 review로 superseded) |
| `g2.preview.json` | 기본 config(device/mode/canvas/host/port/appRoot/files) | 동일 후보 |
| `Start-G2-Preview.bat` | `serve` 래퍼 | 동일 후보 |
| `Verify-G2-Preview.bat` | `check` 래퍼 — 로컬 정적 빌드 preimage 검사만, 실기기 준비 주장 금지 | 동일 후보 |
| `Close-G2-Preview.bat` | `stop` 래퍼 — 협조적 stop marker 전용, PID/image/port kill 금지 | 동일 후보 |
| `Debug-G2-Preview.bat` | 진단 래퍼(계획 — r2 후보에 미포함) | planned |

승격 설치 경로 제안: repo root(Meta `Start-/Verify-/Close-Meta-Display.bat` 관례와 동일). BAT와 `g2_launcher.py`·`g2.preview.json`은 `%~dp0` 상대 참조로 묶여 있어 같은 디렉터리로 함께 이동한다. 설치·ratify는 dot apply 스코프.

## 2. CLI 계약

```
python -B g2_launcher.py {check|serve|stop} --config <절대-config.json>
```

- 동사는 정확히 `check`/`serve`/`stop` 세 개뿐 — `start` 등 다른 동사는 argparse choices로 거부된다(r2 `g2_launcher.py` 기준).
- `serve` 전에 반드시 `check` — 매니페스트 SHA·자산 불일치면 시작하지 않는다.
- `stop`은 자기 run의 stop marker만 기록한다. 반환 24는 pending이며 kill 권한이 아니다. PID·이미지 이름·포트 기반 종료는 금지.
- BAT 래퍼 계약(r2 수정본 기준): `@echo off` → `setlocal` → `set "ERRORLEVEL="` → `python.exe -B "%~dp0g2_launcher.py" <verb> --config "%~dp0g2.preview.json"` → `%ERRORLEVEL%`를 `G2_EXIT`에 보존 후 `exit /b`. `set "ERRORLEVEL="` 누락은 r1→r2 P2 수정 원인 — 신규 BAT는 반드시 포함한다.

## 3. Config 스키마 (`g2.preview.json`)

```json
{"device":"even-g2","mode":"static-preview","canvas":{"width":576,"height":288},"host":"127.0.0.1","port":18790,"appRoot":null,"files":[]}
```

- canvas 576×288 = per-eye 모노 예산(`DisplayProfile.G2_576x288_MONO16` SSOT; 640×400·컬러 값은 폐기).
- host는 loopback 고정 — 폰에서 절대 도달 불가(preview 전용). 폰 대상 URL은 `demo1-g2-real-device-bringup` §도달성 표(LAN/tailnet/public)를 따른다.

## 4. 포트·run dir

- `var/agent-port-lease`의 G2 엔트리 하나 — 기본 `127.0.0.1:18790`. 점유 시 거절(폴백 포트·PID kill·재사용 금지). 18180–18182·특권/무효 포트는 입력 단계 거부. stale lock 자동 회수 금지.
- run dir `var/g2-display`(port SSOT `devin-g2c-port-261103g2c`).

## 5. 검증·증거 경계

- READY 확인은 G2 프리뷰 포트에서만 한다. 보고는 런처 로그의 run UUID·포트·reason code·count만 — 경로·헤더·본문·config 내용은 기록하지 않는다.
- 런처/프리뷰 PASS는 synthetic 증거 — 실기기·공식 Even Simulator·live 승격 근거가 아니다(판정 축은 `demo1-g2-display-verification` SKILL의 LIVE_PASS/576×288 규칙).
- r2 후보 상태: 독립 bounded code review PASS, native31 수용 NOT_RUN — 승격 전 네이티브 fixture 검증이 선행 조건(r2 README §Future native fixture).
- `scripts/g2_startup_doctor.py`(계획)는 Java·브리지 전제·환경변수 존재·loopback health만 관측한다 — 진단만으로 sync나 완료를 기록하지 않는다.
