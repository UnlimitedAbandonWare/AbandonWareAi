const {test}=require('node:test'),assert=require('node:assert/strict');
const {MODES,nextMode,createLensControl}=require('../../../main/resources/static/assets/display/display-lens.js');
test('five explicit modes cycle and AUTO starts at scene',()=>{
  assert.deepEqual(MODES,['SCENE','TEXT','TRANSLATE','OBJECT','ASK']);
  assert.equal(nextMode('AUTO'),'SCENE');assert.equal(nextMode('ASK'),'SCENE');
  assert.equal(nextMode('TEXT'),'TRANSLATE');
});
test('reads server settings before save and preserves snapshot fields/version',async()=>{
  const calls=[],storage=new Map(),row={settingsVersion:9,settings:{enabled:true,snapshot:{enabled:false,source:'META_GLASSES',cameraAllowed:false,lensMode:'TEXT'}}};
  const client={focusRequest:async(route,body)=>{calls.push({route,body});return route==='settings/read'?row:{...row,settingsVersion:10,settings:body.settings};}};
  const lens=createLensControl({client,storage:{setItem:(k,v)=>storage.set(k,v)}});
  const result=await lens.cycle();assert.equal(result,'TRANSLATE');
  assert.equal(calls[1].route,'settings');assert.equal(calls[1].body.settingsVersion,9);
  assert.deepEqual(calls[1].body.settings.snapshot,{...row.settings.snapshot,lensMode:'TRANSLATE'});
  assert.equal(storage.get('awx.display.lensMode'),'TRANSLATE');
});
test('conflict never commits local cache; busy click performs no duplicate write',async()=>{
  let writes=0,cache=0,release;
  const gate=new Promise(r=>release=r);
  const lens=createLensControl({client:{focusRequest:async(route)=>{if(route==='settings/read'){await gate;return {settingsVersion:1,settings:{snapshot:{lensMode:'SCENE'}}};}writes++;throw Error('focus_settings_conflict');}},storage:{setItem(){cache++;}}});
  const first=lens.cycle();assert.equal(await lens.cycle(),null);release();
  await assert.rejects(first,/focus_settings_conflict/);assert.equal(writes,1);assert.equal(cache,0);
});
test('missing settings or disposed control cannot write',async()=>{
  let writes=0;const lens=createLensControl({client:{focusRequest:async(route)=>{if(route!=='settings/read')writes++;return {};}}});
  await assert.rejects(lens.cycle(),/focus_contract/);lens.dispose();assert.equal(await lens.cycle(),null);assert.equal(writes,0);
});
test('owner/epoch change after settings read cannot write into the replacement session',async()=>{
  let writes=0;const state={assistId:'a',epoch:1,focusProducer:true};
  const client={state,focusRequest:async(route)=>{if(route==='settings/read'){state.assistId='b';state.epoch=2;return {settingsVersion:0,settings:{snapshot:{lensMode:'TEXT'}}};}writes++;return {};}};
  const lens=createLensControl({client});
  await assert.rejects(lens.cycle(),/focus_session_stale/);assert.equal(writes,0);
});
