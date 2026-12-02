'use strict';
// Actual two browser sources; only media, timers and same-origin STT are synthetic.
const fs=require('fs'),path=require('path'),vm=require('vm'),crypto=require('crypto');
const root=process.cwd(); // Run from the repository root.
const paths=['main/resources/static/assets/display/display-voice.js','main/resources/static/assets/dabark/voice-input.js'];
const raw=paths.map(p=>fs.readFileSync(path.join(root,p),'utf8'));
const sha=x=>crypto.createHash('sha256').update(x).digest('hex');
const pins=paths.map((p,i)=>({path:p,sha256:sha(raw[i])}));
const candidate=false;
const adapter=raw[1];
const tick=()=>new Promise(r=>setImmediate(r));
const watch=p=>{const o={settled:false};p.then(value=>Object.assign(o,{settled:true,value}),e=>Object.assign(o,{settled:true,error:e.message}));return o;};
async function fixture(unsupported=false){
  let node,capture,client,clock=0,seq=0,trackStops=0,closes=0,finishingHook=null;
  const timers=new Map(),requests=[],phases=[];
  const track={label:'synthetic microphone',readyState:'live',getSettings:()=>({}),stop(){trackStops++;this.readyState='ended';}};
  const media={getTracks:()=>[track],getAudioTracks:()=>[track]};
  const connectable=()=>({connect(other){return other;},disconnect(){}});
  class AudioContext {constructor(){this.state='running';this.sampleRate=16000;this.destination=connectable();this.audioWorklet={addModule:async()=>{}};} async resume(){} async close(){closes++;this.state='closed';} createMediaStreamSource(){return connectable();} createGain(){return {...connectable(),gain:{value:0}};}}
  class AudioWorkletNode {constructor(){node=this;this.port={onmessage:null,postMessage(message){if(message==='stop')queueMicrotask(()=>node.port.onmessage?.({data:{stopped:true}}));}};} connect(other){return other;} disconnect(){}}
  const env={console,ArrayBuffer,Uint8Array,Int16Array,AbortController,AudioContext,AudioWorkletNode,isSecureContext:true,
    navigator:{mediaDevices:{getUserMedia:async()=>media}},performance:{now:()=>clock},
    setTimeout:(fn,ms)=>{const id=++seq;timers.set(id,{fn,ms});return id;},clearTimeout:id=>timers.delete(id),
    atob:s=>Buffer.from(s,'base64').toString('binary'),btoa:s=>Buffer.from(s,'binary').toString('base64'),
    fetch:(url,options)=>{if(url!=='/api/chat/transcribe')throw Error('unexpected URL');return new Promise((resolve,reject)=>{
      const r={bodyAtCall:Buffer.from(options.body),bodyView:options.body,signal:options.signal,
        ok:()=>resolve({ok:true,json:async()=>({transcript:'synthetic transcript'})}),fail:()=>reject(Error('fixture_transport_failure'))};
      options.signal.addEventListener('abort',()=>reject(Error('aborted')),{once:true});requests.push(r);
    });}
  };
  env.window=env;
  if(unsupported)env.isSecureContext=false;
  const context=vm.createContext(env);vm.runInContext(raw[0],context,{filename:paths[0]});
  const create=context.DisplayVoice.createCapture;
  context.DisplayVoice.createCapture=options=>{client=options.client;capture=create(options);return capture;};
  vm.runInContext(adapter,context,{filename:paths[1]+(candidate?'#overlay':'')});
  const voice=context.DabarkVoiceInput.create(s=>{phases.push(s.phase);if(s.phase==='FINISHING')finishingHook?.();});
  const started=await voice.start();
  if(unsupported){if(started!==false)throw Error('unsupported unexpectedly started');return {voice,capture,requests,cleanup:()=>({trackStops,closes,timerCount:timers.size})};}
  if(started!==true)throw Error('fixture start failed');
  const frame=new Uint8Array(640);for(let i=0;i<frame.length;i++)frame[i]=(i%251)+1;
  const expected=Buffer.from(frame);node.port.onmessage({data:{pcm:frame.buffer}});await tick();
  if(capture.state.frames!==1||!frame.every(x=>x===0))throw Error('actual frame pump did not run and wipe transferred frame');
  return {voice,capture,client,requests,expected,phases,timers,onFinishing:fn=>{finishingHook=fn;},ack:()=>node.port.onmessage({data:{stopped:true}}),
    cleanup:()=>({trackStops,closes,phase:capture.state.phase,timerCount:timers.size}),
    snapshot:()=>({fetches:requests.length,bodyMatches:requests.length?requests[0].bodyAtCall.equals(expected):null,
      nonzeroAtFetch:requests.length?requests[0].bodyAtCall.filter(x=>x!==0).length:null,
      pcmZeroAfter:requests.length?requests[0].bodyView.every(x=>x===0):null})};
}
async function run(name,kind){
  if(kind==='unsupported'){
    const f=await fixture(true),a=watch(f.voice.finish());await tick();
    return {name,first:a,fetches:f.requests.length,cleanup:f.cleanup(),pass:a.error==='unavailable'&&f.requests.length===0&&f.cleanup().trackStops===0&&f.cleanup().timerCount===0};
  }
  if(kind==='cancel-before-finish'){
    const f=await fixture();await f.voice.cancel();const a=watch(f.voice.finish());await tick();
    return {name,first:a,fetches:f.requests.length,cleanup:f.cleanup(),pass:a.error==='unavailable'&&f.requests.length===0&&f.cleanup().trackStops===1&&f.cleanup().closes===1&&f.cleanup().timerCount===0};
  }
  const f=await fixture();let b=null;
  if(kind==='reentrant')f.onFinishing(()=>{if(!b)b=watch(f.voice.finish());});
  const a=watch(f.voice.finish());if(kind.startsWith('two'))b=watch(f.voice.finish());
  await tick();const secondBeforeAck=b?{...b}:null;
  if(kind==='two-cancel-drain'){await f.voice.cancel();f.ack();}
  else {f.ack();await tick();if(f.requests.length!==1)throw Error(name+': expected exactly one transport request');
    if(kind==='two-cancel-fetch')await f.voice.cancel();else if(kind==='error'||kind==='two-error')f.requests[0].fail();else f.requests[0].ok();}
  await tick();await tick();
  let sequential=null;if(kind==='sequential'){sequential=watch(f.voice.finish());await tick();}
  const observations={name,first:a,second:b,secondBeforeAck,sequential,...f.snapshot(),cleanup:f.cleanup()};
  let pass;
  if(kind==='two'||kind==='reentrant'){pass=!secondBeforeAck.settled&&a.value==='synthetic transcript'&&b.value===a.value&&observations.bodyMatches;}
  else if(kind==='two-cancel-drain'){pass=!!a.error&&!!b.error&&f.requests.length===0;}
  else if(kind==='two-cancel-fetch'){pass=!!a.error&&!!b.error&&f.requests[0].signal.aborted&&observations.bodyMatches;}
  else if(kind==='error'||kind==='two-error'){pass=a.error==='fixture_transport_failure'&&(!b||b.error===a.error)&&observations.bodyMatches&&observations.pcmZeroAfter;}
  else pass=a.value==='synthetic transcript'&&observations.bodyMatches&&observations.pcmZeroAfter&&(!sequential||sequential.settled&&sequential.value===''&&f.requests.length===1);
  pass=pass&&a.settled&&(!b||b.settled)&&observations.cleanup.trackStops===1&&observations.cleanup.closes===1&&observations.cleanup.timerCount===0;
  return {...observations,pass};
}
(async()=>{
  const results=[];for(const [name,kind] of [['single-success','single'],['two-finish-before-drain-ack','two'],['synchronous-onChange-finish-reentry','reentrant'],['single-transport-error','error'],['two-finish-transport-error','two-error'],['two-finish-cancel-during-drain','two-cancel-drain'],['two-finish-cancel-during-fetch','two-cancel-fetch'],['sequential-finish-does-not-retain-transcript','sequential'],['unsupported-no-media-no-transport','unsupported'],['cancel-before-finish-no-new-STT','cancel-before-finish']])results.push(await run(name,kind));
  const unchanged=paths.every((p,i)=>sha(fs.readFileSync(path.join(root,p),'utf8'))===pins[i].sha256);
  console.log(JSON.stringify({mode:candidate?'in-memory-adapter-single-flight-candidate':'actual-baseline',synthetic:'media graph, virtual timers, controlled same-origin fetch; actual capture/pump/adapter code',pins,adapterEvaluatedSha256:sha(adapter),sourceUnchanged:unchanged,results},null,2));
  const assert=require('node:assert/strict');
  assert.equal(unchanged,true,'actual source changed during test');
  for(const result of results)assert.equal(result.pass,true,JSON.stringify(result));
  process.exitCode=0;
})().catch(e=>{console.error(e.stack);process.exitCode=1;});
