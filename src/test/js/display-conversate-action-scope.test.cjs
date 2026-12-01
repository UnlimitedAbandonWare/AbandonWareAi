'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');

const path = require('node:path');
const crypto = require('node:crypto');
const TARGET = process.env.DISPLAY_CONVERSATE_PATH || path.resolve(__dirname,'../../../main/resources/static/assets/display/display-conversate.js');
const {createClient} = require(TARGET);
const flush = () => new Promise(setImmediate);
const A='11111111-1111-4111-8111-111111111111';
const B='22222222-2222-4222-8222-222222222222';
function response(body){return {ok:true,status:200,headers:{get:()=>null},json:async()=>body};}
function fixture(transcription,{responseEpoch}={}){
 let server=A,epoch=1,version=1,releaseAction;
 const calls=[],timers=new Map();let timerId=0;
 const view=()=>({assistId:server,epoch,ready:true,version:version++,captionTtlMs:5000,cardTtlMs:5000,role:'PHONE',linked:true,hintsEnabled:true,focusProducer:true,caption:null,card:null});
 const client=createClient({transcription,uuid:()=>crypto.randomUUID(),setTimer(fn,delay){timers.set(++timerId,{fn,delay});return timerId;},clearTimer(id){timers.delete(id);},fetchImpl:async(url,init)=>{
   const route=url.replace('/api/assist/display/','');const body=JSON.parse(init.body);calls.push({route,body,signal:init.signal});
   if(route==='hints'){const oldView={...view(),epoch:responseEpoch??epoch,hintsEnabled:body.enabled};return new Promise(resolve=>{releaseAction=()=>resolve(response(oldView));});}
   return response(view());
 }});
 return {client,calls,timers,setServer(id){server=id;},setEpoch(value){epoch=value;},release(){assert.equal(typeof releaseAction,'function');releaseAction();}};
}
for(const transcription of [false,true])for(const preserveSession of [false,true])test('retired hints completion cannot restore old assist after reconnect; transcription='+transcription+' preserveSession='+preserveSession,async()=>{
 const f=fixture(transcription);f.client.start();await flush();assert.equal(f.client.state.assistId,A);
 const pending=f.client.hints(false);await flush();
 f.setServer(B);await f.client.reconnect({preserveSession});await flush();assert.equal(f.client.state.assistId,B,'fresh bootstrap accepted');
 f.release();await pending;
 try{assert.equal(f.client.state.assistId,B,'old action completion must not replace current session');}finally{f.client.dispose();}
});
test('same-session hints completion still applies',async()=>{
 const f=fixture(true);f.client.start();await flush();const pending=f.client.hints(false);await flush();f.release();await pending;
 assert.equal(f.client.state.assistId,A);assert.equal(f.client.state.hintsEnabled,false);f.client.dispose();
});

test('same-session pause retires action presentation without changing its successful return',async()=>{
 const f=fixture(true);f.client.start();await flush();const pending=f.client.hints(false);await flush();
 f.client.pause();assert.equal(f.client.state.assistId,A);assert.equal(f.client.state.epoch,1);
 f.release();const view=await pending;
 try{
  assert.equal(view.hintsEnabled,false,'the original successful response still resolves');
  assert.equal(f.client.state.connection,'PAUSED','a retired action cannot make a paused client READY');
  assert.equal(f.client.state.hintsEnabled,true,'retired presentation remains unapplied');
 }finally{f.client.dispose();}
});

test('current action may advance response epoch when its originating connection is still current',async()=>{
 const f=fixture(true,{responseEpoch:2});f.client.start();await flush();assert.equal(f.client.state.epoch,1);
 const pending=f.client.hints(false);await flush();f.release();const view=await pending;
 try{
  assert.equal(view.epoch,2);assert.equal(f.client.state.assistId,A);
  assert.equal(f.client.state.epoch,2,'a successful current action may advance its own epoch');
  assert.equal(f.client.state.hintsEnabled,false);
 }finally{f.client.dispose();}
});
test('same-assist poll epoch change retires old action without a pause or reconnect',async()=>{
 const f=fixture(false);f.client.start();await flush();const pending=f.client.hints(false);await flush();
 f.setEpoch(2);
 const entry=[...f.timers].find(([,row])=>row.fn.name==='tick');assert.ok(entry,'ordinary poll is scheduled');
 f.timers.delete(entry[0]);await entry[1].fn();await flush();
 await f.client.focusRequest('settings/read');assert.equal(f.calls.at(-1).body.epoch,2,'poll advances the actual connection epoch');
 f.release();await pending;
 try{
  assert.equal(f.client.state.assistId,A);
  await f.client.focusRequest('settings/read');
  assert.equal(f.calls.at(-1).body.epoch,2,'old action cannot restore epoch one after a same-assist poll');
 }finally{f.client.dispose();}
});

test('answer cancellation preserves unrelated action success and applies its state',async()=>{
 const f=fixture(true);f.client.start();await flush();f.client.setMessage('ordinary synthetic question');
 const submitted=f.client.submit();await flush();
 const pending=f.client.hints(false);await flush();const hints=f.calls.find(call=>call.route==='hints');assert.ok(hints);
 f.client.cancel();assert.equal(hints.signal.aborted,false,'answer cancellation leaves the separate action alive');
 f.release();const view=await pending;await submitted;
 try{
  assert.equal(view.hintsEnabled,false);
  assert.equal(f.client.state.hintsEnabled,false,'unrelated action must still apply after turn generation changes');
  assert.equal(f.client.state.assistId,A);
 }finally{f.client.dispose();}
});