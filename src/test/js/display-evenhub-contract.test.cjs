'use strict';
// Synthetic official-envelope fixtures; no SDK, device, network or Bluetooth calls.
const {test}=require('node:test');
const assert=require('node:assert/strict');
const path=require('node:path');
const root=process.env.DEMO1_G2_FIXTURE_ROOT||path.resolve(__dirname,'../../..');
const dir=path.join(root,'main/resources/static/assets/display');
const R1=require(path.join(dir,'display-remote-r1.js'));
const Input=require(path.join(dir,'display-input-arbiter.js'));

function fixture(options={}) {
  const config=JSON.parse(JSON.stringify(Input.DEFAULT_CONFIG));
  config.roles.even_r1.enabled=true;
  const actions=[],observed=[];
  let deliver;
  const arbiter=Input.createArbiter(config,{webBluetooth:true,now:()=>1000,
    onAction:(action,info)=>actions.push({action,source:info.source})});
  assert.equal(R1.attachEvenHub({onEvenHubEvent(fn){deliver=fn;}},arbiter,
    {...options,onEvent:(result)=>observed.push(result)}),true);
  return {actions,observed,deliver,arbiter};
}

test('explicit legacy system click remains SELECT from RING',()=>{
  const f=fixture();f.deliver({sysEvent:{eventSource:'RING',eventType:0}});
  assert.deepEqual(f.actions,[{action:'SELECT',source:'RING'}]);
});
test('omitted zero on an existing system envelope means a single click',()=>{
  const f=fixture();f.deliver({sysEvent:{eventSource:'GLASSES_R'}});
  assert.deepEqual(f.actions,[{action:'SELECT',source:'GLASSES_R'}]);
});
test('text scroll uses its scalar eventType and temple source',()=>{
  const f=fixture();f.deliver({textEvent:{eventSource:'GLASSES_L',eventType:1}});
  assert.deepEqual(f.actions,[{action:'SCROLL_UP',source:'GLASSES_L'}]);
});
test('list double click remains BACK instead of becoming SELECT',()=>{
  const f=fixture();f.deliver({listEvent:{eventSource:'RING',eventType:3}});
  assert.deepEqual(f.actions,[{action:'BACK',source:'RING'}]);
});
test('text envelope omitted zero is SELECT',()=>{
  const f=fixture();f.deliver({textEvent:{eventSource:'GLASSES_R'}});
  assert.deepEqual(f.actions,[{action:'SELECT',source:'GLASSES_R'}]);
});
test('list envelope omitted zero is SELECT',()=>{
  const f=fixture();f.deliver({listEvent:{eventSource:'RING'}});
  assert.deepEqual(f.actions,[{action:'SELECT',source:'RING'}]);
});
test('text event can use a source-only system envelope without inventing a tap',()=>{
  const f=fixture();f.deliver({sysEvent:{eventSource:'GLASSES_L'},textEvent:{eventType:2}});
  assert.deepEqual(f.actions,[{action:'SCROLL_DOWN',source:'GLASSES_L'}]);
});
test('documented simulator source 1 is a right-temple click, not a ring click',()=>{
  const f=fixture();f.deliver({sysEvent:{eventSource:1,eventType:0}});
  assert.deepEqual(f.actions,[{action:'SELECT',source:'GLASSES_R'}]);
});
test('numeric source without a verified map cannot become a ring action',()=>{
  const f=fixture();f.deliver({sysEvent:{eventSource:73,eventType:3}});
  assert.deepEqual(f.actions,[]);
  assert.equal(f.observed.at(-1).reason,'unknown-hub-source');
});
test('caller can supply a verified SDK source map without changing the arbiter',()=>{
  const f=fixture({eventSourceMap:{73:'RING'}});
  f.deliver({textEvent:{eventSource:73,eventType:2}});
  assert.deepEqual(f.actions,[{action:'SCROLL_DOWN',source:'RING'}]);
});
test('missing source on long press is ambiguous and cannot start LONG_ACTION',()=>{
  const f=fixture();f.deliver({sysEvent:{eventType:9}});
  assert.deepEqual(f.actions,[]);
  assert.equal(f.observed.at(-1).reason,'unknown-hub-source');
});
test('explicit long press and release keep one action and a release signal',()=>{
  const f=fixture();
  f.deliver({sysEvent:{eventSource:'GLASSES_L',eventType:9}});
  f.deliver({sysEvent:{eventSource:'GLASSES_L',eventType:10}});
  assert.deepEqual(f.actions,[{action:'LONG_ACTION',source:'GLASSES_L'}]);
  assert.equal(f.observed.at(-1).signal,true);
});
test('audio, menu, launch and absent envelopes never synthesize clicks',()=>{
  const f=fixture();
  for(const e of [null,undefined,{}, {audioEvent:{audioPcm:new Uint8Array(2)}},
    {menuItemClickEvent:{itemID:1}}, {launchSource:'appMenu'}]) f.deliver(e);
  assert.deepEqual(f.actions,[]);
});
test('unknown and malformed event codes do not trigger a click',()=>{
  const f=fixture();
  for(const value of [4,8,999,null,'0',{},[]])
    f.deliver({sysEvent:{eventSource:'GLASSES_R',eventType:value}});
  assert.deepEqual(f.actions,[]);
});
test('disabled R1 remains rejected while temple input remains usable',()=>{
  const config=JSON.parse(JSON.stringify(Input.DEFAULT_CONFIG));
  const actions=[],observed=[];let deliver;
  const arbiter=Input.createArbiter(config,{webBluetooth:true,onAction:(action)=>actions.push(action)});
  R1.attachEvenHub({onEvenHubEvent(fn){deliver=fn;}},arbiter,{onEvent:r=>observed.push(r)});
  deliver({textEvent:{eventSource:'RING',eventType:0}});
  assert.deepEqual(actions,[]);assert.equal(observed.at(-1).reason,'device-disabled');
  deliver({textEvent:{eventSource:'GLASSES_R',eventType:0}});
  assert.deepEqual(actions,['SELECT']);
});
test('existing cross-source dedupe still suppresses the second equal action',()=>{
  const f=fixture();
  f.deliver({textEvent:{eventSource:'GLASSES_R',eventType:1}});
  f.deliver({listEvent:{eventSource:'RING',eventType:1}});
  assert.deepEqual(f.actions,[{action:'SCROLL_UP',source:'GLASSES_R'}]);
  assert.equal(f.observed.at(-1).reason,'dedupe');
});
