const {test}=require('node:test');
const assert=require('node:assert/strict'),path=require('node:path');
const DIR=path.resolve(__dirname,'../../../main/resources/static/assets/display');
const DisplayConversate=require(path.join(DIR,'display-conversate.js'));

const ID='11111111-1111-1111-1111-111111111111';
const tick2=()=>new Promise(setImmediate);
function okRes(body){return {ok:true,status:200,headers:{get:()=>null},json:async()=>body};}
const CARD={kind:'ANSWER',text:'복구 카드',requestId:'req-rec-1',expiresAt:Date.now()+20000,sourceTitles:[]};
function view(n,extra={}){return {assistId:ID,epoch:1,ready:true,version:n,cardTtlMs:20000,captionTtlMs:8000,hintsEnabled:true,processing:false,...extra};}

// A turn error must survive unrelated poll updates and clear only on the
// turn's own recovery; a transport poll error clears on the next live poll.
function makeClient(views,{failAt}={}){
  const timers=[];let calls=0;
  const fetchImpl=(url)=>{
    const route=url.split('/').pop();
    if(route==='poll'||route==='transcription'){
      calls++;
      if(failAt===calls)return Promise.reject(Error('display-timeout'));
      return Promise.resolve(okRes(views.length?views.shift():view(98)));
    }
    return Promise.resolve(okRes(view(97)));
  };
  const client=DisplayConversate.createClient({transcription:true,fetchImpl,
    setTimer:(fn,ms)=>{timers.push({fn,ms});return timers.length;},clearTimer:()=>{}});
  return {client,timers};
}
async function pollOnce(timers){timers.at(-1).fn();await tick2();await tick2();}

test('a turn error survives an unrelated live poll update',async()=>{
  const {client,timers}=makeClient([view(1,{reason:'RATE_LIMITED'}),view(2),view(3)]);
  client.start();await tick2();await tick2();
  assert.equal(client.state.error?.code,'rate_limited','turn error must be recorded');
  await pollOnce(timers); // unrelated healthy update
  assert.equal(client.state.error?.code,'rate_limited','unrelated poll must not wipe the visible error');
});

test('a turn error clears only on its own recovery (successful card)',async()=>{
  const {client,timers}=makeClient([view(1,{reason:'RATE_LIMITED'}),view(2),view(3,{card:CARD})]);
  client.start();await tick2();await tick2();
  await pollOnce(timers);
  assert.equal(client.state.error?.code,'rate_limited');
  await pollOnce(timers); // the answer card arrives = the turn's recovery
  assert.equal(client.state.hint?.text,'복구 카드');
  assert.equal(client.state.error,null,'successful reply clears the error');
});

test('a transport poll error recovers on the next successful poll',async()=>{
  const {client,timers}=makeClient([view(1),view(2)],{failAt:2});
  client.start();await tick2();await tick2(); // connect ok
  await pollOnce(timers); // this poll rejects
  assert.equal(client.state.error?.code,'display-timeout','transport error recorded');
  assert.equal(client.state.connection,'RECONNECTING');
  await pollOnce(timers); // retry poll succeeds
  assert.equal(client.state.error,null,'transport recovery clears the poll-scope error');
});
