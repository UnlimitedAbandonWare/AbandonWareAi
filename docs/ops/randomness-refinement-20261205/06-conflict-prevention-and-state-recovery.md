# 06. 에이전트 충돌 방지 및 10-상태 정규화·복구 설계

## 1. 기존 상태 체계와의 무중복 10-상태 정규화 매핑 (`normalize_to_rotation_state`)
새로운 상태 DB를 만들지 않고 기존 `orch/eye/state_classifier.py`(13상태), `commander_state.py`(13시그널), `devin_fleet_progress.py`를 아래 10개 회전 상태로 정규화 투영한다:
- 정규 상태 목록: `['READY', 'ANALYZING', 'PLANNING', 'RUNNING', 'WAITING', 'VERIFYING', 'HANDOFF', 'RECOVERING', 'BLOCKED', 'COMPLETED']`
- 회전 사이클: `ANALYZING → PLANNING → RUNNING(소유권 확보) → VERIFYING(독립 검증) → HANDOFF(해제·인계) → READY(후속 실행)`

## 2. 핵심 충돌·연쇄 붕괴 차단 메커니즘 (`verify_claim_handoff_fence`)
1. **TTL 만료 단독 종료 오판 금지**: `central_exec_coordinator.py:218`에서 `pid=null` 선점 클레임이더라도 `.fleet-progress.json` 워커 상태가 `RUNNING/PENDING/DISPATCHING`이거나 프로세스 종료가 미확인(`unknown`)이면 TTL 만료만으로 소유권을 박탈하지 않고 `WAIT_FOR_RELEASE` / `HOLD_UNVERIFIED_EXPIRY` 유지.
2. **Late-Writer 덮어쓰기 원천 차단**: 후속 작업에 소유권이 넘어간 뒤(`generation` 증가) 이전 작업자가 뒤늦게 복귀하면 `incoming_generation < active_generation` 및 `preimage != current_sha256` 검사로 `QUARANTINE_LATE_WRITER` 격리(현재 트리·타 작업자 staging 삭제 0건).
3. **완료 작업 중복 재출격 차단**: `workIdentity + postimage SHA-256`가 이미 독립 수락(`COMPLETED`)된 항목은 `SKIP_DUPLICATE_COMPLETED`로 즉시 스킵.
4. **공용 서버·포트 보호**: 워커의 `18180/18190/19950` 및 `caddy.exe` 재시작 금지 유지; 중앙 코디네이터(`role=coordinator`)만 포트 권한을 직렬화.
