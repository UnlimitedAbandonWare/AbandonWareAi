'use strict';
// display-input-arbiter 단위 테스트 (node --test)
// SSOT: configs/input-devices.yaml — 손 제스처 기본 OFF, 중복 억제 150ms, 자동 교정은 런타임만.
const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');

const arbiterPath = path.join(__dirname, '..', '..', '..',
  'main', 'resources', 'static', 'assets', 'display', 'display-input-arbiter.js');
const Aw = require(arbiterPath);

function baseConfig() {
  return JSON.parse(JSON.stringify(Aw.DEFAULT_CONFIG));
}
function clock() {
  let t = 0;
  return { now: () => t, advance: ms => { t += ms; }, set: v => { t = v; } };
}
function makeArbiter(raw, opts) {
  const clk = (opts && opts.clk) || clock();
  const log = [];
  const fired = [];
  const arbiter = Aw.createArbiter(raw, Object.assign({
    now: clk.now,
    log: m => log.push(m),
    onAction: (action, info) => fired.push({ action, info }),
    webBluetooth: true,
  }, opts || {}));
  return { arbiter, clk, log, fired };
}
function cfg() { // 기본 config: 손·R1 OFF, G2·HID ON
  return baseConfig();
}

test('hand gesture ignored by default (neural_band_hand.enabled=false)', () => {
  const { arbiter, fired } = makeArbiter(cfg());
  const r = arbiter.ingest({ source: 'HAND', type: 'gesture', value: 'single_tap' });
  assert.equal(r.accepted, false);
  assert.equal(r.reason, 'device-disabled');
  assert.equal(fired.length, 0);
});

test('hand gesture accepted only when explicitly enabled', () => {
  const c = cfg();
  c.roles.neural_band_hand.enabled = true;
  const { arbiter, fired } = makeArbiter(c);
  const r = arbiter.ingest({ source: 'HAND', type: 'gesture', value: 'single_tap' });
  assert.equal(r.accepted, true);
  assert.equal(r.action, 'SELECT');
  assert.equal(fired.length, 1);
});

test('dedupe: same action from different device within 150ms fires once', () => {
  const c = cfg(); c.roles.even_r1.enabled = true;
  const { arbiter, clk, fired } = makeArbiter(c);
  const a = arbiter.ingest({ source: 'HID', type: 'key', value: 'ArrowUp' });
  assert.equal(a.accepted, true);
  clk.advance(100); // 100ms < 150ms 창
  const b = arbiter.ingest({ source: 'RING', type: 'gesture', value: 'swipe_up' });
  assert.equal(b.accepted, false);
  assert.equal(b.reason, 'dedupe');
  assert.equal(fired.length, 1);
});

test('dedupe: same action after window accepted', () => {
  const c = cfg(); c.roles.even_r1.enabled = true;
  const { arbiter, clk, fired } = makeArbiter(c);
  assert.equal(arbiter.ingest({ source: 'HID', type: 'key', value: 'ArrowUp' }).accepted, true);
  clk.advance(200); // 200ms > 150ms 창
  const b = arbiter.ingest({ source: 'RING', type: 'gesture', value: 'swipe_up' });
  assert.equal(b.accepted, true);
  assert.equal(fired.length, 2);
});

test('disabled device event ignored', () => {
  const { arbiter, fired } = makeArbiter(cfg()); // even_r1.enabled=false
  const r = arbiter.ingest({ source: 'RING', type: 'gesture', value: 'swipe_up' });
  assert.equal(r.accepted, false);
  assert.equal(r.reason, 'device-disabled');
  assert.equal(fired.length, 0);
});

test('contradictory config: same key on two actions corrected at runtime only', () => {
  const c = cfg();
  c.keymap.BACK = ['Escape', 'Backspace', 'ArrowUp']; // ArrowUp가 두 동작에 중복
  const log = [];
  const res = Aw.validateAndFixConfig(c, { log: m => log.push(m), webBluetooth: true });
  assert.ok(res.corrections.some(x => x.rule === 'keymap-conflict'));
  assert.equal(res.config.keymap.BACK.includes('ArrowUp'), false);
  assert.equal(res.config.keymap.SCROLL_UP.includes('ArrowUp'), true);
  assert.ok(log.some(m => m.startsWith('[AWX][input-fix]'))); // 경고 1줄 prefix
  assert.equal(c.keymap.BACK.includes('ArrowUp'), true); // 원본(raw) 불변
});

test('disabled device declared primary is corrected', () => {
  const c = cfg();
  c.priority = ['neural_band_hand', 'even_r1', 'hid_remote']; // 손·R1 둘 다 OFF
  const res = Aw.validateAndFixConfig(c, { log: () => {}, webBluetooth: true });
  assert.ok(res.corrections.some(x => x.rule === 'priority-disabled'));
  assert.equal(res.config.priority[0], 'hid_remote'); // 첫 활성 기기가 선두
});

test('r1 enabled without Web Bluetooth -> runtime disabled + correction', () => {
  const c = cfg(); c.roles.even_r1.enabled = true;
  const res = Aw.validateAndFixConfig(c, { log: () => {}, webBluetooth: false });
  assert.ok(res.corrections.some(x => x.rule === 'r1-no-webbluetooth'));
  assert.equal(res.config.roles.even_r1.enabled, false);
});

test('unknown event value ignored', () => {
  const c = cfg(); c.roles.even_r1.enabled = true;
  const { arbiter, fired } = makeArbiter(c);
  const r = arbiter.ingest({ source: 'RING', type: 'gesture', value: 'teleport' });
  assert.equal(r.accepted, false);
  assert.equal(r.reason, 'unknown-event');
  const k = arbiter.ingest({ source: 'HID', type: 'key', value: 'F13' });
  assert.equal(k.accepted, false);
  assert.equal(k.reason, 'unknown-event');
  assert.equal(fired.length, 0);
});

test('gesture mapping to unknown action dropped at validation', () => {
  const c = cfg(); c.r1_gestures.moonwalk = 'TELEPORT';
  const res = Aw.validateAndFixConfig(c, { log: () => {}, webBluetooth: true });
  assert.ok(res.corrections.some(x => x.rule === 'unknown-action'));
  assert.equal(res.config.r1_gestures.moonwalk, undefined);
});

test('invertSwipe: left hand auto-inverts swipe direction', () => {
  const c = cfg();
  c.roles.even_r1.enabled = true;
  c.roles.even_r1.hand = 'left';
  c.roles.even_r1.invert_swipe = 'auto';
  const { arbiter } = makeArbiter(c);
  const r = arbiter.ingest({ source: 'RING', type: 'gesture', value: 'swipe_up' });
  assert.equal(r.accepted, true);
  assert.equal(r.action, 'SCROLL_DOWN'); // 반전
});

test('invertSwipe explicit false keeps direction', () => {
  const c = cfg();
  c.roles.even_r1.enabled = true;
  c.roles.even_r1.hand = 'left';
  c.roles.even_r1.invert_swipe = false;
  const { arbiter } = makeArbiter(c);
  const r = arbiter.ingest({ source: 'RING', type: 'gesture', value: 'swipe_up' });
  assert.equal(r.action, 'SCROLL_UP');
});

test('LONG_ACTION always marks visible indicator', () => {
  const c = cfg(); c.roles.even_r1.enabled = true;
  const { arbiter, fired } = makeArbiter(c);
  const r = arbiter.ingest({ source: 'RING', type: 'gesture', value: 'hold' });
  assert.equal(r.accepted, true);
  assert.equal(r.action, 'LONG_ACTION');
  assert.equal(r.visibleIndicator, true); // 화면 표시 필수
  const d = arbiter.diagnostics();
  assert.ok(d.lastLongAction && d.lastLongAction.source === 'RING');
  assert.ok(fired[0].info.indicator === 'required');
});

test('diagnostics reports last action source id', () => {
  const { arbiter } = makeArbiter(cfg());
  arbiter.ingest({ source: 'HID', type: 'key', value: 'Enter' });
  const d = arbiter.diagnostics();
  assert.equal(d.sources.HID.lastAction, 'SELECT');
  assert.equal(d.sources.HID.count, 1);
});

test('hub event values map per Even Hub doc; unmapped value ignored', () => {
  const { arbiter, fired } = makeArbiter(cfg());
  const r0 = arbiter.ingest({ source: 'GLASSES_R', type: 'hub', value: 0 }); // CLICK_EVENT
  assert.equal(r0.action, 'SELECT');
  const r9 = arbiter.ingest({ source: 'GLASSES_L', type: 'hub', value: 9 }); // LONG_PRESS_EVENT
  assert.equal(r9.action, 'LONG_ACTION');
  const bad = arbiter.ingest({ source: 'GLASSES_L', type: 'hub', value: 77 });
  assert.equal(bad.accepted, false);
  assert.equal(bad.reason, 'unknown-event');
  assert.equal(fired.length, 2);
});

test('r1 byte parser: gesture/battery/state/unknown per protocol doc', () => {
  const r1 = require(path.join(__dirname, '..', '..', '..',
    'main', 'resources', 'static', 'assets', 'display', 'display-remote-r1.js'));
  assert.equal(r1.parseR1Notification([0xFF, 0x03, 0x00]).gesture, 'hold');
  assert.equal(r1.parseR1Notification([0xFF, 0x04, 0x01]).gesture, 'single_tap');
  assert.equal(r1.parseR1Notification([0xFF, 0x04, 0x02]).gesture, 'double_tap');
  assert.equal(r1.parseR1Notification([0xFF, 0x05, 0x20]).gesture, 'swipe_up');
  assert.equal(r1.parseR1Notification([0xFF, 0x05, 0x90]).gesture, 'swipe_down');
  assert.equal(r1.parseR1Notification([0x55, 0x00]).battery, 0x55); // 길이2·≤100 = 배터리
  assert.equal(r1.parseR1Notification([0x01]).state, 'ready');
  assert.equal(r1.parseR1Notification([0xFF, 0x77, 0x00]).gesture, null); // 미확인 바이트 무시
});

test('embedded DEFAULT_CONFIG parity with configs/input-devices.yaml SSOT', () => {
  const fs = require('node:fs');
  const yamlText = fs.readFileSync(
    path.join(__dirname, '..', '..', '..', 'configs', 'input-devices.yaml'), 'utf8');
  const parsed = Aw.parseInputConfigYaml(yamlText); // 최소 파서(같은 파일에서 제공)
  assert.deepEqual(parsed.actions, Aw.DEFAULT_CONFIG.actions);
  assert.equal(parsed.timing_ms.dedupe_window, Aw.DEFAULT_CONFIG.timing_ms.dedupe_window);
  assert.equal(parsed.roles.neural_band_hand.enabled, false);
  assert.deepEqual(parsed.keymap.SCROLL_UP, Aw.DEFAULT_CONFIG.keymap.SCROLL_UP);
  assert.deepEqual(parsed.r1_gestures, Aw.DEFAULT_CONFIG.r1_gestures);
});


function remoteInputPage(showSourceChip, prior) {
  const Remote = require(path.join(path.dirname(arbiterPath), 'display-remote-input.js'));
  const nodes = prior ? prior.nodes : {}, values = prior ? prior.values : new Map();
  const doc = { getElementById: id => nodes[id] || null,
    createElement() { const el = {hidden:false, textContent:'', style:{}, setAttribute(){}};
      Object.defineProperty(el, 'id', {get:()=>el._id, set:id=>{el._id=id; nodes[id]=el;}});return el; },
    body:{appendChild(){}}, defaultView:{setTimeout(){return 1;},clearTimeout(){}} };
  const storage = {getItem:k=>values.get(k)||null,setItem:(k,v)=>values.set(k,v)};
  const handle = Remote.init({document:doc, storage, keyboard:false,
    location:{search:'?r1=1'}, webBluetooth:true, showSourceChip});
  return {Remote, handle, doc, nodes, values};
}
test('default Fold and Lens input keep diagnostic snapshot without a visible source chip', () => {
  for (const page of ['fold','lens']) {
    const p=remoteInputPage(), r=p.handle.ingest({source:'RING',type:'gesture',value:'single_tap'});
    assert.equal(r.action,'SELECT',page); assert.equal(r.accepted,true,page);
    assert.ok(!p.nodes['awx-input-source'] || p.nodes['awx-input-source'].hidden,page+' ordinary surface must not show input diagnostics');
    const snapshot=JSON.parse(p.values.get(p.Remote.DIAG_KEY));
    assert.equal(snapshot.last.source,'RING');assert.equal(snapshot.last.action,'SELECT');assert.ok(snapshot.sources.includes('RING'));
    assert.equal(p.handle.diagnostics().sources.RING.count,1);p.handle.destroy();
  }
});
test('developer source chip is explicit and a later normal mount hides the stale chip', () => {
  const debug=remoteInputPage(true);debug.handle.ingest({source:'RING',type:'gesture',value:'single_tap'});
  assert.equal(debug.nodes['awx-input-source'].hidden,false);assert.equal(debug.nodes['awx-input-source'].textContent,'IN RING · SELECT');debug.handle.destroy();
  const normal=remoteInputPage(undefined,debug);assert.equal(normal.nodes['awx-input-source'].hidden,true);
  normal.handle.ingest({source:'RING',type:'gesture',value:'double_tap'});
  assert.equal(normal.nodes['awx-input-source'].hidden,true);assert.equal(JSON.parse(normal.values.get(normal.Remote.DIAG_KEY)).last.action,'BACK');normal.handle.destroy();
});
test('default user presentation still requires the LONG ACTION safety indicator', () => {
  const p=remoteInputPage(),r=p.handle.ingest({source:'RING',type:'gesture',value:'hold'});
  assert.equal(r.action,'LONG_ACTION');assert.equal(r.visibleIndicator,true);
  assert.equal(p.nodes[p.Remote.INDICATOR_ID].style.display,'block');assert.match(p.nodes[p.Remote.INDICATOR_ID].textContent,/LONG ACTION/);
  assert.ok(!p.nodes['awx-input-source'] || p.nodes['awx-input-source'].hidden);
  assert.equal(JSON.parse(p.values.get(p.Remote.DIAG_KEY)).last.action,'LONG_ACTION');p.handle.destroy();
});
