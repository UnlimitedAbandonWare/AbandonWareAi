const {test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');
const ROOT=process.env.DEMO1_R1_ROOT||path.resolve(__dirname,'../../..');
const source=fs.readFileSync(path.join(ROOT,'main/resources/static/assets/display/meta/receiver.js'),'utf8');
function receiverFixture({active=true,picker=true,sourceType='RING',hidden=false,gestureEnabled=false,reply=()=>Promise.resolve({accepted:true})}={}){
 const start=source.indexOf('onAction:(action,info)=>{',source.indexOf('const remoteInput='));
 const end=source.indexOf('}});',start);assert.ok(start>=0&&end>start);
 const events=[],pickBox={open:picker,items:['close']},lastState={focus:{serverInstanceId:'server',activationId:'activation'}};
 const helperAt=source.indexOf('    function requestModeClose(){'),selectAt=source.indexOf('    function pickSelect(id){'),selectEnd=source.indexOf('    function pickHandle(event){',selectAt);
 const helper=helperAt<0?'':source.slice(helperAt,selectAt),select=source.slice(selectAt,selectEnd);let driver;
 const callback=new Function('lastState','document','focus','pickBox','pickClose','receiver','pickHandle','gestureOn','pickOpen','lunaCtl','lensHistoryAction','openLensHistory','moveHint',
  'let ringClosePending="";'+helper+select+'const act=(action,info)=>{'+source.slice(start+'onAction:(action,info)=>{'.length,end)+'};return {act,select:pickSelect};');
 driver=callback(lastState,{hidden},{isActive:()=>active},pickBox,()=>{pickBox.open=false;events.push('picker-close');},{gesture:pick=>{events.push('gesture:'+pick);return reply();}},
  e=>{events.push('picker:'+e.key);if(e.key==='Enter')driver.select('close');return true;},()=>gestureEnabled,()=>{pickBox.open=true;events.push('picker-open');},{active:()=>false,cancelInput:()=>events.push('luna-cancel')},a=>{events.push('history:'+a);return true;},()=>events.push('history-open'),n=>events.push('hint:'+n));
 return {events,lastState,act:a=>driver.act(a,{source:sourceType})};
}
test('R1 double tap resolves to BACK without changing swipe mappings',()=>{
 const cfg=require(path.join(ROOT,'main/resources/static/assets/display/display-input-arbiter.js')).DEFAULT_CONFIG;
 assert.equal(cfg.r1_gestures.double_tap,'BACK');assert.equal(cfg.r1_gestures.swipe_up,'SCROLL_UP');assert.equal(cfg.r1_gestures.swipe_down,'SCROLL_DOWN');
});
test('active RING BACK closes mode before an open picker even when gesture setting is OFF',()=>{
 const f=receiverFixture();f.act('BACK');assert.deepEqual(f.events,['picker-close','gesture:close']);
});
test('active RING BACK with closed picker still closes mode',()=>{
 const f=receiverFixture({picker:false});f.act('BACK');assert.deepEqual(f.events,['picker-close','gesture:close']);
});
test('inactive RING BACK retains picker priority',()=>{
 const f=receiverFixture({active:false});f.act('BACK');assert.deepEqual(f.events,['picker:Escape']);
});
test('inactive RING BACK retains history navigation',()=>{
 const f=receiverFixture({active:false,picker:false});f.act('BACK');assert.deepEqual(f.events,['history:BACK']);
});
test('HID BACK and active picker up/down are unchanged',()=>{
 const f=receiverFixture({sourceType:'HID'});f.act('BACK');assert.deepEqual(f.events,['picker:Escape']);
 const u=receiverFixture();u.act('SCROLL_UP');assert.deepEqual(u.events,['picker:ArrowLeft']);
 const d=receiverFixture();d.act('SCROLL_DOWN');assert.deepEqual(d.events,['picker:ArrowRight']);
});
test('hidden lens ignores RING BACK',()=>{const f=receiverFixture({hidden:true});f.act('BACK');assert.deepEqual(f.events,[]);});
function rawAdapter(f){
 const api=require(path.join(ROOT,'main/resources/static/assets/display/display-input-arbiter.js'));
 const config=JSON.parse(JSON.stringify(api.DEFAULT_CONFIG));config.roles.even_r1.enabled=true;
 const trace=[],arbiter=api.createArbiter(config,{webBluetooth:true,onAction:(action,info)=>{trace.push({action,source:info.source});f.act(action);}});
 const r1=require(path.join(ROOT,'main/resources/static/assets/display/display-remote-r1.js'));
 return {trace,ble(bytes){const normalized=r1.parseR1Notification(bytes);const result=arbiter.ingest({source:'RING',type:'gesture',value:normalized.gesture});return {normalized:normalized.gesture,action:result.action,accepted:result.accepted};},hub(){let deliver;r1.attachEvenHub({onEvenHubEvent(fn){deliver=fn;}},arbiter);return code=>deliver({sysEvent:{eventSource:'RING',eventType:code}});}};
}
test('raw BLE single and double normalize separately and preserve SELECT before BACK close',()=>{
 const f=receiverFixture({picker:false,gestureEnabled:true}),r=rawAdapter(f);
 assert.deepEqual(r.ble([255,4,1]),{normalized:'single_tap',action:'SELECT',accepted:true});assert.equal(f.events.filter(e=>e==='gesture:close').length,0);assert.equal(f.events.at(-1),'picker-open');
 assert.deepEqual(r.ble([255,4,2]),{normalized:'double_tap',action:'BACK',accepted:true});assert.equal(f.events.filter(e=>e==='gesture:close').length,1);
});
test('raw Even Hub event0 SELECT and event3 BACK take the same active-mode path',()=>{
 const f=receiverFixture({picker:false,gestureEnabled:true}),r=rawAdapter(f),emit=r.hub();emit(0);assert.equal(f.events.filter(e=>e==='gesture:close').length,0);emit(3);
 assert.deepEqual(r.trace,[{action:'SELECT',source:'RING'},{action:'BACK',source:'RING'}]);assert.equal(f.events.filter(e=>e==='gesture:close').length,1);
});
test('single plus duplicate double callbacks close the same activation exactly once',async()=>{
 const f=receiverFixture({picker:false,gestureEnabled:true}),r=rawAdapter(f);r.ble([255,4,1]);r.ble([255,4,2]);r.ble([255,4,2]);await new Promise(setImmediate);r.ble([255,4,2]);
 assert.equal(f.events.filter(e=>e==='gesture:close').length,1);
});
test('single selection in an already open close picker plus double still closes only once',async()=>{
 const f=receiverFixture({picker:true,gestureEnabled:true}),r=rawAdapter(f);r.ble([255,4,1]);r.ble([255,4,2]);await new Promise(setImmediate);
 assert.equal(f.events.filter(e=>e==='gesture:close').length,1);
});
test('failed close permits explicit retry and a new activation permits a new close',async()=>{
 let accepted=false;const f=receiverFixture({reply:()=>Promise.resolve({accepted})});f.act('BACK');await new Promise(setImmediate);accepted=true;f.act('BACK');await new Promise(setImmediate);
 assert.equal(f.events.filter(e=>e==='gesture:close').length,2);f.lastState.focus.activationId='next';f.act('BACK');assert.equal(f.events.filter(e=>e==='gesture:close').length,3);
});
test('server closed view releases owned stream and fences late upload in actual controls',async()=>{
 const common=fs.readFileSync(path.join(ROOT,'src/test/js/display-camera-mode-lifetime.test.cjs'),'utf8');
 const begin=common.indexOf('function cameraControlsFixture('),end=common.indexOf("test('explicit camera mode");
 const fixtureCode=common.slice(begin,end);
 const mount=require(path.join(ROOT,'main/resources/static/assets/display/display-focus-controls.js')).mount;
 const {cameraControlsFixture,snapshotFixture}=new Function('require','path','ROOT','mount','flush',fixtureCode+';return {cameraControlsFixture,snapshotFixture};')(require,path,ROOT,mount,()=>new Promise(setImmediate));
 const f=cameraControlsFixture(false,{state:{focus:{active:true,activationId:'act',cameraMode:true,phase:'LISTENING'}}});
 const hardware=snapshotFixture();
 try{
  hardware.camera.setCameraMode(true);assert.equal((await hardware.camera.captureOnce()).ok,true);assert.equal(hardware.streams[0].getTracks()[0].stopped,false);
  await f.ready();f.controls.update({...f.command(),focus:{active:true,activationId:'act',cameraMode:true,phase:'SNAPSHOT'}});await new Promise(setImmediate);
  const before=f.stops;f.controls.update({...f.command(),focusControl:null,focus:{active:false,activationId:'act',cameraMode:false,phase:'CLOSED'}});
  assert.ok(f.stops>before);assert.equal(f.modeCalls.at(-1),false);
  hardware.camera.setCameraMode(false);assert.equal(hardware.streams[0].getTracks()[0].stopped,true);
  f.captures[0]({ok:true,base64:'QUJD',mimeType:'image/jpeg',width:1,height:1,bytes:3});await new Promise(setImmediate);
  assert.equal(f.calls.filter(c=>c.route==='snapshot/result').length,0);
 }finally{f.controls.dispose();hardware.camera.stop();}
});
test('actual controls stop the exact MediaStream owned by the actual snapshotter on close',async()=>{
 const common=fs.readFileSync(path.join(ROOT,'src/test/js/display-camera-mode-lifetime.test.cjs'),'utf8');
 const begin=common.indexOf('function cameraControlsFixture('),end=common.indexOf("test('explicit camera mode");
 const mount=require(path.join(ROOT,'main/resources/static/assets/display/display-focus-controls.js')).mount;
 const {cameraControlsFixture,snapshotFixture}=new Function('require','path','ROOT','mount','flush',common.slice(begin,end)+';return {cameraControlsFixture,snapshotFixture};')(require,path,ROOT,mount,()=>new Promise(setImmediate));
 const hardware=snapshotFixture(),focus={active:true,serverInstanceId:'server-a',activationId:'act',turnId:'turn',answerVersion:1,phase:'SNAPSHOT',cameraMode:true};
 const f=cameraControlsFixture(false,{state:{focus},hostExtra:{DisplaySnapshot:{createSnapshotter:()=>hardware.camera}}});
 try{
  await f.ready();f.controls.update({...f.command(),focus});await new Promise(setImmediate);await new Promise(setImmediate);
  assert.equal(hardware.opens,1);const owned=hardware.streams[0].getTracks()[0];assert.equal(owned.stopped,false);
  assert.equal(f.calls.filter(c=>c.route==='snapshot/result').length,1);
  f.controls.update({...f.command(),focusControl:null,focus:{...focus,active:false,cameraMode:false,phase:'ARMED'}});
  assert.equal(owned.stopped,true);assert.equal(hardware.timers.size,0);assert.equal(hardware.opens,1);
 }finally{f.controls.dispose();hardware.camera.stop();}
});
