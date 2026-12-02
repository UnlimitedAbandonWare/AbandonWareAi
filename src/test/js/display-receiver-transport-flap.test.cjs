const {test}=require('node:test');
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');
const SRC=fs.readFileSync(path.resolve(__dirname,'../../../main/resources/static/assets/display/receiver.js'),'utf8');
const ID='11111111-1111-1111-1111-111111111111';
const tick2=()=>new Promise(setImmediate);

// jsdom 없이 receiver.js가 쓰는 DOM/전역만 얕게 흉내 낸다. 타이머는 실행하지 않고
// 수집만 해서 카드 expires는 그대로 유효한 상태로 둔다.
function boot({protocol='http:',fetches=[]}={}){
  const els={};
  const el=id=>els[id]||(els[id]={textContent:'',tagName:id==='card'?'ARTICLE':'DIV',
    addEventListener(){},focus(){},click(){}});
  const streams=[],timers=[];
  class FakeEventSource{constructor(url){this.url=url;this.listeners={};this.onerror=null;streams.push(this);}addEventListener(t,fn){this.listeners[t]=fn;}close(){}}
  let fetchCalls=0;
  const view={assistId:ID,epoch:1,state:'RUNNING',version:1,caption:null,
    card:{kind:'ANSWER',text:'아직 유효한 답변 카드',expiresAt:Date.now()+60000,requestId:'req-1',sourceTitles:['출처1']}};
  const globals={
    window:{addEventListener(){},InterviewCore:{outputClientId:()=>'test-client'}},
    document:{getElementById:el,addEventListener(){},activeElement:el('card'),visibilityState:'visible'},
    location:{hash:'#session='+ID+'&epoch=1',protocol},
    EventSource:FakeEventSource,
    fetch:async()=>{const step=fetches[fetchCalls++]||'ok';if(step==='reject')throw Error('poll-failed');return {ok:true,json:async()=>view};},
    requestAnimationFrame:fn=>fn(),
    setTimeout:fn=>{timers.push(fn);return timers.length;},
    clearTimeout:()=>{},
    URLSearchParams};
  new Function(...Object.keys(globals),SRC)(...Object.values(globals));
  return {els,streams,timers};
}

test('stream.onerror keeps a still-valid card and shows only the status',()=>{
  const {els,streams}=boot();
  assert.equal(streams.length,1);
  streams[0].listeners.assist({data:JSON.stringify({assistId:ID,epoch:1,state:'RUNNING',version:1,caption:null,
    card:{kind:'ANSWER',text:'아직 유효한 답변 카드',expiresAt:Date.now()+60000,requestId:'req-1',sourceTitles:['출처1']}})});
  assert.equal(els['receiver-text'].textContent,'아직 유효한 답변 카드');
  assert.equal(els['page-count'].textContent,'1 / 2');
  streams[0].onerror();
  assert.equal(els['receiver-status'].textContent,'연결 확인 중');
  assert.equal(els['receiver-text'].textContent,'아직 유효한 답변 카드','card text must survive a transient stream error');
  assert.equal(els['page-count'].textContent,'1 / 2','rendered pages must survive while card TTL is valid');
});

test('a failed poll keeps a still-valid card and shows only the status',async()=>{
  const {els,timers}=boot({protocol:'https:',fetches:['ok','ok','reject']});
  await tick2();await tick2();
  assert.equal(els['receiver-text'].textContent,'아직 유효한 답변 카드');
  const next=timers.at(-1);assert.ok(next,'the poll reschedule must be captured');
  next();await tick2();await tick2();
  assert.equal(els['receiver-status'].textContent,'연결 확인 중');
  assert.equal(els['receiver-text'].textContent,'아직 유효한 답변 카드','card text must survive a failed poll');
  assert.equal(els['page-count'].textContent,'1 / 2');
});
