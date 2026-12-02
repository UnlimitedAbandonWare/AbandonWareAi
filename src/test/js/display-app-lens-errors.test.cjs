const {test}=require('node:test');
const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm'),path=require('node:path');
const flush=()=>new Promise(setImmediate);
const APP=path.resolve(__dirname,'../../../main/resources/static/assets/display/app.js');
const {createClient}=require('../../../main/resources/static/assets/display/display-conversate.js');
const KEY='awx.display.settings.live';
const LENS_V1={transcriptFontPx:26,hintFontPx:26,transcriptMaxLines:4,hintPageLines:11,transcriptTtlMs:20000,hintTtlMs:20000,autoPageMs:5000,triggerQuietMs:2500,cueCooldownMs:10000,forceAfterMs:180000,hintTargetChars:1000,historyEnabled:true,topicResetEnabled:true,historyWindowMs:0,historyMaxChars:0,historyMaxTokens:0};
const status=(lensDisplay,version)=>({relay:{eventOwner:'THIS DEVICE',enabled:true,segmentSeconds:0},lensDisplay,lensSettingsScope:'owner:fixture',lensSettingsVersion:version});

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

function open(storage,{search='?mode=phone-test',lensReply}={}){
 const nodes=new Map(),hintCalls=[],relayCalls=[],lensCalls=[],handlers={};
 const get=id=>{if(!nodes.has(id))nodes.set(id,node());return nodes.get(id);};
 const client={state:{connection:'PREPARING',ready:false,role:'STANDALONE',linked:false,hintsEnabled:false,
   testStatus:{relay:{eventOwner:'THIS DEVICE',enabled:true,segmentSeconds:0}}},
  storedLensLink:()=>null,lensLink:async()=>null,start(){change(client.state);},pause(){},dispose(){},
  reconnect:async()=>{},acknowledge:async()=>{},background:async()=>{},contextReset:async()=>{},
  setAutoVoicePresentation(){},pairingCode:async()=>({code:'000000',validForMs:120000}),join:async()=>{},approve:async()=>{},
  unlink:async()=>{},stopAudio:async()=>{},
  hints:async e=>{hintCalls.push(e);client.state.hintsEnabled=e;},
  relaySettings:async(enabled,segment)=>{relayCalls.push({enabled,segment});client.state.testStatus.relay={...client.state.testStatus.relay,enabled,segmentSeconds:segment};},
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
 return {get,client,capture,hintCalls,relayCalls,lensCalls,handlers,
  async ready(patch={}){Object.assign(client.state,{connection:'READY',ready:true,assistId:'fixture-assist',epoch:1},patch);change(client.state);await flush();await flush();},
  stored(){const raw=storage.getItem(KEY);return raw?JSON.parse(raw):{};}};
}

// display-conversate.js post(): a server 'invalid_lens_settings:<field>' reason must
// survive as error.message=<base code> + error.field=<field>, not collapse to display_http.
function rejectingClient(status,reason){
 return createClient({transcription:true,uuid:()=>'12345678-1234-4234-8234-123456789abc',setTimer:()=>1,clearTimer(){},
  fetchImpl:async()=>({ok:false,status,headers:{get:()=>null},json:async()=>({reason})})});
}

test('post() keeps a code:field reason as base message + error.field',async()=>{
 const c=rejectingClient(400,'invalid_lens_settings:transcriptFontPx');
 const error=await c.lensSettings({transcriptFontPx:40},false).then(()=>null,e=>e);
 assert.equal(error.message,'invalid_lens_settings','message stays the base code other paths compare on');
 assert.equal(error.field,'transcriptFontPx','the field suffix is carried separately');
 assert.equal(error.status,400);
 c.dispose();
});

test('post() keeps bare and dotted-field reasons but drops malformed shapes',async()=>{
 for(const [reason,message,field] of [
  ['invalid_lens_settings','invalid_lens_settings',undefined],
  ['invalid_lens_settings:autoVoiceTrigger.hintLines','invalid_lens_settings','autoVoiceTrigger.hintLines'],
  ['lens_settings_conflict','lens_settings_conflict',undefined],
  ['pair_code_invalid','pair_code_invalid',undefined],
  ['invalid_lens_settings:BAD FIELD','display_http',undefined],
  ['UPPERCASE:transcriptFontPx','display_http',undefined],
  ['!!','display_http',undefined],
 ]){
  const c=rejectingClient(409,reason);
  const error=await c.lensSettings({hintFontPx:26},false).then(()=>null,e=>e);
  assert.equal(error.message,message,'reason '+JSON.stringify(reason));
  assert.equal(error.field,field,'reason '+JSON.stringify(reason));
  c.dispose();
 }
});

// app.js readLensPatch: font/lines are range-checked before any post (server stays authoritative).
test('out-of-range font/lines are blocked before the post and name their range',async()=>{
 for(const [id,value,expect] of [['ld-cap-font','40','20~36'],['ld-hint-font','19','20~36'],['ld-cap-lines','2','3~8'],['ld-hint-lines','14','4~13']]){
  const page=open(memoryStorage());await page.ready({testStatus:status(LENS_V1,1)});
  const sent=page.lensCalls.length;
  page.get(id).value=value;page.get(id).dispatchEvent({type:'input'});
  await page.get('ld-apply').onclick();
  assert.equal(page.lensCalls.length,sent,id+'='+value+' must not reach lensSettings');
  const err=page.get('error').textContent;
  assert.match(err,new RegExp(expect),id+'='+value+' must name the allowed range');
  assert.match(err,/코드: invalid_lens_settings/);assert.doesNotMatch(err,/다시 연결/);
 }
});

test('in-range font still posts normally',async()=>{
 const page=open(memoryStorage(),{lensReply:()=>({testStatus:{lensDisplay:{...LENS_V1,transcriptFontPx:30}}})});
 await page.ready({testStatus:status(LENS_V1,1)});
 page.get('ld-cap-font').value='30';page.get('ld-cap-font').dispatchEvent({type:'input'});
 await page.get('ld-apply').onclick();
 assert.equal(page.lensCalls.length,1);assert.equal(page.lensCalls[0].patch.transcriptFontPx,30);
});

// app.js reportError: server invalid_lens_settings:<field> names the field and its limits.
test('server invalid_lens_settings + error.field names the field range',async()=>{
 for(const [field,expect] of [['transcriptFontPx','20~36'],['hintFontPx','20~36'],['transcriptMaxLines','3~8'],['hintPageLines','4~13'],['hintTargetChars','240~1100']]){
  const page=open(memoryStorage(),{lensReply:()=>{throw Object.assign(Error('invalid_lens_settings'),{status:400,field});}});
  await page.ready({testStatus:status(LENS_V1,1)});
  page.get('ld-cap-font').value='30';page.get('ld-cap-font').dispatchEvent({type:'input'});
  await page.get('ld-apply').onclick();
  assert.equal(page.lensCalls.length,1,'an in-range value still reaches the server');
  const err=page.get('error').textContent;
  assert.match(err,new RegExp(expect),'field '+field+' must name its limits');
  assert.match(err,/코드: invalid_lens_settings/);assert.doesNotMatch(err,/다시 연결/);
 }
});

test('reportError also splits a raw code:field message (no error.field)',async()=>{
 const page=open(memoryStorage(),{lensReply:()=>{throw Error('invalid_lens_settings:transcriptFontPx');}});
 await page.ready({testStatus:status(LENS_V1,1)});
 page.get('ld-cap-font').value='30';page.get('ld-cap-font').dispatchEvent({type:'input'});
 await page.get('ld-apply').onclick();
 const err=page.get('error').textContent;
 assert.match(err,/20~36/);assert.match(err,/코드: invalid_lens_settings\)/);assert.doesNotMatch(err,/다시 연결|request_failed/);
});

test('lens_settings_conflict and lens_settings_stale get field-independent messages',async()=>{
 for(const code of ['lens_settings_conflict','lens_settings_stale']){
  const page=open(memoryStorage(),{lensReply:()=>{throw Object.assign(Error(code),{status:409});}});
  await page.ready({testStatus:status(LENS_V1,1)});
  page.get('ld-cap-font').value='30';page.get('ld-cap-font').dispatchEvent({type:'input'});
  await page.get('ld-apply').onclick();
  const err=page.get('error').textContent;
  assert.match(err,/새로 고친/,code+' must tell the wearer to refresh and retry');
  assert.match(err,new RegExp('코드: '+code));assert.doesNotMatch(err,/다시 연결|연결 상태를 확인/);
 }
});
