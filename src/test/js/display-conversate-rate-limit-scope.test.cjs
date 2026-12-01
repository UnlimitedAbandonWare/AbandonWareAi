'use strict';
const test=require('node:test');
const assert=require('node:assert/strict');
const path=require('node:path');
const TARGET=process.env.DISPLAY_CONVERSATE_PATH||path.resolve(__dirname,'../../../main/resources/static/assets/display/display-conversate.js');
const {createClient}=require(TARGET);
const A='11111111-1111-4111-8111-111111111111',B='22222222-2222-4222-8222-222222222222';
const flush=()=>new Promise(setImmediate);
const ok=body=>({ok:true,status:200,headers:{get:()=>null},json:async()=>body});
const limited=(header='2',status=429)=>({ok:false,status,headers:{get:key=>key==='Retry-After'?header:null},
  json:async()=>({reason:'rate_limited:quota'})});

function fixture(t,transcription=true){
  let id=A,epoch=1,version=1,time=1000,timerId=0;
  const calls=[],timers=new Map(),plans=new Map(),notices=[];
  const view=extra=>({assistId:id,epoch,ready:true,version:version++,captionTtlMs:5000,
    cardTtlMs:5000,role:'PHONE',linked:true,hintsEnabled:true,caption:null,card:null,...extra});
  const client=createClient({transcription,uuid:()=>A,now:()=>time,
    setTimer(fn,delay){timers.set(++timerId,{fn,delay});return timerId;},
    clearTimer(value){timers.delete(value);},onChange(state){notices.push({...state});},
    fetchImpl:async(url,init)=>{
      const route=url.replace('/api/assist/display/',''),body=JSON.parse(init.body);
      const call={route,body,signal:init.signal};calls.push(call);
      const next=plans.get(route)?.shift();
      return next?next(call):ok(view(route==='hints'?{hintsEnabled:body.enabled}:{}));
    }});
  t.after(()=>client.dispose());
  function plan(route,handler){if(!plans.has(route))plans.set(route,[]);plans.get(route).push(handler);}
  function defer(route){
    let release;
    // Deliberately ignores AbortSignal: a retired fetch may still complete.
    plan(route,()=>new Promise(resolve=>{release=resolve;}));
    return {release(response){assert.equal(typeof release,'function');release(response);}};
  }
  return {client,calls,timers,notices,view,plan,defer,setServer(value){id=value;},
    setEpoch(value){epoch=value;},setTime(value){time=value;},
    async start(){client.start();await flush();client.setMessage('fresh question');assert.equal(client.canSubmit(),true);},
    async poll(){const timer=[...timers].find(([,value])=>value.fn.name==='tick');
      assert.ok(timer,'poll is scheduled');timers.delete(timer[0]);await timer[1].fn();await flush();}};
}
const settle=promise=>promise.then(value=>({value}),error=>({error}));
function assertRateError(result,...expected){
  const retryAfterMs=expected.length?expected[0]:2000,status=expected[1]??429;
  assert.equal(result.value,undefined,'HTTP failure must never resolve successfully');
  assert.ok(result.error instanceof Error);
  assert.equal(result.error.message,'rate_limited');
  assert.equal(result.error.field,'quota');
  assert.equal(result.error.status,status);
  assert.equal(result.error.retryAfterMs,retryAfterMs);
}

for(const transcription of [false,true])for(const preserveSession of [false,true])
test(`retired 429 cannot throttle a different assist; transcription=${transcription} preserveSession=${preserveSession}`,async t=>{
  const f=fixture(t,transcription);await f.start();
  const gate=f.defer('hints'),pending=settle(f.client.hints(false));await flush();
  f.setServer(B);await f.client.reconnect({preserveSession});await flush();
  assert.equal(f.client.state.assistId,B);assert.equal(f.client.canSubmit(),true);
  const notices=f.notices.length;gate.release(limited());assertRateError(await pending);
  assert.equal(f.client.canSubmit(),true,'retired 429 must not set the new connection cooldown');
  assert.equal(f.client.state.assistId,B);assert.equal(f.notices.length,notices);
  assert.equal(f.calls.filter(call=>call.route==='hints').length,1,'no implicit action retry');
});

test('same assist and epoch reconnect retires the previous 429',async t=>{
  const f=fixture(t);await f.start();
  const gate=f.defer('hints'),pending=settle(f.client.hints(false));await flush();
  await f.client.reconnect({preserveSession:true});await flush();
  assert.equal(f.client.state.assistId,A);assert.equal(f.client.state.epoch,1);
  gate.release(limited());assertRateError(await pending);
  assert.equal(f.client.canSubmit(),true,'poll generation retires even the same identity');
});

test('pause retires a pending 429 without changing its rejection',async t=>{
  const f=fixture(t);await f.start();
  const gate=f.defer('hints'),pending=settle(f.client.hints(false));await flush();
  f.client.pause();assert.equal(f.client.canSubmit(),true);
  gate.release(limited());assertRateError(await pending);
  assert.equal(f.client.canSubmit(),true);assert.equal(f.client.state.connection,'PAUSED');
});

test('poll epoch advance retires a 429 without pause or reconnect',async t=>{
  const f=fixture(t);await f.start();
  const gate=f.defer('hints'),pending=settle(f.client.hints(false));await flush();
  f.setEpoch(2);await f.poll();
  assert.equal(f.client.state.assistId,A);assert.equal(f.client.state.epoch,2);
  gate.release(limited());assertRateError(await pending);
  assert.equal(f.client.canSubmit(),true,'epoch fence works when poll generation is unchanged');
});

test('dispose retires an abort-resistant 429 without reopening client state',async t=>{
  const f=fixture(t);await f.start();
  const gate=f.defer('hints'),pending=settle(f.client.hints(false));await flush();
  f.client.dispose();assert.equal(f.calls.find(call=>call.route==='hints').signal.aborted,true);
  const notices=f.notices.length;gate.release(limited());assertRateError(await pending);
  assert.equal(f.client.canSubmit(),true);assert.equal(f.client.state.connection,'PAUSED');
  assert.equal(f.notices.length,notices);assert.equal(f.timers.size,0);
});

for(const [header,millis] of [['2',2000],['0.25',250],['7200',3600000],[null,undefined],
  ['0',undefined],['-1',undefined],['invalid',undefined],['Infinity',undefined]])
test(`current 429 retains Retry-After parsing and bound: ${String(header)}`,async t=>{
  const f=fixture(t);await f.start();f.plan('hints',()=>limited(header));
  const notices=f.notices.length;
  assertRateError(await settle(f.client.hints(false)),millis);
  assert.equal(f.client.state.hintsEnabled,true);assert.equal(f.notices.length,notices);
  assert.equal(f.calls.filter(call=>call.route==='hints').length,1);
  if(millis===undefined)assert.equal(f.client.canSubmit(),true,'unknown/nonpositive delay creates no cooldown');
  else {
    assert.equal(f.client.canSubmit(),false);
    f.setTime(1000+millis-1);assert.equal(f.client.canSubmit(),false);
    f.setTime(1000+millis);assert.equal(f.client.canSubmit(),true);
  }
  const result=await f.client.hints(false);
  assert.equal(result.hintsEnabled,false);assert.equal(f.client.state.hintsEnabled,false);
  assert.equal(f.calls.filter(call=>call.route==='hints').length,2,'explicit retry only');
});

test('answer cancel does not retire an unrelated current action cooldown',async t=>{
  const f=fixture(t);await f.start();
  const input=f.defer('input'),submitted=f.client.submit();await flush();await flush();
  assert.ok(f.calls.some(call=>call.route==='input'));
  const gate=f.defer('hints'),pending=settle(f.client.hints(false));await flush();
  f.client.cancel();f.client.setMessage('a different question');
  assert.equal(f.calls.find(call=>call.route==='hints').signal.aborted,false);
  assert.equal(f.client.canSubmit(),true);
  gate.release(limited());assertRateError(await pending);
  assert.equal(f.client.canSubmit(),false,'turn generation must not suppress unrelated action backoff');
  input.release(ok(f.view()));await submitted;await flush();
  f.setTime(3000);assert.equal(f.client.canSubmit(),true);
});

test('initial null connection bootstrap still applies current 429 backoff',async t=>{
  const f=fixture(t,false);
  f.plan('bootstrap',()=>limited());
  f.client.setMessage('initial question');f.client.start();await flush();
  assert.equal(f.calls[0].body.assistId,null);assert.equal(f.calls[0].body.epoch,0);
  assert.equal(f.client.state.assistId,undefined);assert.equal(f.client.state.connection,'RECONNECTING');
  assert.equal(f.client.canSubmit(),false,'null/zero current connection remains eligible for backoff');
  f.setTime(2999);assert.equal(f.client.canSubmit(),false);
  f.setTime(3000);assert.equal(f.client.canSubmit(),true);
});

test('non-429 rejection with Retry-After keeps error metadata without a cooldown',async t=>{
  const f=fixture(t);await f.start();f.plan('hints',()=>limited('2',503));
  assertRateError(await settle(f.client.hints(false)),undefined,503);
  assert.equal(f.client.canSubmit(),true);
});

test('same-epoch healthy poll does not retire a current action 429',async t=>{
  const f=fixture(t);await f.start();
  const gate=f.defer('hints'),pending=settle(f.client.hints(false));await flush();
  const beforeVersion=f.client.state.version;await f.poll();
  assert.ok(f.client.state.version>beforeVersion);assert.equal(f.client.state.epoch,1);
  gate.release(limited());assertRateError(await pending);
  assert.equal(f.client.canSubmit(),false,'view version advance alone is not a new connection');
});

test('current 429 headers establish backoff before delayed error JSON and reconnect',async t=>{
  const f=fixture(t);await f.start();let releaseJson;
  f.plan('hints',()=>({...limited(),json:()=>new Promise(resolve=>{
    releaseJson=()=>resolve({reason:'rate_limited:quota'});
  })}));
  const pending=settle(f.client.hints(false));await flush();
  assert.equal(typeof releaseJson,'function');
  assert.equal(f.client.canSubmit(),false,'backoff is established when current 429 headers arrive');
  f.setServer(B);await f.client.reconnect({preserveSession:false});await flush();
  assert.equal(f.client.state.assistId,B);
  assert.equal(f.client.canSubmit(),false,'already observed current backoff keeps its existing lifetime');
  releaseJson();assertRateError(await pending);assert.equal(f.client.state.assistId,B);
  f.setTime(2999);assert.equal(f.client.canSubmit(),false);
  f.setTime(3000);assert.equal(f.client.canSubmit(),true);
});

for(const epochOnly of [false,true])test(`old audio startup cleanup posted after reconnect cannot throttle its successor; epochOnly=${epochOnly}`,async t=>{
  const f=fixture(t);await f.start();
  f.plan('transcription',()=>ok(f.view({audioAvailable:true,audioState:'OFF'})));
  const startup=f.defer('audio/start'),cleanup=f.defer('audio/stop');
  const pending=settle(f.client.beginVoice());await flush();await flush();
  const startupCall=f.calls.find(call=>call.route==='audio/start');
  assert.ok(startupCall);assert.equal(startupCall.body.assistId,A);assert.equal(startupCall.body.epoch,1);
  if(epochOnly)f.setEpoch(2);else f.setServer(B);
  await f.client.reconnect({preserveSession:true});await flush();
  assert.equal(f.client.state.assistId,epochOnly?A:B);
  assert.equal(f.client.state.epoch,epochOnly?2:1);
  startup.release(limited('2',503));await flush();await flush();
  const cleanupCall=f.calls.find(call=>call.route==='audio/stop');
  assert.ok(cleanupCall,'old startup failure emits the bounded cleanup after reconnect');
  assert.equal(cleanupCall.body.assistId,A);assert.equal(cleanupCall.body.epoch,1);
  cleanup.release(limited());assertRateError(await pending,undefined,503);
  assert.equal(f.client.state.assistId,epochOnly?A:B);assert.equal(f.client.state.voiceActive,false);
  assert.equal(f.client.canSubmit(),true,'request body ownership must override current connection at post entry');
  assert.equal(f.calls.filter(call=>call.route==='audio/stop').length,1);
});

for(const retired of [false,true])test(`identity-free join uses its captured connection; retired=${retired}`,async t=>{
  const f=fixture(t);await f.start();
  const gate=f.defer('link/join'),pending=settle(f.client.join('123456'));await flush();
  const call=f.calls.find(value=>value.route==='link/join');
  assert.equal(Object.hasOwn(call.body,'assistId'),false);
  if(retired){f.setServer(B);await f.client.reconnect({preserveSession:true});await flush();}
  gate.release(limited());assertRateError(await pending);
  assert.equal(f.client.canSubmit(),retired,'identity-free request must retain current backoff but reject retired backoff');
  assert.equal(f.calls.filter(value=>value.route==='link/join').length,1);
});
