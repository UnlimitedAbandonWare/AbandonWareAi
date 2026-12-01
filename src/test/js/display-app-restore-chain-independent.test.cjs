const {test}=require('node:test');
const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm'),path=require('node:path');
const flush=()=>new Promise(setImmediate);
const APP=path.resolve(process.env.DISPLAY_APP_PATH||path.join(__dirname,'../../../main/resources/static/assets/display/app.js'));
const KEY='awx.display.settings.live';

function memoryStorage(){const data=new Map();return {data,getItem:k=>data.has(k)?data.get(k):null,setItem:(k,v)=>data.set(k,String(v)),removeItem:k=>data.delete(k)};}
function node(){
 const n={tagName:'DIV',textContent:'',checked:false,disabled:false,hidden:false,children:[],dataset:{},files:[],
  style:{setProperty(name,value){this[name]=value;}},classList:{toggle(){}},attributes:{},clientWidth:320,src:'about:blank',open:false,placeholder:'',
  setAttribute(name,value){this.attributes[name]=String(value);},removeAttribute(name){delete this[name];},
  addEventListener(event,fn){this[event]=fn;},removeEventListener(){},focus(){},
  append(...rows){this.children.push(...rows);},replaceChildren(...rows){this.children=[...rows];},
  add(option){this.children.push(option);},remove(){},
  dispatchEvent(event){this['on'+event.type]?.(event);this[event.type]?.(event);return true;},
  querySelector(){return null;},getClientRects:()=>[]};
 Object.defineProperty(n,'value',{get(){return n._value??'';},set(v){n._value=String(v??'');}});
 Object.defineProperty(n,'options',{get:()=>n.children.filter(row=>row.tagName==='OPTION')});
 return n;
}
class Option{constructor(text,value){this.tagName='OPTION';this.textContent=text;this.value=String(value??'');}}

// app.js:231-234 — new-session cache restore replays hints then segment in ONE await chain: a transient
// hints failure (e.g. 429 display_rate_limited) aborts the chain, so the cached segment is skipped for the
// whole session (settingsApplied :224 is one-shot) even though the segment replay itself would succeed.
function open(storage,{search='?mode=phone-test',lensReply,hintsError,relayError,hintsReply,relayReply}={}){
 const nodes=new Map(),hintCalls=[],relayCalls=[],lensCalls=[],handlers={};let serverSegment=0;
 const get=id=>{if(!nodes.has(id))nodes.set(id,node());return nodes.get(id);};
 const client={state:{connection:'PREPARING',ready:false,role:'STANDALONE',linked:false,hintsEnabled:false,
   testStatus:{relay:{eventOwner:'THIS DEVICE',enabled:true,segmentSeconds:0}}},
  storedLensLink:()=>null,lensLink:async()=>null,start(){change(client.state);},pause(){},dispose(){},
  reconnect:async()=>{},acknowledge:async()=>{},background:async()=>{},contextReset:async()=>{},
  setAutoVoicePresentation(){},pairingCode:async()=>({code:'000000',validForMs:120000}),join:async()=>{},approve:async()=>{},
  unlink:async()=>{},stopAudio:async()=>{},
  hints:async e=>{hintCalls.push(e);if(hintsError)throw hintsError;if(hintsReply)await hintsReply();client.state.hintsEnabled=e;},
  relaySettings:async(enabled,segment)=>{relayCalls.push({enabled,segment});
   if(!(segment===0||(Number.isInteger(segment)&&segment>=5&&segment<=60)))throw Error('invalid_segment_seconds');
   if(relayError)throw relayError;
   serverSegment=segment;if(relayReply)await relayReply(segment);
   client.state.testStatus.relay={...client.state.testStatus.relay,enabled,segmentSeconds:segment};},
  lensSettings:async(patch,reset)=>{lensCalls.push({patch:patch===null?null:JSON.parse(JSON.stringify(patch)),reset});
   return lensReply?lensReply({patch,reset},lensCalls.length):{testStatus:{lensDisplay:{}}};}};
 const capture={state:{phase:'OFF'},isActive:()=>false,start:async()=>true,stop(){},finish:async()=>{},reconnect:async()=>{},resume:async()=>{},setFocusActive(){},deviceChanged:async()=>{}};
 let change=()=>{};
 const host={DisplayCore:{paginate:t=>[t]},
  DisplayConversate:{createClient(opts){change=opts.onChange||(()=>{});return client;}},
  DisplayVoice:{createCapture:()=>capture},
  NovaFocusControls:{mount:()=>({update(){},active:()=>false,close:async()=>{}})},
  location:{href:'https://example.test/assets/display/index.html'+search,search},
  addEventListener(event,fn){handlers[event]=fn;}};
 const context={window:host,location:host.location,
  document:{body:{hasAttribute:()=>false},getElementById:get,createElement:tag=>{const el=node();el.tagName=String(tag).toUpperCase();return el;},addEventListener(){},visibilityState:'visible'},
  navigator:{},localStorage:storage,sessionStorage:memoryStorage(),
  URL,URLSearchParams,crypto:{randomUUID:()=>'abcdefab-0000-4000-8000-abcdefabcdef'},
  setTimeout:()=>1,clearTimeout(){},requestAnimationFrame:fn=>fn(),Option,TextDecoder};
 vm.runInNewContext(fs.readFileSync(APP,'utf8'),context);
 return {get,client,capture,hintCalls,relayCalls,lensCalls,handlers,serverSegment:()=>serverSegment,
  async ready(patch={}){Object.assign(client.state,{connection:'READY',ready:true,assistId:'fixture-assist',epoch:1},patch);change(client.state);await flush();await flush();},
  stored(){const raw=storage.getItem(KEY);return raw?JSON.parse(raw):{};}};
}
const rateLimited=()=>Object.assign(Error('display_rate_limited'),{status:429});

test('new session: a 429 on the hints replay does not skip the cached segment replay',async()=>{
 const storage=memoryStorage();
 storage.setItem(KEY,JSON.stringify({hints:true,segment:10}));
 const page=open(storage,{hintsError:rateLimited()});
 await page.ready({assistId:'new-session-aaaa'});
 assert.deepEqual(page.hintCalls,[true],'hints replay attempted exactly once (no retry on 429)');
 assert.deepEqual(page.relayCalls,[{enabled:true,segment:10}],'cached segment must still be replayed after the hints failure');
 assert.equal(page.client.state.testStatus.relay.segmentSeconds,10,'segment replay applied server-side');
 assert.notEqual(page.get('error').textContent,'','the kept first error is still surfaced');
 assert.equal(page.stored().confirmedAssistId,undefined,'partial failure must not confirm the session (next reload retries)');
});

test('new session: a 429 on the segment replay keeps the applied hints restore',async()=>{
 const storage=memoryStorage();
 storage.setItem(KEY,JSON.stringify({hints:true,segment:10}));
 const page=open(storage,{relayError:rateLimited()});
 await page.ready({assistId:'new-session-bbbb'});
 assert.deepEqual(page.hintCalls,[true],'hints replay attempted exactly once (no retry on 429)');
 assert.equal(page.client.state.hintsEnabled,true,'the successful hints replay stays applied');
 assert.deepEqual(page.relayCalls,[{enabled:true,segment:10}],'segment replay attempted exactly once');
 assert.notEqual(page.get('error').textContent,'','the kept first error is still surfaced');
 assert.equal(page.stored().confirmedAssistId,undefined,'partial failure must not confirm the session (next reload retries)');
});

test('new session: when every replay succeeds confirmedAssistId is stored once',async()=>{
 const storage=memoryStorage();
 storage.setItem(KEY,JSON.stringify({hints:true,segment:10}));
 const page=open(storage);
 await page.ready({assistId:'new-session-cccc'});
 assert.deepEqual(page.hintCalls,[true]);
 assert.deepEqual(page.relayCalls,[{enabled:true,segment:10}]);
 assert.equal(page.get('error').textContent,'','no error on a clean restore');
 assert.equal(page.stored().confirmedAssistId,'new-session-cccc','all replays succeeded -> session confirmed');
});
test('a delayed hints restore cannot overwrite a newer explicit segment apply',async()=>{
 const storage=memoryStorage();storage.setItem(KEY,JSON.stringify({hints:true,segment:10}));
 let releaseHints,releaseApply;const hints=new Promise(resolve=>{releaseHints=resolve;}),apply=new Promise(resolve=>{releaseApply=resolve;});
 const page=open(storage,{hintsReply:()=>hints,relayReply:seconds=>seconds===15?apply:undefined});
 await page.ready({assistId:'new-session-intent'});
 page.get('segment-preset').value='15';page.get('segment-preset').onchange();
 const pending=page.get('segment-apply').onclick();await flush();
 assert.equal(page.serverSegment(),15,'server accepted the explicit choice but response is pending');
 releaseHints();await flush();await flush();
 releaseApply();await pending;await flush();
 assert.deepEqual(page.relayCalls,[{enabled:true,segment:15}],'stale automatic restore must not be sent');
 assert.equal(page.serverSegment(),15);assert.equal(page.client.state.testStatus.relay.segmentSeconds,15);
 assert.equal(page.get('segment-preset').value,'15');assert.equal(page.stored().segment,15);
});
