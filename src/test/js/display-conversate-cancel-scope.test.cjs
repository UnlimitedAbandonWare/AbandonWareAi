const {test}=require('node:test');
const assert=require('node:assert/strict'),path=require('node:path');
const DIR=path.resolve(__dirname,'../../../main/resources/static/assets/display');
const DisplayConversate=require(path.join(DIR,'display-conversate.js'));

const VIEW={assistId:'11111111-1111-1111-1111-111111111111',epoch:1,ready:true,version:1};
function okRes(body){return {ok:true,status:200,headers:{get:()=>null},json:async()=>body};}

// bootstrap resolves instantly; every other route stays pending so its
// AbortSignal can be inspected after cancel()/dispose().
function makeClient(){
  const calls=[];
  const fetchImpl=(url,init={})=>{
    const route=url.split('/').pop();
    if(route==='bootstrap')return Promise.resolve(okRes(VIEW));
    return new Promise((resolve,reject)=>{
      const call={route,signal:init.signal||null,resolve:()=>resolve(okRes(VIEW))};
      calls.push(call);
      init.signal&&init.signal.addEventListener('abort',()=>reject(Object.assign(new Error('aborted'),{name:'AbortError'})));
    });
  };
  const timers=[];
  const client=DisplayConversate.createClient({fetchImpl,setTimer:fn=>{timers.push(fn);return timers.length;},clearTimer:()=>{}});
  return {client,calls,timers};
}
const tick2=()=>new Promise(setImmediate);

test('answer cancel (90s timer / clearDraft) must not abort unrelated user actions in flight',async()=>{
  const {client,calls}=makeClient();
  client.start();await tick2();
  client.setMessage('첫 질문');
  const submitted=client.submit();
  await tick2();await tick2();
  const hintsDone=client.hints(true).catch(()=>{});
  await tick2();
  const input=calls.find(c=>c.route==='input'),hints=calls.find(c=>c.route==='hints');
  assert.ok(input,'answer input request must be in flight');
  assert.ok(hints,'hints action request must be in flight');
  client.cancel();
  assert.equal(client.state.phase,'ERROR');
  assert.equal(input.signal.aborted,true,'the turn request itself is released');
  assert.equal(hints.signal.aborted,false,'an unrelated user action must survive the answer cancel');
  hints.resolve();await hintsDone;await submitted;
});

test('dispose() still aborts every in-flight request',async()=>{
  const {client,calls}=makeClient();
  client.start();await tick2();
  const hintsDone=client.hints(true).then(v=>v,error=>error);
  await tick2();
  const hints=calls.find(c=>c.route==='hints');assert.ok(hints);
  client.dispose();
  assert.equal(hints.signal.aborted,true,'dispose is teardown: everything dies');
  assert.equal((await hintsDone).name,'AbortError');
});
