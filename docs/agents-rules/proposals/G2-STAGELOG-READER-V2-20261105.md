# G2-STAGELOG-READER-V2 (proposal, 2026-11-05)

Lane: GrokBot-dothelp / Devin buffer. Status: proposal only — v1 `scripts/g2_stage_status.ps1` untouched.

## 목적

G2 답변 전달 디버깅(Codex Astra+SOL 병렬 작업) 보조. v1은 세션별 최신 단계만 보여 reqId 경계 지연이 안 보인다.
v2는 **새 파일** `scripts/g2_stage_status_v2.ps1`로, 같은 파서 위에 3가지만 추가한다.

## v1 대비 diff 요약

| 항목 | v1 | v2 |
|---|---|---|
| 파일 | `scripts/g2_stage_status.ps1` (수정 없음) | `scripts/g2_stage_status_v2.ps1` (신규) |
| 파서/별칭/파일수집/세션그룹/정렬 | 기존 | 동일 (복사) |
| 헤더 | `# g2_stage_status log=.. sessions=.. skippedLines=..` | `g2_stage_status_v2` + `since=<KST|->` + `sinceDropped=<n>` |
| 단계 줄/verdict | 동일 | 동일 — Compare-Object 결과 추가분만 존재 |
| reqId 지연 | 없음 | `requests:` 블록: `req=<id> first=HH:mm:ss.fff answer_ms= render_ms= e2e_ms= span_ms= missing=` |
| 누락 단계 | 세션 A/B 유무만 | reqId별 `missing=<csv>` (기대 파이프라인 `-Expect` 대비) + `reqSummary: total= renderOk= open=` |
| `-Since` | 없음 | 절대(ts 파서 동일 형식) 또는 상대 `30s/10m/2h/1d`; ts 없는 이벤트는 유지 |
| `-Sid` | exact/`*wild*` | 동일 |

## 지연 의미 (ms, 각 단계 첫 occurrence, KST)

- `answer_ms` = server_answer_received − request_sent
- `render_ms` = render_ok − (render_called > server_answer_received > request_sent 중 가장 가까운 존재하는 선행 단계)
- `e2e_ms` = render_ok − request_sent
- `span_ms` = 해당 reqId 첫→마지막 이벤트
- 음수 지연은 원시 delta 그대로 출력 (로그 시계 역전 탐지용)
- `-Expect` 기본: `request_sent,server_answer_received,render_called,render_ok`

## 검증 (synthetic sample — 실 stage JSONL이 트리에 없음, ledger에 생성)

- `v1.out.txt` vs `v2.out.txt` diff = 추가분만 (requests/reqSummary/헤더필드)
- r1: answer_ms=1832 render_ms=640 e2e_ms=2640 / r9: answer_ms=2500 missing=render_ok
- `-Since 1h` → sinceDropped=1, r0 제거 / `-Since '2026-11-05 07:15:05'` → sinceDropped=6
- `-Sid sess-qr1` → 1 세션 / `-Since bogus` → 오류+exit≠0
- 라이브 18180/실기 로그 대상 실행: NOT_RUN (본 lane은 문서·도구·제안만)

## 채택 방법

v1과 병존 (디버깅 lane이 필요할 때만 `-LogPath`로 호출). 채택 시 demo1-g2-stage-vars 스킬의
실행 예시를 v2로 갱신하는 후속 패치만 필요. 원본 교체·삭제는 범위 밖.
