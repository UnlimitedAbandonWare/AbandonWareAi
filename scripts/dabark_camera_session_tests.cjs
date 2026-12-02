const {test} = require('node:test');
const assert = require('node:assert/strict');
const {createSession, scenarioQuestion} = require('../main/resources/static/assets/dabark/camera-session.js');

function fixture(source='phone', capture=async()=>({ok:true,base64:'/9j/eA==',mimeType:'image/jpeg'})) {
  const calls=[], states=[], answers=[], fallbacks=[];
  let command=null, focus={serverInstanceId:'server',activationId:'activation',active:true,cameraMode:true}, fail=null, serial=0,granted=true,accepted=true;
  const base={assistId:'11111111-1111-4111-8111-111111111111',epoch:1,ready:true,focusProducer:true};
  const client=createSession({source,visible:()=>true,uuid:()=>String(++serial),autoPoll:false,
    snapshotter:{captureOnce:capture,stop(){states.push({phase:'STOPPED'});}},
    onState:s=>states.push(s),onAnswer:s=>answers.push(s),onFallback:s=>fallbacks.push(s),
    fetchImpl:async(url,options)=>{
      const body=JSON.parse(options.body),route=url.replace('/api/assist/display/',''); calls.push({route,body,options});
      if(fail===route)return {ok:false,status:403,json:async()=>({})};
      let value={...base,focus,focusControl:command};
      if(route==='focus/settings/read')value={settingsVersion:2,settings:{enabled:false,snapshot:{enabled:false},recallEnabled:true}};
      if(route==='focus/open')value=focus={serverInstanceId:'server',activationId:'activation',answerVersion:0,active:true,phase:'LISTENING'};
      if(route==='focus/input')value=focus={...focus,questionText:body.text,turnId:'turn',phase:'SNAPSHOT'};
      if(route==='focus/snapshot/claim')value={claimed:granted,granted};
      if(route==='focus/snapshot/result')value={accepted};
      if(route==='link/code')value={code:'123456',validForMs:120000};
      if(route==='link/join')value={confirmation:'4321',pending:true};
      return {ok:true,status:200,json:async()=>value};
    }});
  return {client,calls,states,answers,fallbacks,setCommand:v=>command=v,setFocus:v=>focus=v,denyClaim:()=>granted=false,rejectResult:()=>accepted=false,fail:r=>fail=r,get focus(){return focus;}};
}
const shot={kind:'snapshot',requestId:'request',captureId:'capture',source:'DUAL',sources:['phone','watch'],expiresInMs:3000};
const flush=()=>new Promise(resolve=>setImmediate(resolve));

test('camera stays off until explicit connect; setup preserves unrelated settings',async()=>{
  const f=fixture();assert.equal(f.calls.length,0);await f.client.connect();
  const settings=f.calls.find(c=>c.route==='focus/settings').body;
  assert.equal(settings.settings.recallEnabled,true);assert.equal(settings.settings.snapshot.source,'DUAL');
  assert.equal(f.calls.some(c=>c.route.includes('snapshot/')),false);f.client.dispose();
});
test('both devices independently claim and upload the same DUAL command',async()=>{
  const a=fixture('phone'),b=fixture('watch');await Promise.all([a.client.connect(),b.client.connect()]);
  a.setCommand(shot);b.setCommand(shot);await Promise.all([a.client.poll(),b.client.poll()]);await flush();
  assert.deepEqual([a,b].map(f=>f.calls.find(c=>c.route==='focus/snapshot/result').body.source),['phone','watch']);
  assert.equal(a.calls.filter(c=>c.route==='focus/snapshot/result').length,1);
  await a.client.poll();await flush();assert.equal(a.calls.filter(c=>c.route==='focus/snapshot/result').length,1);
  a.client.dispose();b.client.dispose();
});
for(const failed of ['phone','watch'])test(failed+' failure preserves the other source',async()=>{
  const a=fixture('phone',async()=>failed==='phone'?{ok:false,error:'camera_black_frame'}:{ok:true,base64:'/9j/eA==',mimeType:'image/jpeg'});
  const b=fixture('watch',async()=>failed==='watch'?{ok:false,error:'permission_denied'}:{ok:true,base64:'/9j/eA==',mimeType:'image/jpeg'});
  await Promise.all([a.client.connect(),b.client.connect()]);a.setCommand(shot);b.setCommand(shot);
  await Promise.all([a.client.poll(),b.client.poll()]);await flush();
  const uploads=[a,b].map(f=>f.calls.find(c=>c.route==='focus/snapshot/result').body);
  assert.equal(uploads.filter(x=>x.imageBase64).length,1);assert.equal(uploads.filter(x=>x.error).length,1);
  a.client.dispose();b.client.dispose();
});
test('confirmed no-image outcome invokes voice fallback exactly once',async()=>{
  const f=fixture();await f.client.connect();await f.client.ask('풍경 설명');
  f.setFocus({...f.focus,phase:'WAITING',reason:'snapshot_unusable',answerText:''});
  await f.client.poll();await f.client.poll();assert.equal(f.fallbacks.length,1);assert.equal(f.answers.length,0);f.client.dispose();
});
test('complete answer is bound to the current question and delivered once',async()=>{
  const f=fixture();await f.client.connect();await f.client.ask('현재 질문');
  const focus={...f.focus,phase:'ANSWER_READY',answerVersion:1,answerText:'사진 답',answerComplete:true};
  f.setFocus({...focus,questionText:'이전 질문'});await f.client.poll();assert.equal(f.answers.length,0);
  f.setFocus({...focus,answerComplete:false});await f.client.poll();assert.equal(f.answers.length,0);
  f.setFocus(focus);await f.client.poll();await f.client.poll();assert.deepEqual(f.answers,['사진 답']);f.client.dispose();
});
test('camera HTTP 403 stops the lane without retry',async()=>{
  const f=fixture();f.fail('phone-test');await assert.rejects(f.client.connect());
  assert.equal(f.calls.length,1);await assert.rejects(f.client.connect());assert.equal(f.calls.length,1);f.client.dispose();
});
test('cancelled acquisition never uploads a late frame',async()=>{
  let release;const f=fixture('phone',()=>new Promise(resolve=>release=resolve));await f.client.connect();
  f.setCommand(shot);await f.client.poll();await flush();f.client.dispose();release({ok:true,base64:'/9j/eA==',mimeType:'image/jpeg'});await flush();
  assert.equal(f.calls.some(c=>c.route==='focus/snapshot/result'),false);
});
test('malformed result is reported as an error, not uploaded as a photo',async()=>{
  const f=fixture('watch',async()=>({ok:true,base64:'not an image',mimeType:'text/plain'}));await f.client.connect();
  f.setCommand(shot);await f.client.poll();await flush();
  const result=f.calls.find(c=>c.route==='focus/snapshot/result').body;assert.equal(!!result.error,true);assert.equal(result.imageBase64,undefined);f.client.dispose();
});
test('expired or wrong-source commands never open a camera',async()=>{
  let count=0;const f=fixture('phone',async()=>{count++;return {ok:false,error:'camera_unavailable'};});await f.client.connect();
  f.setCommand({...shot,expiresInMs:0});await f.client.poll();f.setCommand({...shot,sources:['watch']});await f.client.poll();await flush();
  assert.equal(count,0);f.client.dispose();
});

test('activation change stops pending capture and rejects its late result',async()=>{
  let release;const f=fixture('phone',()=>new Promise(resolve=>release=resolve));await f.client.connect();
  f.setCommand(shot);await f.client.poll();await flush();
  const stops=f.states.filter(s=>s.phase==='STOPPED').length;
  f.setFocus({...f.focus,activationId:'different',active:false,cameraMode:false});await f.client.poll();
  assert.ok(f.states.filter(s=>s.phase==='STOPPED').length>stops);
  assert.ok(f.states.some(s=>s.phase==='CAPTURE_CANCELLED'));
  release({ok:true,base64:'/9j/eA==',mimeType:'image/jpeg'});await flush();
  assert.equal(f.calls.some(c=>c.route==='focus/snapshot/result'),false);f.client.dispose();
});

test('cancel retires the opened activation even before the first poll and when close fails',async()=>{
  let focus={serverInstanceId:'s',activationId:'old',active:true,cameraMode:true},command=null,captures=0;
  const client=createSession({autoPoll:false,uuid:()=>require('node:crypto').randomUUID(),visible:()=>true,
    snapshotter:{stop(){},captureOnce:async()=>{captures++;return {ok:true,base64:'/9j/eA==',mimeType:'image/jpeg'};}},
    fetchImpl:async(url,options)=>{
      const body=JSON.parse(options.body);let value={assistId:'session',epoch:1,ready:true,focusProducer:true,focus,focusControl:command};
      if(url.endsWith('settings/read'))value={settingsVersion:1,settings:{}};
      if(url.endsWith('/open'))value={...focus,activationId:'new',answerVersion:0};
      if(url.endsWith('/input')){focus={...focus,activationId:'new',questionText:body.text,turnId:'accepted'};command={...shot,captureId:'new-capture'};value=focus;}
      if(url.endsWith('/close'))return {ok:false,status:500,json:async()=>({})};
      if(url.endsWith('/claim'))value={claimed:true,granted:true};
      if(url.endsWith('/result'))value={accepted:true};
      return {ok:true,json:async()=>value};
    }});
  await client.connect();await client.ask('cancel me');client.cancel();await client.poll();await flush();
  assert.equal(captures,0);client.dispose();
});

test('explicit reconnect accepts an authoritative advancing epoch',async()=>{
  let epoch=0;const client=createSession({autoPoll:false,uuid:()=>require('node:crypto').randomUUID(),
    fetchImpl:async(url)=>({ok:true,json:async()=>url.endsWith('settings/read')?{settingsVersion:1,settings:{}}:
      {assistId:'session',epoch:url.endsWith('phone-test')?++epoch:epoch,ready:true,focusProducer:true}})});
  await client.connect();await client.connect();assert.equal(epoch,2);client.dispose();
});
test('ask reserves a turn before open settles; duplicate ask is rejected',async()=>{
  let release,opens=0;const f=fixture();await f.client.connect();
  // Delay only the asynchronous open by using a fresh transport wrapper.
  const client=createSession({source:'phone',autoPoll:false,uuid:()=>String(++opens),visible:()=>true,
    fetchImpl:async(url,opts)=>{
      const route=url.split('/').at(-1);
      if(route==='phone-test')return {ok:true,json:async()=>({assistId:'s',epoch:1,ready:true,focusProducer:true})};
      if(url.endsWith('settings/read'))return {ok:true,json:async()=>({settingsVersion:1,settings:{}})};
      if(route==='open')return new Promise(resolve=>release=()=>resolve({ok:true,json:async()=>({serverInstanceId:'s',activationId:'a',answerVersion:0})}));
      return {ok:true,json:async()=>({turnId:'t'})};
    }});
  await client.connect();const first=client.ask('question');assert.equal(client.busy,true);
  await assert.rejects(client.ask('question'));release();await first;client.dispose();f.client.dispose();
});
test('same text in a different accepted turn cannot complete current question',async()=>{
  const f=fixture();await f.client.connect();await f.client.ask('같은 질문');
  f.setFocus({...f.focus,phase:'ANSWER_READY',answerVersion:1,answerText:'다른 턴',answerComplete:true,turnId:'other-turn'});
  await f.client.poll();assert.equal(f.answers.length,0);f.client.dispose();
});
test('pairing is explicit and join does not change the peer settings',async()=>{
  const a=fixture(),b=fixture('watch');await a.client.connect();assert.equal((await a.client.pair()).code,'123456');
  await b.client.join('123456');assert.equal(b.calls.some(c=>c.route==='focus/settings'),false);
  assert.ok(b.calls.some(c=>c.route==='transcription'));assert.equal(b.calls.some(c=>c.route==='phone-test'),false);
  assert.equal(b.states.some(s=>s.confirmation==='4321'),true);a.client.dispose();b.client.dispose();
});

test('denied source claim never opens or uploads a camera',async()=>{
  let count=0;const f=fixture('phone',async()=>{count++;return {ok:false,error:'capture_failed'};});
  await f.client.connect();f.denyClaim();f.setCommand(shot);await f.client.poll();await flush();
  assert.equal(count,0);assert.equal(f.calls.some(c=>c.route==='focus/snapshot/result'),false);f.client.dispose();
});
test('rejected result receipt cannot become CAPTURED',async()=>{
  const f=fixture();await f.client.connect();f.rejectResult();f.setCommand(shot);await f.client.poll();await flush();
  assert.equal(f.states.some(s=>s.phase==='CAPTURED'),false);
  assert.ok(f.states.some(s=>s.phase==='ERROR'&&s.code==='snapshot_not_accepted'));f.client.dispose();
});
test('hung capture expires independently and a late frame cannot upload again',async()=>{
  let release;const f=fixture('phone',()=>new Promise(resolve=>release=resolve));await f.client.connect();
  f.setCommand({...shot,expiresInMs:20});await f.client.poll();await new Promise(resolve=>setTimeout(resolve,50));
  assert.equal(f.calls.filter(c=>c.route==='focus/snapshot/result').length,1);
  assert.equal(f.calls.find(c=>c.route==='focus/snapshot/result').body.error,'snapshot_timeout');
  release({ok:true,base64:'/9j/eA==',mimeType:'image/jpeg'});await flush();
  assert.equal(f.calls.filter(c=>c.route==='focus/snapshot/result').length,1);f.client.dispose();
});
test('scenario prompts preserve the question and do not infer a missing photo',()=>{
  assert.equal(scenarioQuestion('general','안녕'),'안녕');
  for(const mode of ['riding','interview','development'])assert.ok(scenarioQuestion(mode,'질문').endsWith('질문'));
  assert.ok(scenarioQuestion('interview','연습').includes('식별'));
});

test('cancelled capture deadline cannot stop a newer capture',async()=>{
  let now=10000,timerId=0,serial=0,activation='old',activeCapture=0;
  const timers=new Map(),captures=[],stopped=[],uploads=[];
  const focus=()=>({serverInstanceId:'synthetic-server',activationId:activation,active:true,cameraMode:true});
  const client=createSession({autoPoll:false,now:()=>now,uuid:()=>String(++serial),visible:()=>true,
    setTimer(fn,ms){const id=++timerId;timers.set(id,{fn,due:now+ms});return id;},
    clearTimer(id){timers.delete(id);},
    snapshotter:{stop(){if(activeCapture)stopped.push(activeCapture);activeCapture=0;},
      captureOnce(){activeCapture=captures.length+1;return new Promise(resolve=>captures.push(resolve));}},
    fetchImpl:async(url,options)=>{
      const body=JSON.parse(options.body);
      let value={assistId:'synthetic-assist',epoch:1,ready:true,focusProducer:true,focus:focus(),
        focusControl:{kind:'snapshot',requestId:'request-'+activation,captureId:'capture-'+activation,source:'DUAL',sources:['phone'],expiresInMs:3000}};
      if(url.endsWith('settings/read'))value={settingsVersion:1,settings:{}};
      if(url.endsWith('/claim'))value={claimed:true,granted:true};
      if(url.endsWith('/result')){uploads.push(body);value={accepted:true};}
      return {ok:true,status:200,json:async()=>value};
    }});
  try{
    await client.connect();await flush();assert.equal(captures.length,1);
    client.cancel();now+=1000;activation='new';
    await client.connect();await flush();assert.equal(captures.length,2);assert.equal(activeCapture,2);
    now+=2000;
    for(const [id,row] of [...timers])if(row.due<=now&&timers.delete(id))row.fn();
    await flush();
    assert.equal(activeCapture,2,'a retired timer must not stop the current camera');
    assert.equal(stopped.includes(2),false);
    captures[0]({ok:true,base64:'/9j/eA==',mimeType:'image/jpeg'});await flush();assert.equal(uploads.length,0);
    captures[1]({ok:true,base64:'/9j/eA==',mimeType:'image/jpeg'});await flush();
    assert.equal(uploads.length,1);assert.equal(uploads[0].captureId,'capture-new');
  }finally{client.dispose();for(const resolve of captures)resolve({ok:false,error:'cancelled'});await flush();}
  assert.equal(timers.size,0);
});
