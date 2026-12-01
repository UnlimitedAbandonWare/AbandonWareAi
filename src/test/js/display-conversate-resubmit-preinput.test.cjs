const {test}=require('node:test');
const assert=require('node:assert/strict'),path=require('node:path');
const DIR=path.resolve(__dirname,'../../../main/resources/static/assets/display');
const DisplayConversate=require(path.join(DIR,'display-conversate.js'));

const READY={assistId:'11111111-1111-1111-1111-111111111111',epoch:1,ready:true,version:1};
function okRes(body){return {ok:true,status:200,headers:{get:()=>null},json:async()=>body};}
const tick2=()=>new Promise(setImmediate);

// 라우트별 응답을 큐로 둔다 — 'preparing'은 display-preparing 실패, 'reject'는 전송 오류,
// 'pending'은 응답 없이 붙잡아 두어 post('input') 도달 여부만 관찰한다.
function makeClient(plan){
  const calls=[];
  const fetchImpl=(url)=>{
    const route=url.split('/').pop();calls.push(route);
    const spec=Array.isArray(plan[route])?(plan[route].length?plan[route].shift():'ready'):plan[route]||'ready';
    if(spec==='reject')return Promise.reject(Error('network'));
    if(spec==='preparing')return Promise.resolve(okRes({...READY,ready:false}));
    if(spec==='pending')return new Promise(()=>{});
    return Promise.resolve(okRes(READY));
  };
  const timers=[];
  const client=DisplayConversate.createClient({fetchImpl,setTimer:fn=>{timers.push(fn);return timers.length;},clearTimer:()=>{}});
  return {client,calls};
}

test('identical question can be resubmitted after a PRE-input failure',async()=>{
  const {client,calls}=makeClient({bootstrap:['ready','preparing','ready'],input:'pending'});
  client.start();await tick2();await tick2();
  client.setMessage('같은 질문');
  const first=client.submit();
  await tick2();await tick2();await tick2();
  assert.equal(client.state.phase,'ERROR','display-preparing must end the flight in ERROR');
  assert.equal(calls.filter(r=>r==='input').length,0,'post(input) was never sent');
  assert.equal(client.canSubmit(),true,'PRE-input failure must re-arm the same text');
  client.submit();
  await tick2();await tick2();await tick2();
  assert.equal(calls.filter(r=>r==='input').length,1,'the resubmitted question must reach post(input)');
  await first;
});

test('a failure AFTER post(input) keeps the double-submit guard',async()=>{
  const {client,calls}=makeClient({bootstrap:'ready',input:'reject'});
  client.start();await tick2();await tick2();
  client.setMessage('지켜야 할 질문');
  const done=client.submit();
  await tick2();await tick2();await tick2();
  assert.equal(client.state.phase,'ERROR');
  assert.equal(calls.filter(r=>r==='input').length,1,'input was sent before the failure');
  assert.equal(client.canSubmit(),false,'post-input failure keeps submittedRevision');
  assert.equal(await client.submit(),false,'identical resubmit stays a silent no-op');
  await done;
});
