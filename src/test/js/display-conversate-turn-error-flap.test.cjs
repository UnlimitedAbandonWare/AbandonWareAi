const {test}=require('node:test');
const assert=require('node:assert/strict'),path=require('node:path');
const DisplayConversate=require(path.resolve(__dirname,'../../../main/resources/static/assets/display/display-conversate.js'));

const ID='11111111-1111-1111-1111-111111111111';
const flush=()=>new Promise(setImmediate);
const BASE={assistId:ID,epoch:1,ready:true,cardTtlMs:20000,captionTtlMs:8000,hintsEnabled:true,processing:false};

// judge33 open note: a transport blip overwrote errorScope='turn' with 'poll',
// then the next healthy poll erased the visible turn error entirely.
function client(views,{failAt}={}){
  const timers=[];let n=0;
  const c=DisplayConversate.createClient({transcription:true,fetchImpl:async()=>{
    n++;
    if(failAt===n)throw Error('display-timeout');
    return {ok:true,status:200,headers:{get:()=>null},json:async()=>({...BASE,version:n,...views[n-1]})};
  },setTimer:(fn,ms)=>{timers.push({fn,ms});return timers.length;},clearTimer:()=>{}});
  return {c,timers};
}

test('a turn error survives a transport flap and the following healthy poll',async()=>{
  const {c,timers}=client([{reason:'RATE_LIMITED'},{},{}],{failAt:2});
  c.start();await flush();await flush();
  assert.equal(c.state.error?.code,'rate_limited','turn failure is recorded');
  timers.at(-1).fn();await flush();await flush(); // transport blip
  assert.equal(c.state.error?.code,'rate_limited','a transport error must not overwrite the turn error');
  assert.equal(c.state.connection,'RECONNECTING','transport state still surfaces via connection');
  timers.at(-1).fn();await flush();await flush(); // healthy poll, no card yet
  assert.equal(c.state.error?.code,'rate_limited','healthy poll without turn recovery must keep the error visible');
});

test('a poll error still surfaces when no turn error is showing (guard)',async()=>{
  const {c,timers}=client([{},{}],{failAt:2});
  c.start();await flush();await flush();
  assert.equal(c.state.error,null);
  timers.at(-1).fn();await flush();await flush();
  assert.equal(c.state.error?.code,'display-timeout','transport error must still surface without a turn error');
});
