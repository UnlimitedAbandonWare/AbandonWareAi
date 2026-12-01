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
function httpFail(status,reason){return {ok:false,status,headers:{get:()=>null},json:async()=>({reason})};}
// Deferred-route fixture: deferred routes capture the era's view at request
// time so a late settle answers with the assist the request belonged to.
function fixture(transcription){
 let server=A,epoch=1,version=1;
 const calls=[],timers=new Map(),deferred=new Map();let timerId=0;
 const view=()=>({assistId:server,epoch,ready:true,version:version++,captionTtlMs:5000,cardTtlMs:5000,role:'PHONE',linked:true,hintsEnabled:true,focusProducer:true,caption:null,card:null});
 const client=createClient({transcription,uuid:()=>crypto.randomUUID(),setTimer(fn,delay){timers.set(++timerId,{fn,delay});return timerId;},clearTimer(id){timers.delete(id);},fetchImpl:(url,init)=>{
   const route=url.replace('/api/assist/display/','');const body=init&&init.body?JSON.parse(init.body):{};calls.push({route,body,signal:init&&init.signal});
   const captured=view();
   if(deferred.has(route))return new Promise((resolve,reject)=>{const q=deferred.get(route),entry={resolve,reject,captured};q.push(entry);
     init&&init.signal&&init.signal.addEventListener('abort',()=>{const i=q.indexOf(entry);if(i>=0)q.splice(i,1);reject(Object.assign(new Error('aborted'),{name:'AbortError'}));},{once:true});});
   return Promise.resolve(response(captured));
 }});
 const defer=route=>{if(!deferred.has(route))deferred.set(route,[]);};
 const settle=(route,outcome={})=>{const q=deferred.get(route)||[];assert.ok(q.length,'expected a deferred '+route+' request');for(const p of q.splice(0)){
   if(outcome.http)p.resolve(httpFail(outcome.http,outcome.reason||'display_http'));
   else if(outcome.reject)p.reject(outcome.reject);
   else p.resolve(response(outcome.view||p.captured));}};
 return {client,calls,timers,defer,settle,setServer(id){server=id;},setEpoch(value){epoch=value;}};
}
function settled(p){return p.then(v=>({ok:true,v}),e=>({ok:false,e}));}

for(const transcription of [false,true])for(const preserveSession of [false,true])
test('stale action rejection cannot touch the reconnected session; transcription='+transcription+' preserveSession='+preserveSession,async()=>{
 const f=fixture(transcription);f.defer('hints');f.client.start();await flush();assert.equal(f.client.state.assistId,A);
 const seen=settled(f.client.hints(false));await flush();
 f.setServer(B);await f.client.reconnect({preserveSession});await flush();assert.equal(f.client.state.assistId,B,'fresh bootstrap accepted');
 const epochB=f.client.state.epoch,connB=f.client.state.connection,phaseB=f.client.state.phase;
 const outcome=preserveSession?{http:500,reason:'server_error'}:{reject:Object.assign(new Error('network down'),{status:undefined})};
 f.settle('hints',outcome);const r=await seen;await flush();
 try{
  assert.equal(r.ok,false,'the old action rejection still reaches its own caller');
  assert.equal(f.client.state.assistId,B,'old action rejection must not restore the old assist');
  assert.equal(f.client.state.epoch,epochB,'old action rejection must not change the epoch');
  assert.equal(f.client.state.connection,connB,'old action rejection must not change the connection');
  assert.equal(f.client.state.phase,phaseB,'old action rejection must not change the phase');
  assert.ok(f.client.state.error==null,'old action rejection must not paint an error over the new assist');
 }finally{f.client.dispose();}
});

for(const transcription of [false,true])
test('same-connection action rejection still surfaces to the caller; transcription='+transcription,async()=>{
 const f=fixture(transcription);f.defer('hints');f.client.start();await flush();
 const seen=settled(f.client.hints(false));await flush();
 f.settle('hints',{http:503,reason:'api_unavailable'});const r=await seen;
 try{
  assert.equal(r.ok,false,'a current failure must not be swallowed');
  assert.equal(r.e.message,'api_unavailable');assert.equal(r.e.status,503);
  assert.equal(f.client.state.assistId,A);
 }finally{f.client.dispose();}
});

for(const transcription of [false,true])for(const preserveSession of [false,true])
test('stale turn rejection cannot write an error over the reconnected session; transcription='+transcription+' preserveSession='+preserveSession,async()=>{
 const f=fixture(transcription);f.defer('input');f.client.start();await flush();assert.equal(f.client.state.assistId,A);
 f.client.setMessage('question on the old assist');
 const submitted=f.client.submit();await flush();await flush();
 assert.ok(f.calls.some(call=>call.route==='input'),'old-era input request is in flight');
 f.setServer(B);await f.client.reconnect({preserveSession});await flush();assert.equal(f.client.state.assistId,B);
 const epochB=f.client.state.epoch,connB=f.client.state.connection;
 f.settle('input',{http:500,reason:'server_error'});await submitted;await flush();
 try{
  assert.equal(f.client.state.assistId,B,'old turn rejection must not restore the old assist');
  assert.equal(f.client.state.epoch,epochB,'old turn rejection must not change the epoch');
  assert.equal(f.client.state.connection,connB,'old turn rejection must not disconnect the new session');
  assert.ok(f.client.state.error==null,'old turn rejection must not paint an error over the new assist');
 }finally{f.client.dispose();}
});

for(const transcription of [false,true])
test('stale turn success cannot revert the session to the old assist; transcription='+transcription,async()=>{
 const f=fixture(transcription);f.defer('input');f.client.start();await flush();assert.equal(f.client.state.assistId,A);
 f.client.setMessage('question on the old assist');
 const submitted=f.client.submit();await flush();await flush();
 f.setServer(B);await f.client.reconnect({preserveSession:true});await flush();assert.equal(f.client.state.assistId,B);
 const epochB=f.client.state.epoch;
 submitted.then(()=>{},()=>{});f.settle('input');await flush();await flush();
 try{
  assert.equal(f.client.state.assistId,B,'old-era answer must not replace the reconnected assist');
  assert.equal(f.client.state.epoch,epochB,'old-era answer must not change the epoch');
 }finally{f.client.dispose();}
});

for(const transcription of [false,true])
test('unrelated answer cancellation keeps the reconnected session and never hides a later current failure; transcription='+transcription,async()=>{
 const f=fixture(transcription);f.defer('hints');f.defer('input');f.client.start();await flush();
 const seen=settled(f.client.hints(false));await flush();
 f.setServer(B);await f.client.reconnect({preserveSession:true});await flush();assert.equal(f.client.state.assistId,B);
 f.settle('hints',{http:500,reason:'server_error'});await seen;await flush();
 f.client.setMessage('first question on the new assist');
 const first=f.client.submit();await flush();await flush();
 f.client.cancel();await first;await flush();
 assert.equal(f.client.state.assistId,B,'answer cancellation must not move the session');
 assert.equal(f.client.state.error&&f.client.state.error.code,'outcome-unknown','cancel is a current-turn error of its own');
 f.client.setMessage('second question on the new assist');
 const second=f.client.submit();await flush();await flush();
 f.settle('input',{http:500,reason:'server_error'});await second;await flush();
 try{
  assert.equal(f.client.state.assistId,B);
  assert.equal(f.client.state.error&&f.client.state.error.code,'outcome-unknown','a genuine current failure must stay visible after the stale rejection');
 }finally{f.client.dispose();}
});
