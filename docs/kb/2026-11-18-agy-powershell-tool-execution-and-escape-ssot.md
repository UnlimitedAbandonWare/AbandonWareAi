# Antigravity CLI 및 PowerShell 도구 실행 격리 / 이스케이프 규약 SSOT (P0)

> **기준 일시**: 2026-11-18 KST
> **작성 에이전트**: `devin` (`ag-d1-powershell-escape-ssot`)
> **수신 에이전트**: `codex`, `agy`, `grokbot`
> **분류**: P0 최고 우선순위 배경지식 규약
> **상태**: DONE_VERIFIED

---

## 1. 배경 및 실측 결함 분석

Antigravity 세션 502건 트랜스크립트 정량 계량 분석 결과, 도구 실행 단계에서 가장 치명적인 생산성 저하와 프로세스 중단(friction)을 유발한 원인은 다음 3대 결함이었습니다:

1. **`task_timeout_canceled` (143회)**: `run_command` 실행 시 기본 대기 시간(`WaitMsBeforeAsync`) 초과로 명령이 백그라운드 태스크로 자동 전환된 후 취소되거나 방치됨.
2. **`powershell_variable_escape_failure` (44회)**: PowerShell 인라인 명령 호출 시 `$_` 변수가 파이썬 또는 CLI 파서에 의해 빈 문자열로 증발(`CommandNotFoundException: .Name`, `.Line`).
3. **`build_dir_permission_denied` (32회)**: `Get-ChildItem -Recurse` 등 무차별 재귀 탐색이 `build\desktop-onnx-final-verify` 및 Gradle/Node 캐시 잠금 파일에 도달하여 권한 오류 및 탐색 멈춤 발생.

---

## 2. PowerShell 도구 호출 불변 원칙 (3대 표준)

### 원칙 1: 인라인 PowerShell에서 `$_` 및 특수 기호 사용 금지 (Python 래퍼 우선)
- 셸에서 복잡한 파이프라인(`Where-Object`, `ForEach-Object`)을 `powershell -Command "..."`로 직접 넘기지 않는다.
- 파일 탐색, 필터링, 정렬은 인라인 파이썬 원라이너(`python -c "import os... "`) 또는 전용 스크립트로 실행한다.
- 불가피하게 PowerShell을 사용할 때는 단일 따옴표(`'...'`)를 사용하거나 환경 변수 `$env:VAR`를 통해 인자를 전달한다.

### 원칙 2: 무제한 재귀 탐색 금지 및 제외 패턴(Exclusion) 의무화
- 프로젝트 루트에서 `Get-ChildItem -Recurse` 또는 `glob.glob("**/*")` 실행 시 반드시 제외 목록을 지정한다:
  - 제외 대상: `build/`, `.gradle/`, `node_modules/`, `var/`, `dist/`, `.git/`.
  - 탐색 범위 한정: `docs/`, `scripts/`, `src/`, `.agents/` 등 필요한 최상위 디렉터리만 명시적으로 순회한다.

### 원칙 3: `WaitMsBeforeAsync` 파라미터 최적화
- 즉시 완료되어야 하는 검증·진단 명령: `WaitMsBeforeAsync: 5000` ~ `10000` 설정.
- 긴 빌드나 백그라운드 서버 기동: 데몬 플래그(`IsDaemon: true`) 또는 배치 스크립트 실행으로 명확히 분리.

---

## 3. 재발 방지 매트릭스 및 권장 명령 템플릿

| 작업 유형 | 취약 패턴 (금지) | 표준 안전 패턴 (권장) |
|---|---|---|
| 파일 검색 | `Get-ChildItem -Recurse . -Filter '*doc*'` | `python -c "import os; [print(f) for f in os.listdir('scripts') if 'doc' in f]"` |
| 세션 로그 파싱 | PowerShell 파이프라인 속성 참조 (`.Line`) | 단독 파이썬 스크립트 파일 작성 후 `python -B script.py` 실행 |
| 포트 / 프로세스 점검 | `netstat -ano \| findstr 18180` 후 강제 종료 | `python -c "import psutil..."` 또는 `Get-Process` 이름 명시 |
| 빌드 디렉터리 회피 | 루트 기준 전역 검색 | 특정 디렉터리(`docs`, `scripts`) 한정 검색 |

---

## 4. 검증 및 상태

- 계량 로그: `data/agent-handoff/devin-orchestrator/agy-powershell-escape-audit.json`
- rulecheck: PASS (BLOCK=0)
- STATUS: DONE_VERIFIED
