'use strict';
const {test}=require('node:test'),assert=require('node:assert/strict'),path=require('node:path');
const root=process.env.DEMO1_G2_FIXTURE_ROOT||path.resolve(__dirname,'../../..');
const dir=path.join(root,'main/resources/static/assets/display');
const Input=require(path.join(dir,'display-input-arbiter.js'));
const R1=require(path.join(dir,'display-remote-r1.js'));
function input({ring=true,hub=false,bluetooth=false}={}) {
  const config=JSON.parse(JSON.stringify(Input.DEFAULT_CONFIG));config.roles.even_r1.enabled=ring;
  const actions=[];
  const arbiter=Input.createArbiter(config,{evenHubInput:hub,webBluetooth:bluetooth,log:()=>{},
    now:()=>1000,onAction:(action,info)=>actions.push({action,source:info.source})});
  return {arbiter,actions};
}
function bridge(mode='normal') {
  const active=new Set(),captured=[];
  const state={registrations:0,unsubscribes:0,active,captured,
    onEvenHubEvent(fn){
      state.registrations++;active.add(fn);captured.push(fn);
      if(mode==='missing')return undefined;
      if(mode==='subscribe-throw')throw new Error('synthetic-subscribe-failure');
      return ()=>{state.unsubscribes++;if(mode==='throw')throw new Error('synthetic-unsubscribe-failure');active.delete(fn);};
    },emit(event){for(const fn of [...active])fn(event);}};
  return state;
}
const ringClick={sysEvent:{eventSource:'RING',eventType:0}};
const templeClick={sysEvent:{eventSource:1,eventType:0}};
function detach(b,a){assert.equal(typeof R1.detachEvenHub,'function','adapter must expose explicit lifecycle cleanup');return R1.detachEvenHub(b,a);}

test('official Hub R1 is eligible with explicit Hub capability and no Web Bluetooth',()=>{
  const i=input({hub:true}),b=bridge();R1.attachEvenHub(b,i.arbiter);b.emit(ringClick);
  assert.deepEqual(i.actions,[{action:'SELECT',source:'RING'}]);
  assert.equal(i.arbiter.diagnostics().enabled.even_r1,true);
});
test('Meta or direct-BLE-only path still disables R1 without Web Bluetooth',()=>{
  const i=input(),b=bridge();R1.attachEvenHub(b,i.arbiter);b.emit(ringClick);
  assert.deepEqual(i.actions,[]);assert.equal(i.arbiter.diagnostics().enabled.even_r1,false);
});
test('explicitly disabled R1 stays disabled even with Hub capability',()=>{
  const i=input({ring:false,hub:true}),b=bridge();R1.attachEvenHub(b,i.arbiter);b.emit(ringClick);
  assert.deepEqual(i.actions,[]);assert.equal(i.arbiter.diagnostics().enabled.even_r1,false);
});
test('existing direct BLE capability still permits R1 independently of Hub',()=>{
  const i=input({bluetooth:true}),b=bridge();R1.attachEvenHub(b,i.arbiter);b.emit(ringClick);
  assert.deepEqual(i.actions,[{action:'SELECT',source:'RING'}]);
});
test('Meta HID mapping stays usable with no G2 or Bluetooth capability',()=>{
  const i=input();i.arbiter.ingest({source:'HID',type:'key',value:'Enter'});
  assert.deepEqual(i.actions,[{action:'SELECT',source:'HID'}]);
});
test('repeated attach of the same bridge and arbiter delivers one action',()=>{
  const i=input({hub:true}),b=bridge();
  assert.equal(R1.attachEvenHub(b,i.arbiter),true);assert.equal(R1.attachEvenHub(b,i.arbiter),true);
  b.emit(templeClick);assert.deepEqual(i.actions,[{action:'SELECT',source:'GLASSES_R'}]);
  assert.equal(b.registrations,1);
});
test('explicit detach calls the returned unsubscribe once and fences a late callback',()=>{
  const i=input({hub:true}),b=bridge();R1.attachEvenHub(b,i.arbiter);
  assert.equal(detach(b,i.arbiter),true);assert.equal(detach(b,i.arbiter),false);
  b.emit(templeClick);b.captured[0](templeClick);
  assert.deepEqual(i.actions,[]);assert.equal(b.unsubscribes,1);assert.equal(b.active.size,0);
});
test('reattach after confirmed detach creates only one new active subscription',()=>{
  const i=input({hub:true}),b=bridge();R1.attachEvenHub(b,i.arbiter);assert.equal(detach(b,i.arbiter),true);
  assert.equal(R1.attachEvenHub(b,i.arbiter),true);b.captured[0](templeClick);b.emit(templeClick);
  assert.deepEqual(i.actions,[{action:'SELECT',source:'GLASSES_R'}]);assert.equal(b.active.size,1);
});
test('missing unsubscribe is UNKNOWN with local fencing and no extra registration on reattach',()=>{
  const i=input({hub:true}),b=bridge('missing'),status=[];
  R1.attachEvenHub(b,i.arbiter,{onStatus:s=>status.push(s)});
  assert.equal(detach(b,i.arbiter),false);b.emit(templeClick);assert.deepEqual(i.actions,[]);
  assert.ok(status.includes('hub-unsubscribe-unavailable'));
  assert.equal(R1.attachEvenHub(b,i.arbiter),true);b.emit(templeClick);
  assert.deepEqual(i.actions,[{action:'SELECT',source:'GLASSES_R'}]);assert.equal(b.registrations,1);
});
test('throwing unsubscribe stays fenced and cannot register another uncertain subscription',()=>{
  const i=input({hub:true}),b=bridge('throw'),status=[];
  R1.attachEvenHub(b,i.arbiter,{onStatus:s=>status.push(s)});
  assert.equal(detach(b,i.arbiter),false);assert.equal(R1.attachEvenHub(b,i.arbiter),false);
  b.emit(templeClick);assert.deepEqual(i.actions,[]);assert.equal(b.registrations,1);
  assert.ok(status.includes('hub-unsubscribe-failed'));
});
test('subscription ownership is per bridge and arbiter, leaving other runtime and HID intact',()=>{
  const a=input({hub:true}),c=input({hub:true}),b=bridge(),other=bridge();
  R1.attachEvenHub(b,a.arbiter);R1.attachEvenHub(other,c.arbiter);assert.equal(detach(b,a.arbiter),true);
  other.emit(templeClick);a.arbiter.ingest({source:'HID',type:'key',value:'Enter'});
  assert.deepEqual(a.actions,[{action:'SELECT',source:'HID'}]);
  assert.deepEqual(c.actions,[{action:'SELECT',source:'GLASSES_R'}]);
});
test('repeated attach updates observer options without retaining the former callback',()=>{
  const i=input({hub:true}),b=bridge(),old=[],latest=[];
  R1.attachEvenHub(b,i.arbiter,{onEvent:r=>old.push(r)});
  R1.attachEvenHub(b,i.arbiter,{onEvent:r=>latest.push(r)});b.emit(templeClick);
  assert.equal(old.length,0);assert.equal(latest.length,1);assert.equal(i.actions.length,1);
});
test('menu foreground events do not automatically dispose the input subscription',()=>{
  const i=input({hub:true}),b=bridge();R1.attachEvenHub(b,i.arbiter);
  b.emit({sysEvent:{eventSource:1,eventType:4}});b.emit({sysEvent:{eventSource:1,eventType:5}});b.emit(templeClick);
  assert.deepEqual(i.actions,[{action:'SELECT',source:'GLASSES_R'}]);assert.equal(b.unsubscribes,0);
});
test('uncertain subscribe failure returns false, fences callbacks and does not retry registration',()=>{
  const i=input({hub:true}),b=bridge('subscribe-throw'),status=[];
  assert.equal(R1.attachEvenHub(b,i.arbiter,{onStatus:s=>status.push(s)}),false);
  assert.equal(R1.attachEvenHub(b,i.arbiter),false);b.emit(templeClick);
  assert.deepEqual(i.actions,[]);assert.equal(b.registrations,1);assert.ok(status.includes('hub-subscribe-failed'));
});
test('a nonconforming asynchronous unsubscribe is UNKNOWN rather than confirmed cleanup',()=>{
  const i=input({hub:true}),status=[];let callback;
  const b={onEvenHubEvent(fn){callback=fn;return ()=>Promise.resolve();}};
  R1.attachEvenHub(b,i.arbiter,{onStatus:s=>status.push(s)});
  assert.equal(detach(b,i.arbiter),false);callback(templeClick);
  assert.deepEqual(i.actions,[]);assert.ok(status.includes('hub-unsubscribe-unknown'));
  assert.equal(R1.attachEvenHub(b,i.arbiter),false);
});
