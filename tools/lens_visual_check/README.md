# tools/lens_visual_check

Meta Display(MRBD 600x600) 렌즈 페이지 실렌더 점검. 규칙: `docs/agents-rules/DEMO1-LENS-VISUAL-VERIFY.md`.

- 의존성: 기존 `var/input-verify/node_modules/playwright-core`(1.55.1) + `%LOCALAPPDATA%\ms-playwright\chromium-1187` (없으면 Chrome). 새 설치 없음.
- 읽기 전용: 정적 GET만. 기본 모드는 `/api/**`를 브라우저 안에서 가로채 `lens/text`만 최악 조합 응답, 나머지는 204(서버 쓰기·ACK 없음). `--url` 실링크 모드는 `preview=1`을 강제.
- 판정: #hint/#transcript/#status 겹침, .stage 밖 이탈, scrollHeight>clientHeight(잘림), transcript 줄 수 > transcriptMaxLines, stage/page overflow.
- 결과: `data/agent-handoff/lens-visual-check/<KST>-<mode>/` 에 `<size>-<combo>.png`, `results.json`, `SUMMARY.md`.
- 옵션: `--base URL`, `--serve-source`, `--url LINK`, `--sizes 600x600[,WxH]`, `--out DIR`. env `LVC_CHROME`, `LVC_PLAYWRIGHT_FROM`.
- evidenceGate: `LIVE_PASS` | `LIVE_STALE(...)` | `SOURCE_ONLY_PASS(=PARTIAL...)` | `FAIL`.
