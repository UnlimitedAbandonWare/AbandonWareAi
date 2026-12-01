const {test}=require('node:test'),assert=require('node:assert/strict');
const Flow=require('../../../main/resources/static/assets/display/display-focus-flow.js');
const Focus=require('../../../main/resources/static/assets/display/display-focus.js');
const {createCapture}=require('../../../main/resources/static/assets/display/display-voice.js');
const {mount}=require('../../../main/resources/static/assets/display/display-focus-controls.js');
const flush=()=>new Promise(setImmediate);
const base={active:true,phase:'ANSWER_READY',serverInstanceId:'synthetic-boot',activationId:'synthetic-activation',turnId:'turn',stateVersion:1,answerVersion:1,draftText:'',questionText:'질문',answerText:'정상 답변입니다.',answerComplete:true,idleRemainingMs:20000,renderTarget:'fold',renderReceiptTicket:null};
function renderer(target='fold',extra={}){
 const frames=new Map(),nodes=new Map();let id=0,time=0;
 const doc={hidden:false,createElement(){const n={style:{},dataset:{},children:[],textContent:'',append(...children){this.children.push(...children);for(const c of children)c.parent=this;},appendChild(c){this.append(c);},replaceChildren(...children){this.children=[];this.append(...children);},remove(){if(this.parent)this.parent.children=this.parent.children.filter(c=>c!==this);},setAttribute(){}};Object.defineProperty(n,'lastElementChild',{get:()=>n.children.at(-1)});n.ownerDocument=doc;return n;}};
 const el=name=>{if(!nodes.has(name))nodes.set(name,doc.createElement());return nodes.get(name);};
 const opts={host:{setTimeout:()=>1,clearTimeout(){},getComputedStyle:()=>({lineHeight:'24px'})},document:doc,target,panel:el('panel'),status:el('status'),answer:el('answer'),draft:el('draft'),question:el('question'),fallbackStatus:el('fallback'),requestFrame(fn){frames.set(++id,fn);return id;},cancelFrame:i=>frames.delete(i),fitsLine:()=>true,...extra};
 const projection=Focus.createProjection(opts);
 return {projection,el,doc,opts,run(ms=10000){for(let t=0;t<ms;t+=80){time+=80;const jobs=[...frames.values()];frames.clear();jobs.forEach(fn=>fn(time));}},text(name){const read=n=>n.textContent+(n.children||[]).map(read).join('');return read(el(name));}};
}
for(const target of ['fold','lens']){
 test(target+' maps evidence marker in answer to a short Korean label',()=>{
  const f=renderer(target),value={...base,renderTarget:target,answerText:'evidence_needed: 실시간'},before=JSON.stringify(value);
  f.projection.update(value);f.run();assert.equal(f.text('answer'),'실시간 정보 확인이 필요합니다.');assert.equal(JSON.stringify(value),before);f.projection.dispose();
 });
 test(target+' hides reason-code lines and URL lists in the answer',()=>{
  const f=renderer(target);f.projection.update({...base,renderTarget:target,answerText:'답변입니다.\nreason_code: synthetic_provider_failed\n출처:\n- https://example.invalid/one\n- https://example.invalid/two'});f.run();
  assert.doesNotMatch(f.text('answer'),/reason_code|synthetic_provider_failed|https:|출처:\s*-/);assert.match(f.text('answer'),/답변입니다/);assert.match(f.text('answer'),/확인이 필요합니다/);f.projection.dispose();
 });
 test(target+' maps a legacy reason callback and failed-question status',()=>{
  const f=renderer(target,{reasonText:code=>code});f.projection.update({...base,renderTarget:target,reason:'synthetic_provider_failed',failedQuestionText:'evidence_needed: 실시간'});
  assert.doesNotMatch(f.text('status'),/synthetic_provider_failed|evidence_needed/);assert.match(f.text('status'),/확인|완료하지 못했습니다/);f.projection.dispose();
 });
}
test('unknown fallback reason is mapped without changing model metadata',()=>{
 const f=renderer(),value={...base,isFallback:true,requestedModel:'fixture-primary',effectiveModel:'fixture-backup',fallbackReasonCode:'synthetic_provider_failed'};
 f.projection.update(value);assert.doesNotMatch(f.text('fallback'),/synthetic_provider_failed/);assert.match(f.text('fallback'),/모델 응답 확인 필요/);assert.equal(value.fallbackReasonCode,'synthetic_provider_failed');f.projection.dispose();
});
test('terminal reason callback cannot expose internal markers',()=>{
 const f=renderer('fold',{reasonText:code=>code});f.projection.update(base);f.projection.update({...base,active:false,stateVersion:2,reason:'new_reason'});
 assert.doesNotMatch(f.text('status'),/new_reason/);assert.match(f.text('status'),/완료하지 못했습니다/);f.projection.dispose();
});
test('direct flow masks diagnostic text but keeps raw streaming-prefix validation',()=>{
 const frames=new Map(),events=[];let time=0,id=0;const flow=Flow.createFlow({requestFrame:fn=>{frames.set(++id,fn);return id;},cancelFrame:i=>frames.delete(i),fitsLine:()=>true,onEvent:name=>events.push(name)});
 const run=()=>{for(let i=0;i<100;i++){time+=80;const pending=[...frames.values()];frames.clear();pending.forEach(fn=>fn(time));}};
 assert.equal(flow.accept({...base,answerText:'evidence_needed: 실시간',answerComplete:false,answerPrefixStable:true}),true);run();assert.doesNotMatch(flow.state().lines.join(''),/evidence_needed/);
 assert.equal(flow.accept({...base,stateVersion:2,answerText:'다른 답변',answerComplete:true}),false,'raw non-prefix replacement must still fail');
 assert.equal(flow.accept({...base,stateVersion:3,answerText:'evidence_needed: 실시간 확인',answerComplete:true}),true);run();assert.equal(flow.state().lines.join(''),'실시간 정보 확인이 필요합니다.');assert.equal(events.filter(x=>x==='presentation_done').length,1);flow.dispose();
});
test('ordinary Korean, math, code identifiers and graphemes remain readable',()=>{
 const f=renderer(),text='한국어 👨‍👩‍👧‍👦 é · Δx Δp ≥ ħ/2 · snake_case = 2 ** 3';f.projection.update({...base,answerText:text});f.run();assert.equal(f.text('answer'),text);f.projection.dispose();
});
test('ordinary paragraph spacing remains intact',()=>{
 const f=renderer(),text='첫 문단입니다.\n\n둘째 문단입니다.';f.projection.update({...base,answerText:text});f.run();assert.equal(f.el('answer').children.map(n=>n.textContent).join('\n'),text);f.projection.dispose();
});
test('direct lens flow removes URL lists without exposing internal failure suffixes',()=>{
 const frames=new Map();let id=0,time=0;const flow=Flow.createFlow({requestFrame:fn=>{frames.set(++id,fn);return id;},cancelFrame:i=>frames.delete(i),fitsLine:()=>true});
 flow.accept({...base,answerText:'질문을 다시 말씀해 주세요.\n오류: synthetic_provider_failed\n출처:\n- https://example.invalid/one\n- https://example.invalid/two'});
 for(let i=0;i<300;i++){time+=80;const pending=[...frames.values()];frames.clear();pending.forEach(fn=>fn(time));}
 assert.doesNotMatch(flow.state().lines.join('\n'),/https:|example.invalid|synthetic_provider_failed/);assert.match(flow.state().lines.join('\n'),/질문을 다시/);flow.dispose();
});
function voiceFixture(){
 const calls=[],worklets=[],timers=new Map();let stops=0,id=0;
 class Context{constructor(){this.state='running';this.audioWorklet={addModule:async()=>{}};this.destination={};}async resume(){this.state='running';}async close(){}createMediaStreamSource(){return {connect:()=>({connect:()=>({connect(){}})})};}createGain(){return {gain:{value:1}};}}
 class Worklet{constructor(){this.port={postMessage(){}};worklets.push(this);}disconnect(){}}
 const state={audioAvailable:true,role:'STANDALONE'},media={getTracks:()=>[{stop(){stops++;}}],getAudioTracks:()=>[]};
 const client={state,async beginVoice(){calls.push('voice/start');},async voiceChunk(sequence,pcm){calls.push(['pcm',sequence,pcm.length]);},async endVoice(){calls.push('voice/stop');}};
 const capture=createCapture({client,env:{isSecureContext:true,navigator:{mediaDevices:{getUserMedia:async()=>media}},AudioContext:Context,AudioWorkletNode:Worklet,btoa},setTimer:fn=>{timers.set(++id,fn);return id;},clearTimer:i=>timers.delete(i)});
 return {capture,client,calls,stops:()=>stops,send(){worklets[0].port.onmessage({data:{pcm:new ArrayBuffer(7680)}});}};
}
test('데빈 -> follow-up -> follow-up -> 노바 keeps voice Focus active and cancels late camera work',async()=>{
 const v=voiceFixture(),r=renderer(),elements=new Map(),requests=[],shots=[],cameraModes=[];let cameraStops=0,control;
 const element=id=>{if(!elements.has(id))elements.set(id,{value:'',checked:false,disabled:false,hidden:true,textContent:'',dataset:{},style:{},append(){},replaceChildren(){},removeAttribute(){}});return elements.get(id);};
 const snapshotter={setCameraMode:value=>cameraModes.push(value),stop(){cameraStops++;},captureOnce(){return new Promise(resolve=>shots.push(resolve));}};
 const client={state:v.client.state,async focusRequest(route,body,options){requests.push({route,body,options});return route==='snapshot/claim'?{claimed:true,granted:true}:{};}};
 const controls=mount({host:{DisplaySnapshot:{createSnapshotter:()=>snapshotter},NovaFocus:{createProjection:()=>r.projection,receiptSender:()=>()=>{}}},document:{getElementById:element,createElement:()=>({append(){}}),addEventListener(){},removeEventListener(){}},client});
 // Accepted server transitions are synthetic. Wake matching/physical ASR belongs to server/device proof.
 const deliver=async(text,cameraMode,version)=>{const focus={...base,stateVersion:version,phase:cameraMode?'SNAPSHOT':'LISTENING',cameraMode,answerText:'',questionText:text};control={kind:'snapshot',captureId:'capture-'+version,requestId:'request-'+version,trigger:'camera_wake',source:'FOLD_REAR',expiresInMs:15000,claimed:false};Object.assign(client.state,{assistId:'synthetic-assist',epoch:1,ready:true,connection:'READY',focusProducer:true,focus,focusControl:control});controls.update(client.state);v.capture.setFocusActive(focus.active);await flush();};
 try{
  await v.capture.start();await deliver('데빈',true,1);shots[0]({ok:true,base64:'QUJD',mimeType:'image/jpeg'});await flush();
  await deliver('첫 후속 질문',true,2);shots[1]({ok:true,base64:'QUJD',mimeType:'image/jpeg'});await flush();
  await deliver('둘째 후속 질문',true,3);assert.equal(shots.length,3);const pending=requests.filter(x=>x.route==='snapshot/claim').at(-1),before=cameraStops;
  await deliver('노바',false,4);assert.ok(cameraStops>before);assert.equal(pending.options.signal.aborted,true);shots[2]({ok:true,base64:'QUJD',mimeType:'image/jpeg'});await flush();
  assert.equal(requests.filter(x=>x.route==='snapshot/result').length,2,'cancelled photo must not upload');assert.equal(shots.length,3,'stale capture command is blocked');assert.equal(cameraModes.at(-1),false);
  assert.equal(v.capture.isActive(),true);assert.equal(r.projection.isActive(),true);assert.match(r.text('status'),/듣는 중/);assert.equal(v.stops(),0);
  v.send();await flush();assert.equal(v.calls.filter(x=>Array.isArray(x)&&x[0]==='pcm').length,1,'follow-up PCM still reaches voice transport');
  await deliver('음성 후속 질문',false,5);assert.equal(shots.length,3);assert.equal(client.state.focus.cameraMode,false);
 }finally{controls.dispose();await v.capture.stop();}
});
test('Focus activation never restarts an explicitly stopped microphone',()=>{
 const v=voiceFixture();v.capture.setFocusActive(true);assert.equal(v.capture.isActive(),false);assert.equal(v.calls.length,0);v.capture.setFocusActive(false);
});
