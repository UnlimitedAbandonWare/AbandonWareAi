const {test}=require('node:test');
const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm'),path=require('node:path');
const flush=()=>new Promise(setImmediate);
const DIR=path.resolve(__dirname,'../../../main/resources/static/assets/display');
const APP=path.join(DIR,'app.js');
const {createCapture}=require(path.join(DIR,'display-voice.js'));
const {createClient}=require(path.join(DIR,'display-conversate.js'));
const DisplayCore=require(path.join(DIR,'display-core.js'));
const ASSIST='abcdefab-0000-4000-8000-abcdefabcdef';
const LENS={transcriptFontPx:26,hintFontPx:26,transcriptMaxLines:4,hintPageLines:11,transcriptTtlMs:20000,hintTtlMs:20000,autoPageMs:5000,triggerQuietMs:2500,cueCooldownMs:10000,forceAfterMs:180000,hintTargetChars:1000,historyEnabled:true,topicResetEnabled:true,historyWindowMs:0,historyMaxChars:0,historyMaxTokens:0};

function memoryStorage(){const data=new Map();return {data,getItem:k=>data.has(k)?data.get(k):null,setItem:(k,v)=>data.set(k,String(v)),removeItem:k=>data.delete(k)};}
function fakeTimers(){const timers=new Map();let next=0;return {timers,
 set(fn){const id=++next;timers.set(id,fn);return id;},
 clear(id){timers.delete(id);},
 runAll(){for(const [id,fn]of[...timers]){timers.delete(id);fn();}}};}
function el(){const n={tagName:'DIV',textContent:'',checked:false,disabled:false,hidden:false,children:[],dataset:{},files:[],
 style:{setProperty(name,value){this[name]=value;}},classList:{toggle(){}},attributes:{},clientWidth:320,src:'about:blank',open:false,placeholder:'',
 setAttribute(name,value){this.attributes[name]=String(value);},removeAttribute(name){delete this[name];},getAttribute(name){return this.attributes[name];},
 addEventListener(event,fn){this[event]=fn;},removeEventListener(){},focus(){},
 append(...rows){this.children.push(...rows);},replaceChildren(...rows){this.children=[...rows];},
 add(option){this.children.push(option);},remove(){},
 dispatchEvent(event){this['on'+event.type]?.(event);this[event.type]?.(event);return true;},
 querySelector(){return null;},querySelectorAll(){return[];},getClientRects:()=>[]};
 Object.defineProperty(n,'value',{get(){return n._value??'';},set(v){n._value=String(v??'');}});
 Object.defineProperty(n,'options',{get:()=>n.children.filter(row=>row.tagName==='OPTION')});
 return n;}
class Option{constructor(text,value){this.tagName='OPTION';this.textContent=text;this.value=String(value??'');}}

function voiceEnv(){const chain={connect:()=>chain},worklets=[];
 class Ctx{constructor(){this.audioWorklet={addModule:async()=>{}};this.destination={};this.state='running';this.sampleRate=16000;}
  async resume(){this.state='running';}async close(){this.state='closed';}
  createMediaStreamSource(){return {connect:()=>chain};}createGain(){return {gain:{value:0},connect:()=>chain};}}
 class Worklet{constructor(){this.port={postMessage(){},onmessage:null};worklets.push(this);}disconnect(){}}
 const track={stop(){},readyState:'live',label:'fake-mic',getSettings:()=>({deviceId:'mic1'}),addEventListener(){}};
 const media={getTracks:()=>[track],getAudioTracks:()=>[track]};
 return {worklets,media,env:{isSecureContext:true,btoa,document:{hidden:false},
  navigator:{mediaDevices:{getUserMedia:async()=>media,enumerateDevices:async()=>[{kind:'audioinput',deviceId:'mic1',label:'fake-mic'}],addEventListener(){}}},
  AudioContext:Ctx,AudioWorkletNode:Worklet}};}
const pcm=byte=>{const b=new ArrayBuffer(3200);new Uint8Array(b).fill(byte);return b;};
const feed=(fx,byte)=>fx.env.worklets.at(-1).port.onmessage({data:{pcm:pcm(byte)}});

// App-level harness: real app.js + real display-voice.js, fake session client.
function openApp({search='',fold6=false,seed={}}={}){
 const nodes=new Map(),winListeners={},lensCalls=[],hintsCalls=[],relayCalls=[],reconnectCalls=[];
 const clock={t:0},timers=fakeTimers(),ve=voiceEnv(),storage=memoryStorage();
 if(Object.keys(seed).length)storage.setItem('awx.display.settings.live',JSON.stringify(seed));
 const get=id=>{if(!nodes.has(id))nodes.set(id,el());return nodes.get(id);};
 let change=()=>{},reconnectInFlight=null,reconnectBlock=null;
 const client={state:{connection:'PREPARING',ready:false,role:fold6?'STANDALONE':'DISPLAY',linked:false,linkPending:false,assistId:null,epoch:0,version:0,hintsEnabled:false,audioAvailable:true,audioState:'OFF',
   testStatus:{relay:{eventOwner:'THIS DEVICE',enabled:true,segmentSeconds:0,subscribers:1},lensDisplay:LENS,lensSettingsScope:'owner:fixture',lensSettingsVersion:1,canClaimProducer:true}},
  storedLensLink:()=>null,lensLink:async()=>null,start(){change(client.state);},pause(){},dispose(){},
  reconnect(opts={}){if(reconnectInFlight)return reconnectInFlight;
   reconnectInFlight=(async()=>{reconnectCalls.push(opts);if(reconnectBlock)await reconnectBlock;Object.assign(client.state,{connection:'READY',ready:true,assistId:client.state.assistId||ASSIST,epoch:client.state.epoch||5});change(client.state);})().finally(()=>{reconnectInFlight=null;});return reconnectInFlight;},
  acknowledge:async()=>{},background:async()=>{},contextReset:async()=>{},setAutoVoicePresentation(){},
  pairingCode:async()=>({code:'000000',validForMs:120000}),join:async()=>({confirmation:'0000',pending:false}),approve:async()=>{},unlink:async()=>{},stopAudio:async()=>{},
  hints:async v=>{hintsCalls.push(v);},relaySettings:async(e,s)=>{relayCalls.push([e,s]);},relayTest:async()=>({}),
  lensSettings:async(patch,reset)=>{lensCalls.push({patch,reset});return {testStatus:{lensDisplay:LENS,lensSettingsVersion:2,lensSettingsScope:'owner:fixture'}};},
  beginVoice:async()=>{},endVoice:async()=>{},voiceChunk:async()=>{},voiceBatch:async()=>({acceptedCount:0,acceptedThrough:0}),captureDiagnostic:async()=>{},focusRequest:async()=>({})};
 const host={DisplayCore,
  DisplayConversate:{createClient(opts){change=opts.onChange||(()=>{});return client;}},
  DisplayVoice:{createCapture(opts){return createCapture({...opts,env:ve.env,setTimer:timers.set,clearTimer:timers.clear,now:()=>clock.t});}},
  NovaFocusControls:{mount:()=>({update(){},active:()=>false,close:async()=>{}})},
  location:{href:'https://example.test/assets/display/index.html'+search,search},
  addEventListener(name,fn){(winListeners[name]??=[]).push(fn);}};
 const context={window:host,location:host.location,
  document:{body:{hasAttribute:a=>fold6&&a==='data-fold6-test'},hidden:false,activeElement:null,getElementById:get,
   createElement:tag=>{const n=el();n.tagName=String(tag).toUpperCase();return n;},
   addEventListener(name,fn){(winListeners['doc:'+name]??=[]).push(fn);},visibilityState:'visible'},
  navigator:{mediaDevices:{enumerateDevices:async()=>[],addEventListener(){},getUserMedia:ve.env.navigator.mediaDevices.getUserMedia}},
  localStorage:storage,sessionStorage:memoryStorage(),
  URL,URLSearchParams,crypto:{randomUUID:()=>ASSIST},
  setTimeout:timers.set,clearTimeout:timers.clear,requestAnimationFrame:fn=>fn(),Option,TextDecoder,btoa};
 vm.runInNewContext(fs.readFileSync(APP,'utf8'),context);
 return {get,client,clock,reconnectCalls,lensCalls,hintsCalls,relayCalls,
  async push(patch={}){Object.assign(client.state,patch);change(client.state);await flush();await flush();},
  ready(patch={}){return this.push({connection:'READY',ready:true,assistId:ASSIST,epoch:5,...patch});},
  fire(name){for(const fn of winListeners[name]||[])fn();},
  blockReconnect(){reconnectBlock=new Promise(r=>{this.releaseReconnect=r;});}};
}

// Voice-level harness: real display-voice.js capture + scripted client.
function voiceFixture(){
 const calls=[],ve=voiceEnv(),timers=fakeTimers(),clock={t:0};
 let reconnectInFlight=null;
 const client={state:{role:'STANDALONE',audioAvailable:true,epoch:5,assistId:ASSIST,testStatus:{relay:{eventOwner:'THIS DEVICE'},asr:{}}},
  beginVoice:null,endVoice:async o=>{calls.push(['end',o]);},
  voiceChunk:async(sequence,payload)=>{calls.push(['chunk',sequence,payload]);},
  reconnect(opts={}){if(reconnectInFlight)return reconnectInFlight;
   reconnectInFlight=(async()=>{calls.push(['reconnect',opts]);})().finally(()=>{reconnectInFlight=null;});return reconnectInFlight;},
  captureDiagnostic:async()=>{}};
 let beginGate=null;
 client.beginVoice=o=>{calls.push(['begin',o]);return beginGate?beginGate():Promise.resolve();};
 const capture=createCapture({client,env:ve.env,continuous:true,setTimer:timers.set,clearTimer:timers.clear,now:()=>clock.t});
 return {capture,client,calls,env:ve,clock,
  holdNextBegin(){beginGate=()=>new Promise(r=>{this.releaseBegin=r;});}};
}

// Client-level harness: real display-conversate.js + scripted fetch.
function clientFixture({connectViews,pollViews}={}){
 const posts=[],timers=fakeTimers(),emissions=[];let connects=0,polls=0,offline=false;
 const view=(over={})=>({assistId:ASSIST,epoch:5,ready:true,version:1,captionTtlMs:20000,cardTtlMs:15000,role:'STANDALONE',linked:false,linkPending:false,
  audioAvailable:true,audioState:'READY',hintsEnabled:true,hint:null,card:null,
  testStatus:{relay:{eventOwner:'THIS DEVICE',enabled:true,segmentSeconds:0},lensSettingsScope:'owner:fixture',lensSettingsVersion:1},...over});
 const fetch=async(url,opts)=>{const route=/display\/(.+)$/.exec(url)[1],body=JSON.parse(opts.body);posts.push({route,body});
  const ok=v=>({ok:true,status:200,headers:{get:()=>null},json:async()=>v});
  if(offline)throw new TypeError('Failed to fetch');
  if(['phone-test','transcription','bootstrap'].includes(route))return ok(view({...(connectViews||[])[connects++]||{}}));
  if(route==='poll')return ok(view({...(pollViews||[])[polls++]||{}}));
  return ok(view());};
 const client=createClient({transcription:true,standalone:true,fetchImpl:fetch,setTimer:timers.set,clearTimer:timers.clear,
  uuid:()=>ASSIST,onChange:s=>emissions.push(s.caption?[s.caption.utteranceId,s.caption.revision,s.caption.isFinal,s.caption.text].join(':'):null)});
 return {client,posts,timers,emissions,drop(){offline=true;},heal(){offline=false;}};
}

// A1: one offline->online edge must trigger exactly one session-preserving reconnect.
test('A1 one offline->online edge triggers exactly one session-preserving reconnect (companion)',async()=>{
 const page=openApp();
 await page.ready();
 await page.push({connection:'RECONNECTING'});
 page.fire('online');await flush();await flush();
 assert.equal(page.reconnectCalls.length,1,'one online event = one reconnect');
 assert.equal(page.reconnectCalls[0].preserveSession,true,'the reconnect preserves the session');
});

// A2: browser can fire online in bursts; a second event inside 1 s is a duplicate.
test('A2 two online events within 1 s collapse into one reconnect',async()=>{
 const page=openApp();
 await page.ready();await page.push({connection:'RECONNECTING'});
 page.fire('online');page.fire('online');await flush();await flush();
 assert.equal(page.reconnectCalls.length,1,'same-tick online burst shares the in-flight reconnect');
 page.clock.t+=500;
 page.fire('online');await flush();await flush();
 assert.equal(page.reconnectCalls.length,1,'an online event 500 ms after the last reconnect kick must not start another');
});

// A3: reconnect while a transcript answer is still streaming: no replayed line, no lost tail.
test('A3 reconnect during a streaming caption keeps one history row and renders the final tail',async()=>{
 const page=openApp();
 await page.ready({caption:{utteranceId:'u1',revision:1,isFinal:false,text:'alpha'},version:2});
 await page.push({connection:'RECONNECTING'});
 page.fire('online');await flush();await flush();
 assert.equal(page.reconnectCalls.length,1);
 // The server echoes the same caption revision after the reconnect.
 await page.push({connection:'READY',caption:{utteranceId:'u1',revision:1,isFinal:false,text:'alpha'},version:2});
 // The tail arrives as the next revision.
 await page.push({caption:{utteranceId:'u1',revision:2,isFinal:true,text:'alpha beta tail'},version:3});
 const panel=page.get('conversation-history');panel.open=true;panel.toggle();
 const rows=page.get('conversation-history-list').children.map(c=>c.children.map(p=>p.textContent));
 assert.equal(rows.length,1,'one transcript row, not a replayed duplicate');
 assert.equal(rows[0][1],'alpha beta tail','the row carries the final tail text');
 assert.equal(page.get('caption-text').textContent,'alpha beta tail','the lens line shows the final tail');
});

// A4: the reconnect button mirrors connection state; clicking during RECONNECTING is single-flight.
test('A4 reconnect button follows connection state and a click during RECONNECTING is single-flight',async()=>{
 const page=openApp();
 await page.ready();
 assert.equal(page.get('reconnect').hidden,true,'companion hides the button while READY');
 await page.push({connection:'RECONNECTING'});
 assert.equal(page.get('reconnect').hidden,false,'RECONNECTING shows the button');
 page.blockReconnect();
 const first=page.get('reconnect').onclick();
 await flush();
 const second=page.get('reconnect').onclick();
 await flush();await flush();
 page.releaseReconnect();await first;await second;await flush();
 assert.equal(page.reconnectCalls.length,1,'the busy gate keeps a queued click from re-entering reconnect');
 await page.push({connection:'DISCONNECTED'});
 assert.equal(page.get('reconnect').hidden,false,'DISCONNECTED keeps the button visible');
});

// A5: standalone vs companion mode.
test('A5 standalone keeps the button visible; companion gates it on connection state',async()=>{
 const fold=openApp({search:'?mode=phone-test',fold6:true});
 await fold.ready();
 assert.equal(fold.get('reconnect').hidden,false,'standalone shows the button even while READY');
 await fold.push({connection:'RECONNECTING'});
 fold.fire('online');await flush();await flush();
 assert.equal(fold.reconnectCalls.length,1);
 assert.equal(fold.reconnectCalls[0].preserveSession,true);
 const phone=openApp();
 await phone.ready();
 assert.equal(phone.get('reconnect').hidden,true);
 await phone.push({connection:'PAUSED'});
 assert.equal(phone.get('reconnect').hidden,false,'PAUSED also exposes the button in companion mode');
});

// A6: reconnect must never auto-post cached lens/hint/segment prefs.
test('A6 a drop-reconnect cycle never posts cached lens or hint prefs',async()=>{
 const page=openApp({seed:{confirmedAssistId:ASSIST,hints:true,segment:15}});
 await page.ready({hintsEnabled:true});
 await page.push({connection:'RECONNECTING'});
 page.fire('online');await flush();await flush();await flush();
 await page.push({connection:'READY'});
 await page.get('reconnect').onclick();await flush();await flush();
 assert.equal(page.lensCalls.length,0,'no lens-settings POST from a reconnect');
 assert.equal(page.hintsCalls.length,0,'no hints POST from a reconnect');
 assert.equal(page.relayCalls.length,0,'no relay-settings POST from a reconnect');
});

// V1: reconnect during an active capture renews exactly once and keeps the queued tail.
test('V1 reconnect during active capture renews once and delivers the queued tail exactly once',async()=>{
 const fx=voiceFixture();
 await fx.capture.start();
 feed(fx,1);await flush();await flush();
 assert.equal(fx.calls.filter(c=>c[0]==='chunk').length,1);
 fx.holdNextBegin();
 const first=fx.capture.reconnect();
 await flush();await flush();await flush();
 feed(fx,2);await flush();
 const second=fx.capture.reconnect();
 fx.releaseBegin();await first;await second;await flush();await flush();
 const kinds=fx.calls.filter(c=>c[0]!=='chunk').map(c=>c[0]);
 assert.deepEqual(kinds,['begin','end','reconnect','begin'],'one endVoice + one client reconnect + one continuation begin');
 assert.equal(fx.calls.find(c=>c[0]==='end')?.[1]?.finish,true,'the old segment finishes before the new one');
 assert.equal(fx.calls.find(c=>c[0]==='reconnect')?.[1]?.preserveSession,true);
 assert.equal(fx.calls.filter(c=>c[0]==='begin'&&c[1]?.continuation===true).length,1,'the renewal continues the session');
 const chunks=fx.calls.filter(c=>c[0]==='chunk');
 assert.equal(chunks.length,2,'each PCM frame is delivered exactly once across the reconnect');
 assert.notEqual(chunks[0][2],chunks[1][2],'the second chunk is the queued tail, not a replay');
});

// V2: two sequential kicks inside 1 s collapse to one reconnect (the burst-dedup contract).
test('V2 a second reconnect kick inside 1 s is a duplicate',async()=>{
 const fx=voiceFixture();
 await fx.capture.reconnect();
 fx.clock.t+=500;
 await fx.capture.reconnect();
 const recs=fx.calls.filter(c=>c[0]==='reconnect');
 assert.equal(recs.length,1,'a kick within 1 s of the previous one must not re-handshake');
 assert.equal(recs[0][1].preserveSession,true);
});

// V3: after an active renewal completes, another kick inside 1 s must not re-run the renew chain.
test('V3 a second kick right after a completed renewal is skipped',async()=>{
 const fx=voiceFixture();
 await fx.capture.start();
 await fx.capture.reconnect();
 const after=fx.calls.length;
 fx.clock.t+=500;
 await fx.capture.reconnect();
 assert.equal(fx.calls.length,after,'no endVoice/reconnect/beginVoice for a duplicate kick');
});

// V4: concurrent inactive kicks already share the in-flight client reconnect (existing guard).
test('V4 concurrent inactive kicks share one client reconnect',async()=>{
 const fx=voiceFixture();
 let release;fx.client.reconnect=opts=>{if(fx.inflight)return fx.inflight;fx.calls.push(['reconnect',opts]);fx.inflight=new Promise(r=>release=r);return fx.inflight.finally(()=>{fx.inflight=null;});};
 const a=fx.capture.reconnect(),b=fx.capture.reconnect();
 release();await a;await b;
 assert.equal(fx.calls.filter(c=>c[0]==='reconnect').length,1,'two same-tick kicks already coalesce through the client');
});

// X1: real client - a session-preserving reconnect re-handshakes once and the stream never regresses.
test('X1 session-preserving reconnect reuses assistId/epoch and the caption stream keeps the tail',async()=>{
 const cap1={utteranceId:'u1',revision:1,isFinal:false,text:'alpha'};
 const cap2={utteranceId:'u1',revision:2,isFinal:true,text:'alpha beta tail'};
 const fx=clientFixture({
  connectViews:[{version:1,caption:cap1},{version:1,caption:cap1}],
  pollViews:[{},{version:2,caption:cap2},{version:3,caption:cap2}]});
 fx.client.start();await flush();await flush();await flush();
 assert.equal(fx.client.state.connection,'READY');
 assert.equal(fx.client.state.caption?.text,'alpha');
 fx.drop();fx.timers.runAll();await flush();await flush();await flush();
 assert.equal(fx.client.state.connection,'RECONNECTING','a failed poll moves the client to RECONNECTING');
 fx.heal();
 await fx.client.reconnect({preserveSession:true});await flush();await flush();await flush();
 const connects=fx.posts.filter(p=>p.route==='phone-test');
 assert.equal(connects.length,2,'one reconnect = one new handshake');
 assert.deepEqual({assistId:connects[1].body.assistId,epoch:connects[1].body.epoch},{assistId:ASSIST,epoch:5},'the handshake reuses the preserved session');
 fx.timers.runAll();await flush();await flush();await flush();
 assert.equal(fx.client.state.caption?.text,'alpha beta tail','the post-reconnect poll delivers the tail');
 const seq=fx.emissions.filter(Boolean).map(e=>e.split(':'));
 for(let i=1;i<seq.length;i++){assert.ok(Number(seq[i][1])>=Number(seq[i-1][1]),'caption revision never regresses across a reconnect');}
 const seen=new Map();for(const e of seq){const key=e.slice(0,3).join(':');if(seen.has(key))assert.equal(seen.get(key),e[3],'the same caption key never re-renders with different text');seen.set(key,e[3]);}
});
