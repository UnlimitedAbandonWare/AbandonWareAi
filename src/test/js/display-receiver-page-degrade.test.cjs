const {test}=require('node:test');
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');
const SRC=fs.readFileSync(path.resolve(__dirname,'../../../main/resources/static/assets/display/receiver.js'),'utf8');
const ID='11111111-1111-1111-1111-111111111111';

// 카드 페이지 탐색과 전송 일시 장애 시 캡션 유지 — receiver.js만 얕게 흉내 낸다.
function boot(){
  const els={},docListeners={};
  const el=id=>els[id]||(els[id]={textContent:'',tagName:id==='card'?'ARTICLE':'DIV',
    addEventListener(){},focus(){},click(){}});
  const streams=[],timers=[];
  class FakeEventSource{constructor(url){this.listeners={};this.onerror=null;streams.push(this);}addEventListener(t,fn){this.listeners[t]=fn;}close(){}}
  const globals={
    window:{addEventListener(){},InterviewCore:{outputClientId:()=>'test-client'}},
    document:{getElementById:el,addEventListener(t,fn){docListeners[t]=fn;},activeElement:el('card'),visibilityState:'visible'},
    location:{hash:'#session='+ID+'&epoch=1',protocol:'http:'},
    EventSource:FakeEventSource,
    fetch:async()=>({ok:true,json:async()=>({})}),
    requestAnimationFrame:fn=>fn(),
    setTimeout:(fn,delay)=>{timers.push({fn,delay});return timers.length;},
    clearTimeout:()=>{},
    URLSearchParams};
  new Function(...Object.keys(globals),SRC)(...Object.values(globals));
  return {els,streams,docListeners};
}
function send(streams,version,caption,card){
  streams[0].listeners.assist({data:JSON.stringify({assistId:ID,epoch:1,state:'RUNNING',version,caption:caption||null,card:card||null})});
}
const CARD={kind:'ANSWER',text:'여러 페이지 답변 본문',expiresAt:Date.now()+60000,requestId:'req-1',sourceTitles:['출처A','출처B']};
const key=k=>({key:k,preventDefault(){},target:{tagName:'DIV'}});

test('reading position survives an unrelated version bump while the same card is shown',()=>{
  const {els,streams,docListeners}=boot();
  send(streams,1,null,CARD);
  assert.equal(els['page-count'].textContent,'1 / 3');
  docListeners.keydown(key('ArrowRight')); // user moves to page 2
  assert.equal(els['page-count'].textContent,'2 / 3');
  send(streams,2,{utteranceId:'u1',revision:2,text:'말하는 중 갱신',isFinal:false,expiresAt:Date.now()+8000,words:[]},CARD); // same card, new version (live caption update)
  assert.equal(els['page-count'].textContent,'2 / 3','a new snapshot version for the SAME card must not snap the reader back to page 1');
  assert.equal(els['receiver-text'].textContent,'출처A');
});

test('a different card starts at page 1 again (guard against never-resetting)',()=>{
  const {els,streams,docListeners}=boot();
  send(streams,1,null,CARD);
  docListeners.keydown(key('ArrowRight'));
  assert.equal(els['page-count'].textContent,'2 / 3');
  send(streams,2,null,{...CARD,requestId:'req-2',text:'다른 답변'});
  assert.equal(els['page-count'].textContent,'1 / 3','a new card must restart at the first page');
});

test('a transport flap keeps a TTL-alive caption visible (degrade keeps caption like the card)',()=>{
  const {els,streams}=boot();
  send(streams,1,{utteranceId:'u1',revision:1,text:'살아 있는 자막',isFinal:false,expiresAt:Date.now()+8000,words:[]},null);
  assert.equal(els['receiver-caption'].textContent,'살아 있는 자막');
  streams[0].onerror();
  assert.equal(els['receiver-status'].textContent,'연결 확인 중');
  assert.equal(els['receiver-caption'].textContent,'살아 있는 자막','a still-valid caption must survive a transient stream error');
});
