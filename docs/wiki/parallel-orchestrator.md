---
{
  "sources": [
    {
      "path": "scripts/orch/common.py",
      "sha12": "2a207c3386d2"
    },
    {
      "path": "scripts/orch/plan.py",
      "sha12": "83d2b7033092"
    },
    {
      "path": "scripts/orch/queue.py",
      "sha12": "9c86879c06d1"
    },
    {
      "path": "scripts/orch/restart_window.py",
      "sha12": "35aaeb199dce"
    },
    {
      "path": "scripts/orch/know.py",
      "sha12": "d585037de8bf"
    },
    {
      "path": "scripts/orch/measure.py",
      "sha12": "822c5cbf7fe6"
    },
    {
      "path": "scripts/orch/board.py",
      "sha12": "96c15148ab0d"
    },
    {
      "path": "configs/orch.yaml",
      "sha12": "708fece2c876"
    },
    {
      "path": "scripts/test_orch.py",
      "sha12": "ad931c539ca1"
    },
    {
      "path": "docs/agents-rules/DEMO1-ORCHESTRATOR.md",
      "sha12": "9549f34041fa"
    }
  ],
  "verified_at": "2026-10-11T03:53:03.125629+00:00",
  "owner_session": "codex-parallel-orch-20261011-f15ab3fd",
  "verified_commit": "43848544624907800827477d9ec9875b8b2fc217",
  "facts": {
    "orch.lease_authority": "existing-source-edit-session",
    "orch.minimum_idle_seconds": 900,
    "orch.read_raw_sessions": false
  }
}
---
# 병렬 오케스트레이터 지도

새 레이어 없이 기존 lease와 협동 검증 도구를 사용한다. 경로 정규화 및 lock 재사용: scripts/orch/common.py:12.
계획용 경로 owner는 configs/orch.yaml:3 이며 실제 쓰기 권한을 부여하지 않는다. 허용 범위 파싱: scripts/orch/plan.py:31, 충돌과 순서: scripts/orch/plan.py:43.
기존 Markdown을 보존하는 티켓 추가: scripts/orch/queue.py:36. 선행 작업/owner/lease 기반 next: scripts/orch/queue.py:55.
재시작 guard: scripts/orch/restart_window.py:29. RUNNING 선기록과 한 번 실행: scripts/orch/restart_window.py:95. Focus shadow WARN: scripts/orch/restart_window.py:76.
공유 지도는 mtime 대신 검증 시각과 소스 sha12로 선택: scripts/orch/know.py:11.
계측의 누락된 시간은 null, restart 언급과 실행은 구분: scripts/orch/measure.py:20. 읽기 전용 보드: scripts/orch/board.py:11.
운영 규칙과 know 선조회: docs/agents-rules/DEMO1-ORCHESTRATOR.md:3. 회귀 테스트: scripts/test_orch.py:16.

검증: python -B -m unittest scripts.test_orch -q (23 tests, exit 0).
실제 재시작은 조건 미충족으로 거부했고 실제 BAT 실행은 NOT_RUN이다. 관리자 보호 결과와 다른 세션의 wiki stale 상태는 별도 보고서의 근거를 확인한다.
