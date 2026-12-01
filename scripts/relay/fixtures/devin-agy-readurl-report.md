외부 API: agy(Gemini) 라이브 프롬프트 2회 사용(12 상한). 실패 없음 — npmjs.com 는 원격 403(사이트 봇차단, 권한 문제 아님, 재시도 0).
상태: DONE (A1 재시작 구간만 사용자 측 잔여 — 메커니즘은 라이브 증명됨)
확인된 원인: 공용층 ~/.gemini/config/config.json 의 userSettings.internetAccessPolicy 미설정 + globalPermissionGrants.allow 에 read_url(*) 부재가 'Allow access to this URL? (outside workspace)' 확인창의 게이트였다 (install.py 독스트링 :15-16 동일 지적; YOLO 플래그가 붙은 세션에서도 뜬다면 이 층). settings.json 층은 이미 allow 라 원인 아님. IDE(Antigravity 에디터)는 별도 allowlist — 미검증(W5).

| A | verdict | evidence |
|---|---------|----------|
| A1 | PARTIAL | 라이브 증명: agy -p (YOLO 플래그 없이) read_url_content https://example.com/ -> "Example Domain" 성공, transcript 1d1318aa 의 permission steps=0; npmjs.com 은 실행 후 원격 403(사이트 차단). 런처별·재시작 후 실행 = NOT_RUN(물리 재부팅 필요 — 사용자 측) |
| A2 | PASS | real-home repair x2: settings/config sha12 E33FD4920276/1D695C250FBD 불변, *.bak-readurl-* 0개, `--check` exit 0 + "READ_URL OK" |
| A3 | PASS | temp --home corrupt settings -> "ERROR <path>: unparsable" exit 2, 바이트 불변; unittest exit 0 (12/12) |
| A4 | PASS | 보호대상 쓰기 0회 — 본 세션의 settings/config 실쓰기도 0(이미 복구 상태, 해시 불변). 다른 세션 변경은 EXTERNAL_DRIFT 기록 |
| A5 | PASS | live 2/12, 401/403/429 재시도 0, push·비밀값 출력 0 |

FILES_TOUCHED:
- scripts/agy_websearch_install.py (patched: ask/deny strip, atomic write, exit2, READ_URL verdict, .bak-readurl-<ts>)
- scripts/test_agy_websearch_install.py (new, 12 tests)
- scripts/test_agy_websearch_hook.py (SCOPE_EXPAND: 3 assertions -> new exit contract)
- Start-Agy-CLI.bat / Start-Agy-CLI-Yolo.bat / Start-Agy-GrokBot.bat (check||repair + read_url status line; backups *.bak-readurl-20261013103322)
- data/agent-handoff/devin-agy-read-url-autoapprove-13e3db38/{EVIDENCE,STATUS,FOR_CODEX,report}.md
- var/lease-wait/20261013T012458Z-*/before.json (autoflow artifact)
SCOPE_EXPAND: scripts/test_agy_websearch_hook.py — unleased post-release, check=allowed, needed for suite consistency with new exit contract.
EXTERNAL_DRIFT: owner session devin-agy-read-url-auto-168a80d7 landed install.py rewrite(10:19)+config repair+bat wiring(10:18) before this session resumed; its lease freed cleanly.
NEXT: 재부팅 후 각 런처로 agy 세션을 열어 read_url 한 번씩 확인창 0회 확인(사용자 측 잔여 검증).