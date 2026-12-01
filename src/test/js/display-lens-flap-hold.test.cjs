const {test}=require('node:test');
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');
const SRC=fs.readFileSync(path.resolve(__dirname,'../../../main/resources/static/assets/display/lens.js'),'utf8');

// lens.js는 DisplayConversate 클라이언트의 onChange(state)를 받아 렌즈 페이지를 칠한다.
// 클라이언트는 전송 일시 장애에도 state.caption/state.hint(TTL 생존)를 유지하므로,
// 페이지는 연결 상태가 아니라 콘텐츠 생존으로 표시를 결정해야 한다.
function boot(){
  const els={};
  const el=id=>els[id]||(els[id]={textContent:''});
  let onChange=null;
  const client={start(){},pause(){},dispose(){},acknowledge:async()=>{}};
  const globals={
    window:{addEventListener(){},DisplayConversate:{createClient:o=>{onChange=o.onChange;return client;}}},
    document:{getElementById:el,addEventListener(){},visibilityState:'visible'},
    requestAnimationFrame:fn=>fn(),
    URLSearchParams};
  new Function(...Object.keys(globals),SRC)(...Object.values(globals));
  return {els,render:s=>onChange(s)};
}
const LIVE={connection:'READY',epoch:1,version:3,
  caption:{text:'살아 있는 자막',utteranceId:'u1',revision:2,isFinal:false,expiresAt:Date.now()+8000},
  hint:{kind:'ANSWER',text:'살아 있는 힌트'}};

test('a poll flap keeps a TTL-alive caption and hint on the lens page',()=>{
  const {els,render}=boot();
  render(LIVE);
  assert.equal(els['caption-text'].textContent,'살아 있는 자막');
  assert.equal(els['hint-text'].textContent,'살아 있는 힌트');
  render({...LIVE,connection:'RECONNECTING'});
  assert.equal(els['caption-text'].textContent,'살아 있는 자막','transient flap must not blank a live caption');
  assert.equal(els['hint-text'].textContent,'살아 있는 힌트','transient flap must not blank a live hint');
  render({...LIVE,connection:'DISCONNECTED'});
  assert.equal(els['caption-text'].textContent,'','terminal disconnect must still clear the caption');
  assert.equal(els['hint-text'].textContent,'','terminal disconnect must still clear the hint');
});

test('pause/restart notices keep the live caption (guard)',()=>{
  const {els,render}=boot();
  render(LIVE);
  render({...LIVE,connection:'PAUSED'});
  assert.equal(els['caption-text'].textContent,'살아 있는 자막','pause notice must not blank a live caption');
  render({...LIVE,connection:'PREPARING'});
  assert.equal(els['caption-text'].textContent,'살아 있는 자막','re-prepare must not blank a live caption');
});
