const {test}=require('node:test');
const assert=require('node:assert/strict');
const {createClient}=require('../main/resources/static/assets/display/display-conversate.js');
const id='12345678-1234-4234-8234-123456789abc',other='22345678-1234-4234-8234-123456789abc';
const flush=()=>new Promise(setImmediate);
const response=(body,status=200)=>({ok:status===200,status,headers:{get:()=>null},json:async()=>body});
const view=(extra={})=>({assistId:id,epoch:1,version:1,ready:true,role:'STANDALONE',
  audioAvailable:true,audioState:'READY',audioFinished:true,captionTtlMs:0,cardTtlMs:0,...extra});
function fixture(handler){
  const calls=[],timers=new Map();let next=0;
  const client=createClient({transcription:true,standalone:true,uuid:()=>id,
    setTimer(fn,ms){timers.set(++next,{fn,ms});return next;},clearTimer(n){timers.delete(n);},
    fetchImpl(url,options){const request={route:url.split('/').at(-1),body:JSON.parse(options.body)};
      calls.push(request);return handler(request);}});
  return {client,calls};
}
test('local stale cleanup never stops a successor epoch',async()=>{
  let serverEpoch=1;
  const f=fixture(r=>Promise.resolve(r.route==='stop'&&r.body.epoch!==serverEpoch
    ?response({reason:'stale_epoch'},409):response(view({epoch:serverEpoch,
      audioState:r.route==='start'?'STREAMING':r.route==='stop'?'OFF':'READY'}))));
  try{f.client.start();await flush();await f.client.beginVoice();serverEpoch=2;
    await f.client.endVoice().catch(()=>{});
    assert.deepEqual(f.calls.filter(r=>r.route==='stop').map(r=>r.body.epoch),[1]);
  }finally{f.client.dispose();}
});
test('late accepted voice start cannot replace a newly selected assist',async()=>{
  let selected=id,accept;
  const f=fixture(r=>r.route==='start'?new Promise(resolve=>{accept=()=>resolve(response(view({epoch:2,audioState:'STREAMING'})));}):
    Promise.resolve(response(view({assistId:r.route==='stop'?r.body.assistId:selected,
      epoch:r.route==='stop'?r.body.epoch:1}))));
  try{f.client.start();await flush();const starting=f.client.beginVoice();await flush();
    selected=other;await f.client.reconnect({preserveSession:true});accept();
    await assert.rejects(starting,/voice-cancelled/);
    assert.equal(f.client.state.assistId,other);assert.equal(f.client.state.voiceActive,false);
    const stops=f.calls.filter(r=>r.route==='stop');assert.equal(stops.length,1);
    assert.equal(stops[0].body.assistId,id);assert.equal(stops[0].body.epoch,2);
  }finally{f.client.dispose();}
});
