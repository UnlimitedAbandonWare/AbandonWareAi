const {test}=require('node:test');
const assert=require('node:assert/strict'),path=require('node:path');
const DIR=path.resolve(__dirname,'../../../main/resources/static/assets/display');
const DisplayConversate=require(path.join(DIR,'display-conversate.js'));

const ID='11111111-1111-1111-1111-111111111111';
const tick2=()=>new Promise(setImmediate);
function okRes(body){return {ok:true,status:200,headers:{get:()=>null},json:async()=>body};}
const CAP=(u,rev=1,extra={})=>({utteranceId:u,revision:rev,text:'자막 한 줄',isFinal:false,...extra});
function view(n,caption){return {assistId:ID,epoch:1,ready:true,version:n,cardTtlMs:20000,captionTtlMs:8000,hintsEnabled:false,processing:false,caption};}

// Queue the poll views and collect setTimer as (fn,ms) so the caption TTL timer
// can be fired directly: armed at first show, identical re-polls never extend
// it, an expired caption is never revived, and rolling captions never expire.
function makeClient(views){
  const timers=[];
  const fetchImpl=(url)=>{
    const route=url.split('/').pop();
    const body=route==='poll'||route==='transcription'?(views.length?views.shift():view(98,CAP('late'))):view(97);
    return Promise.resolve(okRes(body));
  };
  const client=DisplayConversate.createClient({transcription:true,fetchImpl,
    setTimer:(fn,ms)=>{timers.push({fn,ms});return timers.length;},clearTimer:()=>{}});
  return {client,timers};
}
const capTimers=ts=>ts.filter(t=>t.ms>4000&&t.ms<9000);
async function pollOnce(timers){timers.at(-1).fn();await tick2();await tick2();}

test('a shown caption expires at its TTL (first show anchors the timer)',async()=>{
  const {client,timers}=makeClient([view(1,CAP('u1')),view(2,CAP('u1'))]);
  client.start();await tick2();await tick2();
  assert.equal(client.state.caption?.text,'자막 한 줄','caption must be presented');
  const armed=capTimers(timers);
  assert.equal(armed.length,1,'caption TTL timer must be armed at first show');
  armed[0].fn();
  assert.equal(client.state.caption,null,'caption must clear at TTL expiry');
});

test('identical caption re-polls never extend the first-show TTL',async()=>{
  const {client,timers}=makeClient([view(1,CAP('u1')),view(2,CAP('u1')),view(3,CAP('u1'))]);
  client.start();await tick2();await tick2();
  assert.equal(capTimers(timers).length,1,'armed once at first show');
  await pollOnce(timers); // next poll re-delivers the same caption
  assert.equal(client.state.caption?.text,'자막 한 줄');
  assert.equal(capTimers(timers).length,1,'same-caption re-poll must not re-arm the TTL');
});

test('an expired caption is not revived by a late re-send',async()=>{
  const {client,timers}=makeClient([view(1,CAP('u1')),view(2,CAP('u1')),view(3,CAP('u1'))]);
  client.start();await tick2();await tick2();
  capTimers(timers)[0].fn(); // first-show TTL reached
  assert.equal(client.state.caption,null);
  await pollOnce(timers); // the same caption arrives again afterwards
  assert.equal(client.state.caption,null,'expired caption must not be revived');
  assert.equal(capTimers(timers).length,1,'no second TTL arm for a retired caption');
});

test('a rolling caption never gets an expiry timer',async()=>{
  const rolling=CAP('u9',3,{text:'rolling line',isFinal:true,rolling:true});
  const {client,timers}=makeClient([view(1,rolling)]);
  client.start();await tick2();await tick2();
  assert.equal(client.state.caption?.text,'rolling line');
  assert.equal(capTimers(timers).length,0,'rolling captions mirror ROLLING_EXPIRY=MAX_LONG - no TTL arm');
});
