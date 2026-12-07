# d07 Browser Playwright Auth 감사

## 결론 (3줄)
1. bare `require('playwright')` 실패는 설치 손상이 아니라 Node bare-specifier 검색 경로에 repo/`var/input-verify`의 `node_modules`가 없기 때문이다.
2. 현재 해석 가능한 자산은 `var/input-verify/node_modules/playwright-core`뿐이며, 직접 경로 또는 `createRequire(var/input-verify/package.json)` fallback으로 npm install 없이 로드된다.
3. 브라우저 실행 3개 파일에는 이미 fallback이 있지만 중복되어 있으므로 공통 resolver로 통합하고, receipt 계층에는 resolver를 추가하지 않는 것이 맞다.

## 검증된 근거

### 실측 명령(모든 명령은 repo root, 읽기 전용)
- `node --version` -> exit 0, `v24.13.0`.
- `node -e "require('playwright')"` -> exit 1, `Cannot find module 'playwright'`.
- `node -e "require('playwright-core')"` -> exit 1, `Cannot find module 'playwright-core'`.
- `node -e "require('./var/input-verify/node_modules/playwright-core')"` -> exit 0, `chromium=true`, version `1.55.1`.
- repo의 없는 `package.json`을 anchor로 한 `createRequire` probe -> exit 0; bare 2개는 `MODULE_NOT_FOUND`, 절대 vendored 경로는 `chromium=true`.
- `createRequire(path.resolve('var/input-verify/package.json'))` probe -> exit 0; `playwright`는 실패하지만 `playwright-core`는 vendored `index.js`로 해석됨.
- `require.resolve.paths('playwright')` -> exit 0; 검색 경로는 repo/상위 `node_modules`, 사용자/시스템 fallback이며 `var/input-verify/node_modules`는 포함되지 않음.
- 상위 5개 `node_modules` 및 사용자/시스템 후보 4개 `Test-Path` -> 모두 absent.
- `python -B scripts/vibe_browser_session.py status --url http://127.0.0.1:3000/dashboard --profile local-dev --json` -> exit 0, `runtime=PLAYWRIGHT_CHROME`, `non_admin=true`.
- `python -B scripts/browser_verify_receipt.py handoff-plan ... --reason browser_unavailable ...` -> exit 0, `verdict=PLANNED`, `requiresAdmin=false`.
- `node --check scripts/codex_browser_agent.js` -> exit 0.
- `node --check scripts/chat_public_browser_verify.mjs` -> exit 0.
- Python AST parse 2개(`vibe_browser_session.py`, `browser_verify_receipt.py`) -> exit 0, `python_ast_ok=2`.
- `require('./scripts/chat_rag_golden_browser.js').loadChromium()` -> exit 0, `helperChromium=true`.

### 파일 앵커
- `scripts/vibe_browser_session.py:532-539`: Python 측 availability가 vendored `playwright-core`를 첫 후보로 본다.
- `scripts/vibe_browser_session.py:625-641`, `scripts/vibe_browser_session.py:1259-1269`: verify/enroll용 embedded Node가 bare `playwright` -> bare `playwright-core` -> vendored 절대 경로 순으로 시도한다.
- `scripts/vibe_browser_session.py:894-906`: `REUSE_VALID`는 쿠키만으로 인정하지 않고 server-observed operator identity를 요구한다.
- `scripts/codex_browser_agent.js:321-325`, `scripts/codex_browser_agent.js:874-884`: fault/urlSmoke 경로가 동일한 3단 fallback을 갖고 실패 시 `PLAYWRIGHT_MISSING`/`playwright_missing`으로 fail-closed 한다.
- `scripts/codex_browser_agent.js:617-619`: chat-ui smoke는 `chat_rag_golden_browser.loadChromium()`에 위임한다.
- `scripts/chat_rag_golden_browser.js:12-18`: 위임 helper는 bare `playwright` 후 vendored core로 fallback한다.
- `scripts/chat_public_browser_verify.mjs:196-203`: 동일한 3단 fallback을 `createRequire(import.meta.url)`로 수행한다.
- `scripts/chat_public_browser_verify.mjs:274-334`, `scripts/chat_public_browser_verify.mjs:845-865`: 세션 쿠키 + 서버 관측 operator identity가 함께 있어야 `SESSION_REUSED`다.
- `scripts/browser_verify_receipt.py:25-33`: receipt는 playwright 계열 client/auth mode를 기록하지만, Playwright resolver가 없다(정상적인 책임 분리).
- `scripts/browser_verify_receipt.py:282-351`: v2 validation은 surface/channel/profile reuse/artifact hash/freshness/restart persistence를 검증한다.
- `var/input-verify/package.json:13-15`, `var/input-verify/package-lock.json:15-25`: `playwright-core` `^1.55.1`/`1.55.1`이 선언·고정되어 있다.
- `scripts/answer_quality_browser.js:65-68`: 이미 repo 안에 있는 더 나은 counterexample 패턴으로, `createRequire(var/input-verify/package.json)` 후 bare `playwright-core`를 로드한다.

## 수치 요약
- 감사 대상 4개 파일 중 Playwright 해석 로직 있음 3개, 없음 1개(`browser_verify_receipt.py`).
- `vibe_browser_session.py`: Python path detector 1개 + embedded Node 3-candidate loop 2개.
- `codex_browser_agent.js`: 논리적 resolution site 3개(직접 loop 2개 포함), helper-only load 1개.
- `chat_public_browser_verify.mjs`: `loadChromium` 1개, 사용 지점 2개.
- repo-wide contiguous vendored-path 참조는 8개 파일/13줄(embedded `path.join` 조각은 제외되므로 하한값).
- JS syntax check 2/2 PASS, Python AST 2/2 PASS.

## Positive / Negative / Counterexample
- Positive: vendored core는 locked·존재·로드 가능하고, status probe가 비관리자 `PLAYWRIGHT_CHROME` 선택을 확인했다.
- Positive: 인증 재사용은 쿠키 존재가 아니라 서버가 관측한 operator identity까지 요구한다.
- Negative: bare spec는 root/script 어디에서도 해석되지 않으며, `playwright` meta-package는 vendored fixture에도 없다.
- Negative: fallback이 여러 파일에 복제되어 향후 한 곳만 수정될 회귀 위험이 있다.
- Negative: `playwright-core`는 브라우저를 포함하지 않으므로 chrome/msedge channel-first 실행 계약을 유지해야 한다.
- Counterexample: root `package.json` 부재는 진짜 원인이 아니다. 같은 probe에서 anchor 생성은 성공했고, bare 해석만 검색 경로 부재로 실패했다.
- Counterexample: root npm install 없이도 input-verify package anchor는 bare `playwright-core`를 성공적으로 해석한다.

## 권고(패치/운영, 이번 run에서는 미적용)
1. `scripts/playwright_resolver.js` 같은 공통 resolver를 추가해 bare `playwright` -> bare `playwright-core` -> `createRequire(var/input-verify/package.json)('playwright-core')` 순으로 통합한다.
2. `vibe_browser_session.py` embedded Node 2곳, `codex_browser_agent.js` 3곳, `chat_public_browser_verify.mjs` `loadChromium`을 그 resolver로 교체한다.
3. resolver diagnostics에 non-secret `selectedSpecifier`, `resolvedPath`, `playwrightCoreVersion`, `nodeVersion`만 남긴다.
4. root `npm install`/`NODE_PATH` 변경은 하지 않는다. vendored fixture가 없는 다른 checkout에서는 승인된 dependency 절차로 복구하고, 없으면 기존처럼 fail-closed 한다.
5. receipt 계층은 resolver를 추가하지 말고, artifact hash + fresh v2 receipt를 완료 게이트로 유지한다.

## NOT_RUN
- live browser navigation/persistent-profile 실기동 검증: NOT_RUN — analysis/evidence mode이며 브라우저/profile/artifact 쓰기가 필요하다.
- focused unittest/node test suite: NOT_RUN — acceptance가 요구하지 않고 일부 suite는 evidence/temp artifact를 만들므로, 대신 syntax/AST와 실제 resolution probe를 실행했다.
- Gradle/build/server/Caddy restart/public `/chat` 변경: NOT_RUN — brief에서 금지 또는 불필요.
- npm install/dependency mutation: NOT_RUN — 목표가 install 없는 automatic fallback 확인·제안이다.

상세 JSON: `var/postboot-synergy-20261207/workers/d07-browser-playwright-auth/summary.json`
