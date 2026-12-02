const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
// display/receiver.js is an IIFE (no exports): run it in a vm sandbox with a
// controllable setTimeout so the poll cadence is observable without wall-clock waits.
const RECEIVER=path.join(__dirname,'..','..','..','main','resources','static','assets','display','receiver.js');
const settle=async()=>{for(let i=0;i<6;i++)await new Promise(setImmediate);};
const ID='aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa';
const okStep=()=>({kind:'ok'});
const netErr=()=>({kind:'err'});
const httpErr=status=>({kind:'http',status});
function mount(steps){
  const elements={};
  const el=id=>elements[id]||(elements[id]={textContent:'',tagName:'DIV',addEventListener(){},click(){},focus(){}});
  let seq=0,ver=0;const timers=new Map(),pollDelays=[];
  const fetchImpl=async url=>{
    if(String(url).includes('/ack'))return{ok:true,status:200,json:async()=>({})};
    const step=steps.length?steps.shift():okStep();
    if(step.kind==='err')throw step.error||Error('network');
    if(step.kind==='http')return{ok:false,status:step.status,json:async()=>({})};
    return{ok:true,status:200,json:async()=>({version:++ver,assistId:ID,epoch:1,state:'RUNNING',card:{kind:'STATUS',text:'status card',expiresAt:Date.now()+60000,requestId:'req-'+ver}})};
  };
  const sandbox={
    console,
    document:{getElementById:el,addEventListener(){},visibilityState:'visible',activeElement:null,hidden:false},
    location:{protocol:'https:',hash:'#session='+ID+'&epoch=1'},
    window:{addEventListener(){},InterviewCore:{outputClientId:()=>'client-test'}},
    URLSearchParams,AbortController,Promise,
    setTimeout:(fn,ms)=>{const id=++seq;timers.set(id,{fn,ms});if(fn&&fn.name==='poll')pollDelays.push(ms);return id;},
    clearTimeout:id=>timers.delete(id),
    setInterval:()=>0,clearInterval:()=>{},
    requestAnimationFrame:()=>0,
    fetch:fetchImpl,
  };
  sandbox.window.fetch=fetchImpl;
  vm.createContext(sandbox);
  vm.runInContext(fs.readFileSync(RECEIVER,'utf8'),sandbox,{filename:'receiver.js'});
  return{elements,pollDelays,timers,
    async tick(){const hit=[...timers.entries()].find(([,t])=>t.fn&&t.fn.name==='poll');if(!hit)return false;timers.delete(hit[0]);await hit[1].fn();await settle();return true;}};
}
test('network errors back off with a cap and success restores the 1s cadence',async()=>{
  const f=mount([netErr(),netErr(),netErr(),netErr(),netErr(),okStep()]);
  await settle();
  for(let i=0;i<4;i++)assert.equal(await f.tick(),true,'poll loop keeps running during network errors');
  assert.deepEqual(f.pollDelays,[2000,4000,8000,16000,30000],'backoff doubles per failure, capped at 30s');
  assert.equal(f.elements['receiver-status'].textContent,'연결 확인 중','error state is shown while reconnecting');
  assert.equal(await f.tick(),true);
  assert.equal(f.pollDelays[5],1000,'first successful poll restores the 1s cadence');
  assert.equal(f.elements['receiver-status'].textContent,'요청 상태 표시','rendered card state on recovery');
});
test('503 burst backs off to the 30s cap without freezing',async()=>{
  const f=mount([httpErr(503),httpErr(503),httpErr(503),httpErr(503),httpErr(503),httpErr(503)]);
  await settle();
  for(let i=0;i<5;i++)assert.equal(await f.tick(),true,'loop survives the 503 burst');
  assert.equal(Math.max(...f.pollDelays)<=30000,true,'no delay exceeds the 30s cap: '+JSON.stringify(f.pollDelays));
  assert.equal(f.pollDelays[f.pollDelays.length-1],30000,'sustained failures sit at the cap');
  assert.equal(f.elements['receiver-status'].textContent,'연결 확인 중');
});
test('timeout error takes the same backoff path and recovers',async()=>{
  const aborted=Object.assign(Error('aborted'),{name:'AbortError'});
  const f=mount([{kind:'err',error:aborted},okStep()]);
  await settle();
  assert.equal(await f.tick(),true);
  assert.deepEqual(f.pollDelays,[2000,1000],'timeout backs off once then success restores 1s');
  assert.equal(f.elements['receiver-status'].textContent,'요청 상태 표시');
});
test('steady-state success keeps the 1s cadence (no backoff without errors)',async()=>{
  const f=mount([]);
  await settle();
  assert.equal(await f.tick(),true);
  assert.deepEqual(f.pollDelays,[1000,1000],'healthy polls stay at the 1s base interval');
  assert.equal(f.elements['receiver-status'].textContent,'요청 상태 표시');
});