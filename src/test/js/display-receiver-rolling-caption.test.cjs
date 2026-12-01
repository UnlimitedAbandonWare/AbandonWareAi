const {test}=require('node:test');
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');
const SRC=fs.readFileSync(path.resolve(__dirname,'../../../main/resources/static/assets/display/receiver.js'),'utf8');
const ID='11111111-1111-1111-1111-111111111111';
const ROLLING_EXPIRY=9007199254740991; // server ConversateSessionService.ROLLING_EXPIRY = Long.MAX_VALUE

// jsdom 없이 receiver.js가 쓰는 DOM/전역만 얕게 흉내 낸다. 타이머는 (fn,delay)로 수집한다.
function boot(){
  const els={};
  const el=id=>els[id]||(els[id]={textContent:'',tagName:id==='card'?'ARTICLE':'DIV',
    addEventListener(){},focus(){},click(){}});
  const streams=[],timers=[];
  class FakeEventSource{constructor(url){this.url=url;this.listeners={};this.onerror=null;streams.push(this);}addEventListener(t,fn){this.listeners[t]=fn;}close(){}}
  const globals={
    window:{addEventListener(){},InterviewCore:{outputClientId:()=>'test-client'}},
    document:{getElementById:el,addEventListener(){},activeElement:el('card'),visibilityState:'visible'},
    location:{hash:'#session='+ID+'&epoch=1',protocol:'http:'},
    EventSource:FakeEventSource,
    fetch:async()=>({ok:true,json:async()=>({})}),
    requestAnimationFrame:fn=>fn(),
    setTimeout:(fn,delay)=>{timers.push({fn,delay});return timers.length;},
    clearTimeout:()=>{},
    URLSearchParams};
  new Function(...Object.keys(globals),SRC)(...Object.values(globals));
  return {els,streams,timers};
}
function send(streams,caption,card,version=1){
  streams[0].listeners.assist({data:JSON.stringify({assistId:ID,epoch:1,state:'RUNNING',version,caption,card:card||null})});
}

test('a rolling caption (expiresAt=Long.MAX_VALUE) must not get a timer that can fire',()=>{
  const {els,streams,timers}=boot();
  send(streams,{utteranceId:'u1',revision:1,text:'실시간 롤링 자막',isFinal:false,expiresAt:ROLLING_EXPIRY,words:[]});
  assert.equal(els['receiver-caption'].textContent,'실시간 롤링 자막','rolling caption must render');
  const expiry=timers.filter(t=>t.delay!==undefined);
  const overflowing=expiry.filter(t=>t.delay>0x7fffffff);
  assert.equal(overflowing.length,0,'a delay above int32 overflows browser setTimeout and fires almost immediately');
  for(const t of expiry)t.fn(); // run every armed timer - the rolling caption must survive
  assert.equal(els['receiver-caption'].textContent,'실시간 롤링 자막','rolling caption must stay until superseded, never expire');
});

test('a TTL caption still expires on its armed timer (guard against never-clearing)',()=>{
  const {els,streams,timers}=boot();
  send(streams,{utteranceId:'u2',revision:1,text:'기한 있는 자막',isFinal:true,expiresAt:Date.now()+5000,words:[]});
  assert.equal(els['receiver-caption'].textContent,'기한 있는 자막');
  const expiry=timers.filter(t=>t.delay>0&&t.delay<=0x7fffffff);
  assert.equal(expiry.length,1,'bounded expiry must arm exactly one timer');
  expiry[0].fn();
  assert.equal(els['receiver-caption'].textContent,'','TTL caption must clear on its own timer');
});
