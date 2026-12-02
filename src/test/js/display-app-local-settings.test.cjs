const {test}=require('node:test');
const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm'),path=require('node:path');
const flush=()=>new Promise(setImmediate);
const APP=path.resolve(__dirname,'../../../main/resources/static/assets/display/app.js');
const KEY='awx.display.settings.live';
const CONTEXT_PATCH={historyEnabled:false,topicResetEnabled:true,historyWindowMs:60000,historyMaxChars:500,historyMaxTokens:200};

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

// Fresh module + DOM per open() sharing one storage = close/reopen + reload simulation.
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
  URL,URLSearchParams,crypto:{randomUUID:()=> 'abcdefab-0000-4000-8000-abcdefabcdef'},
  setTimeout:()=>1,clearTimeout(){},requestAnimationFrame:fn=>fn(),Option,TextDecoder};
 vm.runInNewContext(fs.readFileSync(APP,'utf8'),context);
 return {get,client,capture,hintCalls,relayCalls,lensCalls,handlers,
  async ready(patch={}){Object.assign(client.state,{connection:'READY',ready:true,assistId:'fixture-assist',epoch:1},patch);change(client.state);await flush();await flush();},
  stored(){const raw=storage.getItem(KEY);return raw?JSON.parse(raw):{};}};
}

test('all client-local settings survive save -> close/reopen -> reload on the same storage',async()=>{
 const storage=memoryStorage(),first=open(storage);
 await first.ready();
 first.get('stt-engine').value='soniox';first.get('stt-engine').onchange();
 first.get('stt-fallback').checked=true;first.get('stt-fallback').onchange();
 first.get('stt-backup').value='deepgram';
 await first.get('stt-apply').onclick();
 await first.get('hints').onclick();
 first.get('segment-preset').value='10';await first.get('segment-apply').onclick();
 first.get('input-device').value='mic-42';first.get('input-device').onchange();
 first.get('hc-history').checked=false;first.get('hc-topic').checked=true;
 first.get('hc-window').value='60';first.get('hc-chars').value='500';first.get('hc-tokens').value='200';
 await first.get('hc-apply').onclick();
 const snapshot=first.stored();
 assert.deepEqual(snapshot.sttPolicy,{engine:'soniox',fallbackAllowed:true,allowedFallbacks:['deepgram']});
 assert.equal(snapshot.hints,true);assert.equal(snapshot.segment,10);assert.equal(snapshot.device,'mic-42');
 assert.deepEqual(snapshot.lensDisplay,{},'hc-apply caches only echoed context fields; an empty echo confirms nothing');
 assert.deepEqual(first.hintCalls,[true]);assert.deepEqual(first.relayCalls,[{enabled:true,segment:10}]);

 const second=open(storage);
 assert.equal(second.get('stt-engine').value,'soniox','stt engine must rehydrate after reopen');
 assert.equal(second.get('stt-fallback').checked,true,'stt fallback must rehydrate after reopen');
 assert.equal(second.get('stt-backup').value,'deepgram','stt backup must rehydrate after reopen');
 assert.equal(second.get('segment-preset').value,'10','segment preset must rehydrate after reopen');
 assert.equal(second.get('segment-custom').hidden,true,'preset value must keep custom input hidden');
 assert.ok(second.get('input-device').options.some(o=>o.value==='mic-42'),'saved device option must be re-added');
 assert.equal(second.get('input-device').value,'mic-42','saved device must be selected after reopen');
 await second.ready({assistId:'11111111-2222-4333-8444-555555555555'});
 assert.deepEqual(second.hintCalls,[true],'stored hints=true must be re-applied when server reports false');
 assert.deepEqual(second.relayCalls,[{enabled:true,segment:10}],'stored segment must be re-applied on reconnect');
 await second.ready({assistId:'11111111-2222-4333-8444-555555555555'});
 assert.equal(second.hintCalls.length,1,'re-apply runs once per page load, not per reconnect render');
 const reopened=second.stored();
 assert.equal(reopened.confirmedAssistId,'11111111-2222-4333-8444-555555555555','re-apply must stamp the confirming server session id');
 assert.deepEqual({...reopened,confirmedAssistId:snapshot.confirmedAssistId},snapshot,'stored settings JSON must be unchanged by a reload except the session marker');
});

test('reopen in the same server session adopts newer server hints/segment instead of re-posting the cache',async()=>{
 const storage=memoryStorage();
 storage.setItem(KEY,JSON.stringify({hints:true,segment:10,confirmedAssistId:'fixture-assist'}));
 const page=open(storage);
 await page.ready();
 assert.deepEqual(page.hintCalls,[],'same-session reopen must not re-post cached hints over the server echo');
 assert.deepEqual(page.relayCalls,[],'same-session reopen must not re-post cached segment over the server echo');
 const stored=page.stored();
 assert.equal(stored.hints,false,'cache must adopt the newer server hints value');
 assert.equal(stored.segment,0,'cache must adopt the newer server segment value');
});

test('server restart (new assistId) still restores cached hints/segment',async()=>{
 const storage=memoryStorage();
 storage.setItem(KEY,JSON.stringify({hints:true,segment:10,confirmedAssistId:'fixture-assist'}));
 const page=open(storage);
 await page.ready({assistId:'99999999-0000-4000-8000-000000000009'});
 assert.deepEqual(page.hintCalls,[true],'cached hints must be restored into a new server session');
 assert.deepEqual(page.relayCalls,[{enabled:true,segment:10}],'cached segment must be restored into a new server session');
});

test('preset apply without a lens echo must not drop previously stored lensDisplay fields',async()=>{
 const storage=memoryStorage(),seed={preset:'DENSE',transcriptFontPx:22,hintFontPx:22,transcriptMaxLines:8,hintPageLines:13,...CONTEXT_PATCH};
 storage.setItem(KEY,JSON.stringify({lensDisplay:seed}));
 const page=open(storage,{lensReply:()=>({testStatus:{}})});
 page.get('ld-preset').value='READ_EASY';
 await page.get('ld-preset-apply').onclick();
 assert.deepEqual(page.lensCalls,[{patch:{preset:'READ_EASY'},reset:false}]);
 const stored=page.stored().lensDisplay;
 assert.equal(stored?.preset,'READ_EASY','applied preset must be recorded');
 for(const field of ['historyEnabled','topicResetEnabled','historyWindowMs','historyMaxChars','historyMaxTokens','transcriptFontPx'])
  assert.deepEqual(stored?.[field],seed[field],'lensDisplay.'+field+' must survive a preset save with no echo');
});

test('ld-apply writes the echoed lens settings into the local lensDisplay cache',async()=>{
 const storage=memoryStorage(),seed={preset:'DENSE',...CONTEXT_PATCH};
 storage.setItem(KEY,JSON.stringify({lensDisplay:seed}));
 const echo={transcriptFontPx:30,hintFontPx:28,transcriptMaxLines:6,hintPageLines:9,transcriptTtlMs:20000,hintTtlMs:20000,autoPageMs:5000,triggerQuietMs:2500,cueCooldownMs:10000,forceAfterMs:180000,hintTargetChars:800};
 const page=open(storage,{lensReply:()=>({testStatus:{lensDisplay:echo}})});
 page.get('ld-cap-font').value='30';page.get('ld-hint-font').value='28';page.get('ld-cap-lines').value='6';page.get('ld-hint-lines').value='9';page.get('ld-hint-chars').value='800';
 await page.get('ld-apply').onclick();
 assert.deepEqual(page.lensCalls,[{patch:{transcriptFontPx:30,hintFontPx:28,transcriptMaxLines:6,hintPageLines:9,hintTargetChars:800},reset:false}]);
 const stored=page.stored().lensDisplay;
 assert.equal(stored?.transcriptFontPx,30,'ld-apply must cache the echoed geometry');
 assert.equal(stored?.hintFontPx,28);assert.equal(stored?.transcriptMaxLines,6);assert.equal(stored?.hintPageLines,9);assert.equal(stored?.hintTargetChars,800);
 assert.equal(stored?.preset,'DENSE','un-echoed stored fields must survive');
 assert.equal(stored?.historyEnabled,false,'un-echoed stored fields must survive');
});

test('preset apply with a partial lens echo keeps the preset marker and un-echoed fields',async()=>{
 const storage=memoryStorage(),seed={preset:'DENSE',transcriptFontPx:22,hintFontPx:22,transcriptMaxLines:8,hintPageLines:13,...CONTEXT_PATCH};
 storage.setItem(KEY,JSON.stringify({lensDisplay:seed}));
 const echo={transcriptFontPx:30,hintFontPx:30,transcriptMaxLines:8,hintPageLines:8,transcriptTtlMs:20000,hintTtlMs:20000,autoPageMs:5000,triggerQuietMs:2500,cueCooldownMs:10000,forceAfterMs:180000,hintTargetChars:1000};
 const page=open(storage,{lensReply:()=>({testStatus:{lensDisplay:echo}})});
 page.get('ld-preset').value='READ_EASY';
 await page.get('ld-preset-apply').onclick();
 const stored=page.stored().lensDisplay;
 assert.equal(stored?.preset,'READ_EASY','preset marker must survive when the echo omits it');
 assert.equal(stored?.transcriptFontPx,30,'echoed fields must win');
 assert.equal(stored?.historyEnabled,false,'un-echoed stored fields must survive');
 assert.equal(stored?.historyWindowMs,60000,'un-echoed stored fields must survive');
});

test('segment select follows server relay.segmentSeconds on a fresh device',async()=>{
 const page=open(memoryStorage());
 await page.ready({testStatus:{relay:{eventOwner:'THIS DEVICE',enabled:true,segmentSeconds:10}}});
 assert.equal(page.get('segment-preset').value,'10','segment select must show the server value on a fresh device');
 assert.equal(page.get('segment-custom').hidden,true,'preset value must keep custom input hidden');
 assert.equal(page.relayCalls.length,0,'server hydration must not post relay settings');
 assert.equal(page.stored().segment,undefined,'server hydration must not write the local cache');
 const page7=open(memoryStorage());
 await page7.ready({testStatus:{relay:{eventOwner:'THIS DEVICE',enabled:true,segmentSeconds:7}}});
 assert.equal(page7.get('segment-preset').value,'custom','non-preset server value must select custom');
 assert.equal(page7.get('segment-custom').value,'7','custom input must show the server value');
 assert.equal(page7.get('segment-custom').hidden,false,'custom input must be visible for a custom value');
 assert.equal(page7.relayCalls.length,0,'server hydration must not post relay settings');
 assert.equal(page7.stored().segment,undefined,'server hydration must not write the local cache');
});

test('user-edited segment select is not overwritten by a later render',async()=>{
 const page=open(memoryStorage());
 await page.ready({testStatus:{relay:{eventOwner:'THIS DEVICE',enabled:true,segmentSeconds:10}}});
 assert.equal(page.get('segment-preset').value,'10');
 page.get('segment-preset').value='15';page.get('segment-preset').onchange();
 await page.ready();
 assert.equal(page.get('segment-preset').value,'15','an unapplied user edit must survive a re-render');
 await page.ready({testStatus:{relay:{eventOwner:'THIS DEVICE',enabled:true,segmentSeconds:0}}});
 assert.equal(page.get('segment-preset').value,'15','an unapplied user edit must survive a changed server value');
});

test('hint font reset updates the local lensDisplay cache to the echoed value',async()=>{
 const storage=memoryStorage(),seed={preset:'DENSE',transcriptFontPx:22,hintFontPx:34,transcriptMaxLines:8,hintPageLines:13,...CONTEXT_PATCH};
 storage.setItem(KEY,JSON.stringify({lensDisplay:seed}));
 const echo={transcriptFontPx:22,hintFontPx:26,transcriptMaxLines:8,hintPageLines:13,transcriptTtlMs:20000,hintTtlMs:20000,autoPageMs:5000,triggerQuietMs:2500,cueCooldownMs:10000,forceAfterMs:180000,hintTargetChars:1000};
 const page=open(storage,{lensReply:()=>({testStatus:{lensDisplay:echo}})});
 page.get('ld-hint-font').value='34';
 await page.get('ld-hint-font-reset').onclick();
 assert.deepEqual(page.lensCalls,[{patch:{hintFontPx:26},reset:false}]);
 const stored=page.stored().lensDisplay;
 assert.equal(stored?.hintFontPx,26,'hint font reset must cache the echoed value');
 assert.equal(stored?.preset,'DENSE','un-echoed stored fields must survive');
 assert.equal(stored?.historyEnabled,false,'un-echoed stored fields must survive');
});

test('context apply caches the server echo, not the request',async()=>{
 const storage=memoryStorage(),seed={preset:'DENSE',transcriptFontPx:22,...CONTEXT_PATCH};
 storage.setItem(KEY,JSON.stringify({lensDisplay:seed}));
 const echo={...CONTEXT_PATCH,historyMaxChars:600,transcriptFontPx:99};
 const page=open(storage,{lensReply:()=>({testStatus:{lensDisplay:echo}})});
 page.get('hc-history').checked=false;page.get('hc-topic').checked=true;
 page.get('hc-window').value='60';page.get('hc-chars').value='500';page.get('hc-tokens').value='200';
 await page.get('hc-apply').onclick();
 assert.deepEqual(page.lensCalls,[{patch:CONTEXT_PATCH,reset:false}]);
 const stored=page.stored().lensDisplay;
 assert.equal(stored?.historyMaxChars,600,'cache must hold the echoed value, not the requested 500');
 assert.equal(stored?.historyEnabled,false,'echoed context fields must be cached');
 assert.equal(stored?.historyWindowMs,60000);assert.equal(stored?.historyMaxTokens,200);
 assert.equal(stored?.preset,'DENSE','other cached lens fields must be kept');
 assert.equal(stored?.transcriptFontPx,22,'non-context echo fields must not overwrite the cache');
});

test('stt policy saves server-side and a fresh device hydrates controls from the echo',async()=>{
 const storage=memoryStorage();let serverPolicy=null;
 const first=open(storage,{lensReply:({patch})=>({testStatus:{lensDisplay:{sttPolicy:(serverPolicy=patch?.sttPolicy??null)}}})});
 await first.ready();
 first.get('stt-engine').value='local';first.get('stt-engine').onchange();
 await first.get('stt-apply').onclick();
 assert.deepEqual(first.lensCalls,[{patch:{sttPolicy:{engine:'local',fallbackAllowed:false,allowedFallbacks:[]}},reset:false}],'stt-apply must persist the policy through lens-settings');
 // Glasses webview / another browser with cleared storage, same owner: the echo hydrates the controls.
 const second=open(memoryStorage());
 await second.ready({testStatus:{relay:{eventOwner:'THIS DEVICE'},lensDisplay:{sttPolicy:serverPolicy}}});
 assert.equal(second.get('stt-engine').value,'local','fresh device must hydrate the stt engine from the server echo');
 assert.equal(second.get('stt-fallback').checked,false,'local engine keeps the fallback checkbox off');
 assert.equal(second.get('stt-fallback').disabled,true,'local engine keeps the fallback checkbox disabled');
 assert.equal(second.get('stt-backup').disabled,true,'local engine keeps the backup select disabled');
 assert.deepEqual(second.lensCalls,[],'echo hydration must not re-post anything');
 assert.deepEqual(second.stored().sttPolicy,JSON.parse(JSON.stringify(serverPolicy)),'echo is adopted into the local cache as fallback');
});

test('context apply without echo leaves the cache unchanged',async()=>{
 const storage=memoryStorage(),seed={preset:'DENSE',transcriptFontPx:22,...CONTEXT_PATCH};
 storage.setItem(KEY,JSON.stringify({lensDisplay:seed}));
 const page=open(storage,{lensReply:()=>({testStatus:{}})});
 page.get('hc-history').checked=true;page.get('hc-topic').checked=false;
 page.get('hc-window').value='120';page.get('hc-chars').value='900';page.get('hc-tokens').value='300';
 await page.get('hc-apply').onclick();
 assert.deepEqual(page.lensCalls,[{patch:{historyEnabled:true,topicResetEnabled:false,historyWindowMs:120000,historyMaxChars:900,historyMaxTokens:300},reset:false}]);
 assert.deepEqual(page.stored().lensDisplay,seed,'no echo must leave the lensDisplay cache unchanged');
});


test('selected transcript silence duration saves as milliseconds and restores from the echo without changing hint or history settings',async()=>{
 const storage=memoryStorage(),seed={preset:'DENSE',transcriptFontPx:26,hintFontPx:26,transcriptMaxLines:4,hintPageLines:11,
  transcriptTtlMs:20000,hintTtlMs:40000,autoPageMs:5000,triggerQuietMs:2500,cueCooldownMs:10000,forceAfterMs:180000,hintTargetChars:800,...CONTEXT_PATCH};
 let persisted={...seed};
 const reply=({patch})=>{persisted={...persisted,...patch};return {testStatus:{lensDisplay:{...persisted}}};};
 const first=open(storage,{lensReply:reply});await first.ready({testStatus:{lensDisplay:{...persisted}}});
 first.get('ld-cap-ttl').value='7';first.get('ld-cap-ttl').dispatchEvent({type:'input'});
 await first.get('ld-apply').onclick();
 assert.equal(first.lensCalls.length,1);assert.equal(first.lensCalls[0].patch.transcriptTtlMs,7000);
 assert.equal(first.lensCalls[0].patch.hintTtlMs,40000,'caption selection does not replace the independent hint hold');
 assert.equal(first.lensCalls[0].reset,false);assert.equal(first.get('ld-cap-ttl').value,'7');
 assert.equal(first.stored().lensDisplay.transcriptTtlMs,7000);
 for(const field of ['hintTtlMs','autoPageMs',...Object.keys(CONTEXT_PATCH)])assert.equal(first.stored().lensDisplay[field],seed[field],field+' survives');
 const reopened=open(storage,{lensReply:reply});await reopened.ready({testStatus:{lensDisplay:{...persisted}}});
 assert.equal(reopened.get('ld-cap-ttl').value,'7');assert.equal(reopened.get('ld-hint-ttl').value,'40');
 assert.deepEqual(reopened.lensCalls,[],'reopening only hydrates the confirmed setting');
 assert.equal(reopened.stored().lensDisplay.transcriptTtlMs,7000);
 const emptyCache=open(memoryStorage(),{lensReply:reply});await emptyCache.ready({testStatus:{lensDisplay:{...persisted}}});
 assert.equal(emptyCache.get('ld-cap-ttl').value,'7','synthetic owner echo also restores an empty local cache');
 assert.deepEqual(emptyCache.lensCalls,[]);
});

test('empty custom segment apply is rejected instead of posting 0 (continuous)',async()=>{
 const page=open(memoryStorage());
 await page.ready({testStatus:{relay:{eventOwner:'THIS DEVICE',enabled:true,segmentSeconds:10}}});
 page.get('segment-preset').value='custom';page.get('segment-preset').onchange();
 page.get('segment-custom').value='10';page.get('segment-custom').oninput();
 await page.get('segment-apply').onclick();
 assert.deepEqual(page.relayCalls,[{enabled:true,segment:10}],'a valid custom value must post relay settings');
 assert.equal(page.stored().segment,10,'a valid custom apply must be cached');
 page.get('segment-custom').value='';page.get('segment-custom').oninput();
 await page.get('segment-apply').onclick();
 assert.equal(page.relayCalls.length,1,'an emptied custom input must not post another relay call');
 assert.notEqual(page.get('error').textContent,'','an emptied custom input must tell the user');
 assert.equal(page.stored().segment,10,'a rejected apply must keep the stored segment');
});

test('non-integer or out-of-range custom segment apply is rejected',async()=>{
 const page=open(memoryStorage());
 await page.ready({testStatus:{relay:{eventOwner:'THIS DEVICE',enabled:true,segmentSeconds:10}}});
 page.get('segment-preset').value='custom';page.get('segment-preset').onchange();
 for(const bad of ['7.5','3']){
  page.get('segment-custom').value=bad;page.get('segment-custom').oninput();
  await page.get('segment-apply').onclick();
  assert.equal(page.relayCalls.length,0,'custom '+bad+' must not post relay settings');
  assert.notEqual(page.get('error').textContent,'','custom '+bad+' must tell the user');
 }
 assert.equal(page.stored().segment,undefined,'rejected applies must not write the local cache');
});
