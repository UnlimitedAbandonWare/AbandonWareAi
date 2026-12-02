const {test}=require('node:test');
const assert=require('node:assert/strict');
const path=require('node:path');
const receiver=require(path.resolve(process.env.META_RECEIVER_SOURCE||'main/resources/static/assets/display/meta/receiver.js'));

function fixture(kind,initial={}){
  let now=10000,nextId=0,payload;
  const timers=new Map(),changes=[];
  const display={autoVoiceTrigger:{modeEnabled:true,hintsEnabled:true}};
  const grant={state:'EXPIRED',activationValidUntil:11000,hintDisplayValidUntil:11000};
  const base=kind==='lens'
    ?{conversation:'Synthetic complete caption',hint:'',focus:{active:false},display,autoVoiceTrigger:grant}
    :{serverId:'synthetic-server',eventId:1,generation:1,sentAt:10000,enabled:true,producerConnected:true,focus:{active:false},display,autoVoiceTrigger:grant};
  payload={...base,...initial};
  const viewCapability=Buffer.alloc(32,1).toString('hex');
  const options={host:{AbortController},token:viewCapability,clientId:'synthetic-client',now:()=>now,
    setTimer(fn,ms){const id=++nextId;timers.set(id,{fn,due:now+ms});return id;},
    clearTimer(id){timers.delete(id);},
    onChange(value){changes.push(structuredClone(value));},
    fetchImpl:async()=>({ok:true,status:200,json:async()=>structuredClone(payload)})};
  const client=kind==='lens'?receiver.createLensReceiver(options):receiver.createReceiver(options);
  return {client,changes,timers,setPayload(value){payload={...payload,...value};},
    advance(ms){now+=ms;const due=[...timers.entries()].filter(([,row])=>row.due<=now);for(const [id,row] of due){if(timers.delete(id))row.fn();}}};
}

for(const kind of ['lens','relay']){
  for(const reason of ['expired','disabled','empty-hint'])test(kind+' publishes one complete snapshot for '+reason,async()=>{
    const initial={};
    if(reason==='disabled')initial.display={autoVoiceTrigger:{modeEnabled:true,hintsEnabled:false}};
    if(reason==='empty-hint')initial.autoVoiceTrigger={state:'ACTIVE',activationValidUntil:11000,hintDisplayValidUntil:11000};
    const f=fixture(kind,initial);
    try{
      await f.client.poll();
      assert.equal(f.changes.length,1,'one transport result must publish one complete state');
      assert.equal(f.changes[0].connection,'CONNECTED');
      assert.equal(f.changes[0].hint,'');
      assert.deepEqual(f.changes[0].focus,{active:false});
      assert.equal(f.changes[0].autoVoiceTrigger.state,initial.autoVoiceTrigger?.state||'EXPIRED');
    }finally{f.client.dispose();}
    assert.equal(f.timers.size,0);
  });

  test(kind+' active grant expiry still publishes a cleared hint exactly once',async()=>{
    const hint=kind==='lens'?'Synthetic complete hint':{text:'Synthetic complete hint',requestId:'synthetic-hint',expiresAt:15000};
    const f=fixture(kind,{hint,hintId:'synthetic-hint',hintExpiresAt:15000,
      autoVoiceTrigger:{state:'ACTIVE',activationValidUntil:11000,hintDisplayValidUntil:11000}});
    try{
      await f.client.poll();assert.equal(f.changes.length,1);assert.equal(f.changes[0].hint,'Synthetic complete hint');
      f.advance(1000);assert.equal(f.changes.length,2);assert.equal(f.changes[1].hint,'');
      assert.equal(f.changes[1].connection,'CONNECTED');
      f.advance(2000);assert.equal(f.changes.length,2,'cleared hint timer must not publish again');
    }finally{f.client.dispose();}
    assert.equal(f.timers.size,0);
  });

  test(kind+' repeated inactive polls stay atomic and do not accumulate timers',async()=>{
    const f=fixture(kind);
    try{
      for(let i=0;i<100;i++)await f.client.poll();
      assert.equal(f.changes.length,100);
      assert.ok(f.changes.every(value=>value.connection==='CONNECTED'));
      assert.ok(f.timers.size<=1);
    }finally{f.client.dispose();}
    assert.equal(f.timers.size,0);
  });
}
