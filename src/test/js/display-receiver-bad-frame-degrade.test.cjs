const {test}=require('node:test');
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');
const SRC=fs.readFileSync(path.resolve(__dirname,'../../../main/resources/static/assets/display/receiver.js'),'utf8');
const ID='11111111-1111-1111-1111-111111111111';

// receiver.js가 쓰는 DOM/전역만 얕게 흉내 낸다(display-receiver-transport-flap과 같은 방법).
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
    setTimeout:fn=>{timers.push(fn);return timers.length;},
    clearTimeout:()=>{},
    URLSearchParams};
  new Function(...Object.keys(globals),SRC)(...Object.values(globals));
  return {els,streams,timers};
}
const FRAME=(version,card)=>({data:JSON.stringify({assistId:ID,epoch:1,state:'RUNNING',version,
  caption:{text:'살아 있는 자막',utteranceId:'u1',revision:1,isFinal:true,expiresAt:Date.now()+60000,words:[{speaker:0}]},card})});

// 한 깨진 프레임이 TTL이 살아 있는 카드·자막을 지우면 안 된다(degrade 계약 —
// stream.onerror/poll 실패 경로와 같은 정책). 다음 정상 프레임이 다시 칠한다.
test('one malformed assist frame keeps the live card and caption',()=>{
  const {els,streams}=boot();
  streams[0].listeners.assist(FRAME(1,{kind:'ANSWER',text:'유효한 카드',expiresAt:Date.now()+60000,requestId:'r1',sourceTitles:[]}));
  assert.equal(els['receiver-text'].textContent,'유효한 카드');
  assert.equal(els['receiver-caption'].textContent,'살아 있는 자막');
  streams[0].listeners.assist({data:'{broken json'});
  assert.equal(els['receiver-status'].textContent,'상태 확인 실패');
  assert.equal(els['receiver-text'].textContent,'유효한 카드','one bad frame must not wipe the live card');
  assert.equal(els['receiver-caption'].textContent,'살아 있는 자막','one bad frame must not wipe the live caption');
  streams[0].listeners.assist(FRAME(2,{kind:'ANSWER',text:'다음 카드',expiresAt:Date.now()+60000,requestId:'r2',sourceTitles:[]}));
  assert.equal(els['receiver-text'].textContent,'다음 카드','the next valid frame still renders normally');
});
