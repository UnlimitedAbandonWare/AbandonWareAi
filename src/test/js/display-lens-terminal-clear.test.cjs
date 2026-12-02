const {test}=require('node:test');
const assert=require('node:assert/strict');
const {createLensReceiver}=require('../../../main/resources/static/assets/display/meta/receiver.js');
const flush=()=>new Promise(setImmediate);
function lensFixture(options={}){
 const timers=new Map(),calls=[];let n=0,reply={conversation:'',hint:''},status=200,nowMs=1000,fail=null;
 const receiver=createLensReceiver({token:'a'.repeat(64),now:()=>nowMs,setTimer(fn,ms){timers.set(++n,{fn,ms});return n;},clearTimer:id=>timers.delete(id),
  fetchImpl:async(url,opts)=>{calls.push({url,body:JSON.parse(opts.body)});if(fail)throw fail;return{ok:status===200,status,json:async()=>reply};},...options});
 return {receiver,timers,calls,set(body,code=200){reply=body;status=code;},failWith(err){fail=err;},advance(ms){nowMs+=ms;},
  async poll(){await receiver.poll();await flush();}};
}
test('terminal 404 clears the kept transcript and hint and reports lens_link_expired',async()=>{
 const f=lensFixture();
 f.set({conversation:'마지막으로 들은 전사',hint:'마지막 힌트',hintId:'r1',focus:{active:true,phase:'ANSWERING'},display:{transcriptTtlMs:90000}});await f.poll();
 const s=f.receiver.state;
 assert.equal(s.conversation,'마지막으로 들은 전사');assert.equal(s.hint,'마지막 힌트');assert.equal(s.connection,'CONNECTED');
 f.set(null,404);await f.poll();
 assert.equal(s.connection,'DISCONNECTED');assert.equal(s.errorCode,'lens_link_expired');assert.equal(s.action,'reconnect_from_phone');
 assert.equal(s.conversation,'','a dead lens link must not leave the kept transcript on the 600x600 lens');
 assert.equal(s.conversationExpiresAt,0);
 assert.equal(s.hint,'','a dead lens link must not leave a stale hint');assert.equal(s.hintId,'');assert.equal(s.hintExpiresAt,0);
 assert.equal(s.focus,null,'a dead lens link drops the focus projection');
 assert.equal(f.timers.size,0,'hint/transcript expiry timers are cleared on terminal');
 const calls=f.calls.length;await f.poll();assert.equal(f.calls.length,calls,'terminal stays terminal, no more reads');
 f.receiver.dispose();
});
test('terminal 403 clears the kept transcript and reports lens_link_denied',async()=>{
 const f=lensFixture();
 f.set({conversation:'거부되기 전 전사',hint:'남은 힌트',hintId:'r9'});await f.poll();
 f.set(null,403);await f.poll();
 const s=f.receiver.state;
 assert.equal(s.connection,'DISCONNECTED');assert.equal(s.errorCode,'lens_link_denied');assert.equal(s.action,'reconnect_from_phone');
 assert.equal(s.conversation,'');assert.equal(s.hint,'');assert.equal(f.timers.size,0);
 f.receiver.dispose();
});
test('RECONNECTING keeps the kept transcript and hint',async()=>{
 const f=lensFixture();
 f.set({conversation:'보존해야 할 전사',hint:'보존 힌트',hintId:'k1'});await f.poll();
 f.set(null,500);await f.poll();
 const s=f.receiver.state;
 assert.equal(s.connection,'RECONNECTING');assert.equal(s.errorCode,'http_500');
 assert.equal(s.conversation,'보존해야 할 전사','reconnecting never clears the kept transcript');
 assert.equal(s.hint,'보존 힌트','reconnecting never clears the shown hint');
 f.set({conversation:'다음 전사',hint:''});await f.poll();
 assert.equal(s.connection,'CONNECTED');assert.equal(s.conversation,'다음 전사');
 f.receiver.dispose();
});
test('timeout keeps the kept transcript',async()=>{
 const f=lensFixture();
 f.set({conversation:'타임아웃 전사',hint:''});await f.poll();
 f.failWith(Object.assign(Error('aborted'),{name:'AbortError'}));await f.poll();
 const s=f.receiver.state;
 assert.equal(s.connection,'RECONNECTING');assert.equal(s.errorCode,'timeout');
 assert.equal(s.conversation,'타임아웃 전사','timeout never clears the kept transcript');
 f.receiver.dispose();
});
