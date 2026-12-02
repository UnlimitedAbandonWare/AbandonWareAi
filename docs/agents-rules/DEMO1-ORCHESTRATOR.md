# 병렬 세션 운영 도구

공유 지도를 새로 만들기 전에 `python -B scripts/orch/know.py <주제> --json`으로 검증 시각과 현재 소스 해시를 확인한다.
조회 결과의 `current=false` 또는 `evidence_needed`는 검증 성공으로 취급하지 않는다.

`configs/orch.yaml`의 경로별 owner는 계획용 배정이다. 쓰기 권한은 기존
`agent_scope_lease.py` / `source_edit_session.ps1`의 실제 lease로 확인한다.
`plan.py --brief <지시서>`는 수정 허용 목록만 읽으며, `--input <JSON>`의
`minutes` 추정치로 짧은 작업부터 권장한다. 추정치가 없으면 60분 동률이며
실측 완료시간으로 보고하지 않는다. 충돌은 독립 대상부터 진행하고 남은 대상을 큐에 넣는다.

`queue.py add|next|done|list`는 `data/agent-queue/orch-ticket-<id>.json` 사이드카를
사용한다. 기존 Markdown을 덮어쓰지 않으며 `next`는 추천만 반환한다.
선행 티켓 완료, owner 일치, 현재 lease 충돌 부재를 확인한 뒤 실제 lease를 획득한다.

재시작이 필요하면 `restart_window.py request --owner <세션>`으로 요청한다.
일괄 실행은 `restart_window.py run`만 사용한다. 이 도구는 요청 존재, live-test
marker 부재, 소스/컴파일/테스트/사람의 15분 무활동, 60초 이내 관찰 자료,
협동 writer/runner 및 검증 lock 부재를 모두 요구한다. `activity` 입력은 실제
관찰자가 제공해야 하며 현재 사람 활동을 파일 수정시각으로 추정하지 않는다.
관찰 자료가 없으면 WARN으로 거부한다. 새 서비스나 자동 감시 프로세스를 만들지 않는다.

허용된 배치는 Start-RAG를 한 번 호출하고 기존 `model_default_probe.py --ready`
및 `/chat` HTTP 200을 확인한다. Nova Focus `DEFAULT_SHADOWED_BY_PROFILE`은
WARN이다. RUNNING/WARNING/FAILED를 자동 재시도하지 않으며 각 요청에 결과를 기록한다.

`measure.py`의 `waitMs`는 충돌 등록 lock 대기만 측정한다. 실제 세션 대기시간이
기록되지 않았으면 null로 유지한다. restart 언급 횟수를 실행 횟수로 바꾸지 않는다.
`board.py`와 외부 `push_board.py`의 orch 영역은 읽기 전용이다.
모든 새 CLI는 UTF-8, 비대화형, `--help`, `--json`과 exit 0 PASS / 1 FAIL / 2 WARN을 제공한다.
