const {test}=require('node:test');
const assert=require('node:assert/strict'),path=require('node:path');
const DIR=path.resolve(__dirname,'../../../main/resources/static/assets/display');
const DisplayConversate=require(path.join(DIR,'display-conversate.js'));

const ID='11111111-1111-1111-1111-111111111111';
const tick2=()=>new Promise(setImmediate);
function okRes(body){return {ok:true,status:200,headers:{get:()=>null},json:async()=>body};}
const CARD={kind:'ANSWER',text:'\ubcf4\uc774\ub294 \ud790\ud2b8',requestId:'req-ttl-1',expiresAt:Date.now()+20000,sourceTitles:[]};
function view(n,card){return {assistId:ID,epoch:1,ready:true,version:n,cardTtlMs:20000,captionTtlMs:4000,hintsEnabled:true,processing:false,card};}

// Queue the transcription/poll views and collect setTimer as (fn,ms) so the TTL
// timer can be fired directly: armed at first show, identical re-polls never
// extend it, and an expired card is never revived by a late duplicate view.
function makeClient(views){
  const timers=[];
  const fetchImpl=(url)=>{
    const route=url.split('/').pop();
    const body=route==='poll'||route==='transcription'?(views.length?views.shift():view(98,CARD)):view(97,CARD);
    return Promise.resolve(okRes(body));
  };
  const client=DisplayConversate.createClient({transcription:true,fetchImpl,
    setTimer:(fn,ms)=>{timers.push({fn,ms});return timers.length;},clearTimer:()=>{}});
  return {client,timers};
}
const ttlTimers=ts=>ts.filter(t=>t.ms>15000&&t.ms<30000);
async function pollOnce(timers){timers.at(-1).fn();await tick2();await tick2();}

test('a shown hint expires at its TTL (first show anchors the timer)',async()=>{
  const {client,timers}=makeClient([view(1,CARD),view(2,CARD)]);
  client.start();await tick2();await tick2();
  assert.equal(client.state.hint?.text,'\ubcf4\uc774\ub294 \ud790\ud2b8','candidate card must be presented');
  const armed=ttlTimers(timers);
  assert.equal(armed.length,1,'TTL timer must be armed at first show (hintLife)');
  armed[0].fn();
  assert.equal(client.state.hint,null,'hint must clear at TTL expiry');
});

test('identical re-polls never extend the first-show TTL',async()=>{
  const {client,timers}=makeClient([view(1,CARD),view(2,CARD),view(3,CARD)]);
  client.start();await tick2();await tick2();
  assert.equal(ttlTimers(timers).length,1,'armed once at first show');
  await pollOnce(timers); // next poll re-delivers the same card
  assert.equal(client.state.hint?.text,'\ubcf4\uc774\ub294 \ud790\ud2b8');
  assert.equal(ttlTimers(timers).length,1,'same-card re-poll must not re-arm the TTL');
});

test('an expired card is not revived by a late re-send',async()=>{
  const {client,timers}=makeClient([view(1,CARD),view(2,CARD),view(3,CARD)]);
  client.start();await tick2();await tick2();
  ttlTimers(timers)[0].fn(); // first-show TTL reached
  assert.equal(client.state.hint,null);
  await pollOnce(timers); // the same card arrives again afterwards
  assert.equal(client.state.hint,null,'expired content must not be revived');
  assert.equal(ttlTimers(timers).length,1,'no second TTL arm for a retired card');
});