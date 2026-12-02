# G2 렌더 수정·RED 인계와 접근 제한 확인

이 문서는 실행 파일이나 적용 패치가 아닌 검토용 인계다. 제품 main.ts, 기존 테스트, guard, 정책, 서버는 변경하지 않는다. 아래 코드 블록은 독립 검사 세션에서 실제 실행한 RED 원문이며 이 인계 세션에서 재실행하지 않았다.

## 현재 판단

- 독립 세션: 01a1a8b1-e133-75ca-bc93-62ad90cf60e8, 명령 ID exec-6f4f4130-bf25-49f8-8ed9-9099ec764cfe.
- 최종 실행: stdin의 `node -`, exit 1, 8 tests / 3 PASS / 5 FAIL / cancelled 0 / skipped 0.
- RED 5개: startup=1, rebuild=false, text upgrade=false, 첫 한글 이미지 완료 전 성공 영수증, 이미지 sendFailed 뒤 성공 영수증.
- 이 코드는 SDK/서버/기기와 연결하지 않고 실제 main.ts에서 렌더 함수만 추출한다. 합성 결과이며 물리 렌즈 성공 증거가 아니다.
- SDK 0.0.10 설치 정의의 성공 계약은 startup=0, rebuild/upgrade=true, image='success'다. SDK 정의 근거는 app/node_modules/@evenrealities/even_hub_sdk/dist/index.d.ts:1167–1173.
- 본 세션의 마지막 제품 main.ts 관측 SHA는 8ae6de37ef3c91ea6ddc3d2cda2f4c5f63b860dded863b804da95142a59fecc6이다. 이 문서 저장 시점의 새 source 검사나 실행 빌드 판정으로 재사용하지 않는다.

## 최소 수정 방향 — 아직 구현·GREEN 아님

1. startup, boolean, image API의 성공 반환값을 구분한다. 예외만으로 성공을 판정하지 않는다.
2. startup/rebuild가 실패하면 이미지 전송으로 진행하지 않는다.
3. bitmap 화면은 컨테이너 성공과 4개 이미지의 성공을 한 화면 작업으로 묶어 마지막에 render_ok를 한 번 기록한다.
4. pushCardImages의 각 반환값이 image success인지 검사하고 첫 실패에서 중단한다. 바깥 화면 작업이 render_fail을 기록하도록 전파한다.
5. text-only rebuild/upgrade의 정상 성공 및 SDK promise rejection 대조군을 보존한다.
6. 완료 답변 연결 후보는 별도 경계다. 기존 Focus 답변을 읽어 현재 렌더러에 넘기되 새 모델 요청으로 대체하지 않는다. 기존 후보의 120 PASS는 이번 8개 렌더 영수증 검사의 GREEN이 아니다.

## 무엇이 실제로 거절됐는가

확인한 로그 scratch/restart-loop-opt10-20261031/EXPERIMENT-FAILURE.json은 2026-10-31의 python.exe 및 소유 합성 스크립트 필터에 대한 Get-CimInstance access denied를 기록한다. 이 로그만으로 현재 git.exe 필터 조회도 OS에서 실패한다고 확정할 수 없다.

현재 제품 변경 직전 verify는 재시도 금지 지시 때문에 NOT_RUN이다. 현재 git.exe 조회의 새로운 거절 원문·오류 코드는 없다. source_edit_session.ps1:427 → Get-GitIntake → source_edit_lease_contract.ps1:140에 해당 조회가 있음을 앞선 소스 조사에서 확인했다. claim exit 0도 내부 CIM 성공이나 writerCheckAvailable=true를 증명하지 않는다.

과거 sandbox doctor 스킬의 helper_unknown_error / os error 32 사례는 다른 증상이다. 그 스킬의 ACL 복구·스케줄·프로세스 조치를 이번 문제에 적용하지 않는다.

## 사용자의 최소 조치와 불확실성

관리자 실행, ExecutionPolicy 변경, ACL/WMI 권한 변경, 보안 해제 중 어느 것이 필요한지 현재 근거로는 확정할 수 없다. 자동 재시작이나 설정 변경을 해결책으로 안내하지 않는다.

현재 지시상의 차단을 정상적으로 풀 의도라면, 사용자는 다음처럼 범위를 명확히 재허용할 수 있다. 이는 제안 문구이며 아직 받은 승인이 아니다.

> SRC의 G2 main.ts와 해당 RED 테스트 두 대상에 한해, 변경하지 않은 기존 source-owner guard의 claim/verify에 필요한 Get-CimInstance Win32_Process -Filter "Name='git.exe'" 읽기 조회를 각 1회까지 허용합니다. 새 거절이면 즉시 중단하고 원문을 보고하세요. 다른 프로세스/포트 조회, 종료, guard 변경, 관리자·정책·보안 설정 변경, AGENTS/Vite 거절 재시도는 허용하지 않습니다.

이 문구는 재시도 범위에 대한 승인 제안일 뿐 OS 접근 문제의 기술적 해결을 보장하지 않는다. 사용자가 이미 실패 원문을 가지고 있다면 새 실행 없이 그 원문의 도구·필터·오류 코드·시각을 제공하는 것이 먼저다. 명확한 새 근거/재허용 전에는 조회와 제품 수정 모두 HOLD다.

## 인계 경계

- 기존 제품 작업 journal: data/agent-handoff/codex-autonomy/g2-main-render-focus-20261105-e8e46bb6/journal.json — blocked로 닫힘.
- 같은 디렉터리 handoff.json은 정상 work_journal.py handoff로 생성됐지만 acceptance/source/runtime 성공은 아니다.
- 기존 source lease는 정상 abort exit 0으로 해제했다.
- 이 Markdown은 scoped-blocker-recovery/references/lease-lifecycle.md의 "Read, analysis, Markdown/directive planning → No application-source lease; unique task outputs"와 work-ledger의 docs/ 문서 checkpoint 절차로만 저장한다.
- 아래 테스트는 코드 블록으로만 보존한다. 앱 test 디렉터리에 설치하거나 실행 가능한 .cjs로 저장하지 않았다. 추후 설치 전 새 target lease·preimage·verify가 필요하다.
- guard/접근 제한을 제거하거나 다른 프로세스 열거 방식으로 대체하지 않는다. 서버 재시작·EHPK 설치·실제 렌즈는 NOT_RUN이다.

## 독립 RED 원문 — 167줄

```javascript
'use strict';
// RED regression tests for SDK receipts, using real render functions from src/main.ts.
// No app bootstrap, SDK runtime import, native bridge, network, process API or writes.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const appRoot = path.resolve('data/agent-handoff/devin-g2stage-telemetry-261104/app');
const ts = require(path.join(appRoot, 'node_modules/typescript/lib/typescript.js'));

const sdkRoot = path.join(appRoot, 'node_modules/@evenrealities/even_hub_sdk');
const declarations = ts.createSourceFile('sdk.d.ts',
  fs.readFileSync(path.join(sdkRoot, 'dist/index.d.ts'), 'utf8'),
  ts.ScriptTarget.Latest, true);
function sdkEnum(name) {
  const node = declarations.statements.find(n => ts.isEnumDeclaration(n) && n.name.text === name);
  assert.ok(node, 'Installed SDK declaration missing: ' + name);
  return Object.fromEntries(node.members.map(member => {
    const value = member.initializer;
    assert.ok(value && (ts.isNumericLiteral(value) || ts.isStringLiteral(value)),
      'Fixture requires a literal SDK result value');
    return [member.name.getText(declarations),
      ts.isNumericLiteral(value) ? Number(value.text) : value.text];
  }));
}
const startup = sdkEnum('StartUpPageCreateResult');
const image = sdkEnum('ImageRawDataUpdateResult');
const mainPath = path.join(appRoot, 'src/main.ts');
const mainSource = fs.readFileSync(mainPath, 'utf8');
const mainAst = ts.createSourceFile(mainPath, mainSource, ts.ScriptTarget.Latest, true);
const required = new Set(['renderStep', 'withFooter', 'toPngBase64', 'toImageData',
  'pushCardImages', 'imageObjectsOf', 'showAuthScreen', 'showAnswerScreen', 'upgradePage']);
const renderNodes = mainAst.statements.filter(node => {
  if (ts.isFunctionDeclaration(node)) return node.name && required.has(node.name.text);
  return ts.isVariableStatement(node) && node.declarationList.declarations.some(
    declaration => ts.isIdentifier(declaration.name) && required.has(declaration.name.text));
});
assert.equal(renderNodes.length, required.size, 'All real render functions must be loaded');
const renderJs = ts.transpileModule(renderNodes.map(n => n.getText(mainAst)).join('\\n'), {
  compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.None },
}).outputText;

function fixture(t, options = {}) {
  const events = [];
  let completedTiles = 0;
  const pending = [];
  const sandbox = {
    Uint8Array, Uint8ClampedArray, atob,
    setTimeout(fn) { pending.push(fn); queueMicrotask(() => pending.shift()?.()); return 0; },
    document: { createElement(tag) {
      assert.equal(tag, 'canvas', 'Only an in-memory canvas is available');
      return { getContext: () => ({
        createImageData: (w, h) => ({ data: new Uint8ClampedArray(w * h * 4) }),
        putImageData() {},
      }), toDataURL: () => 'data:image/png;base64,AA==' };
    } },
    BEACON: {
      mark(stage, ok = true) { events.push({ stage, ok, completedTiles }); },
      tag: () => '[fixture] boot',
    },
  };
  const context = vm.createContext(sandbox, { codeGeneration: { strings: false, wasm: false } });
  for (const name of ['g2/g2-text-budget.js', 'g2/g2-romanize.js', 'g2/g2-app.js',
    'g2/g2-auth-qr.js', 'answer-hangul-atlas.js', 'answer-hangul-bitmap.js',
    'answer-hangul.js', 'auth-endpoint.js']) {
    vm.runInContext(fs.readFileSync(path.join(appRoot, 'src', name), 'utf8'),
      context, { filename: name, timeout: 1000 });
  }
  // These are data-only stand-ins for SDK payload classes, never native SDK code.
  class Payload { constructor(value) { Object.assign(this, value); } }
  const bridge = {
    createStartUpPageContainer: async () => options.startup ?? startup.success,
    rebuildPageContainer: async () => {
      if (options.rebuildError) throw options.rebuildError;
      return options.rebuild ?? true;
    },
    textContainerUpgrade: async () => options.upgrade ?? true,
    updateImageRawData: async payload => {
      const result = options.upload ? await options.upload(payload) : image.success;
      completedTiles++;
      return result;
    },
  };
  Object.assign(sandbox, {
    bridge, QR: sandbox.G2AuthQr, APP: sandbox.G2App,
    HAN: sandbox.G2AnswerHangul, AUTH: sandbox.G2AuthEndpoint,
    ImageRawDataUpdate: Payload, ImageContainerProperty: Payload,
    TextContainerProperty: Payload, CreateStartUpPageContainer: Payload,
    RebuildPageContainer: Payload, TextContainerUpgrade: Payload,
  });
  sandbox.cfg = sandbox.APP.resolveConfig({ search: options.bitmap ? '?hangul=bitmap' : '' });
  sandbox.state = sandbox.APP.initialState(sandbox.cfg);
  sandbox.APP.setAnswer(sandbox.state, options.bitmap ? '\\uD55C\\uAE00 \\uB2F5\\uBCC0' : 'fixture answer', 42);
  vm.runInContext(renderJs, context, { filename: mainPath + ':render-functions', timeout: 1000 });
  const api = vm.runInContext('({ showAuthScreen, showAnswerScreen, upgradePage })', context);
  t.after(() => { pending.length = 0; });
  return { api, events };
}
async function capture(operation) {
  try { await operation(); return null; } catch (error) { return error; }
}
function expectRejectedReceipt(events) {
  assert.equal(events.some(e => e.stage === 'render_ok'), false,
    'SDK failure must not publish render_ok');
  assert.ok(events.some(e => e.stage === 'render_fail' && e.ok === false),
    'SDK failure must publish render_fail');
}

test('startup success enum 0 is accepted (positive control)', async t => {
  const f = fixture(t);
  assert.equal(await capture(() => f.api.showAuthScreen(true)), null);
  assert.ok(f.events.some(e => e.stage === 'render_ok'));
});
test('startup invalid enum 1 must not publish a successful render receipt', async t => {
  const f = fixture(t, { startup: startup.invalid });
  await capture(() => f.api.showAuthScreen(true));
  expectRejectedReceipt(f.events);
});
test('rebuild false must not publish a successful answer receipt', async t => {
  const f = fixture(t, { rebuild: false });
  await capture(() => f.api.showAnswerScreen(false));
  expectRejectedReceipt(f.events);
});
test('text upgrade false must not publish a successful page receipt', async t => {
  const f = fixture(t, { upgrade: false });
  await capture(() => f.api.upgradePage());
  expectRejectedReceipt(f.events);
});
test('successful text rebuild and upgrade are accepted (positive control)', async t => {
  const f = fixture(t);
  assert.equal(await capture(() => f.api.showAnswerScreen(false)), null);
  assert.equal(await capture(() => f.api.upgradePage()), null);
  assert.equal(f.events.filter(e => e.stage === 'render_ok').length, 2);
});
test('rejected SDK promise publishes failure (negative control)', async t => {
  const f = fixture(t, { rebuildError: new Error('synthetic SDK rejection') });
  assert.ok(await capture(() => f.api.showAnswerScreen(false)));
  expectRejectedReceipt(f.events);
});
test('Hangul receipt waits for all four image transfers to finish', { timeout: 3000 }, async t => {
  let releaseFirst;
  let reachedFirst;
  const firstReached = new Promise(resolve => { reachedFirst = resolve; });
  const firstResult = new Promise(resolve => { releaseFirst = resolve; });
  let calls = 0;
  const f = fixture(t, { bitmap: true, upload: async () => {
    if (++calls === 1) { reachedFirst(); return firstResult; }
    return image.success;
  } });
  const rendering = capture(() => f.api.showAnswerScreen(false));
  await Promise.race([firstReached, rendering.then(error => {
    throw error || new Error('Render finished without reaching an image transfer');
  })]);
  const earlySuccess = f.events.some(e => e.stage === 'render_ok');
  releaseFirst(image.success); // Always settle the synthetic operation before asserting.
  assert.equal(await rendering, null);
  assert.equal(earlySuccess, false, 'render_ok published before the first image completed');
  assert.equal(f.events.at(-1).stage, 'render_ok');
  assert.equal(f.events.at(-1).completedTiles, 4, 'receipt must cover all four images');
});
test('Hangul sendFailed enum must not leave a successful answer receipt', async t => {
  const f = fixture(t, { bitmap: true, upload: async () => image.sendFailed });
  await capture(() => f.api.showAnswerScreen(false));
  expectRejectedReceipt(f.events);
});

```
