const {test}=require('node:test'),assert=require('node:assert/strict');
const {createClient}=require('../../../main/resources/static/assets/display/display-conversate.js');
const {mount}=require('../../../main/resources/static/assets/display/display-focus-controls.js');
const flush=()=>new Promise(setImmediate);

// Synthetic settings-only harness. Select membership comes from the actual HTML.
function settingsMemorySeed(){
 return {waitForUtteranceEnd:true,followupContextEnabled:true,enabled:false,recallEnabled:false,rememberFactsEnabled:false,wakeWord:'Wake',cameraWakeWord:'Camera',exitWord:'Exit',
  gestureTriggerEnabled:false,lunaEnabled:false,lunaWord:'Luna',utteranceQuietMs:1300,followupIdleMs:24000,wakeListenTimeoutMs:6000,
  answerLengthChars:480,quickAnswerEnabled:false,answerPreset:'CUSTOM',answerInstruction:'custom line one\ncustom line two',reasoningPreset:'DEEP',webSearchEnabled:false,
  presentation:{sequentialTextEnabled:false,charIntervalMs:80,maxVisibleLines:6,autoFadeEnabled:false,tailHoldMs:5000,fadeMs:300},
  snapshot:{enabled:false,source:'META_GLASSES',cameraAllowed:false},
  answerSelection:{mode:'FIXED',modelId:'fixture-main',routing:{executionTarget:'API_ONLY',fallbackAllowed:true,allowedFallbackIds:['fixture-backup-a','fixture-backup-b','fixture-backup-c']}},
  recentContext:{enabled:false,maxAgeSeconds:90,maxUtterances:4,tokenBudget:640},
  memory:{mode:'RECALL',graphMode:'ON',maxEvidence:3,embeddingPrefer:'LOCAL_ONLY',webOnUnknown:false},
  cameraAliases:[],wakeAliases:[],lunaScripts:[{title:'First',text:'paragraph one\n\nparagraph two'},{title:'Second',text:'last paragraph'}]};
}
function settingsMemoryFixture(initial=settingsMemorySeed(),onRead,catalogFetch){
 const clone=value=>value===undefined?undefined:JSON.parse(JSON.stringify(value));
 const html=require('node:fs').readFileSync(require('node:path').resolve(__dirname,'../../../main/resources/static/assets/display/index.html'),'utf8');
 const server={settings:clone(initial),settingsVersion:7};let sessionNumber=0;
 function open(){
  const elements=new Map(),calls=[];let polls=0;
  const number=++sessionNumber;
  function node(tag,attributes=''){
   let value='';const n={tagName:tag.toUpperCase(),type:(attributes.match(/\btype="([^"]+)"/)||[])[1]||'',checked:/\bchecked\b/.test(attributes),
    disabled:/\bdisabled\b/.test(attributes),hidden:/\bhidden\b/.test(attributes),textContent:'',children:[],dataset:{},style:{},
    append(...rows){this.children.push(...rows);},replaceChildren(...rows){this.children=[...rows];},removeAttribute(name){delete this[name];},
    setAttribute(name,v){this[name]=v;},addEventListener(){},removeEventListener(){},focus(){}};
   Object.defineProperty(n,'options',{get:()=>n.children.filter(row=>row.tagName==='OPTION')});
   Object.defineProperty(n,'value',{get:()=>n.tagName==='SELECT'&&!n.options.some(row=>row.value===value)?'':value,
    set:v=>{value=String(v??'');if(n.tagName==='SELECT'&&!n.options.some(row=>row.value===value))value='';}});
   return n;
  }
  for(const match of html.matchAll(/<([a-z][a-z0-9]*)\b([^>]*\bid="([^"]+)"[^>]*)>/g)){
   const [,tag,attributes,id]=match,n=node(tag,attributes);elements.set(id,n);
   if(tag==='select'){
    const start=match.index+match[0].length,end=html.indexOf('</select>',start),body=html.slice(start,end);
    for(const option of body.matchAll(/<option\b([^>]*)>[\s\S]*?<\/option>/g)){
     const row=node('option',option[1]);row.value=(option[1].match(/\bvalue="([^"]*)"/)||[])[1]||'';row.selected=/\bselected\b/.test(option[1]);n.append(row);
    }
    n.value=(n.options.find(row=>row.selected)||n.options[0])?.value||'';
   }
  }
  const element=id=>{const value=elements.get(id);assert.ok(value,'Missing actual HTML node: '+id);return value;};
  let state={assistId:'11111111-1111-4111-8111-111111111111',epoch:1,ready:true,connection:'READY',focusProducer:true};
  const host={NovaFocus:{createProjection:()=>({update(){},visibility(){},isActive:()=>false,dispose(){}}),receiptSender:()=>()=>{}}};
  if(catalogFetch)host.fetch=catalogFetch;
  const client={state,poll(){polls++;},async focusRequest(route,body){
   const call={route,body:clone(body),assistId:state.assistId,epoch:state.epoch,session:number};calls.push(call);
   if(route==='settings/read'){
    const response={settingsVersion:server.settingsVersion,settings:clone(server.settings)};
    return onRead?onRead(call,response):response;
   }
   if(route==='settings'){
    assert.equal(body.settingsVersion,server.settingsVersion,'Save must use the latest CAS');
    server.settings=clone(body.settings);server.settingsVersion++;
    return {settingsVersion:server.settingsVersion,settings:clone(server.settings)};
   }
   throw Error('Unexpected settings-only route: '+route);
  }};
  const controls=mount({host,document:{getElementById:id=>elements.get(id)||null,createElement:tag=>node(tag),addEventListener(){},removeEventListener(){}},client});
  assert.ok(controls,'Actual controls module must mount');
  return {controls,element,calls,elements,client,get polls(){return polls;},
   update(patch={}){state={...state,...patch};client.state=state;controls.update(state);},
   async ready(){this.update();await flush();},
   edit(id,value,event='input'){
    const e=element(id);if(e.type==='checkbox')e.checked=value;else e.value=value;
    e['on'+event]?.({target:e});element('nova-settings-form')['on'+event]?.({target:e});
   },
   save:()=>element('nova-settings-form').onsubmit({preventDefault(){}}),
   reload:()=>element('nf-reload').onclick(),
   dispose:()=>controls.dispose()};
 }
 return {server,open,clone};
}


test('same epoch late SAVE cannot roll back a newer settings READ, camera OFF or CAS',async()=>{
 const seed=settingsMemorySeed();seed.snapshot={enabled:true,source:'FOLD_REAR',cameraAllowed:true};
 const f=settingsMemoryFixture(seed),p=f.open();let release,delayed=true;
 const request=p.client.focusRequest.bind(p.client);
 p.client.focusRequest=async(route,body)=>{
  const result=await request(route,body);
  if(route==='settings'&&delayed){delayed=false;return new Promise(resolve=>release=()=>resolve(result));}
  return result;
 };
 try{
  await p.ready();const saving=p.save();await flush();assert.equal(f.server.settingsVersion,8);assert.equal(typeof release,'function');
  f.server.settings={...f.server.settings,answerInstruction:'authoritative revision nine',snapshot:{enabled:false,source:'FOLD_REAR',cameraAllowed:false}};
  f.server.settingsVersion=9;await p.reload();
  assert.equal(p.element('nf-answer-instruction').value,'authoritative revision nine');
  release();await saving;
  assert.equal(p.element('nf-answer-instruction').value,'authoritative revision nine','Late SAVE eight must not repaint READ nine');
  assert.equal(p.element('nf-snapshot-enabled').checked,false);assert.equal(p.element('nf-camera-allowed').checked,false);
  await p.save();assert.equal(p.calls.filter(call=>call.route==='settings').at(-1).body.settingsVersion,9);
  assert.equal(f.server.settingsVersion,10);assert.equal(p.calls.filter(call=>call.route==='settings').at(-1).body.settings.snapshot.cameraAllowed,false);
 }finally{release?.();p.dispose();}
});

test('same epoch late SAVE preserves edits after a newer READ and cannot reopen camera traffic',async()=>{
 const seed=settingsMemorySeed();seed.snapshot={enabled:true,source:'FOLD_REAR',cameraAllowed:true};
 const f=settingsMemoryFixture(seed),p=f.open();let release,delayed=true;
 const request=p.client.focusRequest.bind(p.client);
 p.client.focusRequest=async(route,body)=>{
  const result=await request(route,body);
  if(route==='settings'&&delayed){delayed=false;return new Promise(resolve=>release=()=>resolve(result));}
  return result;
 };
 try{
  await p.ready();const saving=p.save();await flush();assert.equal(f.server.settingsVersion,8);assert.equal(typeof release,'function');
  f.server.settings={...f.server.settings,snapshot:{enabled:false,source:'FOLD_REAR',cameraAllowed:false}};f.server.settingsVersion=9;
  await p.reload();p.edit('nf-answer-instruction','draft after revision nine');release();await saving;
  assert.equal(p.element('nf-answer-instruction').value,'draft after revision nine');
  assert.equal(p.element('nf-camera-allowed').checked,false);assert.equal(p.element('nf-snapshot-enabled').checked,false);
  p.update({focusControl:{kind:'snapshot',trigger:'camera_wake',source:'FOLD_REAR',requestId:'synthetic-request-nine',captureId:'synthetic-capture-nine',expiresInMs:12000,claimed:false}});await flush();
  assert.equal(p.calls.filter(call=>call.route.startsWith('snapshot/')).length,0,'READ nine camera OFF must fence all camera traffic after the stale echo');
  await p.save();const next=p.calls.filter(call=>call.route==='settings').at(-1);
  assert.equal(next.body.settingsVersion,9);assert.equal(next.body.settings.answerInstruction,'draft after revision nine');assert.equal(next.body.settings.snapshot.cameraAllowed,false);
 }finally{release?.();p.dispose();}
});

test('settings read cannot overwrite dirty instruction, preset or script edits',async()=>{
 const pending=[],seed=settingsMemorySeed();seed.answerPreset='GENERAL';seed.answerInstruction='';
 const f=settingsMemoryFixture(seed,(_,response)=>new Promise(resolve=>pending.push(()=>resolve(response)))),ui=f.open();
 try{
  ui.update();assert.equal(ui.calls.length,1);pending.shift()();await flush();
  const reloading=ui.reload();assert.equal(ui.calls.filter(c=>c.route==='settings/read').length,2);
  ui.edit('nf-answer-instruction','draft after read started');ui.edit('nf-luna-scripts','Edited|draft script');
  pending.shift()();await reloading;
  assert.equal(ui.element('nf-answer-preset').value,'CUSTOM');
  assert.equal(ui.element('nf-answer-instruction').value,'draft after read started');
  assert.equal(ui.element('nf-luna-scripts').value,'Edited|draft script');
 }finally{ui.dispose();for(const resolve of pending)resolve();await flush();}
});

test('same owner and epoch keep dirty settings across ready false then true without another read',async()=>{
 const f=settingsMemoryFixture(),ui=f.open();
 try{
  await ui.ready();ui.edit('nf-answer-instruction','same owner draft');ui.edit('nf-luna-scripts','Draft|same owner script');
  ui.update({ready:false,connection:'DISCONNECTED'});await flush();
  ui.update({ready:true,connection:'READY'});await flush();
  assert.equal(ui.element('nf-answer-instruction').value,'same owner draft');
  assert.equal(ui.element('nf-answer-preset').value,'CUSTOM');
  assert.equal(ui.element('nf-luna-scripts').value,'Draft|same owner script');
  assert.equal(ui.calls.filter(c=>c.route==='settings/read').length,1);
  assert.equal(ui.calls.filter(c=>c.route==='settings').length,0);assert.equal(ui.polls,0);
 }finally{ui.dispose();}
});

test('new epoch starts its read immediately and old read finally cannot unlock the new flight',async()=>{
 const pending=[],f=settingsMemoryFixture(settingsMemorySeed(),(call,response)=>new Promise(resolve=>pending.push({call,resolve,response}))),ui=f.open();
 try{
  ui.update();assert.equal(pending.length,1);
  ui.update({epoch:2});assert.equal(pending.length,2,'New epoch must not wait for the old read');
  const old=pending[0],fresh=pending[1];
  old.resolve({...old.response,settings:{...old.response.settings,answerInstruction:'retired owner text'}});await flush();
  ui.update({epoch:2});ui.update({epoch:2});await flush();
  assert.equal(ui.calls.filter(c=>c.route==='settings/read').length,2,'Old finally must not clear the current loading token');
  assert.equal(ui.element('nf-save').disabled,true);
  fresh.resolve({...fresh.response,settings:{...fresh.response.settings,answerInstruction:'current epoch text'}});await flush();
  assert.equal(ui.element('nf-answer-instruction').value,'current epoch text');
  assert.equal(ui.element('nf-save').disabled,false);
 }finally{ui.dispose();for(const row of pending)row.resolve(row.response);await flush();}
});

test('all persisted settings survive save, dispose and fresh DOM mount; idle updates do not read or write',async()=>{
 const seed=settingsMemorySeed(),f=settingsMemoryFixture(seed),first=f.open();let second;
 try{
  await first.ready();first.edit('nf-answer-length','320');first.edit('nf-max-evidence','2');await first.save();
  const expected={...seed,answerLengthChars:320,memory:{...seed.memory,maxEvidence:2},transcriptCorrection:{enabled:false,model:null,timeoutMs:2000,mode:'NORMAL'}};
  assert.deepEqual(f.server.settings,expected);first.dispose();second=f.open();await second.ready();
  assert.notEqual(first.elements,second.elements,'Fresh DOM Map is required');
  const values={'nf-wake':'Wake','nf-camera-wake':'Camera','nf-exit':'Exit','nf-luna-word':'Luna','nf-quiet':'1300','nf-idle':'24000','nf-listen':'6000',
   'nf-answer-length':'320','nf-answer-preset':'CUSTOM','nf-answer-instruction':'custom line one\ncustom line two','nf-reasoning':'DEEP','nf-web-search':'false',
   'nf-speed':'80','nf-lines':'6','nf-hold':'5','nf-fade':'300','nf-snapshot-source':'META_GLASSES',
   'nf-answer-model':'fixture-main','nf-answer-target':'API_ONLY','nf-answer-backup-1':'fixture-backup-a','nf-answer-backup-2':'fixture-backup-b','nf-answer-backup-3':'fixture-backup-c',
   'nf-recent-age':'90','nf-recent-count':'4','nf-recent-budget':'640','nf-memory-mode':'RECALL','nf-graph-mode':'ON','nf-max-evidence':'2',
   'nf-embed-prefer':'LOCAL_ONLY','nf-web-unknown':'false','nf-camera-aliases':'','nf-luna-scripts':'First|paragraph one\n\nparagraph two\n\nSecond|last paragraph'};
  for(const [id,value]of Object.entries(values))assert.equal(second.element(id).value,value,id);
  for(const id of ['nf-enabled','nf-recall','nf-remember','nf-gesture-trigger','nf-luna-enabled','nf-quick','nf-sequential','nf-fade-on','nf-snapshot-enabled','nf-camera-allowed','nf-recent-enabled'])
   assert.equal(second.element(id).checked,false,id);
  assert.equal(second.element('nf-answer-fallback').checked,true);
  second.update();second.update();await flush();
  assert.equal(second.calls.filter(c=>c.route==='settings/read').length,1);
  assert.equal(second.calls.filter(c=>c.route==='settings').length,0);assert.equal(second.polls,0);
 }finally{first.dispose();second?.dispose();}
});

test('custom instruction returns after GENERAL and INTERVIEW switches, while reset clears it',async()=>{
 const f=settingsMemoryFixture(),ui=f.open();
 try{
  await ui.ready();const custom=ui.element('nf-answer-instruction').value;
  ui.edit('nf-answer-preset','GENERAL','change');assert.equal(ui.element('nf-answer-instruction').value,'');
  ui.edit('nf-answer-preset','CUSTOM','change');assert.equal(ui.element('nf-answer-instruction').value,custom);
  ui.edit('nf-answer-preset','INTERVIEW','change');assert.notEqual(ui.element('nf-answer-instruction').value,'');
  assert.notEqual(ui.element('nf-answer-instruction').value,custom);
  ui.edit('nf-answer-preset','CUSTOM','change');assert.equal(ui.element('nf-answer-instruction').value,custom);
  ui.element('nf-answer-instruction-reset').onclick();await ui.save();
  assert.equal(f.server.settings.answerPreset,'GENERAL');assert.equal(f.server.settings.answerInstruction,'');
  ui.edit('nf-answer-preset','CUSTOM','change');assert.equal(ui.element('nf-answer-instruction').value,'','Reset must not revive the old custom draft');
 }finally{ui.dispose();}
});

test('unchanged serialized Luna text preserves structured titles and paragraphs; edited legacy grammar still works',async()=>{
 const seed=settingsMemorySeed();seed.lunaScripts=[{title:'Title|with pipe',text:'paragraph one\n\nLine|belongs to the same body'},{title:'Next',text:'tail'}];
 const f=settingsMemoryFixture(seed),ui=f.open();
 try{
  await ui.ready();const serialized=ui.element('nf-luna-scripts').value;
  assert.equal(serialized,'Title|with pipe|paragraph one\n\nLine|belongs to the same body\n\nNext|tail');
  ui.edit('nf-answer-length','320');await ui.save();assert.deepEqual(f.server.settings.lunaScripts,seed.lunaScripts);
  ui.edit('nf-luna-scripts','Edited | first paragraph\n\nsecond paragraph\n\nOther|tail');await ui.save();
  assert.deepEqual(f.server.settings.lunaScripts,[{title:'Edited',text:'first paragraph\n\nsecond paragraph'},{title:'Other',text:'tail'}]);
 }finally{ui.dispose();}
});

test('actual HTML admits CLOUD_THEN_LOCAL and browser-like select preserves its save and reload',async()=>{
 const seed=settingsMemorySeed();seed.memory.embeddingPrefer='CLOUD_THEN_LOCAL';
 const f=settingsMemoryFixture(seed),first=f.open();let second;
 try{
  const select=first.element('nf-embed-prefer');
  assert.ok(select.options.some(option=>option.value==='CLOUD_THEN_LOCAL'),'Backend default must be an actual HTML option');
  select.value='NOT_AN_OPTION';assert.equal(select.value,'','Unknown select values must behave like the browser');
  await first.ready();assert.equal(select.value,'CLOUD_THEN_LOCAL');await first.save();
  assert.equal(f.server.settings.memory.embeddingPrefer,'CLOUD_THEN_LOCAL');first.dispose();second=f.open();await second.ready();
  assert.equal(second.element('nf-embed-prefer').value,'CLOUD_THEN_LOCAL');
 }finally{first.dispose();second?.dispose();}
});

test('changed owner or epoch cannot inherit the previous custom draft or dirty script editor',async()=>{
 const f=settingsMemoryFixture(),ui=f.open();
 try{
  await ui.ready();ui.edit('nf-answer-instruction','private old owner draft');ui.edit('nf-luna-scripts','Old|private draft');
  f.server.settings={...settingsMemorySeed(),answerPreset:'GENERAL',answerInstruction:'',lunaScripts:[]};f.server.settingsVersion++;
  ui.update({assistId:'22222222-2222-4222-8222-222222222222',epoch:2});await flush();
  assert.equal(ui.element('nf-answer-instruction').value,'');assert.equal(ui.element('nf-luna-scripts').value,'');
  ui.edit('nf-answer-preset','CUSTOM','change');assert.equal(ui.element('nf-answer-instruction').value,'');
  assert.equal(ui.calls.filter(c=>c.route==='settings/read').length,2);
 }finally{ui.dispose();}
});
function cameraControlsFixture(auto=false,opts={}){
 const elements=new Map(),calls=[],captures=[],captureOptions=[],claimResolvers=[];let stops=0,failSave=false;
 const node=tag=>{const n={tagName:String(tag).toUpperCase(),id:'',className:'',type:'',value:'',checked:false,disabled:false,hidden:false,textContent:'',children:[],dataset:{},style:{},scrollHeight:0,clientHeight:0,parentNode:null,append(...rows){for(const r of rows)r.parentNode=this;this.children.push(...rows);},appendChild(row){row.parentNode=this;this.children.push(row);return row;},replaceChildren(...rows){for(const r of rows)r.parentNode=this;this.children=[...rows];},removeAttribute(name){delete this[name];},setAttribute(name,v){this[name]=v;},addEventListener(){},removeEventListener(){},focus(){},remove(){const p=this.parentNode;if(p){const i=p.children.indexOf(this);if(i>=0)p.children.splice(i,1);}this.removed=true;},querySelector(sel){const id=String(sel).replace(/^#/,''),stack=[...this.children];while(stack.length){const c=stack.shift();if(c&&c.id===id)return c;stack.push(...(c.children||[]));}return null;}};Object.defineProperty(n,'lastElementChild',{get(){return this.children[this.children.length-1]||null}});n.ownerDocument={createElement:t=>node(t),defaultView:{}};return n;};
 const element=id=>{if(!elements.has(id)){const n=node('div');n.type='number';n.hidden=true;elements.set(id,n);}return elements.get(id);};
 let settings={enabled:true,wakeWord:'노바',cameraWakeWord:'데빈',utteranceQuietMs:1200,followupIdleMs:20000,wakeListenTimeoutMs:8000,answerLengthChars:400,presentation:{},snapshot:{enabled:auto,source:'FOLD_REAR',cameraAllowed:true}};
 const snapshotApi={createSnapshotter:()=>({captureOnce:options=>new Promise((resolve,reject)=>{captureOptions.push(options);resolve.reject=reject;captures.push(resolve);}),stop(){stops++;}})};
 if(opts.profile)snapshotApi.resolveCameraProfile=()=>opts.profile;
 const host={NovaFocus:opts.focusModule||{createProjection:()=>({update(){},visibility(){},isActive:()=>false,dispose(){}}),receiptSender:()=>()=>{}},DisplaySnapshot:snapshotApi};
 Object.assign(host,opts.hostExtra||{});
 const controls=mount({host,document:{getElementById:element,createElement:tag=>node(tag),body:node('body'),hidden:false,addEventListener(){},removeEventListener(){}},client:opts.client||{focusRequest:async(route,body)=>{calls.push({route,body});if(route==='snapshot/claim'){if(opts.holdClaim)return new Promise(resolve=>claimResolvers.push(resolve));return opts.claimReply===undefined?{claimed:true,granted:true}:opts.claimReply;}if(route==='settings'){if(failSave)throw Error('synthetic_settings_failed');settings={...settings,...body.settings};}return {settingsVersion:1,settings};}}});
 const state={assistId:'camera-fixture',epoch:1,ready:true,connection:'READY',focusProducer:true,...(opts.state||{})};
 const command=(trigger='camera_wake',id='capture-a',extra={})=>({...state,focusControl:{kind:'snapshot',trigger,source:'FOLD_REAR',requestId:'request-'+id,captureId:id,expiresInMs:12000,claimed:false,...extra}});
 return {controls,element,calls,captures,captureOptions,claimResolvers,command,get stops(){return stops;},set failSave(value){failSave=value;},async ready(){controls.update(state);await flush();},save:()=>element('nova-settings-form').onsubmit({preventDefault(){}})};
}

test('only allowlisted pre-upload capture numbers travel with the existing result',async()=>{
 const f=cameraControlsFixture();try{await f.ready();f.controls.update(f.command());await flush();
  f.captures[0]({ok:true,base64:'QUJD',mimeType:'image/jpeg',metrics:{cameraReadyMs:12,encodeMs:4,reencodeMs:null,encodedChars:4,decodedBytes:3,privateText:'PRIVATE',imageBase64:'SECRET',resizeMs:-1,blackCheckMs:Infinity,cameraHeldMs:30001}});await flush();
  const upload=f.calls.find(x=>x.route==='snapshot/result');assert.ok(upload);
  assert.deepEqual(upload.body.captureMetrics,{cameraReadyMs:12,encodeMs:4,encodedChars:4,decodedBytes:3});
  assert.equal(JSON.stringify(upload.body.captureMetrics).includes('PRIVATE'),false);
 }finally{f.controls.dispose();}
});

test('snapshot upload timing is separate from audio metrics and fenced before observers',async()=>{
 for(const outcome of ['accepted','duplicate','rejected','stale','aborted','observer-error']){
  let ticks=100,complete;const observations=[];
  const snapshot={assistId:'12345678-1234-4234-8234-123456789abc',epoch:1,ready:true,version:1,caption:null,card:null,captionTtlMs:0,cardTtlMs:0,audioAvailable:false,audioState:'READY',role:'STANDALONE'};
  const client=createClient({transcription:true,standalone:true,uuid:()=>snapshot.assistId,now:()=>ticks,setTimer:()=>1,clearTimer(){},fetchImpl:async url=>url.endsWith('/focus/snapshot/result')?new Promise(resolve=>complete=resolve):{ok:true,json:async()=>snapshot}});
  try{client.start();await flush();const before=structuredClone(client.state.metrics),abort=new AbortController();
   const pending=client.focusRequest('snapshot/result',{}, {signal:abort.signal,isCurrent:()=>outcome!=='stale',onTiming:event=>{observations.push(event);if(outcome==='observer-error')throw Error('observer');}});
   await flush();ticks+=25;if(outcome==='aborted')abort.abort();
   const response={accepted:outcome!=='rejected',duplicate:outcome==='duplicate'};complete({ok:true,json:async()=>response});
   if(['stale','aborted'].includes(outcome)){await assert.rejects(pending,/focus_session_stale/);assert.equal(observations.length,0);}
   else{assert.deepEqual(await pending,response);assert.deepEqual(observations,[{roundTripMs:25,accepted:response.accepted,duplicate:response.duplicate}]);}
   assert.deepEqual(client.state.metrics,before,'snapshot RTT cannot overwrite audio metrics');
  }finally{client.dispose();}
 }
});

test('profile save cancels a pending phone claim before a late grant can use watch settings',async()=>{
 const f=cameraControlsFixture(false,{holdClaim:true});try{
  await f.ready();f.controls.update(f.command('camera_wake','profile-old',{sources:['phone'],claimedSources:[]}));await flush();
  assert.equal(f.captures.length,0);assert.equal(f.claimResolvers.length,1);
  f.element('nf-watch-camera').checked=true;await f.save();
  f.claimResolvers[0]({claimed:true,granted:true});await flush();
  assert.equal(f.captureOptions.some(o=>o.cameraProfile==='single-any'),false,'stale phone claim continued with newly saved watch camera profile');
  assert.equal(f.captures.length,0,'cancelled phone claim must never open the camera');
  f.controls.update(f.command('camera_wake','profile-old',{sources:['phone'],claimedSources:[]}));await flush();
  assert.equal(f.claimResolvers.length,1,'old phone-only command cannot claim the watch slot');
  assert.equal(f.calls.filter(x=>x.route==='snapshot/result').length,0);
 }finally{f.controls.dispose();}
});

test('profile save cancellation survives switching back before the old claim resolves',async()=>{
 const f=cameraControlsFixture(false,{holdClaim:true});try{
  await f.ready();f.controls.update(f.command());await flush();
  f.element('nf-watch-camera').checked=true;await f.save();
  f.element('nf-watch-camera').checked=false;await f.save();
  f.claimResolvers[0]({claimed:true,granted:true});await flush();
  assert.equal(f.captures.length,0,'profile equality must not revive a cancelled job');
  assert.equal(f.calls.filter(x=>x.route==='snapshot/result').length,0);
  f.controls.update(f.command('camera_wake','profile-new'));await flush();
  f.claimResolvers[1]({claimed:true,granted:true});await flush();
  assert.equal(f.captures.length,1);assert.equal(f.captureOptions[0].cameraProfile,'rear-strict');
  f.captures[0]({ok:true,base64:'TkVX',mimeType:'image/jpeg'});await flush();
  const result=f.calls.filter(x=>x.route==='snapshot/result');assert.equal(result.length,1);
  assert.equal(result[0].body.captureId,'profile-new');assert.equal(result[0].body.source,'phone');
 }finally{f.controls.dispose();}
});

test('profile save fences an old claim while a new watch capture owns status and cleanup',async()=>{
 for(const reuseId of [false,true]){const f=cameraControlsFixture(false,{holdClaim:true});try{
  await f.ready();f.controls.update(f.command('camera_wake','profile-old'));await flush();
  f.element('nf-watch-camera').checked=true;await f.save();
  const id=reuseId?'profile-old':'profile-new';
  f.controls.update(f.command('camera_wake',id,{requestId:'request-new',sources:['watch'],claimedSources:[]}));await flush();
  assert.equal(f.claimResolvers.length,2);
  f.claimResolvers[1]({claimed:true,granted:true});await flush();assert.equal(f.captures.length,1);
  const stops=f.stops,status=f.element('nova-snapshot-status').textContent;
  f.claimResolvers[0]({claimed:true,granted:true});await flush();
  assert.equal(f.captures.length,1,'late old grant cannot start another capture');
  assert.equal(f.stops,stops);assert.equal(f.element('nova-snapshot-status').textContent,status);
  f.captures[0]({ok:true,base64:'TkVX',mimeType:'image/jpeg'});await flush();
  const result=f.calls.filter(x=>x.route==='snapshot/result');assert.equal(result.length,1);
  assert.equal(result[0].body.requestId,'request-new');assert.equal(result[0].body.captureId,id);
  assert.equal(result[0].body.source,'watch');assert.equal(f.captureOptions[0].cameraProfile,'single-any');
 }finally{f.controls.dispose();}}
});

test('profile save stops an open capture and old completion cannot disturb the new job',async()=>{
 for(const reject of [false,true])for(const reuseId of [false,true]){const f=cameraControlsFixture();try{
  await f.ready();f.controls.update(f.command('camera_wake','profile-old'));await flush();
  assert.equal(f.captures.length,1);const before=f.stops;
  f.element('nf-watch-camera').checked=true;await f.save();assert.equal(f.stops,before+1,'profile change must stop the owned camera');
  const id=reuseId?'profile-old':'profile-new';
  f.controls.update(f.command('camera_wake',id,{requestId:'request-new',sources:['watch'],claimedSources:[]}));await flush();
  assert.equal(f.captures.length,2);const stops=f.stops,status=f.element('nova-snapshot-status').textContent;
  if(reject)f.captures[0].reject(Error('late_failure'));else f.captures[0]({ok:true,base64:'T0xE',mimeType:'image/jpeg'});
  await flush();assert.equal(f.stops,stops);assert.equal(f.element('nova-snapshot-status').textContent,status);
  f.captures[1]({ok:true,base64:'TkVX',mimeType:'image/jpeg'});await flush();
  const result=f.calls.filter(x=>x.route==='snapshot/result');assert.equal(result.length,1);
  assert.equal(result[0].body.imageBase64,'TkVX');assert.equal(result[0].body.requestId,'request-new');
  assert.equal(result[0].body.captureId,id);assert.equal(result[0].body.source,'watch');
 }finally{f.controls.dispose();}}
});

test('profile save with unchanged profile preserves pending claim and capture for phone and watch',async()=>{
 for(const profile of ['rear-strict','single-any']){const f=cameraControlsFixture(false,{profile,holdClaim:true});try{
  await f.ready();f.controls.update(f.command());await flush();const stops=f.stops;
  await f.save();assert.equal(f.stops,stops);
  f.claimResolvers[0]({claimed:true,granted:true});await flush();assert.equal(f.captures.length,1);
  f.element('nf-answer-instruction').value='ordinary settings edit';await f.save();assert.equal(f.stops,stops);
  f.captures[0]({ok:true,base64:'TkVX',mimeType:'image/jpeg'});await flush();
  const result=f.calls.filter(x=>x.route==='snapshot/result');assert.equal(result.length,1);
  assert.equal(result[0].body.source,profile==='single-any'?'watch':'phone');
  assert.equal(f.captureOptions[0].cameraProfile,profile);assert.equal(result[0].body.captureId,'capture-a');
 }finally{f.controls.dispose();}}
});

test('profile save failure keeps the previous camera profile and pending job',async()=>{
 const storage=new Map(),f=cameraControlsFixture(false,{holdClaim:true,hostExtra:{localStorage:{setItem:(k,v)=>storage.set(k,v),removeItem:k=>storage.delete(k)}}});try{
  await f.ready();f.controls.update(f.command());await flush();const stops=f.stops;
  f.element('nf-watch-camera').checked=true;f.failSave=true;await f.save();assert.equal(f.stops,stops);
  assert.equal(storage.has('awx.display.camProfile'),false);
  f.claimResolvers[0]({claimed:true,granted:true});await flush();assert.equal(f.captures.length,1);
  assert.equal(f.captureOptions[0].cameraProfile,'rear-strict');
  f.captures[0]({ok:true,base64:'TkVX',mimeType:'image/jpeg'});await flush();
  const result=f.calls.filter(x=>x.route==='snapshot/result');assert.equal(result.length,1);
  assert.equal(result[0].body.source,'phone');assert.equal(result[0].body.captureId,'capture-a');
 }finally{f.controls.dispose();}
});

test('profile save cancels a local test shot and suppresses its late preview',async()=>{
 const f=cameraControlsFixture();try{
  await f.ready();const shot=f.element('nf-snapshot-test').onclick(),stops=f.stops;
  f.element('nf-watch-camera').checked=true;await f.save();assert.equal(f.stops,stops+1);
  f.captures[0]({ok:true,base64:'T0xE',mimeType:'image/jpeg',width:640,height:480});await shot;
  assert.equal(f.element('nf-snapshot-preview').hidden,true);assert.equal(f.element('nf-snapshot-preview').src,undefined);
  assert.equal(f.calls.filter(x=>x.route==='snapshot/claim'||x.route==='snapshot/result').length,0);
 }finally{f.controls.dispose();}
});
test('camera wake after saving auto OFF captures and uploads exactly once',async()=>{
 const f=cameraControlsFixture(true);try{await f.ready();f.element('nf-snapshot-enabled').checked=false;await f.save();
  f.controls.update(f.command());await flush();assert.equal(f.captures.length,1);
  f.captures[0]({ok:true,base64:'QUJD',mimeType:'image/jpeg'});await flush();
  assert.equal(f.calls.filter(x=>x.route==='snapshot/claim').length,1);assert.equal(f.calls.filter(x=>x.route==='snapshot/result'&&x.body.imageBase64==='QUJD').length,1);
 }finally{f.controls.dispose();}
});
test('prompt-only save with auto OFF preserves pending camera capture and its IDs',async()=>{
 const f=cameraControlsFixture();try{await f.ready();f.controls.update(f.command());await flush();assert.equal(f.captures.length,1);
  const stops=f.stops;f.element('nf-answer-instruction').value='두 문장으로 답한다.';await f.save();assert.equal(f.stops,stops);
  f.captures[0]({ok:true,base64:'QUJD',mimeType:'image/jpeg'});await flush();
  const upload=f.calls.find(x=>x.route==='snapshot/result');assert.ok(upload);assert.equal(upload.body.captureId,'capture-a');assert.equal(upload.body.requestId,'request-capture-a');
 }finally{f.controls.dispose();}
});
test('auto ON to OFF and camera permission OFF still cancel pending capture',async()=>{
 for(const wholeCamera of [false,true]){const f=cameraControlsFixture(true);try{await f.ready();f.controls.update(f.command(wholeCamera?'camera_wake':'auto'));await flush();
  if(wholeCamera)f.element('nf-camera-allowed').checked=false;else f.element('nf-snapshot-enabled').checked=false;
  await f.save();f.captures[0]({ok:true,base64:'QUJD',mimeType:'image/jpeg'});await flush();assert.equal(f.calls.filter(x=>x.route==='snapshot/result').length,0);
 }finally{f.controls.dispose();}}
});
test('test-shot late result never restores preview after close, scope loss, camera OFF or dispose',async()=>{
 for(const action of ['close','scope','off','dispose']){const f=cameraControlsFixture();try{await f.ready();
  const shot=f.element('nf-snapshot-test').onclick();assert.equal(f.captures.length,1);
  if(action==='close')await f.controls.close();
  if(action==='scope')f.controls.update({assistId:'other',epoch:2,ready:true,connection:'READY',focusProducer:false});
  if(action==='off'){f.element('nf-camera-allowed').checked=false;await f.save();}
  if(action==='dispose')f.controls.dispose();
  f.captures[0]({ok:true,base64:'QUJD',mimeType:'image/jpeg',width:640,height:480});await shot;
  assert.equal(f.element('nf-snapshot-preview').hidden,true);assert.equal(f.element('nf-snapshot-preview').src,undefined);
  assert.equal(f.calls.filter(x=>x.route==='snapshot/claim'||x.route==='snapshot/result').length,0);
 }finally{f.controls.dispose();}}
});
test('cancelled capture A late resolve or reject cannot stop or clear active capture B',async()=>{
 for(const reject of [false,true]){const f=cameraControlsFixture();try{await f.ready();f.controls.update(f.command());await flush();
  await f.controls.close();f.controls.update(f.command('camera_wake','capture-b'));await flush();assert.equal(f.captures.length,2);
  const stops=f.stops,status=f.element('nova-snapshot-status').textContent;
  if(reject)f.captures[0].reject(Error('late_failure'));else f.captures[0]({ok:true,base64:'OLD',mimeType:'image/jpeg'});
  await flush();assert.equal(f.stops,stops);assert.equal(f.element('nova-snapshot-status').textContent,status);
  f.captures[1]({ok:true,base64:'NEW',mimeType:'image/jpeg'});await flush();
  assert.deepEqual(f.calls.filter(x=>x.route==='snapshot/result').map(x=>x.body.imageBase64),['NEW']);
 }finally{f.controls.dispose();}}
});
test('source change with auto OFF cancels the owned pending camera immediately',async()=>{
 const f=cameraControlsFixture();try{await f.ready();f.controls.update(f.command());await flush();const stops=f.stops;
  f.element('nf-snapshot-source').value='META_GLASSES';await f.save();assert.equal(f.stops,stops+1);
  f.captures[0]({ok:true,base64:'QUJD',mimeType:'image/jpeg'});await flush();assert.equal(f.calls.filter(x=>x.route==='snapshot/result').length,0);
 }finally{f.controls.dispose();}
});
test('whole camera OFF remains locally blocked when settings save fails',async()=>{
 const f=cameraControlsFixture();try{await f.ready();f.element('nf-camera-allowed').checked=false;f.failSave=true;await f.save();
  f.controls.update(f.command());await flush();assert.equal(f.captures.length,0);assert.equal(f.calls.filter(x=>x.route==='snapshot/claim').length,0);
  await f.element('nf-snapshot-test').onclick();assert.equal(f.captures.length,0);
 }finally{f.controls.dispose();}
});
test('server closure and owned scope replacement fence old callbacks before the next capture',async()=>{
 for(const boundary of ['server-close','scope'])for(const reject of [false,true]){const f=cameraControlsFixture();try{
  await f.ready();f.controls.update({...f.command(),focus:{active:true}});await flush();
  let b=f.command('camera_wake','capture-b');
  if(boundary==='server-close')f.controls.update({...f.command(),focusControl:null,focus:{active:false}});
  else b={...b,assistId:'new-owner-scope',epoch:2};
  f.controls.update({...b,focus:{active:true}});await flush();assert.equal(f.captures.length,2);
  const stops=f.stops,status=f.element('nova-snapshot-status').textContent;
  if(reject)f.captures[0].reject(Error('late_failure'));else f.captures[0]({ok:true,base64:'OLD',mimeType:'image/jpeg'});
  await flush();assert.equal(f.stops,stops);assert.equal(f.element('nova-snapshot-status').textContent,status);
  f.captures[1]({ok:true,base64:'NEW',mimeType:'image/jpeg'});await flush();assert.deepEqual(f.calls.filter(x=>x.route==='snapshot/result').map(x=>x.body.imageBase64),['NEW']);
 }finally{f.controls.dispose();}}
});
test('camera OFF intent cancels capture before unrelated form validation fails',async()=>{
 for(const wholeCamera of [false,true]){const f=cameraControlsFixture(true);try{
  await f.ready();f.controls.update(f.command(wholeCamera?'camera_wake':'auto'));await flush();const stops=f.stops;
  if(wholeCamera)f.element('nf-camera-allowed').checked=false;else f.element('nf-snapshot-enabled').checked=false;
  f.element('nf-answer-length').value='invalid';await f.save();assert.ok(f.stops>stops);
  f.captures[0]({ok:true,base64:'OLD',mimeType:'image/jpeg'});await flush();
  assert.equal(f.calls.filter(x=>x.route==='settings'||x.route==='snapshot/result').length,0);
 }finally{f.controls.dispose();}}
});
test('Fold projection retains same-scope reconnect but clears old content on assist or epoch replacement',()=>{
 const elements=new Map(),timers=new Map();let id=0;
 const doc={hidden:false,getElementById:name=>name==='nova-fold-answer'?null:element(name),addEventListener(){},removeEventListener(){}};
 function element(name){if(!elements.has(name))elements.set(name,{value:'',hidden:true,textContent:'',children:[],style:{},ownerDocument:doc,replaceChildren(){this.children=[];},removeAttribute(){}});return elements.get(name);}
 const host={NovaFocus:require('../../../main/resources/static/assets/display/display-focus.js'),setTimeout(fn){timers.set(++id,fn);return id;},clearTimeout:id=>timers.delete(id),requestAnimationFrame:()=>0,cancelAnimationFrame(){}};
 const client={state:{},focusRequest:async()=>({})};
 const controls=mount({host,document:doc,client});
 const focus={active:true,phase:'LISTENING',serverInstanceId:'server',activationId:'old',turnId:'',stateVersion:9,answerVersion:0,draftText:'previous scope',questionText:'',answerText:'',renderTarget:'fold',idleRemainingMs:0};
 try{
  controls.update({assistId:'A',epoch:1,ready:false,connection:'PREPARING',focus});assert.equal(element('nova-fold').hidden,false);
  controls.update({assistId:'A',epoch:1,ready:false,connection:'RECONNECTING',focus:null});assert.equal(element('nova-fold').hidden,false);
  controls.update({assistId:'B',epoch:2,ready:false,connection:'RECONNECTING',focus:null});assert.equal(element('nova-fold').hidden,true);assert.equal(element('nova-fold-draft').textContent,'');assert.equal(controls.active(),false);
  controls.update({assistId:'B',epoch:2,ready:false,connection:'PREPARING',focus:{...focus,activationId:'new',stateVersion:1,draftText:'new scope'}});assert.equal(element('nova-fold').hidden,false);assert.equal(element('nova-fold-draft').textContent,'new scope');
  const ended={...focus,active:false,phase:'ARMED',activationId:'',stateVersion:1,draftText:'',reason:'session_changed'};
  controls.update({assistId:'C',epoch:1,ready:false,connection:'RECONNECTING',focus:ended});
  assert.equal(element('nova-fold').hidden,false);assert.equal(element('nova-fold-draft').textContent,'');assert.match(element('nova-fold-status').textContent,/노바 종료됨.*연결 세션/);
  controls.update({assistId:'C',epoch:1,ready:false,connection:'RECONNECTING',focus:ended});assert.equal(timers.size,1);
  for(const fn of timers.values())fn();assert.equal(element('nova-fold').hidden,true);assert.equal(controls.active(),false);
 }finally{controls.dispose();}
});

test('dedicated Gemini search is an explicit existing target option with a manual general-mode action',()=>{
 const html=require('node:fs').readFileSync(require('node:path').resolve(__dirname,'../../../main/resources/static/assets/display/index.html'),'utf8');
 assert.match(html,/value="GEMINI_WEBSEARCH_ONLY"/);
 assert.match(html,/id="nf-general-mode"/);
});

test('dedicated reload preserves disabled backups and manual mode change only saves the next-request policy',async()=>{
 const elements=new Map(),calls=[];
 const element=id=>{if(!elements.has(id))elements.set(id,{value:'',checked:false,disabled:false,type:'number',textContent:'',append(){},replaceChildren(){},removeAttribute(){}});return elements.get(id);};
 let settings={enabled:false,wakeWord:'노바',utteranceQuietMs:1200,followupIdleMs:20000,wakeListenTimeoutMs:8000,answerLengthChars:400,quickAnswerEnabled:false,webSearchEnabled:false,presentation:{},
  answerSelection:{mode:'FIXED',modelId:'llmrouter.gemini-pro',routing:{executionTarget:'GEMINI_WEBSEARCH_ONLY',fallbackAllowed:false,allowedFallbackIds:['llmrouter.backup']}}};
 const host={NovaFocus:{createProjection:()=>({update(){},visibility(){},isActive:()=>false,dispose(){}}),receiptSender:()=>()=>{}}};
 const controls=mount({host,document:{getElementById:element,createElement:()=>({append(){}}),addEventListener(){},removeEventListener(){}},client:{async focusRequest(route,body){calls.push({route,body});if(route==='settings')settings=body.settings;return {settingsVersion:route==='settings'?2:1,settings};}}});
 try{
  controls.update({assistId:'s',epoch:1,ready:true,connection:'READY',focusProducer:true});await flush();
  assert.equal(element('nf-answer-target').value,'GEMINI_WEBSEARCH_ONLY');assert.equal(element('nf-web-search').value,'false');
  assert.equal(element('nf-answer-backup-1').value,'llmrouter.backup');assert.equal(element('nf-answer-backup-1').disabled,true);
  const before=calls.length;element('nf-general-mode').onclick();assert.equal(calls.length,before);assert.equal(element('nf-answer-target').value,'AUTO');assert.equal(element('nf-answer-backup-1').disabled,false);
  await element('nova-settings-form').onsubmit({preventDefault(){}});
  assert.equal(calls.at(-1).route,'settings');assert.equal(calls.at(-1).body.settingsVersion,1);
  assert.equal(calls.at(-1).body.settings.answerSelection.modelId,'llmrouter.gemini-pro');assert.equal(calls.at(-1).body.settings.answerSelection.routing.executionTarget,'AUTO');
  assert.deepEqual(calls.at(-1).body.settings.answerSelection.routing.allowedFallbackIds,['llmrouter.backup']);assert.equal(calls.at(-1).body.settings.webSearchEnabled,false);
  assert.equal(calls.filter(c=>c.route==='input').length,0);
 }finally{controls.dispose();}
});

test('strict mode shows effective fallback OFF, preserves raw preference and explicit ON leaves strict atomically',async()=>{
 const elements=new Map(),calls=[];
 const element=id=>{if(!elements.has(id))elements.set(id,{value:'',checked:false,disabled:false,type:'number',textContent:'',append(){},replaceChildren(){},removeAttribute(){}});return elements.get(id);};
 let settings={enabled:false,wakeWord:'노바',utteranceQuietMs:1200,followupIdleMs:20000,wakeListenTimeoutMs:8000,answerLengthChars:400,quickAnswerEnabled:false,webSearchEnabled:true,presentation:{},
  answerSelection:{mode:'FIXED',modelId:'llmrouter.gemini-pro',routing:{executionTarget:'GEMINI_WEBSEARCH_ONLY',fallbackAllowed:true,effectiveFallbackAllowed:false,allowedFallbackIds:['llmrouter.backup']}}};
 const host={NovaFocus:{createProjection:()=>({update(){},visibility(){},isActive:()=>false,dispose(){}}),receiptSender:()=>()=>{}}};
 const controls=mount({host,document:{getElementById:element,createElement:()=>({append(){}}),addEventListener(){},removeEventListener(){}},client:{async focusRequest(route,body){calls.push({route,body});if(route==='settings')settings=body.settings;return {settingsVersion:route==='settings'?2:1,settings};}}});
 try{
  controls.update({assistId:'s',epoch:1,ready:true,connection:'READY',focusProducer:true});await flush();
  assert.equal(element('nf-answer-fallback').checked,false);assert.equal(element('nf-answer-fallback').disabled,false);
  assert.equal(element('nf-answer-backup-1').disabled,true);assert.match(element('nf-model-status').textContent,/OFF/);
  await element('nova-settings-form').onsubmit({preventDefault(){}});
  assert.equal(calls.at(-1).body.settings.answerSelection.routing.fallbackAllowed,true);
  assert.equal(calls.at(-1).body.settings.answerSelection.routing.executionTarget,'GEMINI_WEBSEARCH_ONLY');
  const before=calls.length;element('nf-answer-fallback').checked=true;element('nf-answer-fallback').onchange();
  assert.equal(calls.length,before);assert.equal(element('nf-answer-target').value,'AUTO');
  assert.equal(element('nf-answer-model').value,'llmrouter.gemini-pro');assert.equal(element('nf-web-search').value,'true');
  assert.equal(element('nf-answer-backup-1').disabled,false);assert.match(element('nf-model-status').textContent,/전환 ON/);
  await element('nova-settings-form').onsubmit({preventDefault(){}});
  const saved=calls.at(-1).body.settings;
  assert.equal(saved.answerSelection.mode,'FIXED');assert.equal(saved.answerSelection.modelId,'llmrouter.gemini-pro');
  assert.equal(saved.answerSelection.routing.executionTarget,'AUTO');assert.equal(saved.answerSelection.routing.fallbackAllowed,true);
  assert.deepEqual(saved.answerSelection.routing.allowedFallbackIds,['llmrouter.backup']);assert.equal(saved.webSearchEnabled,true);
  assert.equal(calls.filter(c=>c.route==='input').length,0);
 }finally{controls.dispose();}
});

test('lens font save sends its CAS version and rejects a late response from the previous scope',async()=>{
 const a='12345678-1234-4234-8234-123456789abc',b='12345678-1234-4234-8234-123456789abd';
 const timers=new Map();let n=0,completeFont,scope=a;
 const calls=[];const snapshot=()=>({assistId:scope,epoch:1,ready:true,version:1,caption:null,card:null,captionTtlMs:0,cardTtlMs:0,audioAvailable:false,audioState:'READY',hintsEnabled:false,role:'STANDALONE',testStatus:{lensSettingsVersion:7,lensSettingsScope:scope,display:{hintFontPx:26}}});
 const client=createClient({transcription:true,standalone:true,setTimer(fn,ms){timers.set(++n,{fn,ms});return n;},clearTimer:id=>timers.delete(id),fetchImpl:async(url,options)=>{
  const body=JSON.parse(options.body);calls.push({url,body});
  if(url.endsWith('/relay/lens-settings'))return new Promise(resolve=>completeFont=()=>resolve({ok:true,json:async()=>({...snapshot(),assistId:a,testStatus:{lensSettingsVersion:8,lensSettingsScope:a,display:{hintFontPx:36}}})}));
  return {ok:true,json:async()=>snapshot()};
 }});
 try{client.start();await flush();const pending=client.lensSettings({hintFontPx:36});await flush();assert.equal(calls.at(-1).body.expectedSettingsVersion,7);
  scope=b;await client.reconnect({preserveSession:false});completeFont();await assert.rejects(pending,/lens_settings_stale/);
  assert.equal(client.state.assistId,b);assert.equal(client.state.testStatus.display.hintFontPx,26);
 }finally{client.dispose();}
});
test('a late lens save cannot roll back a newer settings revision in the same scope',async()=>{
 const scope='12345678-1234-4234-8234-123456789abc',timers=new Map();let n=0,completeFont,revision=7,font=26;
 const snapshot=()=>({assistId:scope,epoch:1,ready:true,version:1,caption:null,card:null,captionTtlMs:0,cardTtlMs:0,audioAvailable:false,audioState:'READY',hintsEnabled:false,role:'STANDALONE',testStatus:{lensSettingsVersion:revision,lensSettingsScope:scope,display:{hintFontPx:font}}});
 const client=createClient({transcription:true,standalone:true,setTimer(fn,ms){timers.set(++n,{fn,ms});return n;},clearTimer:id=>timers.delete(id),fetchImpl:async(url)=>{
  if(url.endsWith('/relay/lens-settings'))return new Promise(resolve=>completeFont=()=>resolve({ok:true,json:async()=>({...snapshot(),testStatus:{lensSettingsVersion:8,lensSettingsScope:scope,display:{hintFontPx:36}}})}));
  return {ok:true,json:async()=>snapshot()};
 }});
 try{client.start();await flush();const pending=client.lensSettings({hintFontPx:36});await flush();
  revision=9;font=20;await client.reconnect({preserveSession:true});completeFont();await assert.rejects(pending,/lens_settings_stale/);
  assert.equal(client.state.testStatus.lensSettingsVersion,9);assert.equal(client.state.testStatus.display.hintFontPx,20);
 }finally{client.dispose();}
});
test('an older poll preserves newer lens settings while updating audio state',async()=>{
 const scope='12345678-1234-4234-8234-123456789abc',timers=new Map();let n=0,completePoll;
 const snapshot=(revision,font,audioState='READY')=>({assistId:scope,epoch:1,ready:true,version:1,caption:null,card:null,captionTtlMs:0,cardTtlMs:0,audioAvailable:false,audioState,hintsEnabled:false,role:'STANDALONE',testStatus:{lensSettingsVersion:revision,lensSettingsScope:scope,lensDisplay:{hintFontPx:font},processing:false}});
 const client=createClient({transcription:true,standalone:true,setTimer(fn,ms){timers.set(++n,{fn,ms});return n;},clearTimer:id=>timers.delete(id),fetchImpl:async(url)=>{
  if(url.endsWith('/poll'))return new Promise(resolve=>completePoll=()=>resolve({ok:true,json:async()=>snapshot(7,26,'STOPPED')}));
  return {ok:true,json:async()=>url.endsWith('/relay/lens-settings')?snapshot(8,36):snapshot(7,26)};
 }});
 try{client.start();await flush();const poll=[...timers.values()].find(t=>t.ms===1000);const polling=poll.fn();await flush();
  await client.lensSettings({hintFontPx:36});assert.equal(client.state.testStatus.lensSettingsVersion,8);
  completePoll();await polling;assert.equal(client.state.testStatus.lensSettingsVersion,8);
  assert.equal(client.state.testStatus.lensDisplay.hintFontPx,36);assert.equal(client.state.audioState,'STOPPED');
 }finally{client.dispose();}
});
test('only selected memory API work requests its bounded transport budget',async()=>{
  const calls=[],timers=new Map();let n=0;
  const snapshot={assistId:'12345678-1234-4234-8234-123456789abc',epoch:1,ready:true,version:1,caption:null,card:null,captionTtlMs:0,cardTtlMs:0,audioAvailable:false,audioState:'READY',hintsEnabled:false,role:'STANDALONE'};
  const client=createClient({transcription:true,standalone:true,uuid:()=>snapshot.assistId,setTimer(fn,ms){timers.set(++n,{fn,ms});return n;},clearTimer:id=>timers.delete(id),
    fetchImpl:async(url,options)=>{calls.push({url,headers:options.headers});return {ok:true,json:async()=>url.includes('/focus/')?{}:snapshot};}});
  try{
    client.start();await flush();
    await client.focusRequest('memory/save',{edit:{}});assert.equal(calls.at(-1).headers['X-Budget-Ms'],'5000');
    await client.focusRequest('memory/search',{text:'synthetic query'});assert.equal(calls.at(-1).headers['X-Budget-Ms'],'5000');
    await client.focusRequest('settings/read');assert.equal(calls.at(-1).headers['X-Budget-Ms'],undefined);
    await client.focusRequest('memory/read');assert.equal(calls.at(-1).headers['X-Budget-Ms'],undefined);
  }finally{client.dispose();}
});
test('owner cache restores unacknowledged input without auto submission and reconciles durable acceptance',async()=>{
  const rows=new Map(),scopeA='a'.repeat(64),scopeB='b'.repeat(64);let scope=scopeA,accepted=false,online=true,inputCalls=0,failInput=true;
  const cache={async read(key){return key?structuredClone(rows.get(key)||{pages:{},outbox:[]}):null;},async change(key,fn){if(!key)return null;const row=structuredClone(rows.get(key)||{pages:{},outbox:[]});fn(row);rows.set(key,row);return row;}};
  const settings={presentation:{}};
  function setup(){
    const elements=new Map();const element=id=>{if(!elements.has(id))elements.set(id,{value:'',textContent:'',type:'text',disabled:false,children:[],append(){},removeAttribute(){},replaceChildren(){this.children=[];},append(...items){this.children.push(...items);}});return elements.get(id);};
    const host={NovaFocus:{createProjection:()=>({update(){},visibility(){},isActive:()=>false,dispose(){}}),receiptSender:()=>()=>{}},crypto:{randomUUID:()=> 'stable-request'}};
    const client={async focusRequest(route,body){
      if(route==='settings/read')return {settingsVersion:1,settings,cacheScope:scope};
      if(route==='input/status')return {accepted};
      if(route==='input'){inputCalls++;if(failInput)throw Error('timeout');accepted=true;return {};}
      if(route==='history'){if(!online)throw Error('offline');return {turns:[{question:'synthetic question',answer:'synthetic answer',state:'COMPLETED'}],beforeSequence:null};}
      throw Error(route);
    }};
    const controls=mount({host,cache,document:{getElementById:element,removeEventListener(){},createElement:()=>({textContent:'',append(){}}),addEventListener(){},createElement:tag=>({textContent:'',append(){}})},client});
    return {controls,element,connect:id=>controls.update({assistId:id,epoch:1,ready:true,connection:'READY',focusProducer:true})};
  }
  const first=setup();first.connect('first');await flush();first.element('nova-question').value='pending synthetic question';
  await first.element('nova-question-form').onsubmit({preventDefault(){}});
  assert.equal(rows.get(scopeA).outbox.length,1);assert.equal(inputCalls,1);first.controls.dispose();
  const second=setup();second.connect('second');await flush();
  assert.equal(second.element('nova-question').value,'pending synthetic question');assert.equal(inputCalls,1);
  failInput=false;await second.element('nova-question-form').onsubmit({preventDefault(){}});
  assert.equal(inputCalls,2);assert.equal(rows.get(scopeA).outbox.length,0);
  await second.element('nova-history-open').onclick();assert.equal(Object.keys(rows.get(scopeA).pages).length,1);
  online=false;await second.element('nova-history-open').onclick();assert.match(second.element('nf-status').textContent,/임시 기록/);
  scope=scopeB;second.connect('other-owner');await flush();
  assert.equal(second.element('nova-question').value,'');assert.equal(second.element('nova-history-list').children.length,0);
  await second.element('nova-history-open').onclick();assert.equal(second.element('nova-history-list').children.length,0);
  second.controls.dispose();
});
test('Focus input uses its owned endpoint during capture and does not stop audio',async()=>{
  const calls=[],timers=new Map();let n=0;
  const snapshot={assistId:'12345678-1234-4234-8234-123456789abc',epoch:1,ready:true,version:1,caption:null,card:null,captionTtlMs:0,cardTtlMs:0,audioAvailable:true,audioState:'READY',hintsEnabled:false,role:'STANDALONE'};
  const focus={serverInstanceId:'s',activationId:'a',stateVersion:1,active:true};
  const client=createClient({transcription:true,standalone:true,uuid:()=>snapshot.assistId,setTimer(fn,ms){timers.set(++n,{fn,ms});return n;},clearTimer:id=>timers.delete(id),
    fetchImpl:async(url,options)=>{calls.push({url,body:JSON.parse(options.body)});return {ok:true,json:async()=>url.includes('/focus/')?focus:snapshot};}});
  client.start();await flush();await client.beginVoice();
  assert.equal(client.state.voiceActive,true);
  await client.focusRequest('input',{requestId:'r',text:'독립 질문'});
  const request=calls.at(-1);assert.match(request.url,/\/focus\/input$/);assert.equal(request.body.assistId,snapshot.assistId);assert.equal(request.body.epoch,1);
  assert.equal(client.state.voiceActive,true);assert.equal(client.state.hintsEnabled,false);
  await client.focusRequest('close');assert.equal(calls.filter(c=>c.url.endsWith('/audio/stop')).length,0);client.dispose();
});

test('settings load from server, send CAS version, and never write localStorage',async()=>{
  const elements=new Map(),calls=[];let localWrites=0;
  const element=id=>{if(!elements.has(id))elements.set(id,{type:['nf-enabled','nf-sequential','nf-fade-on'].includes(id)?'checkbox':'number',value:'',checked:false,disabled:false,textContent:'',append(){},removeAttribute(){},replaceChildren(){},append(){}});return elements.get(id);};
  const settings={enabled:false,wakeWord:'노바',utteranceQuietMs:1200,followupIdleMs:20000,wakeListenTimeoutMs:8000,answerLengthChars:480,quickAnswerEnabled:false,presentation:{sequentialTextEnabled:true,charIntervalMs:80,maxVisibleLines:6,autoFadeEnabled:true,tailHoldMs:5000,fadeMs:400}};
  const host={NovaFocus:{createProjection:()=>({update(){},visibility(){},isActive:()=>false,dispose(){}}),receiptSender:()=>()=>{}},localStorage:{setItem(){localWrites++;}},crypto:{randomUUID:()=> 'r'}};
  const controls=mount({host,document:{getElementById:element,removeEventListener(){},createElement:()=>({textContent:'',append(){}}),addEventListener(){}},client:{async focusRequest(route,body){calls.push({route,body});return {settingsVersion:route==='settings'?8:7,settings};}}});
  controls.update({assistId:'s',epoch:1,ready:true,connection:'READY',focusProducer:true,testStatus:null});await flush();
  assert.equal(element('nova-open').disabled,false);
  assert.equal(element('nf-speed').value,80);assert.equal(element('nf-enabled').checked,false);
  assert.equal(element('nf-hold').value,5);
  assert.equal(element('nf-answer-length').value,480);
  assert.equal(element('nf-reasoning').value,'STANDARD');
  element('nf-reasoning').value='DEEP';
  element('nf-answer-length').value='320';element('nf-quick').checked=true;element('nf-web-search').value='false';
  element('nf-speed').value='100';element('nf-hold').value='3';await element('nova-settings-form').onsubmit({preventDefault(){}});
  assert.equal(calls.at(-1).body.settingsVersion,7);assert.equal(calls.at(-1).body.settings.presentation.charIntervalMs,100);
  assert.equal(calls.at(-1).body.settings.answerLengthChars,320);assert.equal(calls.at(-1).body.settings.quickAnswerEnabled,true);
  assert.equal(calls.at(-1).body.settings.webSearchEnabled,false);
  assert.equal(calls.at(-1).body.settings.reasoningPreset,'DEEP');
  assert.equal(calls.at(-1).body.settings.presentation.tailHoldMs,3000);
  settings.presentation.tailHoldMs=3000;await element('nf-reload').onclick();assert.equal(element('nf-hold').value,3);
  element('nf-hold').value='5';await element('nova-settings-form').onsubmit({preventDefault(){}});
  assert.equal(calls.at(-1).body.settings.presentation.tailHoldMs,5000);
  assert.equal(localWrites,0);controls.dispose();
});
test('late settings save cannot re-enable a previous producer after scope loss',async()=>{
 const elements=new Map();let complete;
 const element=id=>{if(!elements.has(id))elements.set(id,{value:'',checked:false,disabled:false,type:'number',textContent:'',append(){},replaceChildren(){},removeAttribute(){}});return elements.get(id);};
 const settings={enabled:false,wakeWord:'노바',utteranceQuietMs:1200,followupIdleMs:20000,wakeListenTimeoutMs:8000,answerLengthChars:400,presentation:{}};
 const host={NovaFocus:{createProjection:()=>({update(){},visibility(){},isActive:()=>false,dispose(){}}),receiptSender:()=>()=>{}}};
 const controls=mount({host,document:{getElementById:element,createElement:()=>({append(){}}),addEventListener(){},removeEventListener(){}},client:{focusRequest(route){return route==='settings'?new Promise(resolve=>{complete=resolve;}):Promise.resolve({settingsVersion:1,settings});}}});
 controls.update({assistId:'s',epoch:1,ready:true,connection:'READY',focusProducer:true});await flush();
 const saving=element('nova-settings-form').onsubmit({preventDefault(){}});
 controls.update({assistId:'s',epoch:1,ready:true,connection:'READY',focusProducer:false});
 complete({settingsVersion:2,settings});await saving;
 assert.equal(element('nf-save').disabled,true);controls.dispose();
});
test('settings save echo preserves edits made while the save was pending and advances CAS',async()=>{
 const elements=new Map(),calls=[];let complete;
 const element=id=>{if(!elements.has(id))elements.set(id,{value:'',checked:false,disabled:false,type:'number',textContent:'',append(){},replaceChildren(){},removeAttribute(){}});return elements.get(id);};
 const settings={enabled:false,wakeWord:'노바',utteranceQuietMs:1200,followupIdleMs:20000,wakeListenTimeoutMs:8000,answerLengthChars:400,presentation:{},answerSelection:{mode:'FIXED',modelId:'fixture-a'}};
 const host={NovaFocus:{createProjection:()=>({update(){},visibility(){},isActive:()=>false,dispose(){}}),receiptSender:()=>()=>{}}};
 const controls=mount({host,document:{getElementById:element,createElement:()=>({append(){}}),addEventListener(){},removeEventListener(){}},client:{focusRequest(route,body){calls.push({route,body});return route==='settings'?new Promise(resolve=>complete=resolve):Promise.resolve({settingsVersion:7,settings});}}});
 try{controls.update({assistId:'a',epoch:1,ready:true,connection:'READY',focusProducer:true});await flush();
  const saving=element('nova-settings-form').onsubmit({preventDefault(){}});
  element('nf-answer-model').value='fixture-b';element('nf-answer-length').value='480';element('nova-settings-form').onchange?.();
  complete({settingsVersion:8,settings});await saving;
  assert.equal(element('nf-answer-model').value,'fixture-b');assert.equal(element('nf-answer-length').value,'480');
  const next=element('nova-settings-form').onsubmit({preventDefault(){}});assert.equal(calls.at(-1).body.settingsVersion,8);assert.equal(calls.at(-1).body.settings.answerSelection.modelId,'fixture-b');
  element('nf-answer-length-reset').onclick();assert.equal(element('nf-answer-length').value,400);
  complete({settingsVersion:9,settings:{...settings,answerLengthChars:480,answerSelection:{mode:'FIXED',modelId:'fixture-b'}}});await next;
  assert.equal(element('nf-answer-length').value,400);
  const resetSaving=element('nova-settings-form').onsubmit({preventDefault(){}});assert.equal(calls.at(-1).body.settingsVersion,9);assert.equal(calls.at(-1).body.settings.answerLengthChars,400);
  complete({settingsVersion:10,settings});await resetSaving;
 }finally{controls.dispose();}
});
test('owner change starts a new catalog request and old response preserves manual selection',async()=>{
 const elements=new Map(),catalog=[];
 const element=id=>{if(!elements.has(id))elements.set(id,{value:'',checked:false,disabled:false,type:'number',children:[],textContent:'',append(...v){this.children.push(...v);},replaceChildren(){this.children=[];},removeAttribute(){}});return elements.get(id);};
 const settings={answerLengthChars:400,presentation:{},answerSelection:{mode:'FIXED',modelId:'fixture-a'}};
 const host={NovaFocus:{createProjection:()=>({update(){},visibility(){},isActive:()=>false,dispose(){}}),receiptSender:()=>()=>{}},fetch:()=>new Promise(resolve=>catalog.push(resolve))};
 const controls=mount({host,document:{getElementById:element,createElement:()=>({append(){}}),addEventListener(){},removeEventListener(){}},client:{focusRequest:()=>Promise.resolve({settingsVersion:1,settings})}});
 controls.update({assistId:'a',epoch:1,ready:true,connection:'READY',focusProducer:true});await flush();assert.equal(catalog.length,1);
 controls.update({assistId:'b',epoch:1,ready:true,connection:'READY',focusProducer:true});await flush();assert.equal(catalog.length,2);
 element('nf-answer-model').value='fixture-b';catalog[0]({ok:true,json:async()=>[{id:'fixture-a',provider:'synthetic',modelId:'fixture-a',selectable:true}]});await flush();assert.equal(element('nf-answer-model').value,'fixture-b');
 catalog[1]({ok:true,json:async()=>[{id:'fixture-a',provider:'synthetic',modelId:'fixture-a',selectable:true},{id:'fixture-b',provider:'synthetic',modelId:'fixture-b',selectable:true}]});await flush();assert.equal(element('nf-answer-model').value,'fixture-b');controls.dispose();
});
test('catalog reload distinguishes known nonselectability from missing evidence and preserves the saved model',async()=>{
 const elements=new Map(),catalog=[];
 const element=id=>{if(!elements.has(id))elements.set(id,{value:'',checked:false,disabled:false,type:'number',children:[],textContent:'',append(...v){this.children.push(...v);},replaceChildren(){this.children=[];},removeAttribute(){}});return elements.get(id);};
 const settings={answerLengthChars:480,presentation:{},answerSelection:{mode:'FIXED',modelId:'fixture-b'}};
 const host={NovaFocus:{createProjection:()=>({update(){},visibility(){},isActive:()=>false,dispose(){}}),receiptSender:()=>()=>{}},fetch:()=>new Promise(resolve=>catalog.push(resolve))};
 const calls=[];
 const controls=mount({host,document:{getElementById:element,createElement:()=>({append(){}}),addEventListener(){},removeEventListener(){}},client:{focusRequest(route){calls.push(route);return Promise.resolve({settingsVersion:1,settings});}}});
 const choice=()=>element('nf-answer-model').children.find(row=>row.value==='fixture-b');
 const complete=async rows=>{catalog.at(-1)({ok:true,json:async()=>rows});await flush();};
 const reload=async rows=>{await element('nf-reload').onclick();await complete(rows);};
 try{
  controls.update({assistId:'a',epoch:1,ready:true,connection:'READY',focusProducer:true});await flush();
  await complete([{id:'fixture-a',provider:'synthetic',modelId:'fixture-a',selectable:true},{id:'fixture-b',provider:'synthetic',modelId:'fixture-b',selectable:true}]);
  await reload([{id:'fixture-a',provider:'synthetic',modelId:'fixture-a',selectable:true},{id:'fixture-b',provider:'synthetic',modelId:'fixture-b',selectable:false,reason:'unsupported_endpoint'}]);
  assert.equal(element('nf-answer-model').value,'fixture-b');assert.equal(element('nf-answer-length').value,480);
  assert.match(choice().textContent,/현재 선택 불가/);assert.doesNotMatch(choice().textContent,/미확인/);assert.equal(choice().disabled,true);
  assert.match(element('nf-model-status').textContent,/현재 선택 불가/);
  element('nf-answer-model').value='fixture-a';element('nf-answer-model').onchange();
  assert.doesNotMatch(element('nf-model-status').textContent,/현재 선택 불가/);
  await reload([{id:'fixture-a',provider:'synthetic',modelId:'fixture-a',selectable:true},{id:'fixture-b',provider:'synthetic',modelId:'fixture-b',selectable:true}]);
  assert.equal(element('nf-answer-model').value,'fixture-b');assert.equal(choice().disabled,false);
  assert.doesNotMatch(choice().textContent,/현재 선택 불가|미확인/);
  await reload([{id:'fixture-a',provider:'synthetic',modelId:'fixture-a',selectable:true}]);
  assert.equal(element('nf-answer-model').value,'fixture-b');assert.match(choice().textContent,/미확인/);assert.equal(choice().disabled,true);
  assert.match(element('nf-model-status').textContent,/미확인/);
  assert.ok(calls.every(route=>route==='settings/read'));
 }finally{controls.dispose();}
});

test('a manual retry after an unknown HTTP outcome keeps the same request identity',async()=>{
 const elements=new Map(),requests=[];let id=0;
 const element=name=>{if(!elements.has(name))elements.set(name,{value:'',textContent:'',disabled:false,append(){},removeAttribute(){},replaceChildren(){}});return elements.get(name);};
 const host={NovaFocus:{createProjection:()=>({update(){},visibility(){},isActive:()=>false,dispose(){}}),receiptSender:()=>()=>{}},crypto:{randomUUID:()=>String(++id)}};
 const row={pages:{},outbox:[]},cache={async read(){return row;},async change(scope,fn){fn(row);return row;}};
 const controls=mount({host,cache,document:{getElementById:element,removeEventListener(){},createElement:()=>({textContent:'',append(){}}),addEventListener(){}},client:{async focusRequest(route,body){
   if(route==='settings/read')return {settingsVersion:1,settings:{presentation:{}},cacheScope:'a'.repeat(64)};
   if(route==='input/status')return {accepted:true};
   requests.push({...body});if(requests.length===1)throw Error('timeout');return {};
 }}});
 controls.update({assistId:'s',epoch:1,ready:true,connection:'READY',focusProducer:true});await flush();
 element('nova-question').value='합성 질문';const submit=()=>element('nova-question-form').onsubmit({preventDefault(){}});
 await submit();assert.equal(element('nova-question').value,'합성 질문');await submit();
 assert.equal(requests[0].requestId,requests[1].requestId);assert.equal(element('nova-question').value,'');
 element('nova-question').value='합성 질문';await submit();assert.notEqual(requests[1].requestId,requests[2].requestId);controls.dispose();
});
test('manual input waits for producer scope and works without IndexedDB',async()=>{
 const elements=new Map(),requests=[];let resolveSettings;
 const element=name=>{if(!elements.has(name))elements.set(name,{value:'',textContent:'',disabled:false,append(){},removeAttribute(){},replaceChildren(){}});return elements.get(name);};
 const host={NovaFocus:{createProjection:()=>({update(){},visibility(){},isActive:()=>false,dispose(){}}),receiptSender:()=>()=>{}},crypto:{randomUUID:()=> 'r'}};
 const controls=mount({host,document:{getElementById:element,removeEventListener(){},createElement:()=>({textContent:'',append(){}}),addEventListener(){}},client:{async focusRequest(route){
   requests.push(route);if(route==='settings/read')return new Promise(resolve=>{resolveSettings=resolve;});return {};
 }}});
 controls.update({assistId:'s',epoch:1,ready:true,connection:'READY',focusProducer:true});
 element('nova-question').value='pending';await element('nova-question-form').onsubmit({preventDefault(){}});
 assert.equal(requests.includes('input'),false);
 resolveSettings({settingsVersion:1,settings:{presentation:{}},cacheScope:'a'.repeat(64)});await flush();
 await element('nova-question-form').onsubmit({preventDefault(){}});
 assert.equal(requests.includes('input'),true);
 controls.dispose();
});
test('unavailable settings stop automatic retries and retain an explicit reload action',async()=>{
 const elements=new Map();let attempts=0;
 const element=name=>{if(!elements.has(name))elements.set(name,{value:'',textContent:'',disabled:false,append(){},removeAttribute(){},replaceChildren(){}});return elements.get(name);};
 const host={NovaFocus:{createProjection:()=>({update(){},visibility(){},isActive:()=>false,dispose(){}}),receiptSender:()=>()=>{}}};
 const controls=mount({host,document:{getElementById:element,removeEventListener(){},createElement:()=>({textContent:'',append(){}}),addEventListener(){}},client:{async focusRequest(){attempts++;throw Error('unavailable');}}});
 for(let i=0;i<12;i++){controls.update({assistId:'s',epoch:1,ready:true,connection:'READY',focusProducer:true});await flush();}
 assert.equal(attempts,3);await element('nf-reload').onclick();assert.equal(attempts,4);controls.dispose();
});

test('main-model preset buttons exist next to the answer model settings',()=>{
 const html=require('node:fs').readFileSync(require('node:path').resolve(__dirname,'../../../main/resources/static/assets/display/index.html'),'utf8');
 assert.match(html,/id="nf-preset-luna"/);assert.match(html,/id="nf-preset-gemini"/);assert.match(html,/id="nf-preset-auto"/);assert.match(html,/id="nf-preset-status"/);
});
test('Luna preset selects admitted OAuth only and leaves fields intact when OAuth is unavailable',async()=>{
 const elements=new Map(),calls=[];
 const element=id=>{if(!elements.has(id))elements.set(id,{value:'',checked:false,disabled:false,type:'number',children:[],textContent:'',append(...v){this.children.push(...v);},replaceChildren(){this.children=[];},removeAttribute(){}});return elements.get(id);};
 const settings={enabled:false,wakeWord:'노바',utteranceQuietMs:1200,followupIdleMs:20000,wakeListenTimeoutMs:8000,answerLengthChars:400,quickAnswerEnabled:false,webSearchEnabled:true,presentation:{},
  answerSelection:{mode:'AUTO',modelId:null,routing:{executionTarget:'AUTO',fallbackAllowed:false,allowedFallbackIds:[]}}};
 let available=true;
 const host={NovaFocus:{createProjection:()=>({update(){},visibility(){},isActive:()=>false,dispose(){}}),receiptSender:()=>()=>{}},fetch:async()=>({ok:true,json:async()=>[{id:'llmrouter.openai-economy',endpointId:'openai-economy',provider:'synthetic',modelId:'synthetic-economy',selectable:false},{id:'chatgpt-oauth:gpt-5.6-luna',provider:'chatgpt-oauth',modelId:'gpt-5.6-luna',selectable:available},{id:'llmrouter.gemini-pro',endpointId:'gemini-pro',provider:'gemini',modelId:'gemini-3.8-flash',metadata:{googleSearchSupported:true,focusReasoningSupported:true},selectable:true}]})};
 const controls=mount({host,document:{getElementById:element,createElement:()=>({append(){}}),addEventListener(){},removeEventListener(){}},client:{async focusRequest(route,body){calls.push({route,body});if(route==='settings')settings=body.settings;return {settingsVersion:route==='settings'?2:1,settings};}}});
 try{
  controls.update({assistId:'s',epoch:1,ready:true,connection:'READY',focusProducer:true});await flush();
  element('nf-preset-luna').onclick();
  assert.equal(element('nf-answer-target').value,'API_ONLY');assert.equal(element('nf-answer-model').value,'chatgpt-oauth:gpt-5.6-luna');
  assert.equal(element('nf-web-search').value,'false');assert.match(element('nf-preset-status').textContent,/루나/);
  await element('nova-settings-form').onsubmit({preventDefault(){}});
  const saved=calls.at(-1).body.settings;
  assert.equal(saved.answerSelection.mode,'FIXED');assert.equal(saved.answerSelection.modelId,'chatgpt-oauth:gpt-5.6-luna');
  assert.equal(saved.answerSelection.routing.executionTarget,'API_ONLY');assert.equal(saved.webSearchEnabled,false);
  assert.equal(calls.filter(c=>c.route==='input').length,0);
 }finally{controls.dispose();}
 available=false;calls.length=0;
 const blocked=mount({host,document:{getElementById:element,createElement:()=>({append(){}}),addEventListener(){},removeEventListener(){}},client:{async focusRequest(){return {settingsVersion:1,settings};}}});
 try{blocked.update({assistId:'s2',epoch:1,ready:true,connection:'READY',focusProducer:true});await flush();
 const prior=[element('nf-answer-model').value,element('nf-answer-target').value,element('nf-web-search').value];
 element('nf-preset-luna').onclick();
 assert.deepEqual([element('nf-answer-model').value,element('nf-answer-target').value,element('nf-web-search').value],prior);
 assert.match(element('nf-preset-status').textContent,/선택 가능한.*없/);assert.equal(calls.length,0);
 }finally{blocked.dispose();}
});
test('Gemini preset selects the dedicated websearch route, prefers the pro route, and enables web search',async()=>{
 const elements=new Map(),calls=[];
 const element=id=>{if(!elements.has(id))elements.set(id,{value:'',checked:false,disabled:false,type:'number',children:[],textContent:'',append(...v){this.children.push(...v);},replaceChildren(){this.children=[];},removeAttribute(){}});return elements.get(id);};
 const settings={enabled:false,wakeWord:'노바',utteranceQuietMs:1200,followupIdleMs:20000,wakeListenTimeoutMs:8000,answerLengthChars:400,quickAnswerEnabled:false,webSearchEnabled:false,presentation:{},
  answerSelection:{mode:'AUTO',modelId:null,routing:{executionTarget:'AUTO',fallbackAllowed:true,allowedFallbackIds:['llmrouter.backup']}}};
 const host={NovaFocus:{createProjection:()=>({update(){},visibility(){},isActive:()=>false,dispose(){}}),receiptSender:()=>()=>{}},fetch:async()=>({ok:true,json:async()=>[{id:'llmrouter.gemini-cue',endpointId:'gemini-cue',provider:'gemini',modelId:'gemini-3.5-flash-lite',metadata:{googleSearchSupported:true,focusReasoningSupported:true},selectable:true},{id:'llmrouter.gemini-pro',endpointId:'gemini-pro',provider:'gemini',modelId:'gemini-3.8-flash',metadata:{googleSearchSupported:true,focusReasoningSupported:true},selectable:true}]})};
 const controls=mount({host,document:{getElementById:element,createElement:()=>({append(){}}),addEventListener(){},removeEventListener(){}},client:{async focusRequest(route,body){calls.push({route,body});if(route==='settings')settings=body.settings;return {settingsVersion:route==='settings'?2:1,settings};}}});
 try{
  controls.update({assistId:'s',epoch:1,ready:true,connection:'READY',focusProducer:true});await flush();
  element('nf-preset-gemini').onclick();
  assert.equal(element('nf-answer-target').value,'GEMINI_WEBSEARCH_ONLY');assert.equal(element('nf-answer-model').value,'llmrouter.gemini-pro');
  assert.equal(element('nf-web-search').value,'true');assert.match(element('nf-preset-status').textContent,/제미나이/);
  assert.equal(element('nf-answer-backup-1').disabled,true);
  await element('nova-settings-form').onsubmit({preventDefault(){}});
  const saved=calls.at(-1).body.settings;
  assert.equal(saved.answerSelection.mode,'FIXED');assert.equal(saved.answerSelection.modelId,'llmrouter.gemini-pro');
  assert.equal(saved.answerSelection.routing.executionTarget,'GEMINI_WEBSEARCH_ONLY');
  assert.equal(saved.answerSelection.routing.fallbackAllowed,true);assert.deepEqual(saved.answerSelection.routing.allowedFallbackIds,['llmrouter.backup']);
  assert.equal(saved.webSearchEnabled,true);
 }finally{controls.dispose();}
});
test('auto preset restores server AUTO while an unavailable Luna preset retains the selection',async()=>{
 const elements=new Map(),calls=[];
 const element=id=>{if(!elements.has(id))elements.set(id,{value:'',checked:false,disabled:false,type:'number',children:[],textContent:'',append(...v){this.children.push(...v);},replaceChildren(){this.children=[];},removeAttribute(){}});return elements.get(id);};
 const settings={enabled:false,wakeWord:'노바',utteranceQuietMs:1200,followupIdleMs:20000,wakeListenTimeoutMs:8000,answerLengthChars:400,quickAnswerEnabled:false,webSearchEnabled:false,presentation:{},
  answerSelection:{mode:'AUTO',modelId:null,routing:{executionTarget:'AUTO',fallbackAllowed:false,allowedFallbackIds:[]}}};
 const host={NovaFocus:{createProjection:()=>({update(){},visibility(){},isActive:()=>false,dispose(){}}),receiptSender:()=>()=>{}},fetch:()=>new Promise(()=>{})};
 const controls=mount({host,document:{getElementById:element,createElement:()=>({append(){}}),addEventListener(){},removeEventListener(){}},client:{async focusRequest(route,body){calls.push({route,body});if(route==='settings')settings=body.settings;return {settingsVersion:route==='settings'?2:1,settings};}}});
 try{
  controls.update({assistId:'s',epoch:1,ready:true,connection:'READY',focusProducer:true});await flush();
  element('nf-preset-luna').onclick();
  assert.equal(element('nf-answer-target').value,'AUTO');assert.equal(element('nf-answer-model').value,'');
  assert.match(element('nf-preset-status').textContent,/선택 가능한.*없/);
  element('nf-preset-auto').onclick();
  assert.equal(element('nf-answer-target').value,'AUTO');assert.equal(element('nf-answer-model').value,'');
  assert.match(element('nf-preset-status').textContent,/자동/);
  await element('nova-settings-form').onsubmit({preventDefault(){}});
  const saved=calls.at(-1).body.settings;
  assert.equal(saved.answerSelection.mode,'AUTO');assert.equal(saved.answerSelection.modelId,null);
  assert.equal(saved.answerSelection.routing.executionTarget,'AUTO');assert.equal(saved.webSearchEnabled,false);
 }finally{controls.dispose();}
});


test('late Focus input response cannot replace a newer epoch or fallback banner',async()=>{
 const id='12345678-1234-4234-8234-123456789abc',timers=new Map();let n=0,epoch=1,complete;
 const current={active:true,phase:'ANSWER_READY',serverInstanceId:'boot',activationId:'new',turnId:'new-turn',stateVersion:1,answerVersion:1,draftText:'',questionText:'',answerText:'normal',idleRemainingMs:0,renderTarget:'fold',isFallback:false};
 const snapshot=()=>({assistId:id,epoch,ready:true,version:1,caption:null,card:null,captionTtlMs:0,cardTtlMs:0,audioAvailable:false,audioState:'READY',hintsEnabled:false,role:'STANDALONE',focus:current});
 const client=createClient({transcription:true,standalone:true,setTimer(fn,ms){timers.set(++n,{fn,ms});return n;},clearTimer:id=>timers.delete(id),fetchImpl:async(url)=>{
 if(url.endsWith('/focus/input'))return new Promise(resolve=>complete=()=>resolve({ok:true,json:async()=>({...current,stateVersion:99,activationId:'old',isFallback:true})}));
 return {ok:true,json:async()=>snapshot()};}});
 try{client.start();await flush();const pending=client.focusRequest('input',{requestId:'fixture',text:'synthetic'});await flush();epoch=2;await client.reconnect();complete();await assert.rejects(pending,/focus_session_stale/);assert.equal(client.state.epoch,2);assert.equal(client.state.focus.isFallback,false);}
 finally{client.dispose();}
});

test('answer instruction preset fills textarea, edits store CUSTOM, paint restores saved values',async()=>{
 const elements=new Map(),calls=[];
 const element=id=>{if(!elements.has(id))elements.set(id,{value:'',checked:false,disabled:false,type:'number',textContent:'',append(){},replaceChildren(){},removeAttribute(){}});return elements.get(id);};
 let settings={enabled:false,wakeWord:'노바',utteranceQuietMs:1200,followupIdleMs:20000,wakeListenTimeoutMs:8000,answerLengthChars:400,quickAnswerEnabled:false,presentation:{},answerPreset:'INTERVIEW',answerInstruction:'저장된 지침'};
 const host={NovaFocus:{createProjection:()=>({update(){},visibility(){},isActive:()=>false,dispose(){}}),receiptSender:()=>()=>{}}};
 const controls=mount({host,document:{getElementById:element,createElement:()=>({append(){}}),addEventListener(){},removeEventListener(){}},client:{async focusRequest(route,body){calls.push({route,body});if(route==='settings')settings=body.settings;return {settingsVersion:route==='settings'?2:1,settings};}}});
 try{
  controls.update({assistId:'s',epoch:1,ready:true,connection:'READY',focusProducer:true});await flush();
  assert.equal(element('nf-answer-preset').value,'INTERVIEW');assert.equal(element('nf-answer-instruction').value,'저장된 지침');
  element('nf-answer-preset').value='GENERAL';element('nf-answer-preset').onchange();
  assert.equal(element('nf-answer-instruction').value,'');
  element('nf-answer-preset').value='INTERVIEW';element('nf-answer-preset').onchange();
  assert.equal(element('nf-answer-instruction').value.includes('면접 중인 사용자'),true);
  element('nf-answer-instruction').value='고친 지침\n두 번째 줄';element('nf-answer-instruction').oninput();
  assert.equal(element('nf-answer-preset').value,'CUSTOM');
  assert.match(element('nf-answer-instruction-count').textContent,/^\d+\/1200$/);
  await element('nova-settings-form').onsubmit({preventDefault(){}});
  assert.equal(calls.at(-1).route,'settings');
  assert.equal(calls.at(-1).body.settings.answerPreset,'CUSTOM');
  assert.equal(calls.at(-1).body.settings.answerInstruction,'고친 지침\n두 번째 줄');
  element('nf-answer-instruction-reset').onclick();await element('nova-settings-form').onsubmit({preventDefault(){}});
  assert.equal(calls.at(-1).body.settings.answerPreset,'GENERAL');assert.equal(calls.at(-1).body.settings.answerInstruction,'');
 }finally{controls.dispose();}
});

test('night aliases and paragraph scripts survive save and controls reload without auto examples',async()=>{
 const f=cameraControlsFixture();try{await f.ready();assert.equal(f.element('nf-camera-aliases').value,'');
 f.element('nf-camera-aliases').value='alias-one\nalias-two';f.element('nf-luna-scripts').value='Title | paragraph one\n\nparagraph two\n\nSecond | last';await f.save();
 const saved=f.calls.filter(x=>x.route==='settings').at(-1).body.settings;assert.deepEqual(saved.cameraAliases,['alias-one','alias-two']);assert.equal(saved.cameraWakeWord,'\uB370\uBE48');assert.equal(saved.lunaScripts.length,2);assert.ok(saved.lunaScripts[0].text.includes('paragraph one\n\nparagraph two'));
 await f.ready();assert.equal(f.element('nf-camera-aliases').value,'alias-one\nalias-two');f.element('nf-camera-aliases').value='';await f.save();assert.deepEqual(f.calls.filter(x=>x.route==='settings').at(-1).body.settings.cameraAliases,[]);
 }finally{f.controls.dispose();}
});

test('camera phrase settings reject empty entries duplicates collisions and bounds before save',async()=>{
 for(const text of ['photo\n\nscan','photo\nPHOTO','caf\u00e9\ncafe\u0301','Camera','Wake','Exit','Luna','x'.repeat(17),'a\nb\nc\nd\ne\nf\ng\nh\ni','ph\toto']){
  const f=settingsMemoryFixture(),ui=f.open();try{
   await ui.ready();ui.edit('nf-camera-aliases',text);await ui.save();
   assert.equal(ui.calls.filter(c=>c.route==='settings').length,0,'invalid phrase list must stay local');
   assert.equal(ui.element('nf-camera-aliases').value,text,'invalid draft must remain editable');
   assert.ok(ui.element('nf-status').textContent.length>0);
  }finally{ui.dispose();}
 }
});

test('camera phrase settings normalize save restore edit clear and preserve legacy single command',async()=>{
 const seed=settingsMemorySeed();delete seed.cameraAliases;delete seed.cameraWakeWord;
 const f=settingsMemoryFixture(seed),ui=f.open();let reopened;
 try{
  await ui.ready();assert.equal(ui.element('nf-camera-wake').value,'\uB370\uBE48');assert.equal(ui.element('nf-camera-aliases').value,'');
  ui.edit('nf-camera-aliases','  photo helper  \ncafe\u0301');await ui.save();
  assert.deepEqual(f.server.settings.cameraAliases,['photo helper','caf\u00e9']);assert.equal(f.server.settings.cameraWakeWord,'\uB370\uBE48');
  ui.dispose();reopened=f.open();await reopened.ready();assert.equal(reopened.element('nf-camera-aliases').value,'photo helper\ncaf\u00e9');
  reopened.edit('nf-camera-aliases','scan helper');await reopened.save();assert.deepEqual(f.server.settings.cameraAliases,['scan helper']);
  reopened.edit('nf-camera-aliases','  \n ');await reopened.save();assert.deepEqual(f.server.settings.cameraAliases,[]);
  assert.equal(f.server.settings.cameraWakeWord,'\uB370\uBE48');assert.equal(f.server.settings.snapshot.cameraAllowed,false);
 }finally{ui.dispose();reopened?.dispose();}
});

test('camera phrase settings Add button accepts second and third aliases and restores them',async()=>{
 const f=settingsMemoryFixture(),ui=f.open();let reopened;
 try{
  await ui.ready();assert.equal(typeof ui.element('nf-camera-alias-add').onclick,'function');
  for(const phrase of ['photo helper','scan helper','lens helper']){
   ui.element('nf-camera-alias-new').value=phrase;ui.element('nf-camera-alias-add').onclick();
  }
  assert.equal(ui.element('nf-camera-aliases').value,'photo helper\nscan helper\nlens helper');await ui.save();
  assert.deepEqual(f.server.settings.cameraAliases,['photo helper','scan helper','lens helper']);
  ui.dispose();reopened=f.open();await reopened.ready();assert.equal(reopened.element('nf-camera-aliases').value,'photo helper\nscan helper\nlens helper');
 }finally{ui.dispose();reopened?.dispose();}
});

test('sequential quiet settings preserve a legacy value until explicitly changed',async()=>{
 const f=settingsMemoryFixture(),ui=f.open();try{
  await ui.ready();const quiet=ui.element('nf-quiet');
  assert.equal(quiet.tagName,'SELECT');assert.equal(quiet.value,'1300');
  assert.deepEqual(quiet.options.map(o=>o.value),['1300','3000','4000','5000']);
  ui.edit('nf-answer-length','320');await ui.save();assert.equal(f.server.settings.utteranceQuietMs,1300);
 }finally{ui.dispose();}
});

test('sequential quiet settings save and restore 3 4 5 seconds with photo and aliases intact',async()=>{
 for(const auto of [false,true])for(const ms of [3000,4000,5000]){
  const seed=settingsMemorySeed();seed.snapshot={enabled:auto,source:'FOLD_REAR',cameraAllowed:true};seed.cameraAliases=['photo helper','scan helper'];
  const f=settingsMemoryFixture(seed),ui=f.open();let fresh;
  try{
   await ui.ready();ui.edit('nf-quiet',String(ms),'change');await ui.save();
   assert.equal(f.server.settings.utteranceQuietMs,ms);assert.deepEqual(f.server.settings.snapshot,seed.snapshot);assert.deepEqual(f.server.settings.cameraAliases,seed.cameraAliases);
   ui.dispose();fresh=f.open();await fresh.ready();assert.equal(fresh.element('nf-quiet').value,String(ms));
   assert.deepEqual(fresh.element('nf-quiet').options.map(o=>o.value),['3000','4000','5000']);
  }finally{ui.dispose();fresh?.dispose();}
 }
});

test('sequential quiet settings reject edited values outside 3 to 5 seconds before request',async()=>{
 for(const bad of ['','2500','5001','4000.5']){
  const f=settingsMemoryFixture(),ui=f.open();try{
   await ui.ready();ui.edit('nf-quiet',bad,'change');await ui.save();
   assert.equal(ui.calls.filter(c=>c.route==='settings').length,0);assert.equal(f.server.settings.utteranceQuietMs,1300);
  }finally{ui.dispose();}
 }
});

function exactGeminiChoice(patch={}){
 return {id:'llmrouter.gemini-pro',endpointId:'gemini-pro',provider:'gemini',modelId:'gemini-3.8-flash',
  status:'configured',selectable:true,reason:'',metadata:{googleSearchSupported:true,focusReasoningSupported:true},...patch};
}
test('Gemini cue and pro aliases expose canonical model names and IDs through save and fresh DOM reads',async()=>{
 const rows=[exactGeminiChoice({displayName:'Pro'}),exactGeminiChoice({id:'llmrouter.gemini-cue',endpointId:'gemini-cue',modelId:'gemini-3.5-flash-lite',displayName:'Cue'})];
 const seed=settingsMemorySeed();seed.answerSelection={mode:'FIXED',modelId:'llmrouter.gemini-pro',routing:{executionTarget:'API_ONLY',fallbackAllowed:false,allowedFallbackIds:[]}};
 const f=settingsMemoryFixture(seed,undefined,async()=>({ok:true,json:async()=>rows}));let p=f.open();
 try{
  for(const [id,name,actual] of [['llmrouter.gemini-pro','Gemini 3.8 Flash','gemini-3.8-flash'],['llmrouter.gemini-cue','Gemini 3.5 Flash-Lite','gemini-3.5-flash-lite']]){
   await p.ready();const option=p.element('nf-answer-model').options.find(value=>value.value===id);
   assert.ok(option&&!option.disabled);assert.equal(option.textContent,name+' · '+actual);
   p.edit('nf-answer-model',id,'change');assert.ok(p.element('nf-model-status').textContent.includes(name));assert.ok(p.element('nf-model-status').textContent.includes(actual));
   await p.save();assert.equal(f.server.settings.answerSelection.modelId,id);assert.equal(f.server.settings.answerSelection.routing.fallbackAllowed,false);
   p.dispose();p=f.open();await p.ready();assert.equal(p.element('nf-answer-model').value,id);assert.equal(p.element('nf-answer-model').options.find(value=>value.value===id).textContent,name+' · '+actual);
  }
 }finally{p.dispose();}
});
test('exact Gemini 3.8 options require a real model ID and usable name and survive save and fresh settings read',async()=>{
 const seed=settingsMemorySeed();seed.answerSelection.modelId='llmrouter.gemini-pro';
 const rows=[exactGeminiChoice(),
  exactGeminiChoice({id:'llmrouter.blank-name',endpointId:'blank-name',displayName:'  '}),
  exactGeminiChoice({id:'llmrouter.blank-model',endpointId:'blank-model',modelId:''}),
  exactGeminiChoice({id:'llmrouter.wrong-alias',endpointId:'different-route'}),
  exactGeminiChoice({id:'llmrouter.disabled',endpointId:'disabled',selectable:false,reason:'route_disabled'}),
  exactGeminiChoice({id:'llmrouter.unavailable',endpointId:'unavailable',status:'unavailable'}),
  exactGeminiChoice({id:'catalog:gemini:gemini-3.8-flash',endpointId:'unconfigured'}),
  ...['a','b','c'].map(value=>({id:'fixture-backup-'+value,provider:'synthetic',modelId:'fixture-backup-'+value,status:'configured',selectable:true}))];
 const f=settingsMemoryFixture(seed,undefined,async()=>({ok:true,json:async()=>rows}));let p=f.open();
 try{
  await p.ready();const choices=p.element('nf-answer-model').options.filter(row=>row.value&&!row.disabled);
  assert.deepEqual(choices.map(row=>row.value),['llmrouter.gemini-pro','fixture-backup-a','fixture-backup-b','fixture-backup-c']);
  assert.match(choices[0].textContent,/gemini-3\.8-flash/);assert.ok(choices.every(row=>row.textContent.trim()));
  p.edit('nf-answer-model','llmrouter.gemini-pro','change');await p.save();
  assert.equal(f.server.settings.answerSelection.modelId,'llmrouter.gemini-pro');
  assert.equal(f.server.settings.reasoningPreset,'DEEP');assert.deepEqual(f.server.settings.answerSelection.routing,seed.answerSelection.routing);
  p.dispose();p=f.open();await p.ready();
  assert.equal(p.element('nf-answer-model').value,'llmrouter.gemini-pro');
  assert.equal(p.element('nf-reasoning').value,'DEEP');
 }finally{p.dispose();}
});
test('Gemini preset chooses the exact 3.8 actual model instead of an older version sharing the pro alias',async()=>{
 const seed=settingsMemorySeed();seed.answerSelection={mode:'AUTO',modelId:null,routing:{executionTarget:'AUTO',fallbackAllowed:true,allowedFallbackIds:['fixture-backup-a']}};
 const rows=[exactGeminiChoice({modelId:'gemini-2.5-pro'}),exactGeminiChoice({id:'llmrouter.gemini-v38',endpointId:'gemini-v38'}),
  {id:'fixture-backup-a',provider:'synthetic',modelId:'fixture-backup-a',selectable:true}];
 const f=settingsMemoryFixture(seed,undefined,async()=>({ok:true,json:async()=>rows}));let p=f.open();
 try{
  await p.ready();p.element('nf-preset-gemini').onclick();
  assert.equal(p.element('nf-answer-model').value,'llmrouter.gemini-v38');
  assert.equal(p.element('nf-answer-target').value,'GEMINI_WEBSEARCH_ONLY');
  assert.equal(p.element('nf-reasoning').value,'DEEP');await p.save();
  assert.equal(f.server.settings.answerSelection.modelId,'llmrouter.gemini-v38');
  assert.equal(f.server.settings.answerSelection.routing.fallbackAllowed,true);
  assert.deepEqual(f.server.settings.answerSelection.routing.allowedFallbackIds,['fixture-backup-a']);
  p.dispose();p=f.open();await p.ready();
  assert.equal(p.element('nf-answer-model').value,'llmrouter.gemini-v38');
  assert.equal(p.element('nf-answer-target').value,'GEMINI_WEBSEARCH_ONLY');
  assert.equal(p.element('nf-reasoning').value,'DEEP');
 }finally{p.dispose();}
});
test('late settings and model catalogs keep an unavailable dirty original ID and expose its reason without replacement',async()=>{
 const seed=settingsMemorySeed();seed.answerSelection.modelId='llmrouter.gemini-pro';
 let readCount=0,releaseRead;const catalog=[];
 const f=settingsMemoryFixture(seed,(_call,response)=>++readCount===2?new Promise(resolve=>releaseRead=()=>resolve(response)):response,
  ()=>new Promise(resolve=>catalog.push(resolve)));
 const p=f.open();
 try{
  await p.ready();assert.equal(p.element('nf-answer-model').value,'llmrouter.gemini-pro');
  p.edit('nf-answer-model','llmrouter.gemini-pro','change');
  f.server.settings.answerSelection.modelId='fixture-main';const reading=p.reload();await flush();releaseRead();await reading;
  assert.equal(p.element('nf-answer-model').value,'llmrouter.gemini-pro');
  let selected=p.element('nf-answer-model').options.find(row=>row.value==='llmrouter.gemini-pro');
  assert.equal(selected.disabled,true);assert.match(selected.textContent,/llmrouter\.gemini-pro/);assert.match(selected.textContent,/catalog_model_missing/);
  catalog[0]({ok:true,json:async()=>[{id:'fixture-main',provider:'synthetic',modelId:'fixture-main',selectable:true}]});await flush();
  assert.equal(p.element('nf-answer-model').value,'llmrouter.gemini-pro');
  catalog[1]({ok:true,json:async()=>[exactGeminiChoice({selectable:false,reason:'route_disabled'})]});await flush();
  selected=p.element('nf-answer-model').options.find(row=>row.value==='llmrouter.gemini-pro');
  assert.equal(selected.disabled,true);assert.match(selected.textContent,/route_disabled/);
  assert.equal(p.element('nf-answer-model').value,'llmrouter.gemini-pro');assert.equal(p.element('nf-reasoning').value,'DEEP');
  await p.save();assert.equal(f.server.settings.answerSelection.modelId,'llmrouter.gemini-pro');
 }finally{p.dispose();}
});

test('watch profile joins a single snapshot command with source watch on claim and result',async()=>{
 const f=cameraControlsFixture(false,{profile:'single-any'});try{
  await f.ready();f.controls.update(f.command());await flush();
  const claims=f.calls.filter(x=>x.route==='snapshot/claim');assert.equal(claims.length,1);
  assert.equal(claims[0].body.source,'watch');assert.equal(claims[0].body.captureId,'capture-a');
  assert.equal(f.captures.length,1);assert.equal(f.captureOptions[0].cameraProfile,'single-any');
  f.captures[0]({ok:true,base64:'V0FUQ0g=',mimeType:'image/jpeg'});await flush();
  const uploads=f.calls.filter(x=>x.route==='snapshot/result');assert.equal(uploads.length,1);
  assert.equal(uploads[0].body.source,'watch');assert.equal(uploads[0].body.imageBase64,'V0FUQ0g=');
 }finally{f.controls.dispose();}
});

test('watch joins a multi-source command only while its own source slot is open',async()=>{
 for(const [sources,claimedSources,join]of[
  [['phone','watch'],['phone'],true],
  [['phone','watch'],[],true],
  [['phone','watch'],['phone','watch'],false],
  [['phone'],['phone'],false],
 ]){const f=cameraControlsFixture(false,{profile:'single-any'});try{
  await f.ready();
  f.controls.update(f.command('camera_wake','cap-'+join,{sources,claimedSources}));await flush();
  const claims=f.calls.filter(x=>x.route==='snapshot/claim');
  assert.equal(claims.length,join?1:0,JSON.stringify({sources,claimedSources}));
  if(join){
   assert.equal(claims[0].body.source,'watch');assert.equal(f.captures.length,1);
   f.captures[0]({ok:true,base64:'Vw==',mimeType:'image/jpeg'});await flush();
   assert.equal(f.calls.filter(x=>x.route==='snapshot/result').length,1);
   assert.equal(f.calls.filter(x=>x.route==='snapshot/result')[0].body.source,'watch');
  }else{
   assert.equal(f.captures.length,0);
   assert.equal(f.calls.filter(x=>x.route==='snapshot/result').length,0);
  }
 }finally{f.controls.dispose();}}
});

test('watch claim denial, join or null replies never start a capture',async()=>{
 for(const claimReply of[{claimed:true,granted:false},{claimed:false},null]){const f=cameraControlsFixture(false,{profile:'single-any',claimReply});try{
  await f.ready();f.controls.update(f.command());await flush();
  assert.equal(f.calls.filter(x=>x.route==='snapshot/claim').length,1,JSON.stringify(claimReply));
  assert.equal(f.captures.length,0);assert.equal(f.calls.filter(x=>x.route==='snapshot/result').length,0);
 }finally{f.controls.dispose();}}
});

test('owner or epoch replacement while the watch claim is in flight fences the granted reply',async()=>{
 for(const boundary of['owner','epoch']){const f=cameraControlsFixture(false,{profile:'single-any',holdClaim:true});try{
  await f.ready();f.controls.update(f.command());await flush();
  assert.equal(f.claimResolvers.length,1);const stops=f.stops;
  f.controls.update({assistId:boundary==='owner'?'other-owner':'camera-fixture',epoch:boundary==='epoch'?2:1,ready:true,connection:'READY',focusProducer:true});
  assert.equal(f.stops,stops+1);
  f.claimResolvers[0]({claimed:true,granted:true});await flush();
  assert.equal(f.captures.length,0,boundary);assert.equal(f.calls.filter(x=>x.route==='snapshot/result').length,0,boundary);
  assert.equal(f.calls.filter(x=>x.route==='snapshot/claim').length,1);
 }finally{f.controls.dispose();}}
});

test('dispose during a watch capture stops the snapshotter once and drops the late image',async()=>{
 const f=cameraControlsFixture(false,{profile:'single-any'});try{
  await f.ready();f.controls.update(f.command());await flush();assert.equal(f.captures.length,1);
  const stops=f.stops;f.controls.dispose();assert.equal(f.stops,stops+1);
  f.captures[0]({ok:true,base64:'TEFURQ==',mimeType:'image/jpeg'});await flush();
  assert.equal(f.stops,stops+1);assert.equal(f.calls.filter(x=>x.route==='snapshot/result').length,0);
 }finally{f.controls.dispose();}
});

test('repeating the same captureId command does not claim or capture twice',async()=>{
 const f=cameraControlsFixture(false,{profile:'single-any'});try{
  await f.ready();const c=f.command('camera_wake','cap-repeat',{sources:['phone','watch'],claimedSources:['phone']});
  f.controls.update(c);await flush();
  f.controls.update(c);f.controls.update({...c,focusControl:{...c.focusControl}});await flush();
  assert.equal(f.calls.filter(x=>x.route==='snapshot/claim').length,1);assert.equal(f.captures.length,1);
 }finally{f.controls.dispose();}
});

test('dual-source watch command bounds the capture wait to the shared slot timeout',async()=>{
 const f=cameraControlsFixture(false,{profile:'single-any'});try{
  await f.ready();
  f.controls.update(f.command('camera_wake','cap-dual',{sources:['phone','watch'],claimedSources:['phone']}));await flush();
  assert.equal(f.captures.length,1);
  assert.ok(f.captureOptions[0].timeoutMs>0&&f.captureOptions[0].timeoutMs<=3000,'dual timeout '+f.captureOptions[0].timeoutMs);
  f.captures[0]({ok:true,base64:'RA==',mimeType:'image/jpeg'});await flush();
  f.controls.update(f.command('camera_wake','cap-solo'));await flush();
  assert.equal(f.captures.length,2);assert.ok(f.captureOptions[1].timeoutMs>3000,'solo timeout '+f.captureOptions[1].timeoutMs);
  f.captures[1]({ok:true,base64:'Uw==',mimeType:'image/jpeg'});await flush();
  assert.equal(f.calls.filter(x=>x.route==='snapshot/result').length,2);
 }finally{f.controls.dispose();}
});

// p1-camera-app-fake-photo-integration: joined offline chain. One fake photo
// passes the real controls claim/capture/result path, then the real
// createProjection+flow paints the fake model answer and the real
// receiptSender POSTs the render receipt — once per actual lens mode.
test('a fake photo keeps one requestId/captureId/source chain through claim, fake answer paint and render receipt in every lens mode',async()=>{
 const NovaFocus=require('../../../main/resources/static/assets/display/display-focus.js');
 const {MODES}=require('../../../main/resources/static/assets/display/display-lens.js');
 assert.deepEqual(MODES,['SCENE','TEXT','TRANSLATE','OBJECT','ASK']);
 const photo='R0FLRV9QSE9UT19KT0lORURfMQ==',ticket='9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08';
 for(const lensMode of MODES){
  const frames=new Map(),timers=new Map(),posts=[];let raf=0,seq=0,now=0;
  const hostExtra={requestAnimationFrame(fn){frames.set(++raf,fn);return raf;},cancelAnimationFrame(id){frames.delete(id);},
   setTimeout(fn,ms){timers.set(++seq,{fn,ms});return seq;},clearTimeout(id){timers.delete(id);},AbortController,
   fetch:async(url,opts)=>{posts.push({url,opts});return {ok:true,status:200};}};
  const f=cameraControlsFixture(false,{focusModule:NovaFocus,hostExtra});
  try{
   await f.ready();
   const command=f.command('camera_wake','joined-capture');command.focusControl.requestId='joined-request';
   f.controls.update(command);await flush();await flush();
   const claims=f.calls.filter(x=>x.route==='snapshot/claim');assert.equal(claims.length,1,lensMode);
   assert.deepEqual([claims[0].body.requestId,claims[0].body.captureId,claims[0].body.source],['joined-request','joined-capture','phone'],lensMode);
   assert.equal(f.captures.length,1,lensMode);
   f.captures[0]({ok:true,base64:photo,mimeType:'image/png'});await flush();await flush();
   const uploads=f.calls.filter(x=>x.route==='snapshot/result');assert.equal(uploads.length,1,lensMode);
   assert.deepEqual([uploads[0].body.requestId,uploads[0].body.captureId,uploads[0].body.source],['joined-request','joined-capture','phone'],lensMode);
   assert.equal(uploads[0].body.imageBase64,photo,lensMode);
   const view={active:true,phase:'ANSWER_READY',serverInstanceId:'srv-joined',activationId:'act-joined',turnId:'turn-joined-capture',
    stateVersion:1,answerVersion:1,draftText:'',questionText:'joined photo question',answerText:lensMode+' 가짜 모델 답변.',
    idleRemainingMs:0,renderTarget:'fold',renderReceiptTicket:ticket};
   const focused={assistId:'camera-fixture',epoch:1,ready:true,connection:'READY',focusProducer:true,focus:view};
   f.controls.update(focused);
   for(let t=0;t<12000&&frames.size;t+=20){now+=20;const batch=[...frames.values()];frames.clear();batch.forEach(fn=>fn(now));if(t%400===0)await flush();}
   f.controls.update(focused);await flush();await flush();
   const painted=f.element('nova-fold-answer').children.map(row=>row.textContent).join('');
   assert.equal(painted,view.answerText,lensMode);
   const receipts=posts.filter(p=>p.url==='/api/assist/display/focus/rendered').map(p=>JSON.parse(p.opts.body));
   assert.deepEqual(receipts.map(r=>r.event),['first_visible','presentation_done'],lensMode);
   for(const r of receipts){
    assert.equal(r.turnId,'turn-joined-capture',lensMode);assert.equal(r.serverInstanceId,'srv-joined',lensMode);
    assert.equal(r.activationId,'act-joined',lensMode);assert.equal(r.answerVersion,1,lensMode);assert.equal(r.renderReceiptTicket,ticket,lensMode);
   }
  }finally{f.controls.dispose();}
 }
});


test('reconnect generation stale upload never retries the retired image',async()=>{
 const view={assistId:'12345678-1234-4234-8234-123456789abc',epoch:1,ready:true,version:1,
  caption:null,card:null,captionTtlMs:0,cardTtlMs:0,audioAvailable:false,audioState:'READY',role:'STANDALONE',
  focusProducer:true,focus:{active:true,serverInstanceId:'runtime-fixture',activationId:'focus-1',stateVersion:1}};
 const settings={enabled:true,wakeWord:'Wake',cameraWakeWord:'Camera',utteranceQuietMs:1200,followupIdleMs:20000,
  wakeListenTimeoutMs:8000,answerLengthChars:400,presentation:{},snapshot:{enabled:false,source:'FOLD_REAR',cameraAllowed:true}};
 const response=value=>({ok:true,json:async()=>value});
 const uploads=[];let f,holdBootstrap=false,finishBootstrap,finishUpload,reconnecting;
 const client=createClient({transcription:true,standalone:true,uuid:()=>view.assistId,setTimer:()=>1,clearTimer(){},
  onChange:state=>f?.controls.update(state),fetchImpl:async(url,init)=>{
   if(url.endsWith('/focus/settings/read'))return response({settingsVersion:1,settings});
   if(url.endsWith('/focus/snapshot/claim'))return response({claimed:true,granted:true});
   if(url.endsWith('/focus/snapshot/result')){
    uploads.push({body:JSON.parse(init.body),signal:init.signal});
    if(uploads.length===1)return new Promise(resolve=>finishUpload=resolve);
    return response({accepted:true,duplicate:true});
   }
   if(holdBootstrap)return new Promise(resolve=>finishBootstrap=resolve);
   return response(view);
  }});
 f=cameraControlsFixture(false,{client,state:view});
 try{
  client.start();await flush();assert.equal(client.state.ready,true);assert.equal(client.state.focus.active,true);await f.ready();f.controls.update(f.command());await flush();
  assert.equal(f.captures.length,1,'one granted capture');
  f.captures[0]({ok:true,base64:'QUJD',mimeType:'image/jpeg'});await flush();
  assert.equal(uploads.length,1,'first upload is in flight');const stops=f.stops;
  holdBootstrap=true;reconnecting=client.reconnect({preserveSession:true});await flush();
  assert.equal(typeof finishBootstrap,'function','reconnect bootstrap is pending');
  assert.equal(client.state.connection,'PAUSED');assert.equal(f.stops,stops,'same owner/epoch does not cancel capture job');
  finishUpload(response({accepted:true,duplicate:false}));await flush();await flush();
  assert.equal(uploads.length,1,'focus_session_stale is terminal, not a lost network acknowledgement');
  assert.equal(f.element('nova-snapshot-status').dataset.snapshotAccepted,undefined,'retired response cannot notify observers');
 }finally{
  f.controls.dispose();holdBootstrap=false;finishUpload?.(response({accepted:true,duplicate:false}));
  finishBootstrap?.(response(view));await reconnecting?.catch(()=>{});client.dispose();
 }
});


test('camera upload keeps one retry for network or 5xx and none for 4xx',async()=>{
 for(const status of [0,503,403]){
  const uploads=[];const client={focusRequest:async(route,body)=>{
   if(route==='snapshot/claim')return {claimed:true,granted:true};
   if(route==='snapshot/result'){
    uploads.push(body);
    if(uploads.length===1){const error=Error(status?'display_http':'network_failure');if(status)error.status=status;throw error;}
    return {accepted:true,duplicate:true};
   }
   return {settingsVersion:1,settings:{enabled:true,snapshot:{enabled:false,source:'FOLD_REAR',cameraAllowed:true}}};
  }};
  const f=cameraControlsFixture(false,{client});
  try{await f.ready();f.controls.update(f.command());await flush();assert.equal(f.captures.length,1);
   f.captures[0]({ok:true,base64:'QUJD',mimeType:'image/jpeg'});await flush();await flush();
   assert.equal(uploads.length,status===403?1:2,'bounded retry status '+status);
   if(uploads.length===2)assert.deepEqual(uploads[1],uploads[0],'same image and request identity');
   assert.equal(f.captures.length,1,'retry cannot recapture');
  }finally{f.controls.dispose();}
 }
});


test('focus model failure close reasons use mapped Korean labels, unknown codes still fall back',()=>{
 const {CLOSE_REASONS,closeReasonText}=require('../../../main/resources/static/assets/display/display-focus.js');
 for(const code of ['focus_model_unavailable','focus_model_request_invalid','focus_model_provider_not_configured'])assert.ok(Object.prototype.hasOwnProperty.call(CLOSE_REASONS,code),'missing CLOSE_REASONS label: '+code);
 assert.equal(closeReasonText('focus_model_unavailable'),'선택한 답변 모델을 지금 쓸 수 없어요. 노바 설정에서 모델을 다시 골라 주세요.');
 assert.equal(closeReasonText('focus_model_request_invalid'),'모델 요청이 올바르지 않아 답을 만들지 못했어요. 잠시 후 다시 질문해 주세요.');
 assert.equal(closeReasonText('focus_model_provider_not_configured'),'답변 모델 제공자가 설정되지 않았어요. 노바 설정을 확인해 주세요.');
 assert.equal(closeReasonText('focus_model_unmapped_extra'),'요청을 완료하지 못했습니다. 잠시 후 다시 말씀해 주세요.');
});


test('fold fallback banner maps fixed_model_unselectable to a Korean label, tolerating absent originalError',()=>{
 // judge15 V: FIXED 저장 모델 선택 불가 → primaryModel 1회 대체 후 대체 체인 성공 시
 // ModelOutcome.originalError=null(JsonInclude NON_NULL로 생략)이고 fallbackReasonCode만 내려온다.
 const NovaFocus=require('../../../main/resources/static/assets/display/display-focus.js');
 assert.ok(Object.prototype.hasOwnProperty.call(NovaFocus.FALLBACK_REASONS,'fixed_model_unselectable'),'missing FALLBACK_REASONS label');
 const view={active:true,phase:'ANSWER_READY',serverInstanceId:'srv-fb',activationId:'act-fb',turnId:'turn-fb',
  stateVersion:1,answerVersion:1,draftText:'',questionText:'질문',answerText:'대체 모델의 답변입니다.',idleRemainingMs:0,
  renderTarget:'fold',isFallback:true,requestedModel:'llmrouter.saved-model',effectiveModel:'chatgpt-oauth:gpt-5.6-luna',
  fallbackReasonCode:'fixed_model_unselectable'};
 assert.doesNotThrow(()=>NovaFocus.decode(view),'decode must accept absent originalError');
 const el=(tag='div')=>{const n={tagName:tag.toUpperCase(),hidden:false,textContent:'',children:[],dataset:{},style:{},
  clientHeight:0,scrollHeight:0,ownerDocument:null,
  append(...rows){this.children.push(...rows);},appendChild(row){this.children.push(row);return row;},
  replaceChildren(...rows){this.children=[...rows];},setAttribute(k,v){this[k]=v;},remove(){}};
  Object.defineProperty(n,'lastElementChild',{get(){return n.children[n.children.length-1];}});
  Object.defineProperty(n,'firstElementChild',{get(){return n.children[0];}});return n;};
 const doc={hidden:false,createElement:tag=>{const n=el(tag);n.ownerDocument=doc;return n;}};
 const panel=el(),status=el(),answer=el(),question=el(),draft=el();answer.ownerDocument=doc;
 const proj=NovaFocus.createProjection({host:{},document:doc,target:'fold',panel,status,draft,question,answer,
  requestFrame:()=>1,cancelFrame(){},fitsLine:()=>true});
 try{
  assert.equal(proj.update(view),true,'fallback view must render, not contract-error');
  const banner=panel.children[0];assert.ok(banner,'fallback status element');
  assert.ok(!/fixed_model_unselectable/.test(banner.textContent),'raw token must not render');
  assert.ok(/저장된 모델을 지금 선택할 수 없음/.test(banner.textContent),'Korean label expected');
 }finally{proj.dispose();}
});
