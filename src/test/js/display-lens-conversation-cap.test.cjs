const {test}=require('node:test');
const assert=require('node:assert/strict');
const {createLensReceiver}=require('../../../main/resources/static/assets/display/meta/receiver.js');
const flush=()=>new Promise(setImmediate);

// 서버 contract: conversate.display.lens-conversation-chars는 env knob(기본 280,
// CONVERSATE_LENS_CONVERSATION_CHARS)이며 shortLensText의 절대 클램프는 1400 code
// points다(DisplayConversateController shortLensText Math.min(1400,max)). knob을 올리면
// 서버는 280을 넘는 conversation을 합법적으로 보낸다 — 클라이언트 상한은 서버가 실제로
// 보낼 수 있는 최대치(1400)를 따라야 한다(수신 측은 transport guard일 뿐 정책이 아니다).
function lensFixture(reply){
 const timers=new Map();let n=0,nowMs=1000;
 const receiver=createLensReceiver({token:'a'.repeat(64),now:()=>nowMs,setTimer(fn,ms){timers.set(++n,{fn,ms});return n;},clearTimer:id=>timers.delete(id),
  fetchImpl:async()=>({ok:true,status:200,json:async()=>reply})});
 return {receiver,timers,async poll(){await receiver.poll();await flush();}};
}

test('a configured-cap conversation (>280, <=1400) must not fail the lens contract',async()=>{
 const text='가'.repeat(300); // CONVERSATE_LENS_CONVERSATION_CHARS=350 구성의 합법 프레임
 const f=lensFixture({conversation:text,hint:'',hintId:'r-cap'});
 await f.poll();
 assert.equal(f.receiver.state.errorCode,'','contract must accept the server envelope');
 assert.equal(f.receiver.state.connection,'CONNECTED');
 assert.equal(f.receiver.state.conversation,text,'the full configured caption reaches the lens');
 f.receiver.dispose();
});

test('a conversation past the 1400 absolute server max still fails closed',async()=>{
 const f=lensFixture({conversation:'가'.repeat(1401),hint:'',hintId:'r-over'});
 await f.poll();
 assert.equal(f.receiver.state.errorCode,'contract','over-envelope frames stay rejected');
 f.receiver.dispose();
});
