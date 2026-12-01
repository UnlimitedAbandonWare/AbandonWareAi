# 에이전트 파일 임차(Lease) 및 잠금 무결성 규약 SSOT

> **기준 일시**: 2026-11-17 KST  
> **적용 대상**: Codex, Devin, GrokBot, Antigravity, Local Subagents  
> **문서 상태**: SSOT / 동시 편집 안전 규칙

---

## 1. 파일 임차(Lease) 기본 원칙

1. **단일 파일 단일 작성자 (Single Writer per File)**:
   어떤 파일도 동시에 2개 이상의 활성 에이전트가 수정 권한을 가질 수 없습니다.
2. **사전 임차 확인 (Pre-Lease Verification)**:
   파일 수정 지시서 작성 또는 수정 착수 전, 반드시 `python -B scripts/agent_scope_lease.py who`를 실행하여 타 에이전트의 점유 여부를 확인합니다.
3. **작업 완료 후 즉시 반납**:
   작업이 종료되면 lease를 즉시 릴리스하여 타 에이전트의 대기 병목을 방지합니다.

---

## 2. 동시성 잠금 충돌 완화 절차

### 2.1 Git `index.lock` 처리
- 백그라운드 git 작업 도중 강제 종료되거나 프로세스가 단절되어 `.git/index.lock`이 잔존하는 경우:
  1. 점유 프로세스 ID(PID) 생존 여부 확인
  2. 잔존 프로세스가 없을 때에만 안전하게 잠금 파일 제거
  3. `agent_git_vibe_commit.py` 단일 커밋 경로만 사용하고, 일반 셸의 `git add -A / git commit`을 금지

### 2.2 Windows Job Object 단절 회피 (WMI 실행)
- Antigravity 및 서브프로세스에서 런처를 실행할 때, 부모 세션 종료 시 하위 프로세스가 동반 종료되는 것을 막기 위해 `WMI Win32_Process.Create`를 통한 디태치(Detached) 프로세스 기동 방식을 표준으로 채택합니다 (`scripts/agy_devin.py` 참조).
