# black-photo-fastpath — STATUS (2026-10-13 11:05 KST)

상태: DONE (오프라인 검증 완료; 라이브/디바이스 검증은 미수행 — mock≠live)

외부 API: 0회

A1 PASS — 픽스처 4종: SnapshotImageGuardTest black·pocket-dark 드롭, night-valid·normal 유지; JS 9/9 동일 판정. gradle BUILD SUCCESSFUL exit 0, node exit 0 (run a8420b2d)
A2 PASS — 클라이언트 stats-path e2e 11.54ms/장 (<15ms, node 타이밍 테스트); 서버 가드 per-image <200ms 상한 테스트 통과(실측 수 ms대, ImageIO 디코드 포함); 드롭 판정용 모델 호출 0 (NovaFocusSnapshotFastPathTest 어댑터 카운트 0)
A3 PASS — 보호 대상(chat.js, .env/비밀, 카메라 표시등/얼굴추적/권한 UI, 3s 스킵 로직) 쓰기 0회; checkpoint 선언 대상 6파일만 기록됨
A4 PASS — 라이브 호출 0/10, 비용 0, 재시도 0, 격리 포트 미사용(필요 없었음)
A5 PASS — push/비밀 출력 0; .bak-blackfast-20261013-105059 백업 2건(수정된 기존 2파일)
A6 PASS — 전 장 드롭 시 snapshot_unusable + 모델 호출 0; 1장 생존 시 imagesUsed=[생존 source] (NovaFocusSnapshotFastPathTest)

변경: display-snapshot.js(64px 다운스케일 Rec.601 mean/std fast path + blackCheckMs + 설정 오버라이드), NovaFocusService.java(가드 필터·all-dropped 조기 종료·droppedFast trace), +SnapshotImageGuard.java, +2 Java 테스트, +1 JS 테스트
SCOPE_EXPAND: 5→6파일 (NovaFocusSnapshotFastPathTest, A6 증거용)
EXTERNAL_DRIFT: cycle-01 status=hold(postimage-drift) — cycle-02가 같은 lease로 테스트 1줄 수정 후 verified. 잔여 파일 postimage 전부 일치.
NEXT: 라이브 18190~18199 격리 실기기 스모크는 별도 승인 시에만