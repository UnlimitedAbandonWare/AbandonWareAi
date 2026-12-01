const {test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const {createLensReceiver}=require('../../../main/resources/static/assets/display/meta/receiver.js');
const flush=()=>new Promise(setImmediate),grant={token:'a'.repeat(64)};
function fixtureToken(value){return value.token;}
const token=fixtureToken(grant);
test('lens reader sends preview only when explicitly true',async()=>{
 for(const preview of [undefined,false,true]){
  const requests=[],r=createLensReceiver({token,preview,host:{AbortController},setTimer:()=>1,clearTimer(){},
   fetchImpl:async(url,options)=>{requests.push(JSON.parse(options.body));return {ok:true,json:async()=>({conversation:'',hint:''})};}});
  await r.poll();r.dispose();assert.deepEqual(requests,[preview===true?{token,preview:true}:{token}]);
 }
});
function domNode(tag='div'){
  return {nodeType:1,tagName:String(tag).toUpperCase(),dataset:{},childNodes:[],get textContent(){return this.childNodes.map(child=>child.textContent||'').join('');},set textContent(value){this.replaceChildren();if(value!=null&&String(value))this.append(String(value));},get value(){return this._value??'';},set value(value){this._value=String(value??'');},checked:false,children:[],attributes:{},hidden:false,disabled:false,files:[],style:{setProperty(name,value){this[name]=value;}},clientWidth:320,src:'about:blank',open:false,
  classList:{toggle(){}},setAttribute(name,value){this.attributes[name]=String(value);},removeAttribute(key){delete this[key];},focus(){},add(){},addEventListener(event,fn){this[event]=fn;},dispatchEvent(event){this['on'+event.type]?.(event);this[event.type]?.(event);return true;},append(...values){for(const value of values){const child=value&&typeof value==='object'?value:{nodeType:3,textContent:String(value),parentNode:null};if(child.parentNode)child.parentNode.removeChild(child);this.childNodes.push(child);if(child.nodeType===1)this.children.push(child);child.parentNode=this;}},
  appendChild(child){if(!child||typeof child!=='object')throw new TypeError('appendChild requires a node');this.append(child);return child;},
  removeChild(child){const index=this.childNodes.indexOf(child);if(index<0)throw new Error('NotFoundError');this.childNodes.splice(index,1);const elementIndex=this.children.indexOf(child);if(elementIndex>=0)this.children.splice(elementIndex,1);child.parentNode=null;return child;},
  replaceChildren(...children){for(const child of this.childNodes)child.parentNode=null;this.children=[];this.childNodes=[];this.append(...children);},getClientRects:()=>[]};
}
function lensPage(preview,documentOverrides={}){
 const requests=[],notes=[],receipts=[],nodes={transcript:domNode('p'),hint:domNode('p'),status:domNode('p'),'nova-focus':domNode('section')};
 const host={document:{hidden:false,getElementById:id=>nodes[id]||null,querySelector:()=>null,createElement:tag=>domNode(tag),addEventListener(){},...documentOverrides},location:{search:'',hash:'#view='+token+(preview?'&preview=1':'')},URLSearchParams,AbortController,
  setTimeout:()=>1,clearTimeout(){},addEventListener(){},console:{debug(...args){notes.push(args);}},
  NovaFocus:{receiptSender(){return (...args)=>receipts.push(args);},createProjection(options){options.receipt({event:'first_visible'});return {update:()=>false};}},
  async fetch(url,options){requests.push({url,body:JSON.parse(options.body)});return {ok:true,json:async()=>({conversation:'',hint:''})};}};
 host.AwxDisplayBoot={createId:()=>token.slice(0,32),note(){},fail(reason){throw new Error('lens fixture initialization failed: '+reason);}};
 host.window=host;vm.runInNewContext(fs.readFileSync('main/resources/static/assets/display/meta/receiver.js','utf8'),host);assert.ok(host.DisplayReceiver.current,'lens receiver initialization must complete');return {requests,notes,receipts};
}
test('view preview hash reaches reader and disables presentation receipts and diagnostics',async()=>{
 const p=lensPage(true);await flush();assert.equal(p.requests.length,1);assert.deepEqual(p.requests[0].body,{token,preview:true});assert.equal(p.receipts.length,0);assert.equal(p.notes.length,0);
 const ordinary=lensPage(false);await flush();assert.deepEqual(ordinary.requests[0].body,{token});assert.equal(ordinary.receipts.length,1);
});
function foldPage(saved={token,expiresAt:Date.now()+43200000},search='',{localSettings=null,lensEcho=null,lensReply=null,createElement=domNode}={}){
 const nodes=new Map(),handlers={},lensCalls=[],relayCalls=[],hintCalls=[],storageWrites=[];let change,restores=0;
 const node=()=>domNode();
 const get=id=>{if(!nodes.has(id))nodes.set(id,node());return nodes.get(id);};
 const client={state:{connection:'PREPARING',role:'DISPLAY',ready:false},storedLensLink:()=>saved,
  lensLink:async()=>{restores++;return saved;},start(){change(this.state);},dispose(){},pause(){},reconnect(){},acknowledge:async()=>{},
  lensSettings:async(patch,reset)=>{const request={patch:JSON.parse(JSON.stringify(patch)),reset};lensCalls.push(request);return lensReply?lensReply(request,lensCalls.length):{testStatus:{lensDisplay:lensEcho}};},
  relaySettings:async(enabled,segment)=>{relayCalls.push({enabled,segment});},hints:async(enabled)=>{hintCalls.push(enabled);}};
 const host={DisplayCore:{},DisplayConversate:{createClient(opts){change=opts.onChange;return client;}},DisplayVoice:{createCapture:()=>({state:{},isActive:()=>false,stop(){}})},location:{href:'https://example.test/assets/display/index.html',search},addEventListener(event,fn){handlers[event]=fn;}};
 const context={window:host,location:host.location,document:{body:{hasAttribute:()=>false},getElementById:get,createElement,addEventListener(){},visibilityState:'visible'},navigator:{},localStorage:{getItem:key=>key.startsWith('awx.display.settings.')&&localSettings?JSON.stringify(localSettings):null,setItem(key,value){storageWrites.push({key,value:JSON.parse(value)});}},
  URL,URLSearchParams,crypto:{randomUUID:()=> 'a'.repeat(32)},setTimeout:()=>1,clearTimeout(){},requestAnimationFrame:fn=>fn()};
 vm.runInNewContext(fs.readFileSync('main/resources/static/assets/display/app.js','utf8'),context);
 assert.equal(typeof get('lens-preview-open').onclick,'function','Fold initialization must install preview controls');
 return {get,handlers,lensCalls,relayCalls,hintCalls,storageWrites,get restores(){return restores;},ready(patch={}){Object.assign(client.state,{connection:'READY',ready:true,assistId:'fixture',epoch:1},patch);change(client.state);}};
}
test('Fold saved preview starts blank, scales the actual iframe, and stops on close or collapse',async()=>{
 const p=foldPage();p.ready();await flush();assert.equal(p.restores,0);assert.equal(p.get('lens-preview-frame').src,'about:blank');
 p.get('lens-preview-open').onclick();assert.match(p.get('lens-preview-frame').src,/#view=[a-f0-9]{64}&preview=1$/);assert.equal(p.get('lens-preview-note').textContent,'안경 화면 · …'+token.slice(-6));
 for(const width of [320,840]){p.get('lens-preview-viewport').clientWidth=width;p.handlers.resize();assert.equal(p.get('lens-preview-viewport').style.height,Math.min(600,width)+'px');assert.equal(p.get('lens-preview-frame').style.transform,'scale('+Math.min(1,width/600)+')');}
 p.get('lens-preview-close').onclick();assert.equal(p.get('lens-preview-frame').src,'about:blank');
 p.get('lens-preview-open').onclick();p.get('lens-preview').open=false;p.get('lens-preview').toggle();assert.equal(p.get('lens-preview-frame').src,'about:blank');assert.equal(p.restores,0);
});
test('Fold accepts pasted view URLs or exact tokens and never embeds their supplied origin',()=>{
 const p=foldPage(null);p.get('lens-preview-open').onclick();assert.equal(p.get('lens-preview-note').textContent,'먼저 안경 연결 주소 만들기를 누르세요');
 for(const input of [token,'https://other.example/meta/index.html#view='+token]){p.get('lens-preview-address').value=input;p.get('lens-preview-open').onclick();assert.equal(new URL(p.get('lens-preview-frame').src).origin,'https://example.test');assert.equal(p.get('lens-preview-address').value,'');}
 for(const input of ['bad',token.toUpperCase(),'https://other.example/#view=bad']){p.get('lens-preview-address').value=input;p.get('lens-preview-open').onclick();assert.equal(p.get('lens-preview-frame').src,'about:blank');}
});
test('Fold explicit test channel opens a preview URL while view renderer remains read only',()=>{
 const p=foldPage(null,'?mode=phone-test&clientRole=test&channel=synthetic-preview');p.get('lens-preview-open').onclick();
 const url=new URL(p.get('lens-preview-frame').src);assert.equal(url.searchParams.get('preview'),'1');assert.equal(url.searchParams.get('channel'),'synthetic-preview');
});

function lensPrefs(overrides={}){
 return {transcriptFontPx:26,hintFontPx:26,transcriptMaxLines:4,hintPageLines:11,transcriptTtlMs:20000,hintTtlMs:20000,autoPageMs:5000,
  triggerQuietMs:2500,cueCooldownMs:10000,forceAfterMs:180000,hintTargetChars:1000,historyEnabled:true,historyWindowMs:0,historyMaxChars:0,historyMaxTokens:0,topicResetEnabled:true,...overrides};
}
function lensReady(prefs,scope='fixture-scope'){
 return {role:'STANDALONE',hintsEnabled:false,testStatus:{lensDisplay:prefs,lensSettingsScope:scope,relay:{eventOwner:'THIS DEVICE',enabled:true,segmentSeconds:0}}};
}
test('Fold restores the derived preset label from the four saved numeric fields and round trips preset echoes',async()=>{
 for(const [label,transcriptFontPx,hintFontPx,transcriptMaxLines,hintPageLines] of [['DEFAULT',26,26,4,11],['READ_EASY',30,30,8,8],['DENSE',22,22,8,13]]){
  const prefs=lensPrefs({transcriptFontPx,hintFontPx,transcriptMaxLines,hintPageLines}),p=foldPage(null,'?mode=phone-test',{lensEcho:prefs});
  p.ready(lensReady(prefs));assert.equal(p.get('ld-preset').value,label);assert.equal(p.lensCalls.length,0);
  p.get('ld-preset').value=label;await p.get('ld-preset-apply').onclick();
  assert.deepEqual(p.lensCalls,[{patch:{preset:label},reset:false}]);assert.equal(p.get('ld-preset').value,label);
  const reopened=foldPage(null,'?mode=phone-test');reopened.ready(lensReady(prefs));assert.equal(reopened.get('ld-preset').value,label);
 }
 for(const prefs of [lensPrefs({transcriptFontPx:28,hintPageLines:10}),lensPrefs({transcriptFontPx:undefined})]){
  const p=foldPage(null,'?mode=phone-test');p.get('ld-preset').value='DENSE';p.ready(lensReady(prefs));
  assert.equal(p.get('ld-preset').value,'');assert.equal(p.lensCalls.length,0);
 }
});
test('Fold hydrates saved false zero empty values and upper bounds without replaying legacy lens preferences',async()=>{
 const prefs=lensPrefs({transcriptFontPx:36,hintFontPx:36,transcriptMaxLines:8,hintPageLines:13,transcriptTtlMs:100000,hintTtlMs:100000,autoPageMs:0,
  triggerQuietMs:30000,cueCooldownMs:120000,forceAfterMs:600000,hintTargetChars:1100,historyEnabled:false,historyWindowMs:0,historyMaxChars:0,historyMaxTokens:0,topicResetEnabled:false});
 const p=foldPage(null,'?mode=phone-test',{localSettings:{device:'',sttPolicy:null,hints:false,segment:0,lensDisplay:{preset:'DENSE'}},lensEcho:prefs});
 p.get('av-phrases').children=[{}];p.ready({...lensReady(prefs),autoVoiceSettings:{modeEnabled:false,hintsEnabled:false,language:'ko',preset:'general',hintLines:9,hintChars:500,phrases:[]}});await flush();
 for(const id of ['hc-history','hc-topic','av-mode','av-hints','av-informed','av-consent','stt-fallback'])assert.equal(p.get(id).checked,false,id);
 for(const id of ['hc-window','hc-chars','hc-tokens','ld-auto-page','segment-preset','segment-custom'])assert.equal(p.get(id).value,'0',id);
 for(const id of ['input-device','stt-engine','stt-backup','ld-preset'])assert.equal(p.get(id).value,'',id);
 assert.equal(p.get('av-phrases').children.length,0);assert.equal(p.get('hints').attributes['aria-pressed'],'false');
 for(const [id,value] of [['ld-cap-font','36'],['ld-hint-font','36'],['ld-cap-lines','8'],['ld-hint-lines','13'],['ld-cap-ttl','100'],['ld-hint-ttl','100'],['ld-quiet','30'],['ld-cooldown','120'],['ld-force','600'],['ld-hint-chars','1100'],['av-lines','9'],['av-chars','500']])assert.equal(p.get(id).value,value,id);
 // app.js:212-224 재개/재시작 복원 규칙: 저장 segment 0이 서버 에코와 같으면 relay 재전송을 하지 않는다.
 assert.equal(p.lensCalls.length,0);assert.deepEqual(p.relayCalls,[]);assert.deepEqual(p.hintCalls,[]);
 await p.get('ld-apply').onclick();await p.get('hc-apply').onclick();
 // app.js:400,447,459 lensUnchanged — 수화값 그대로인 비편집 적용은 서버에 재전송하지 않는다.
 assert.deepEqual(p.lensCalls,[]);
 editLensNode(p,'ld-cap-font','30');await p.get('ld-apply').onclick();editLensNode(p,'hc-window','60');await p.get('hc-apply').onclick();
 assert.deepEqual(p.lensCalls,[{patch:{transcriptFontPx:30,hintFontPx:36,transcriptMaxLines:8,hintPageLines:13,transcriptTtlMs:100000,hintTtlMs:100000,autoPageMs:0,hintTargetChars:1100,triggerQuietMs:30000,cueCooldownMs:120000,forceAfterMs:600000},reset:false},
  {patch:{historyEnabled:false,topicResetEnabled:false,historyWindowMs:60000,historyMaxChars:0,historyMaxTokens:0},reset:false}]);
});
test('Fold replays a saved relay segment that differs from the server echo on restart restore',async()=>{
 const p=foldPage(null,'?mode=phone-test',{localSettings:{device:'',sttPolicy:null,hints:false,segment:10,lensDisplay:{preset:'DENSE'}},lensEcho:lensPrefs()});
 p.ready(lensReady(lensPrefs()));await flush();
 // app.js:212-224 재시작 복원: 에코 segmentSeconds(0)와 다른 저장 segment(10)는 한 번 재전송한다.
 assert.deepEqual(p.relayCalls,[{enabled:true,segment:10}]);assert.deepEqual(p.hintCalls,[]);
});
test('Fold preserves lens and context edits before the first status echo and resets them only on a new owner scope',()=>{
 const p=foldPage(null,'?mode=phone-test'),hint=p.get('ld-hint-font'),history=p.get('hc-history'),window=p.get('hc-window');
 hint.value='34';hint.dispatchEvent({type:'input',target:hint});history.checked=false;history.dispatchEvent({type:'change',target:history});window.value='120';window.dispatchEvent({type:'input',target:window});
 const prefs=lensPrefs({historyWindowMs:30000});p.ready(lensReady(prefs));
 assert.equal(hint.value,'34');assert.equal(history.checked,false);assert.equal(window.value,'120');assert.equal(p.get('ld-cap-font').value,'26');assert.equal(p.lensCalls.length,0);
 p.ready(lensReady(prefs,'next-owner-scope'));
 assert.equal(hint.value,'26');assert.equal(history.checked,true);assert.equal(window.value,'30');assert.equal(p.lensCalls.length,0);
});

function deferredLensReply(){let resolve,reject;const promise=new Promise((ok,fail)=>{resolve=ok;reject=fail;});return {promise,resolve,reject};}
function editLensNode(p,id,value,event='input'){
 const node=p.get(id);if(typeof value==='boolean')node.checked=value;else node.value=value;node.dispatchEvent({type:event,target:node});
}
test('Fold lens save preserves a newer edit while accepting the submitted echo for unchanged fields',async()=>{
 const pending=deferredLensReply(),accepted=lensPrefs({transcriptFontPx:28,hintFontPx:30}),latest=lensPrefs({transcriptFontPx:28,hintFontPx:34});
 const p=foldPage(null,'?mode=phone-test',{lensReply:(_request,index)=>index===1?pending.promise:{testStatus:{lensDisplay:latest}}});p.ready(lensReady(lensPrefs()));
 editLensNode(p,'ld-cap-font','28');editLensNode(p,'ld-hint-font','30');const save=p.get('ld-apply').onclick();
 editLensNode(p,'ld-hint-font','34');pending.resolve({testStatus:{lensDisplay:accepted}});await save;
 assert.equal(p.get('ld-hint-font').value,'34');assert.equal(p.get('ld-cap-font').value,'28');assert.equal(p.get('ld-hint-font-range').value,'34');
 assert.equal(p.lensCalls[0].patch.hintFontPx,30);assert.equal(p.lensCalls[0].patch.transcriptFontPx,28);assert.equal(p.lensCalls.length,1);
 await p.get('ld-apply').onclick();assert.equal(p.lensCalls[1].patch.hintFontPx,34);assert.equal(p.get('ld-hint-font').value,'34');assert.equal(p.get('error').textContent,'');
});
test('Fold context save preserves checkbox and numeric edits made while its previous save is pending',async()=>{
 const pending=deferredLensReply(),accepted=lensPrefs({historyEnabled:false,historyWindowMs:60000}),latest=lensPrefs({historyEnabled:true,historyWindowMs:120000});
 const p=foldPage(null,'?mode=phone-test',{lensReply:(_request,index)=>index===1?pending.promise:{testStatus:{lensDisplay:latest}}});p.ready(lensReady(lensPrefs({historyWindowMs:30000})));
 editLensNode(p,'hc-history',false,'change');editLensNode(p,'hc-window','60');const save=p.get('hc-apply').onclick();
 editLensNode(p,'hc-history',true,'change');editLensNode(p,'hc-window','120');pending.resolve({testStatus:{lensDisplay:accepted}});await save;
 assert.equal(p.get('hc-history').checked,true);assert.equal(p.get('hc-window').value,'120');assert.equal(p.get('hc-chars').value,'0');
 assert.equal(p.lensCalls[0].patch.historyEnabled,false);assert.equal(p.lensCalls[0].patch.historyWindowMs,60000);
 await p.get('hc-apply').onclick();assert.equal(p.lensCalls[1].patch.historyEnabled,true);assert.equal(p.lensCalls[1].patch.historyWindowMs,120000);assert.equal(p.get('error').textContent,'');
});
test('Fold keeps new-scope lens and context drafts after the existing client rejects a pending old-scope save',async()=>{
 for(const button of ['ld-apply','hc-apply']){
  const pending=deferredLensReply(),p=foldPage(null,'?mode=phone-test',{lensReply:()=>pending.promise});p.ready(lensReady(lensPrefs({historyWindowMs:30000})));
  editLensNode(p,'ld-hint-font','30');editLensNode(p,'hc-history',false,'change');editLensNode(p,'hc-window','60');const save=p.get(button).onclick();
  p.ready({...lensReady(lensPrefs({hintFontPx:32,historyEnabled:true,historyWindowMs:5000}),'new-owner-scope'),assistId:'new-fixture',epoch:2});
  assert.equal(p.get('ld-hint-font').value,'32');assert.equal(p.get('hc-history').checked,true);assert.equal(p.get('hc-window').value,'5');
  editLensNode(p,'ld-hint-font','34');editLensNode(p,'hc-history',false,'change');editLensNode(p,'hc-window','120');
  // app.js:212-224 — 첫 ready 확인(confirmedAssistId) 쓰기만 선행; 거부된 구-범위 저장은 어떤 키도 쓰지 않는다.
  const writesBeforeReject=p.storageWrites.length;
  pending.reject(Error('lens_settings_stale'));await save;
  assert.equal(p.get('ld-hint-font').value,'34');assert.equal(p.get('hc-history').checked,false);assert.equal(p.get('hc-window').value,'120');
  assert.equal(p.lensCalls.length,1);assert.deepEqual(p.storageWrites,[{key:'awx.display.settings.live',value:{confirmedAssistId:'fixture'}}]);assert.equal(p.storageWrites.length,writesBeforeReject);assert.notEqual(p.get('error').textContent,'');
 }
});
test('Fold preserves an explicitly selected unsaved preset before the first status and clears it on a new owner scope',async()=>{
 const tuples={DEFAULT:[26,26,4,11],READ_EASY:[30,30,8,8],DENSE:[22,22,8,13]};
 for(const choice of ['DEFAULT','READ_EASY','DENSE','']){
  const [transcriptFontPx,hintFontPx,transcriptMaxLines,hintPageLines]=tuples[choice||'DEFAULT'],echo=lensPrefs({transcriptFontPx,hintFontPx,transcriptMaxLines,hintPageLines});
  const p=foldPage(null,'?mode=phone-test',{lensEcho:echo});editLensNode(p,'ld-preset',choice,'change');
  const server=choice==='DEFAULT'?lensPrefs({transcriptFontPx:22,hintFontPx:22,transcriptMaxLines:8,hintPageLines:13}):lensPrefs();p.ready(lensReady(server));
  assert.equal(p.get('ld-preset').value,choice);assert.equal(p.get('ld-hint-font').value,String(server.hintFontPx));assert.equal(p.lensCalls.length,0);
  if(choice){await p.get('ld-preset-apply').onclick();assert.deepEqual(p.lensCalls,[{patch:{preset:choice},reset:false}]);assert.equal(p.get('ld-preset').value,choice);assert.equal(p.get('ld-hint-font').value,String(hintFontPx));}
  else{await p.get('ld-preset-apply').onclick();assert.equal(p.lensCalls.length,0);}
  p.ready({...lensReady(lensPrefs(),'new-owner-scope'),assistId:'new-fixture',epoch:2});assert.equal(p.get('ld-preset').value,'DEFAULT');
 }
});
test('Fold preset save preserves a newer dropdown choice while displaying the numeric fields actually accepted',async()=>{
 const pending=deferredLensReply(),p=foldPage(null,'?mode=phone-test',{lensReply:()=>pending.promise});p.ready(lensReady(lensPrefs()));
 editLensNode(p,'ld-preset','READ_EASY','change');const save=p.get('ld-preset-apply').onclick();editLensNode(p,'ld-preset','DENSE','change');
 pending.resolve({testStatus:{lensDisplay:lensPrefs({transcriptFontPx:30,hintFontPx:30,transcriptMaxLines:8,hintPageLines:8})}});await save;
 assert.deepEqual(p.lensCalls,[{patch:{preset:'READ_EASY'},reset:false}]);assert.equal(p.get('ld-preset').value,'DENSE');
 assert.equal(p.get('ld-cap-font').value,'30');assert.equal(p.get('ld-hint-font').value,'30');assert.equal(p.get('ld-cap-lines').value,'8');assert.equal(p.get('ld-hint-lines').value,'8');
});
