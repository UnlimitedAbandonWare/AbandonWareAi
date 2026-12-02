#!/usr/bin/env node
// R1 = AI user-simulation bug tester for the Ray-Ban Meta Display settings screen (assets/display/app.js).
// v1.22 2026-10-18 05:50 GrokBot: +S32 context-file error feedback (app.js:289-297 background TXT picker: a non-UTF-8 TXT (CP949/EUC-KR or UTF-16 'Unicode' Notepad file) makes TextDecoder fatal :292 throw a TypeError -> reportError :71-73 shows the generic 'check connection' request_failed text instead of the context_limit 'UTF-8 TXT' message :65; the file input is cleared only on success :296, so re-picking the same fixed file fires no change event).
// v1.21 2026-10-18 05:35 GrokBot: +S31 copy-lens failure feedback (app.js:371 copy-lens runs through act() default kind 'save': a denied/missing navigator.clipboard throws a non-code message -> reportError :71-73 shows the generic 'check connection' request_failed text; a pending copy blocks a lens Apply with the 'saving' notice). openPage takes {nav} for navigator.
// v1.20 2026-10-18 05:00 GrokBot: +S30 hints toggle confirms an unreconciled session (app.js:376 stores confirmedAssistId on any hints tap even when the cached segment replay :233 failed; the next same-session reload :227-230 adopts server segment 0 and the saved segment is lost).
// v1.19 2026-10-18 04:20 GrokBot: +S29 restore chain partial failure (app.js:232-234 replays hints then segment in one await chain: a transient hints failure, e.g. 429 display_rate_limited, skips the segment replay for the whole session because settingsApplied :224 is already true).
// v1.18 2026-10-18 04:00 GrokBot: +S28 segment cache restore shape (cached segment 3 / 2.5 passes app.js:231 finite 0..60 check but DisplayRelay.java:47 + Apply :382 allow only 0 or integer 5..60 -> 400 on every new session, error shown, confirmedAssistId :232 skipped).
// v1.17 2026-10-18 02:55 GrokBot: +S27 busy gate vs Stop / non-save action (app.js:143-149 act() shared by ~25 buttons: Stop tapped during a pending lens save is dropped -> capture never stopped; busy notice text claims a save while pairing is in flight). fake capture.stop records 'captureStop'.
// v1.16 2026-10-18 01:55 GrokBot: +S26 apply in flight (double-tap ld-apply -> one POST; hc-apply tapped during a pending lens save, app.js:142 act() busy flag returns early).
// v1.15 2026-10-18 00:25 GrokBot: fake lensSettings mirrors post-Devin LensDisplayPrefs.java:250-252 StrictInteger (transcriptMaxLines/hintPageLines/hintTargetChars/historyMaxChars/historyMaxTokens fractions -> 400) + history zero-or ranges (:26-28); +S25 numeric input strictness (fraction/sign/exponent/blank/out-of-range typed into lens+context fields must be caught on the page, app.js:402-403/:437-439; valid edges save; hc-reset never touches lens settings).
// v1.14 2026-10-17 23:24 GrokBot: fake lensSettings mirrors LensDisplayPrefs.java:215 autoVoiceTrigger hintLines 3..9 / hintChars 200..500 + StrictInteger (:246-247, fractions -> 400); +S24 auto-voice number fields invalid on av-save (app.js:62 Number("")=0 posted after :256 stopAutoVoice).
// v1.13 2026-10-17 22:30 GrokBot: fake relaySettings mirrors DisplayRelay.java:47 (0 or 5..60, NaN->null->int 0 via Jackson); +S23 custom segment empty/invalid -> silently continuous (app.js:370 Number('')=0). +S22 STT apply before ready (app.js:100-104 local-only else-branch shows 'saved', then ready hydration :198/:201 adoptServerStt silently replaces it).
// v1.12 2026-10-17 22:05 GrokBot: +S21 STT draft stale capture (adoptServerStt app.js:92 sttDirty early return skips the capture cache; sttDirty sticks after a rejected apply).
// v1.11 2026-10-17 20:58 GrokBot: fake server applies autoVoiceTrigger partial patches (mirror LensDisplayPrefs.patch autoVoiceTrigger merge, version++); +S20 auto-voice unsaved draft kept (app.js:42-44 vs :248/:249); fake node.querySelector(tag) finds a direct child by tag (readAutoVoice rows); S20 typing fires input events on the field and its hosts (delegation-safe).
// v1.10 2026-10-17 20:50 GrokBot: fake reset mirrors post-S17 restoredDefaults (Devin 20:20 LensDisplayPrefs.java:89 keeps autoVoiceTrigger); S17 becomes a regression guard.
// v1.9 2026-10-17 20:20 GrokBot: +S19 STT policy cross-device (server echo canonical, app.js:189-192 hydrate gap).
// v1.8 2026-10-17 19:55 GrokBot: fake reset mirrors post-S14 LensDisplayPrefs.restoredDefaults (keeps sttPolicy, autoVoiceTrigger->defaults, LensDisplayPrefs.java:85-90); +S17 display reset keeps auto-voice phrases; +S18 strict 600x600 lens shell guard (meta/index.html:5/:13, receiver.js:221).
// v1.7 2026-10-17 19:25 GrokBot: +S16 STT apply rejected (409/offline) must not change local sttPolicy; fake 400 now mirrors post-S11 error shape.
// v1.6 2026-10-17 18:25 GrokBot: +S15 transcript keep / cue idle auto-hide (USER_PRIORITY_TRANSCRIPT_AUTOHIDE).
// v1.5 2026-10-17 18:18 GrokBot: +S14 display reset vs sttPolicy consistency (post-S4).
// v1.4 2026-10-17 17:20 GrokBot: +S11 lens range/error message, +S12 concurrent page overwrite (CAS bypass), +S13 offline save failure; fake server now mirrors LensDisplayPrefs ranges + lensSettingsVersion CAS.
// v1 2026-10-17 GrokBot. Zero deps (node:vm + fake DOM, same pattern as src/test/js/display-app-local-settings.test.cjs).
// Acts like a wearer: open settings -> change each -> save -> close -> reopen -> reload -> compare.
// Server is an in-memory stateful fake (persists across page loads like the real one). No network, no 18180 contact.
'use strict';
const fs=require('node:fs'),vm=require('node:vm'),path=require('node:path'),crypto=require('node:crypto');
const ROOT=path.resolve(__dirname,'../..');
const APP=path.join(ROOT,'main/resources/static/assets/display/app.js');
const OUT=process.argv.includes('--out')?process.argv[process.argv.indexOf('--out')+1]:__dirname;
const KEY='awx.display.settings.live';
const flush=()=>new Promise(setImmediate);
const anomalies=[],steps=[];
const log=(scenario,msg)=>steps.push(`[${scenario}] ${msg}`);
function anomaly(scenario,severity,id,expected,actual,why,evidence){anomalies.push({scenario,severity,id,expected,actual,why,evidence});log(scenario,`ANOMALY ${severity} ${id}: expected=${JSON.stringify(expected)} actual=${JSON.stringify(actual)}`);}
function check(scenario,id,expected,actual,severity,why,evidence){const ok=JSON.stringify(expected)===JSON.stringify(actual);if(!ok)anomaly(scenario,severity,id,expected,actual,why,evidence);else log(scenario,`ok ${id}=${JSON.stringify(actual)}`);return ok;}

function memoryStorage(){const data=new Map();return {data,getItem:k=>data.has(k)?data.get(k):null,setItem:(k,v)=>data.set(k,String(v)),removeItem:k=>data.delete(k),clear:()=>data.clear()};}
function node(){
 const n={tagName:'DIV',textContent:'',checked:false,disabled:false,hidden:false,children:[],dataset:{},files:[],
  style:{setProperty(name,value){this[name]=value;}},classList:{toggle(){}},attributes:{},clientWidth:320,src:'about:blank',open:false,placeholder:'',
  setAttribute(name,value){this.attributes[name]=String(value);},removeAttribute(name){delete this[name];},
  addEventListener(event,fn){this[event]=fn;},removeEventListener(){},focus(){},
  append(...rows){this.children.push(...rows);},replaceChildren(...rows){this.children=[...rows];},
  add(option){this.children.push(option);},remove(){},
  dispatchEvent(event){this['on'+event.type]?.(event);this[event.type]?.(event);return true;},
  querySelector(sel){return this.children.find(c=>c.tagName===String(sel).toUpperCase())||null;},getClientRects:()=>[]};
 Object.defineProperty(n,'value',{get(){return n._value??'';},set(v){n._value=String(v??'');}});
 Object.defineProperty(n,'options',{get:()=>n.children.filter(row=>row.tagName==='OPTION')});
 return n;
}
class Option{constructor(text,value){this.tagName='OPTION';this.textContent=text;this.value=String(value??'');}}

const LENS_DEFAULTS={transcriptFontPx:26,hintFontPx:26,transcriptMaxLines:4,hintPageLines:11,transcriptTtlMs:20000,hintTtlMs:20000,autoPageMs:5000,
 triggerQuietMs:2500,cueCooldownMs:10000,forceAfterMs:180000,hintTargetChars:1000,historyEnabled:true,topicResetEnabled:true,historyWindowMs:0,historyMaxChars:0,historyMaxTokens:0};
const AV_DEFAULTS={modeEnabled:false,hintsEnabled:true,phrases:[],language:'ko',hintLines:3,hintChars:200,preset:'general'}; // LensDisplayPrefs.java:158
const PRESETS={DEFAULT:[26,26,4,11],READ_EASY:[30,30,8,8],DENSE:[22,22,8,13]};
// Stateful fake server: one per "account/channel"; survives page reloads.
function fakeServer(){
 const s={hintsEnabled:false,relay:{enabled:true,segmentSeconds:0,eventOwner:'THIS DEVICE'},lensDisplay:{...LENS_DEFAULTS},version:1,writes:[],autoVoice:undefined};
 s.lensSettings=(patch,reset)=>{
  // mirror LensDisplayPrefs.java:16-18/:48-51/:85 (MIN_FONT 20..36, transcriptMaxLines 1..8 (1-2 -> 3), hintPageLines 4..13); 400 reason 'invalid_lens_settings:<field>'
  // reaches the page as Error('display_http') because display-conversate.js:82 keeps only /^[a-z_]{1,64}$/ reasons.
  if(patch&&!reset)for(const [f,lo,hi] of [['transcriptFontPx',20,36],['hintFontPx',20,36],['transcriptMaxLines',1,8],['hintPageLines',4,13]])if(patch[f]!=null&&(patch[f]<lo||patch[f]>hi))throw Object.assign(Error('invalid_lens_settings'),{status:400,field:f,serverReason:'invalid_lens_settings:'+f});
  if(patch&&!reset&&patch.autoVoiceTrigger&&!patch.autoVoiceTrigger.restoreDefaults)for(const [f,lo,hi] of [['hintLines',3,9],['hintChars',200,500]]){const v=JSON.parse(JSON.stringify(patch.autoVoiceTrigger))[f];if(v!=null&&(!Number.isInteger(v)||v<lo||v>hi))throw Object.assign(Error('invalid_lens_settings'),{status:400,field:f,serverReason:'invalid_lens_settings:autoVoiceTrigger.'+f});} // v1.14 LensDisplayPrefs.java:215/:246-247
  if(patch&&!reset){for(const f of ['transcriptMaxLines','hintPageLines','hintTargetChars','historyMaxChars','historyMaxTokens'])if(patch[f]!=null&&!Number.isInteger(patch[f]))throw Object.assign(Error('invalid_display_integer'),{status:400,field:f});
    for(const [f,lo,hi] of [['historyWindowMs',5000,300000],['historyMaxChars',200,8192],['historyMaxTokens',50,4096]])if(patch[f]!=null&&patch[f]!==0&&(patch[f]<lo||patch[f]>hi))throw Object.assign(Error('invalid_lens_settings'),{status:400,field:f});}
   s.writes.push({op:'lensSettings',patch:patch&&JSON.parse(JSON.stringify(patch)),reset});
  if(reset){const keep=s.lensDisplay.sttPolicy;s.lensDisplay={...LENS_DEFAULTS};if(keep!==undefined)s.lensDisplay.sttPolicy=keep;} // v1.10 mirror post-S17 LensDisplayPrefs.java:84-90 restoredDefaults (keeps sttPolicy AND autoVoiceTrigger; auto-voice clears only via av-reset)
  else if(patch){const p={...patch};if(p.preset&&PRESETS[p.preset]){const [a,b,c,d]=PRESETS[p.preset];Object.assign(p,{transcriptFontPx:a,hintFontPx:b,transcriptMaxLines:c,hintPageLines:d});delete p.preset;}
   if(p.restoreDefaults!==undefined)return;
   if(p.autoVoiceTrigger){const av=p.autoVoiceTrigger;s.autoVoice=av.restoreDefaults?{...AV_DEFAULTS}:{...(s.autoVoice||AV_DEFAULTS),...JSON.parse(JSON.stringify(av))};delete p.autoVoiceTrigger;s.version++;if(!Object.keys(p).length)return;s.version--;} // v1.11 auto-voice partial save
   Object.assign(s.lensDisplay,p);}
  s.version++;};
 return s;
}
// Opens the settings page = fresh module + fresh DOM sharing storage (+ server). Like close/reopen or browser reload.
function openPage(storage,server,{search='?mode=phone-test',nav={}}={}){
 const nodes=new Map(),handlers={},calls=[];
 const get=id=>{if(!nodes.has(id))nodes.set(id,node());return nodes.get(id);};
 let change=()=>{};
 const snapshotState=()=>({connection:client.state.connection,ready:client.state.ready,role:'STANDALONE',linked:false,assistId:client.state.assistId,epoch:1,
   hintsEnabled:server.hintsEnabled,testStatus:{relay:{...server.relay},lensDisplay:{...server.lensDisplay},lensSettingsScope:'owner:fixture/live',lensSettingsVersion:server.version},...(server.autoVoice?{autoVoiceSettings:JSON.parse(JSON.stringify(server.autoVoice))}:{})});
 const push=()=>{client.state=Object.assign(client.state,snapshotState());change(client.state);};
 const client={state:{connection:'PREPARING',ready:false,role:'STANDALONE',linked:false,hintsEnabled:server.hintsEnabled,testStatus:{relay:{...server.relay}}},
  storedLensLink:()=>null,lensLink:async()=>null,start(){change(client.state);},pause(){},dispose(){},
  reconnect:async()=>{},acknowledge:async()=>{},background:async()=>{},contextReset:async()=>{calls.push('contextReset');},
  setAutoVoicePresentation(){},pairingCode:async()=>({code:'000000',validForMs:120000}),join:async()=>{},approve:async()=>{},unlink:async()=>{},stopAudio:async()=>{},
  hints:async e=>{calls.push({hints:e});server.writes.push({op:'hints',value:e});server.hintsEnabled=e;push();},
  relaySettings:async(enabled,segment)=>{calls.push({relay:segment});segment=JSON.parse(JSON.stringify(segment))??0;if(segment!==0&&(segment<5||segment>60))throw Object.assign(Error('invalid_segment_seconds'),{status:400});server.writes.push({op:'relay',segment});server.relay={...server.relay,enabled,segmentSeconds:segment};push();},
  lensSettings:async(patch,reset)=>{calls.push({lens:patch,reset});
   if(server.offline)throw new TypeError('Failed to fetch');
   // CAS like display-conversate.js:336 -> NovaFocusHistoryService.java:158 (expected version = current client state, which pushes keep fresh)
   const exp=client.state.testStatus?.lensSettingsVersion;if(Number.isSafeInteger(exp)&&exp!==server.version)throw Object.assign(Error('lens_settings_conflict'),{status:409});
   server.lensSettings(patch,reset);push();return {testStatus:{lensDisplay:{...server.lensDisplay}}};}};
 const capture={state:{phase:'OFF'},isActive:()=>false,start:async()=>true,stop(){calls.push('captureStop');},finish:async()=>{},reconnect:async()=>{},resume:async()=>{},setFocusActive(){},deviceChanged:async()=>{}};
 const host={DisplayCore:{paginate:t=>[t]},DisplayConversate:{createClient(opts){change=opts.onChange||(()=>{});return client;}},
  DisplayVoice:{createCapture:()=>capture},NovaFocusControls:{mount:()=>({update(){},active:()=>false,close:async()=>{}})},
  location:{href:'https://example.test/assets/display/index.html'+search,search},addEventListener(event,fn){handlers[event]=fn;}};
 const errors=[];
 const context={window:host,location:host.location,console:{log(){},warn(){},error:(...a)=>errors.push(a.map(String).join(' '))},
  document:{body:{hasAttribute:()=>false},getElementById:get,createElement:tag=>{const el=node();el.tagName=String(tag).toUpperCase();return el;},addEventListener(){},visibilityState:'visible'},
  navigator:nav,localStorage:storage,sessionStorage:memoryStorage(),URL,URLSearchParams,crypto:{randomUUID:()=>'abcdefab-0000-4000-8000-abcdefabcdef'},
  setTimeout:()=>1,clearTimeout(){},requestAnimationFrame:fn=>fn(),Option,TextDecoder};
 vm.runInNewContext(fs.readFileSync(APP,'utf8'),context);
 return {get,client,calls,errors,sync(){push();},
  async ready(assistId='fixture-assist'){client.state.connection='READY';client.state.ready=true;client.state.assistId=assistId;push();await flush();await flush();},
  stored(){const raw=storage.getItem(KEY);return raw?JSON.parse(raw):{};},
  uiLens(){return {font:get('ld-cap-font').value,hint:get('ld-hint-font').value,lines:get('ld-cap-lines').value,hintLines:get('ld-hint-lines').value,preset:get('ld-preset').value,
   history:get('hc-history').checked,topic:get('hc-topic').checked,window:get('hc-window').value,chars:get('hc-chars').value,tokens:get('hc-tokens').value};}};
}
async function click(page,id){const fn=page.get(id).onclick;if(typeof fn!=='function')throw Error('no handler '+id);await fn();await flush();}

async function scenarioRoundTrip(){
 const S='S1-roundtrip';const storage=memoryStorage(),server=fakeServer();
 let p=openPage(storage,server);await p.ready();log(S,'open settings, connected');
 p.get('stt-engine').value='soniox';p.get('stt-engine').onchange();p.get('stt-fallback').checked=true;p.get('stt-fallback').onchange();p.get('stt-backup').value='deepgram';await click(p,'stt-apply');
 await click(p,'hints');
 p.get('segment-preset').value='custom';p.get('segment-preset').onchange();p.get('segment-custom').value='7';await click(p,'segment-apply');
 p.get('input-device').value='mic-42';p.get('input-device').onchange();
 for(const [id,v] of [['ld-cap-font','30'],['ld-hint-font','28'],['ld-cap-lines','6'],['ld-hint-lines','9'],['ld-hint-chars','800']]){p.get(id).value=v;p.get(id).input?.();}
 await click(p,'ld-apply');
 p.get('hc-history').checked=false;p.get('hc-history').change?.();p.get('hc-window').value='60';p.get('hc-window').input?.();p.get('hc-chars').value='500';p.get('hc-tokens').value='200';await click(p,'hc-apply');
 log(S,'saved all; server='+JSON.stringify({hints:server.hintsEnabled,seg:server.relay.segmentSeconds,lens:server.lensDisplay}));
 const want={stt:'soniox',fallback:true,backup:'deepgram',segPreset:'custom',segCustom:'7',device:'mic-42',font:'30',hint:'28',lines:'6',hintLines:'9',history:false,window:'60',chars:'500',tokens:'200'};
 for(const phase of ['reopen','reload']){
  p=openPage(storage,server);await p.ready();
  const u=p.uiLens();
  const got={stt:p.get('stt-engine').value,fallback:p.get('stt-fallback').checked,backup:p.get('stt-backup').value,segPreset:p.get('segment-preset').value,segCustom:p.get('segment-custom').value,
   device:p.get('input-device').value,font:u.font,hint:u.hint,lines:u.lines,hintLines:u.hintLines,history:u.history,window:u.window,chars:u.chars,tokens:u.tokens};
  for(const k of Object.keys(want))check(S,`${phase}.${k}`,want[k],got[k],'HIGH','value set+saved by user must reappear after '+phase,'app.js');
  if(p.errors.length)anomaly(S,'MED',phase+'.consoleErrors',[],p.errors,'page logged errors','console');
 }
 // Local cache vs server truth after ld-apply (geometry saved only server-side)
 const cache=storage.getItem(KEY)?JSON.parse(storage.getItem(KEY)).lensDisplay||{}:{};
 check(S,'localCache.lensDisplay.transcriptFontPx(after ld-apply)',30,cache.transcriptFontPx,'LOW','ld-apply (app.js:397) never calls saveSetting, while hc-apply(:409)/preset(:404) do -> local lensDisplay cache is a partial, divergent copy','app.js:397 vs :404/:409');
}
async function scenarioStaleLocalOverride(){
 const S='S2-stale-local-override';const storage=memoryStorage(),server=fakeServer();
 let p=openPage(storage,server);await p.ready();
 await click(p,'hints');p.get('segment-preset').value='10';await click(p,'segment-apply');
 log(S,'device A saved hints=true segment=10 (local+server)');
 // Another device / companion / server-side reset changes the server value while A is closed.
 server.hintsEnabled=false;server.relay.segmentSeconds=0;server.writes.push({op:'external-change',hints:false,segment:0});
 log(S,'external change on server: hints=false segment=0 (other device or reset)');
 const before=server.writes.length;
 p=openPage(storage,server);await p.ready();await flush();
 const autoWrites=server.writes.slice(before);
 check(S,'reload.autoWritesToServer',[],autoWrites,'HIGH','reopening the settings screen silently re-posts stale localStorage hints/segment over the newer server value (app.js:177-181); server echo should be authoritative like lens prefs (:182-183)','app.js:180-181');
 check(S,'reload.server.hintsEnabled',false,server.hintsEnabled,'HIGH','newer server value must not be reverted by a page reload','app.js:180');
 check(S,'reload.server.segment',0,server.relay.segmentSeconds,'HIGH','newer server value must not be reverted by a page reload','app.js:181');
}
async function scenarioReset(){
 const S='S3-reset';const storage=memoryStorage(),server=fakeServer();
 let p=openPage(storage,server);await p.ready();
 p.get('ld-preset').value='READ_EASY';p.get('ld-preset').change?.();await click(p,'ld-preset-apply');
 p.get('hc-history').checked=false;p.get('hc-history').change?.();p.get('hc-window').value='60';await click(p,'hc-apply');
 await click(p,'ld-reset');log(S,'preset READ_EASY + context saved, then reset');
 for(const phase of ['reopen','reload']){p=openPage(storage,server);await p.ready();const u=p.uiLens();
  check(S,phase+'.font',String(LENS_DEFAULTS.transcriptFontPx),u.font,'MED','after reset UI must show defaults','app.js:399');
  check(S,phase+'.history',true,u.history,'MED','after reset UI must show defaults','app.js:399');
  check(S,phase+'.localCache.lensDisplay',undefined,p.stored().lensDisplay,'LOW','reset clears local cache','app.js:399');}
}
async function scenarioNewDevice(){
 const S='S4-new-device-or-cleared-storage';const server=fakeServer();let storage=memoryStorage();
 let p=openPage(storage,server);await p.ready();
 p.get('stt-engine').value='local';p.get('stt-engine').onchange();await click(p,'stt-apply');
 p.get('input-device').value='mic-42';p.get('input-device').onchange();
 log(S,'saved stt=local, device=mic-42; now glasses webview / other browser with empty storage, same account');
 storage=memoryStorage();p=openPage(storage,server);await p.ready();
 check(S,'otherDevice.stt-engine','local',p.get('stt-engine').value,'MED','STT policy is localStorage-only (app.js:84) - never sent to server, so it is lost on another device/webview or after storage clear','app.js:77-86');
}
async function scenarioPreset(){
 const S='S5-preset-roundtrip';const storage=memoryStorage(),server=fakeServer();
 let p=openPage(storage,server);await p.ready();
 p.get('ld-preset').value='DENSE';p.get('ld-preset').change?.();await click(p,'ld-preset-apply');
 for(const phase of ['reopen','reload']){p=openPage(storage,server);await p.ready();
  check(S,phase+'.ld-preset','DENSE',p.get('ld-preset').value,'MED','preset select must show the applied preset after '+phase,'app.js:372-378');
  check(S,phase+'.font','22',p.uiLens().font,'HIGH','preset geometry must persist','app.js:400-405');}
}
async function scenarioHintsWithAutoVoice(){
 const S='S6-hints-vs-autovoice';const storage=memoryStorage(),server=fakeServer();
 let p=openPage(storage,server);await p.ready();await click(p,'hints');
 const ls=p.stored().hints;check(S,'local.hints',true,ls,'LOW','hints toggle cached','app.js:320');
 // Hints toggled twice quickly (double tap on glasses touchpad)
 await click(p,'hints');await click(p,'hints');
 check(S,'doubleToggle.server==local',p.stored().hints,server.hintsEnabled,'MED','local cache and server must agree after rapid toggles','app.js:320');
}
async function scenarioHintFontResetCache(){
 // v1.1 2026-10-17 14:25 GrokBot: other lens buttons must keep the local lensDisplay cache consistent with the server echo (like ld-apply :397 / preset :404 / hc-apply :409).
 const S='S7-hint-font-reset-cache';const storage=memoryStorage(),server=fakeServer();
 let p=openPage(storage,server);await p.ready();
 p.get('ld-hint-font').value='34';p.get('ld-hint-font').input?.();await click(p,'ld-apply');
 log(S,'hint font 34 applied; cache.hintFontPx='+JSON.stringify(p.stored().lensDisplay?.hintFontPx));
 if(typeof p.get('ld-hint-font-reset').onclick!=='function'){log(S,'no ld-hint-font-reset handler; skip');return;}
 await click(p,'ld-hint-font-reset');
 log(S,'hint font reset; server.hintFontPx='+server.lensDisplay.hintFontPx);
 check(S,'ui.ld-hint-font(after reset)','26',p.get('ld-hint-font').value,'MED','hint font reset must show 26 immediately','app.js:398');
 check(S,'localCache.lensDisplay.hintFontPx(after reset)',server.lensDisplay.hintFontPx,p.stored().lensDisplay?.hintFontPx,'LOW','ld-hint-font-reset (app.js:398) does not saveSetting -> local lensDisplay cache keeps the stale pre-reset hint font while server says 26','app.js:398 vs :397');
 for(const phase of ['reopen','reload']){p=openPage(storage,server);await p.ready();
  check(S,phase+'.ld-hint-font','26',p.get('ld-hint-font').value,'MED','reset hint font must persist after '+phase,'app.js:398');}
}
async function scenarioSegmentUiFromServer(){
 // v1.2 2026-10-17 15:25 GrokBot: segment select is hydrated only from localStorage (app.js:311); status text (:159) follows the server. Second device/webview with empty storage.
 const S='S8-segment-ui-server-truth';const server=fakeServer();
 let p=openPage(memoryStorage(),server);await p.ready();
 p.get('segment-preset').value='10';await click(p,'segment-apply');
 log(S,'device A applied segment=10; server.segmentSeconds='+server.relay.segmentSeconds);
 const before=server.writes.length;
 p=openPage(memoryStorage(),server);await p.ready();
 log(S,'device B (empty storage) segment-status text='+JSON.stringify(String(p.get('segment-status').textContent).slice(0,40)));
 check(S,'otherDevice.segment-preset','10',p.get('segment-preset').value,'MED','segment select is hydrated only from local cache (app.js:311), never from server relay.segmentSeconds, so device B shows a different value than the status line (:159); pressing Apply there silently overwrites the server value','app.js:311 vs :159');
 check(S,'otherDevice.autoWritesToServer',[],server.writes.slice(before),'HIGH','opening on a fresh device must not write anything','app.js:177-181');
}
async function scenarioRestartRestore(){
 // v1.3 2026-10-17 16:20 GrokBot: guard for the S2 fix. Server Session is in-memory with a random id (ConversateSessionService.java:111/:704),
 // so a server restart = new assistId + default hints/segment. The cached user choice must still be restored into that NEW session.
 const S='S9-restart-restore';const storage=memoryStorage();let server=fakeServer();
 let p=openPage(storage,server);await p.ready();
 await click(p,'hints');p.get('segment-preset').value='10';await click(p,'segment-apply');
 log(S,'saved hints=true segment=10; server restarts (new session id, defaults hints=false segment=0)');
 server=fakeServer();
 p=openPage(storage,server);await p.ready('99999999-0000-4000-8000-000000000009');await flush();
 check(S,'restart.server.hintsEnabled',true,server.hintsEnabled,'HIGH','cached hints must be restored into a new server session (restart survival)','app.js:184-192');
 check(S,'restart.server.segment',10,server.relay.segmentSeconds,'HIGH','cached segment must be restored into a new server session (restart survival)','app.js:184-192');
}
async function scenarioSameSessionAdopt(){
 // v1.3: same session, newer server value (other device/reset) -> client must adopt it and refresh its cache, so a later restart restores the NEWEST value.
 const S='S10-same-session-adopt-cache';const storage=memoryStorage(),server=fakeServer();
 let p=openPage(storage,server);await p.ready();
 await click(p,'hints');p.get('segment-preset').value='10';await click(p,'segment-apply');
 server.hintsEnabled=false;server.relay.segmentSeconds=0;
 p=openPage(storage,server);await p.ready();await flush();
 const st=p.stored();
 check(S,'reopen.localCache',{hints:false,segment:0},{hints:st.hints,segment:st.segment},'MED','after reopening in the same server session the local cache must follow the server echo (else the next restart replays a stale value)','app.js:184-192 vs :327/:335');
}
async function scenarioRangeValidation(){
 // v1.4: font/lines range. Server rejects out-of-range per field (LensDisplayPrefs.java:16-18,:48-51,:85 -> reason 'invalid_lens_settings:<field>'),
 // but display-conversate.js:82 keeps only /^[a-z_]{1,64}$/ reasons -> 'display_http' -> app.js:61 tells the wearer to reconnect. app.js lensVal (:365) checks digits only.
 const S='S11-lens-range-validation';const storage=memoryStorage(),server=fakeServer();
 const p=openPage(storage,server);await p.ready();
 const sent=p.calls.length;
 p.get('ld-cap-font').value='40';p.get('ld-cap-font').input?.();await click(p,'ld-apply');
 const err=String(p.get('error').textContent||'');
 log(S,'font 40 applied; error='+JSON.stringify(err.slice(0,60))+' server.font='+server.lensDisplay.transcriptFontPx);
 check(S,'server.transcriptFontPx(unchanged)',26,server.lensDisplay.transcriptFontPx,'HIGH','out-of-range font must never be stored','LensDisplayPrefs.java:48,:85');
 check(S,'errorNamesTheRange',true,/20|36|범위|크기/.test(err)&&!/다시 연결/.test(err),'MED','server reason invalid_lens_settings:transcriptFontPx is dropped (":" fails display-conversate.js:82) -> display_http -> "서버 요청이 거부됐습니다. 다시 연결해 주세요." sends the wearer to reconnect instead of naming the 20-36px range','display-conversate.js:82 + app.js:61/:64/:365');
 check(S,'clientRangeCheckBeforeSend',0,p.calls.slice(sent).filter(c=>c&&c.lens).length,'LOW','seconds (:370) and context (:402-404) are range-checked before sending, font/lines are not (index.html min=20 max=36 is not enforced by the click handler)','app.js:365 vs :370/:402-404');
 check(S,'localCache.lensDisplay(untouched)',undefined,p.stored().lensDisplay,'LOW','failed save must not touch the local cache','app.js:413');
}
async function scenarioConcurrentOverwrite(){
 // v1.4: two open settings pages (Fold6 + PC tab) in the SAME session. B saves font 30; A receives the status push.
 // app.js:172-176 re-hydrates inputs only on first sight / scope / assistId change; ld-apply sends every field (readLensPatch :371-377)
 // with expectedSettingsVersion from the push-updated state (display-conversate.js:336), so CAS (NovaFocusHistoryService.java:158) cannot catch stale inputs.
 const S='S12-concurrent-page-overwrite';const server=fakeServer();
 const a=openPage(memoryStorage(),server);await a.ready();
 const b=openPage(memoryStorage(),server);await b.ready();
 b.get('ld-cap-font').value='30';b.get('ld-cap-font').input?.();await click(b,'ld-apply');
 log(S,'page B applied font 30; server v'+server.version+' font='+server.lensDisplay.transcriptFontPx);
 a.sync();await flush();
 check(S,'pageA.ui.ld-cap-font(after push)','30',a.get('ld-cap-font').value,'MED','an open settings page keeps showing the old value after another page saved (status line :177 updates, inputs do not)','app.js:172-176');
 a.get('ld-hint-chars').value='800';a.get('ld-hint-chars').input?.();await click(a,'ld-apply');
 log(S,'page A changed only hint chars=800 and applied; server font='+server.lensDisplay.transcriptFontPx+' error='+JSON.stringify(String(a.get('error').textContent||'').slice(0,40)));
 check(S,'server.transcriptFontPx(after A apply)',30,server.lensDisplay.transcriptFontPx,'HIGH','page A silently reverts page B saved font: readLensPatch sends all fields incl. stale ones and CAS passes because expectedSettingsVersion follows pushes, not the version the inputs were hydrated from','app.js:371-377/:413 + display-conversate.js:336');
 check(S,'server.hintTargetChars',800,server.lensDisplay.hintTargetChars,'LOW','page A own change applied','app.js:413');
}
async function scenarioOfflineSaveFailure(){
 // v1.4: network drops while saving context settings (hc-apply). act() (:122) reports; nothing may be half-applied; draft kept for retry.
 const S='S13-offline-save-failure';const storage=memoryStorage(),server=fakeServer();
 let p=openPage(storage,server);await p.ready();
 const cacheBefore=JSON.stringify(p.stored());
 server.offline=true;
 p.get('hc-window').value='60';p.get('hc-window').input?.();p.get('hc-history').checked=false;p.get('hc-history').change?.();await click(p,'hc-apply');
 const err=String(p.get('error').textContent||'');log(S,'offline hc-apply; error='+JSON.stringify(err.slice(0,50)));
 check(S,'server.historyWindowMs(unchanged)',0,server.lensDisplay.historyWindowMs,'HIGH','offline save must not change the server','app.js:425');
 check(S,'localCache(unchanged)',cacheBefore,JSON.stringify(p.stored()),'MED','offline save must not write the local cache (else a later restore replays an unsaved value)','app.js:425');
 check(S,'ui.keepsDraft','60',p.get('hc-window').value,'MED','typed value must stay in the field for retry','app.js:364/:425');
 check(S,'errorShown',true,err.length>0,'MED','a failed save must be visible','app.js:122/:64');
 server.offline=false;p.sync();await flush();
 check(S,'ui.keepsDraftAfterReconnectPush','60',p.get('hc-window').value,'LOW','a status push after reconnect must not wipe the unsaved draft','app.js:172-176/:364');
 await click(p,'hc-apply');
 check(S,'retry.server.historyWindowMs',60000,server.lensDisplay.historyWindowMs,'MED','retry after reconnect saves the draft','app.js:425');
 p=openPage(storage,server);await p.ready();
 check(S,'reopen.ui.hc-window','60',p.get('hc-window').value,'MED','saved after retry -> reopen shows it','app.js:410');
}
async function scenarioDisplayResetStt(){
// v1.6 2026-10-17 18:25 GrokBot: +S15 transcript keep / cue idle auto-hide (USER_PRIORITY_TRANSCRIPT_AUTOHIDE).
// v1.5 2026-10-17 18:18 GrokBot: after S4 (sttPolicy now rides LensDisplayPrefs JSON), display '기본값 복원' (index.html:218, app.js:423 lensSettings(null,true))
 // restores LensDisplayPrefs.defaults (LensDisplayPrefs.java:34-40 -> sttPolicy null) on the server, but app.js:423 keeps the local sttPolicy + STT controls.
 const S='S14-display-reset-stt-consistency';const server=fakeServer();
 const a=openPage(memoryStorage(),server);await a.ready();
 a.get('stt-engine').value='soniox';a.get('stt-engine').onchange();a.get('stt-fallback').checked=true;a.get('stt-fallback').onchange();a.get('stt-backup').value='deepgram';await click(a,'stt-apply');
 check(S,'server.sttPolicy.engine(after stt-apply)','soniox',server.lensDisplay.sttPolicy?.engine??null,'LOW','S4 guard: STT apply persists to the owner settings blob','app.js:84-92');
 await click(a,'ld-reset');
 log(S,'page A pressed display reset; server sttPolicy='+JSON.stringify(server.lensDisplay.sttPolicy??null)+' local='+JSON.stringify(a.stored().sttPolicy??null));
 check(S,'serverEqualsLocal.sttPolicy(after ld-reset)',JSON.stringify(a.stored().sttPolicy??null),JSON.stringify(server.lensDisplay.sttPolicy??null),'MED','display reset silently clears the server STT policy while this page keeps showing and using its cached engine, so this device and every other device disagree (pick one: keep sttPolicy on display reset, or clear+rehydrate locally)','LensDisplayPrefs.java:34-40 + app.js:423 vs :79-92/:183');
 const b=openPage(memoryStorage(),server);await b.ready();
 check(S,'otherDevice.stt-engine(after A reset)',a.get('stt-engine').value,b.get('stt-engine').value,'LOW','a fresh device must show the same STT engine page A still shows','app.js:183');
}
async function scenarioTranscriptAutohide(){
 // v1.6 2026-10-17 18:25 GrokBot: USER_PRIORITY_TRANSCRIPT_AUTOHIDE (user 18:00 KST, dot Even research REPORT.md).
 // Desired: transcript stays visible/kept; ONLY AI Cue/help overlay auto-hides: visible while speaking, hidden after configured idle
 // (existing hintTtlMs used as the idle setting), reappears on next utterance; capture/memory continue (no extra requests, no stop).
 // Drives the real lens receiver (meta/receiver.js createLensReceiver) with fake clock/timers + fake poll replies. Existing settings only.
 const S='S15-transcript-keep-cue-idle-hide';
 const R=require(path.join(ROOT,'main/resources/static/assets/display/meta/receiver.js'));
 const timers=new Map();let n=0,nowMs=1000,reply={conversation:'',hint:''},calls=0;
 const rc=R.createLensReceiver({token:'a'.repeat(64),now:()=>nowMs,setTimer(fn,ms){timers.set(++n,{fn,at:nowMs+ms});return n;},clearTimer:id=>timers.delete(id),
  fetchImpl:async(url,opts)=>{calls++;return {ok:true,status:200,json:async()=>reply};}});
 const run=async(ms)=>{const end=nowMs+ms;for(;;){const due=[...timers.entries()].filter(([,t])=>t.at<=end).sort((a,b)=>a[1].at-b[1].at)[0];if(!due)break;timers.delete(due[0]);nowMs=Math.max(nowMs,due[1].at);due[1].fn();}nowMs=end;};
 const poll=async(body)=>{reply=body;await rc.poll();await flush();};
 const display={transcriptTtlMs:20000,hintTtlMs:20000};
 log(S,'settings: transcriptTtlMs=20000 hintTtlMs=20000 (defaults, used as cue idle). Speaker talks every 4s for 32s, cue req-1 shown at t=0');
 // 1) continuous speech for 32s with the same cue
 for(let t=0;t<=32000;t+=4000){await poll({conversation:'utterance '+t,hint:'Cue: ask about battery life',hintId:'req-1',display});if(t<32000)await run(4000);}
 check(S,'whileSpeaking.cueVisible@32s','Cue: ask about battery life',rc.state.hint,'HIGH','cue must stay visible while the user keeps speaking (idle timer should restart on each utterance); receiver.js:152-153 expires it hintTtlMs after FIRST show regardless of speech','receiver.js:142-153');
 check(S,'whileSpeaking.transcript@32s','utterance 32000',rc.state.conversation,'HIGH','latest transcript visible while speaking','receiver.js:159-169');
 // 2) silence: 25s idle (> hintTtlMs) then 60s more
 const callsBefore=calls;
 await run(25000);
 check(S,'idle25s.cueHidden','',rc.state.hint,'MED','cue overlay hides after configured idle','receiver.js:142');
 check(S,'idle25s.transcriptKept','utterance 32000',rc.state.conversation,'HIGH','transcript must stay visible/kept after idle; only cues auto-hide. receiver.js:158/167 clears it transcriptTtlMs after show (dot run 2fdfcd9b timerTrace at14000 empty caption)','receiver.js:158-168');
 await run(60000);
 check(S,'idle85s.transcriptKept','utterance 32000',rc.state.conversation,'HIGH','transcript still kept after long idle','receiver.js:158-168');
 // repeated identical polls during silence must not revive an expired transcript nor hide the kept one
 await poll({conversation:'utterance 32000',hint:'',display});
 check(S,'idle.samePoll.transcriptKept','utterance 32000',rc.state.conversation,'HIGH','identical poll during silence keeps transcript (currently suppressedCaptionKey hides it for good)','receiver.js:165');
 // 3) next utterance: new text + new cue id -> both visible immediately
 await poll({conversation:'next utterance',hint:'Cue: mention warranty',hintId:'req-2',display});
 check(S,'nextUtterance.transcript','next utterance',rc.state.conversation,'HIGH','next utterance shown immediately','receiver.js:166');
 check(S,'nextUtterance.cueReappears','Cue: mention warranty',rc.state.hint,'HIGH','cue overlay reappears on the next utterance','receiver.js:143-153');
 // 3b) same cue id as an earlier hidden cue + new utterance (server reused the card)
 await run(25000);
 await poll({conversation:'third utterance',hint:'Cue: mention warranty',hintId:'req-2',display});
 check(S,'nextUtterance.sameCueId.reappears','Cue: mention warranty',rc.state.hint,'LOW','if the server re-sends the same card on a new utterance, retiredHintKeys suppresses it forever (receiver.js:147) - spec says the help overlay reappears on next utterance','receiver.js:141,147');
 // 4) capture/memory continue: hiding must not add requests or stop polling
 check(S,'hide.noExtraRequests',true,calls-callsBefore<=3,'MED','auto-hide must be display-only (no stop/close/extra requests)','receiver.js');
 rc.dispose?.();
}
async function scenarioDisplayResetAutoVoice(){
 // v1.8 2026-10-17 19:55 GrokBot: Devin S14 run (19:37) found ld-reset also wipes the auto-voice trigger: restoredDefaults (LensDisplayPrefs.java:85-90) takes fresh.autoVoiceTrigger
 // = AutoVoiceTrigger.defaults() (:158, phrases=[] modeEnabled=false). Auto-voice has its own reset (app.js:250 av-reset), so a display/font reset (app.js:437) must not erase typed phrases.
 const S='S17-display-reset-keeps-autovoice';const server=fakeServer();
 server.autoVoice={...AV_DEFAULTS,phrases:[{language:'ko',text:'hey nova'}],hintLines:5};
 const a=openPage(memoryStorage(),server);await a.ready();
 await click(a,'ld-reset');
 log(S,'page A pressed display reset; server autoVoice='+JSON.stringify(server.autoVoice));
 check(S,'server.autoVoice.phrases(after ld-reset)',1,(server.autoVoice?.phrases||[]).length,'MED','display reset erases the separately saved auto-voice phrases (user-typed); only av-reset should clear them','LensDisplayPrefs.java:85-90 (fresh.autoVoiceTrigger) vs app.js:250/:437');
 check(S,'server.autoVoice.hintLines(after ld-reset)',5,server.autoVoice?.hintLines??null,'LOW','auto-voice hint lines are auto-voice settings, not display settings','LensDisplayPrefs.java:85-90');
}
async function scenarioLens600Guard(){
 // v1.8 2026-10-17 19:55 GrokBot: Ray-Ban Meta Display renders nothing unless the shell is exactly 600x600 (user 18:46 KST). Static guard for the 600-layout work (dot owner, Codex judge).
 const S='S18-lens-600x600-guard';
 const html=fs.readFileSync(path.join(ROOT,'main/resources/static/assets/display/meta/index.html'),'utf8');
 const recv=fs.readFileSync(path.join(ROOT,'main/resources/static/assets/display/meta/receiver.js'),'utf8');
 const vp=/<meta\s+name="viewport"\s+content="([^"]*)"/i.exec(html);
 check(S,'viewport.width=600,height=600',true,!!vp&&/width=600\b/.test(vp[1])&&/height=600\b/.test(vp[1]),'HIGH','lens shell viewport must stay exactly 600x600','meta/index.html:5');
 check(S,'viewport.noScale',true,!!vp&&/user-scalable=no/.test(vp[1])&&/initial-scale=1(\.0)?\b/.test(vp[1]),'MED','no zoom/scale on the lens','meta/index.html:5');
 const hb=/html\s*,\s*body\s*\{([^}]*)\}/.exec(html);
 check(S,'htmlBody.600x600.overflowHidden',true,!!hb&&/width:\s*600px/.test(hb[1])&&/height:\s*600px/.test(hb[1])&&/overflow:\s*hidden/.test(hb[1]),'HIGH','html/body must be fixed 600x600 with no overflow','meta/index.html:13');
 const pad=/body\s*\{[^}]*padding:\s*(\d+)px/.exec(html);const m=/function hintLineBudget\(display,height=(\d+)/.exec(recv);
 const expectH=pad?600-2*Number(pad[1])-2:null;
 check(S,'receiver.defaultStageHeight',expectH,m?Number(m[1]):null,'LOW','receiver fallback stage height must match 600 - body padding - stage border','receiver.js:221 vs meta/index.html:14/:23');
}
async function scenarioSttApplyRejected(){
 // v1.7 2026-10-17 19:25 GrokBot: STT apply (app.js:87-97) saves the local cache at :91 BEFORE the server POST (:93). If the POST is rejected (409 CAS conflict
 // because another device saved first, or offline), this device keeps the rejected policy in settings.sttPolicy, which capture uses (app.js:230 sttPolicy:()=>settings.sttPolicy).
 const S='S16-stt-apply-rejected';const storage=memoryStorage(),server=fakeServer();
 const a=openPage(storage,server);await a.ready();
 a.get('stt-engine').value='soniox';a.get('stt-engine').onchange();a.get('stt-fallback').checked=true;a.get('stt-fallback').onchange();a.get('stt-backup').value='deepgram';await click(a,'stt-apply');
 check(S,'server.sttPolicy.engine(after first apply)','soniox',server.lensDisplay.sttPolicy?.engine??null,'LOW','S4 guard: first STT apply persists','app.js:87-95');
 // another device saves a different policy; its push has not reached page A yet -> A's expectedSettingsVersion is stale -> 409
 server.lensSettings({sttPolicy:{engine:'deepgram',fallbackAllowed:false,allowedFallbacks:[]}},false);
 const before=JSON.stringify(a.stored().sttPolicy??null);a.get('error').textContent='';a.get('stt-status').textContent='';
 a.get('stt-engine').value='local';a.get('stt-engine').onchange();await click(a,'stt-apply');
 const err=String(a.get('error').textContent||'');log(S,'409 on stt-apply; error='+JSON.stringify(err.slice(0,60))+' local='+JSON.stringify(a.stored().sttPolicy??null)+' server='+JSON.stringify(server.lensDisplay.sttPolicy?.engine??null));
 check(S,'conflict.localCache.sttPolicy(unchanged)',before,JSON.stringify(a.stored().sttPolicy??null),'MED','a rejected STT save must not change the policy this device captures with (local cache written at :91 before the POST)','app.js:91 vs :93/:230');
 check(S,'conflict.errorShown',true,err.length>0,'MED','a rejected STT save must be visible','app.js:133/:64');
 check(S,'conflict.statusNotSaved',true,!String(a.get('stt-status').textContent||''),'LOW','status must not claim the policy was saved','app.js:96');
 check(S,'conflict.ui.keepsDraft','local',a.get('stt-engine').value,'LOW','the chosen engine stays selected for retry','app.js:87');
 // offline while connected: same ordering problem
 const b=openPage(memoryStorage(),server);await b.ready();
 const beforeB=JSON.stringify(b.stored().sttPolicy??null);server.offline=true;
 b.get('stt-engine').value='soniox';b.get('stt-engine').onchange();await click(b,'stt-apply');server.offline=false;
 log(S,'offline stt-apply on device B; local='+JSON.stringify(b.stored().sttPolicy??null)+' server='+JSON.stringify(server.lensDisplay.sttPolicy?.engine??null));
 check(S,'offline.localCache.sttPolicy(unchanged)',beforeB,JSON.stringify(b.stored().sttPolicy??null),'MED','a failed STT save while connected must not leave a local-only policy that silently diverges from the owner setting','app.js:91');
}
async function scenarioSttCrossDevice(){
 // v1.9 2026-10-17 20:20 GrokBot: app.js:90 says the server echo is the canonical STT policy for other devices, but hydration copies the server sttPolicy only when this
 // device has NO cached policy (app.js:189 settings.sttPolicy==null) and the newer-version branch (:190-192) never touches STT. Capture uses settings.sttPolicy (app.js:229).
 const S='S19-stt-policy-cross-device';const storageA=memoryStorage(),server=fakeServer();
 const a=openPage(storageA,server);await a.ready();
 a.get('stt-engine').value='soniox';a.get('stt-engine').onchange();await click(a,'stt-apply');
 const b=openPage(memoryStorage(),server);await b.ready();
 b.get('stt-engine').value='deepgram';b.get('stt-engine').onchange();await click(b,'stt-apply');
 log(S,'device B applied deepgram; server='+JSON.stringify(server.lensDisplay.sttPolicy?.engine??null)+' A.local='+JSON.stringify(a.stored().sttPolicy?.engine??null));
 a.sync();await flush();
 check(S,'livePush.A.localCache.engine(after B apply)',server.lensDisplay.sttPolicy?.engine??null,a.stored().sttPolicy?.engine??null,'LOW','an open page that receives a newer lensSettingsVersion must adopt the owner STT policy it captures with','app.js:190-192 vs :229');
 const a2=openPage(storageA,server);await a2.ready();
 check(S,'reopen.A.localCache.engine(after B apply)',server.lensDisplay.sttPolicy?.engine??null,a2.stored().sttPolicy?.engine??null,'MED','reopening device A keeps its stale cached STT engine and captures with it while the owner setting (server) says otherwise','app.js:189 (only when local null) vs :90/:229');
 check(S,'reopen.A.ui.stt-engine(after B apply)',server.lensDisplay.sttPolicy?.engine??'',a2.get('stt-engine').value,'LOW','settings screen must show the owner STT engine','app.js:85/:189');
}
async function scenarioAutoVoiceDraftKept(){
 // v1.11 2026-10-17 20:58 GrokBot: fillAutoVoice (app.js:37-45) rebuilds EVERY auto-voice control (:43) and replaceChildren() the phrase rows (:44) whenever the server
 // autoVoiceSettings JSON changes (:42). The one-field saves av-hints (:248) and av-mode off (:249) change that JSON, so a phrase the wearer typed (or added with av-add :242)
 // but has not saved via av-save (:244-246) is silently wiped. Lens fields have a draft guard (lensDirty/acknowledgeLensDraft :185/:435); auto-voice has none.
 const S='S20-autovoice-draft-kept';const server=fakeServer();
 server.autoVoice={...AV_DEFAULTS,modeEnabled:true,phrases:[{id:'p1',language:'ko',text:'hey nova'}]};
 const a=openPage(memoryStorage(),server);await a.ready();
 const rows=()=>a.get('av-phrases').children;const texts=()=>Array.from(rows(),r=>r.children?.[1]?.value??null);
 check(S,'hydrate.phrases',['hey nova'],texts(),'LOW','saved phrase is shown on open','app.js:44');
 const type=(el,v)=>{el.value=v;for(const n of [el,a.get('av-phrases'),a.get('auto-voice-settings')]){n.dispatchEvent({type:'input',target:el,bubbles:true});n.dispatchEvent({type:'change',target:el,bubbles:true});}};
 type(rows()[0].children[1],'hey nova please');a.get('av-add').onclick();type(rows()[1].children[1],'okay glasses');
 log(S,'wearer edited phrase 1 and added phrase 2 (not saved yet); toggles hints off');
 a.get('av-hints').checked=false;await a.get('av-hints').onchange();await flush();
 log(S,'after av-hints save: server.hintsEnabled='+server.autoVoice.hintsEnabled+' ui.phrases='+JSON.stringify(texts()));
 check(S,'hintsToggle.server.hintsEnabled',false,server.autoVoice.hintsEnabled,'LOW','av-hints one-field save reaches the server','app.js:248');
 check(S,'hintsToggle.unsavedPhrasesKept',['hey nova please','okay glasses'],texts(),'MED','a one-field auto-voice save (hints toggle) wipes phrases the wearer typed but has not saved: fillAutoVoice rebuilds all rows on any echo change','app.js:42-44 vs :248');
 // another device saves auto-voice hint lines while page A still holds an unsaved phrase edit
 type(rows()[0].children[1],'draft A');
 server.lensSettings({autoVoiceTrigger:{hintLines:6}},false);a.sync();await flush();
 check(S,'livePush.unsavedPhraseKept','draft A',texts()[0]??null,'LOW','a live push from another device silently replaces an unsaved phrase edit (no draft guard like lensDirty)','app.js:42-44 vs :185');
}
async function scenarioSttDraftStaleCapture(){
 // v1.12 2026-10-17 22:05 GrokBot: S19 adoptServerStt (app.js:92) returns early while sttDirty, skipping BOTH the control refresh (correct: keep the draft) AND
 // saveSetting('sttPolicy') (wrong: capture reads settings.sttPolicy, app.js:238). sttDirty is cleared only on a successful apply (:104), so one 409/offline apply makes the
 // page ignore every later owner STT push until reload -> the wearer captures with a stale engine and nothing says so.
 const S='S21-stt-draft-stale-capture';const server=fakeServer();
 const a=openPage(memoryStorage(),server);await a.ready();
 a.get('stt-engine').value='soniox';a.get('stt-engine').onchange();await click(a,'stt-apply');
 a.get('stt-engine').value='local';a.get('stt-engine').onchange();a.get('stt-status').textContent='';
 log(S,'device A applied soniox, then picked local without applying (draft)');
 const b=openPage(memoryStorage(),server);await b.ready();
 b.get('stt-engine').value='deepgram';b.get('stt-engine').onchange();await click(b,'stt-apply');
 a.sync();await flush();
 log(S,'device B applied deepgram; server='+JSON.stringify(server.lensDisplay.sttPolicy?.engine??null)+' A.local='+JSON.stringify(a.stored().sttPolicy?.engine??null)+' A.ui='+JSON.stringify(a.get('stt-engine').value));
 check(S,'draft.livePush.captureCache.engine',server.lensDisplay.sttPolicy?.engine??null,a.stored().sttPolicy?.engine??null,'MED','with an unapplied STT draft, an owner STT change from another device is not adopted into the cache capture uses (settings.sttPolicy) -> stale engine','app.js:92 (sttDirty early return) vs :238');
 check(S,'draft.livePush.ui.keepsDraft','local',a.get('stt-engine').value,'LOW','the unapplied draft stays visible in the control','app.js:92');
 check(S,'draft.livePush.statusNotice',true,String(a.get('stt-status').textContent||'').length>0,'LOW','the wearer is not told the owner STT setting changed while a draft is pending','app.js:92');
 // rejected apply leaves sttDirty=true forever
 const c=openPage(memoryStorage(),server);await c.ready();
 server.lensSettings({sttPolicy:{engine:'auto',fallbackAllowed:false,allowedFallbacks:[]}},false);
 c.get('stt-engine').value='local';c.get('stt-engine').onchange();await click(c,'stt-apply');
 log(S,'device C stt-apply local -> 409 (stale version); C.local='+JSON.stringify(c.stored().sttPolicy?.engine??null));
 server.lensSettings({sttPolicy:{engine:'soniox',fallbackAllowed:false,allowedFallbacks:[]}},false);c.sync();await flush();
 check(S,'afterRejectedApply.livePush.captureCache.engine',server.lensDisplay.sttPolicy?.engine??null,c.stored().sttPolicy?.engine??null,'MED','after one rejected STT apply, sttDirty stays true and every later owner STT push is ignored for the capture cache until reload','app.js:95/:104 vs :92/:238');
}
async function scenarioSttApplyBeforeReady(){
 // v1.13 2026-10-17 22:30 GrokBot: pressing STT apply while the page is not ready (PREPARING/reconnecting) takes app.js:103 (local-only save, no POST) and :104 says
 // 'saved' + clears sttDirty. On ready, adoptServerStt (:92) sees a valid differing owner policy and no draft -> replaces the wearer's just-"saved" choice silently.
 // Fix-agnostic: either never claim 'saved' before ready (disable / defer note) or really sync the choice on ready.
 const S='S22-stt-apply-before-ready';const server=fakeServer();
 server.lensSettings({sttPolicy:{engine:'deepgram',fallbackAllowed:false,allowedFallbacks:[]}},false);
 const a=openPage(memoryStorage(),server);await flush();
 const writesBefore=server.writes.length;const disabledBefore=!!a.get('stt-apply').disabled;
 a.get('stt-engine').value='soniox';a.get('stt-engine').onchange();a.get('stt-status').textContent='';
 if(!disabledBefore)await click(a,'stt-apply');
 const statusPre=String(a.get('stt-status').textContent||'');const claimedSaved=/저장했습니다/.test(statusPre);
 log(S,'pre-ready apply (disabled='+disabledBefore+'): status='+JSON.stringify(statusPre.slice(0,40))+' local='+JSON.stringify(a.stored().sttPolicy?.engine??null)+' serverWrites+'+(server.writes.length-writesBefore));
 await a.ready();
 const cache=a.stored().sttPolicy?.engine??null,srv=server.lensDisplay.sttPolicy?.engine??null,ui=a.get('stt-engine').value;
 log(S,'after ready: server='+JSON.stringify(srv)+' cache='+JSON.stringify(cache)+' ui='+JSON.stringify(ui)+' status='+JSON.stringify(String(a.get('stt-status').textContent||'').slice(0,40)));
 check(S,'preReady.savedClaimHonored',true,!claimedSaved||(cache==='soniox'&&srv==='soniox'),'MED','the settings screen said the STT choice was saved before the page was ready, but it never reached the owner server and ready hydration silently replaced it','app.js:103-104 vs :92/:198');
 check(S,'afterReady.captureCache.matchesServer',srv,cache,'LOW','after ready the capture cache must equal the owner STT policy','app.js:92/:238');
 check(S,'afterReady.statusConsistent',true,!/저장했습니다/.test(String(a.get('stt-status').textContent||''))||ui==='soniox','LOW','stt-status still says saved while the control shows a different engine','app.js:104');
 check(S,'afterReady.applyEnabled',false,!!a.get('stt-apply').disabled,'LOW','stt-apply must be usable once the page is ready','app.js:96');
}
async function scenarioSegmentCustomEmpty(){
 // v1.13 2026-10-17 22:35 GrokBot: segment-apply (app.js:370) sends Number(segment-custom.value). An emptied/invalid number input has value '' -> Number('')=0 -> the
 // server accepts 0 (= continuous, DisplayRelay.java:47) -> the wearer picked "custom" but capture silently switches to continuous and status says applied.
 const S='S23-segment-custom-empty';const server=fakeServer();
 const a=openPage(memoryStorage(),server);await a.ready();
 a.get('segment-preset').value='custom';a.get('segment-preset').onchange();a.get('segment-custom').value='10';a.get('segment-custom').oninput();await click(a,'segment-apply');
 check(S,'custom10.serverSegment',10,server.relay.segmentSeconds,'LOW','guard: a valid custom segment applies','app.js:370');
 a.get('segment-custom').value='';a.get('segment-custom').oninput();a.get('error').textContent='';await click(a,'segment-apply');
 log(S,'custom emptied + apply: server segment='+server.relay.segmentSeconds+' error='+JSON.stringify(String(a.get('error').textContent||'').slice(0,40))+' stored='+JSON.stringify(a.stored().segment??null));
 check(S,'customEmpty.serverSegment(unchanged)',10,server.relay.segmentSeconds,'MED','an empty custom segment is sent as 0 and silently switches capture to continuous','app.js:370 Number("")=0 vs DisplayRelay.java:47');
 check(S,'customEmpty.userTold',true,String(a.get('error').textContent||'').length>0,'LOW','the wearer must be told the custom value is invalid','app.js:370');
}
async function scenarioAutoVoiceNumberInvalid(){
 // v1.14 2026-10-17 23:24 GrokBot: av-save (app.js:255-257) builds the patch with readAutoVoice (app.js:62) hintLines/hintChars = Number(input.value): an emptied
 // number input gives 0 and a typed fraction stays fractional. There is no client range check (unlike segment-apply :372 / lensVal :401), and when a critical
 // field (phrases/mode/language/preset) also changed, :256 stopAutoVoice() runs BEFORE the POST - so the wearer's running auto-voice is stopped and its lens
 // presentation hidden, then the server rejects 400 (LensDisplayPrefs.java:215 3..9 / 200..500, StrictInteger :246-247) and nothing is saved.
 const S='S24-autovoice-number-invalid';const server=fakeServer();
 server.autoVoice={...AV_DEFAULTS,modeEnabled:true,phrases:[{id:'p1',language:'ko',text:'hey nova'}]};
 const a=openPage(memoryStorage(),server);await a.ready();
 const shown=[];a.client.setAutoVoicePresentation=v=>shown.push(v);
 const rows=()=>a.get('av-phrases').children;
 const type=(el,v)=>{el.value=v;el.dispatchEvent({type:'input',target:el,bubbles:true});};
 check(S,'hydrate.lines','3',a.get('av-lines').value,'LOW','guard: hint lines hydrate from the server','app.js:37-50');
 type(rows()[0].children[1],'hey nova please');a.get('av-lines').value='';a.get('error').textContent='';
 const before=a.calls.length;await click(a,'av-save');
 const lensCalls=a.calls.slice(before).filter(c=>c&&c.lens!==undefined).length;
 log(S,'phrase edited + hint lines emptied + av-save: lensCalls='+lensCalls+' presentation='+JSON.stringify(shown)+' server.hintLines='+server.autoVoice.hintLines+' error='+JSON.stringify(String(a.get('error').textContent||'').slice(0,40)));
 check(S,'emptyLines.noPost',0,lensCalls,'LOW','an invalid hint-lines value should be caught on the page (like segment-custom :372) instead of round-tripping a 400','app.js:62 Number("")=0');
 check(S,'emptyLines.autoVoiceNotStopped',[],shown,'MED','an av-save that cannot succeed (invalid number field) still stops the running auto-voice and hides its lens presentation before the POST','app.js:256 stopAutoVoice before :257 POST');
 check(S,'emptyLines.serverUnchanged',3,server.autoVoice.hintLines,'LOW','guard: the server keeps the saved hint lines','LensDisplayPrefs.java:215');
 check(S,'emptyLines.userTold',true,String(a.get('error').textContent||'').length>0,'LOW','the wearer must be told the value is invalid','app.js:142/:71');
 a.get('av-lines').value='3';a.get('av-chars').value='250.5';shown.length=0;a.get('error').textContent='';
 const b2=a.calls.length;await click(a,'av-save');
 const fracCalls=a.calls.slice(b2).filter(c=>c&&c.lens!==undefined).length;
 check(S,'fractionChars.noPost',0,fracCalls,'LOW','a fractional hint-chars value is posted and rejected by the server instead of being caught on the page','app.js:62 vs LensDisplayPrefs.java:247 StrictInteger');
 check(S,'fractionChars.autoVoiceNotStopped',[],shown,'LOW','invalid number field still stops auto-voice','app.js:256');
 a.get('av-chars').value='300';a.get('error').textContent='';const b3=a.calls.length;await click(a,'av-save');
 check(S,'valid.saved',[300,'hey nova please'],[server.autoVoice.hintChars,server.autoVoice.phrases?.[0]?.text??null],'LOW','guard: a valid av-save still posts and saves','app.js:257');
}
async function scenarioNumericInputStrictness(){
 // v1.15: after LensDisplayPrefs.Patch StrictInteger (Devin 23:57), any non-integer reaching the server is a 400 that app.js reports as a generic reconnect error.
 // A wearer typing 6.5 / -5 / 3e2 / blank / out-of-range must be stopped on the page with a range message, keep the draft, and the server must stay unchanged.
 const S='S25-numeric-input-strictness';const storage=memoryStorage(),server=fakeServer();
 const p=openPage(storage,server);await p.ready();
 const RECONNECT=/\ub2e4\uc2dc \uc5f0\uacb0/;
 const type=(id,v)=>{const el=p.get(id);el.value=v;el.dispatchEvent({type:'input',target:el,bubbles:true});};
 const cases=[['ld-cap-lines','6.5','ld-apply'],['ld-hint-lines','-5','ld-apply'],['ld-hint-chars','3e2','ld-apply'],['ld-cap-font','26.0','ld-apply'],
  ['hc-chars','500.5','hc-apply'],['hc-tokens','','hc-apply'],['hc-window','4','hc-apply'],['hc-chars','8193','hc-apply'],['hc-tokens','49','hc-apply']];
 for(const [id,v,btn] of cases){
  const orig=p.get(id).value,before=JSON.stringify(server.lensDisplay),ver=server.version,sent=p.calls.length;
  type(id,v);p.get('error').textContent='';await click(p,btn);
  const posts=p.calls.slice(sent).filter(c=>c&&c.lens!==undefined).length,err=String(p.get('error').textContent||'');
  log(S,id+'='+JSON.stringify(v)+' '+btn+': posts='+posts+' error='+JSON.stringify(err.slice(0,40)));
  check(S,id+'='+v+'.noPost',0,posts,'MED','an invalid number must be caught on the page; a POST now 400s (StrictInteger/range) and the wearer gets a generic reconnect error','app.js:402-403/:437-439 vs LensDisplayPrefs.java:250-252');
  check(S,id+'='+v+'.serverUnchanged',[before,ver],[JSON.stringify(server.lensDisplay),server.version],'HIGH','an invalid value must never be stored','LensDisplayPrefs.java:58-60/:250-252');
  check(S,id+'='+v+'.userToldRange',true,err.length>0&&/[0-9]/.test(err)&&!RECONNECT.test(err),'LOW','the message should name the valid range, not send the wearer to reconnect','app.js:65/:70');
  check(S,id+'='+v+'.draftKept',v,p.get(id).value,'LOW','the typed value stays for correction','app.js:442-444');
  type(id,orig);
 }
 check(S,'localCache.untouched',undefined,p.stored().lensDisplay,'LOW','rejected inputs must not touch the local lens cache','app.js:446/:459');
 type('hc-window','0');type('hc-chars','8192');type('hc-tokens','50');p.get('error').textContent='';await click(p,'hc-apply');
 check(S,'validEdges.saved',[0,8192,50],[server.lensDisplay.historyWindowMs,server.lensDisplay.historyMaxChars,server.lensDisplay.historyMaxTokens],'LOW','guard: 0 (off) and range edges are valid and saved','app.js:437-439 + LensDisplayPrefs.java:58-60');
 check(S,'validEdges.noError','',String(p.get('error').textContent||''),'LOW','guard: valid edges raise no error','app.js:142');
 type('ld-cap-lines','8');type('ld-hint-chars','240');p.get('error').textContent='';await click(p,'ld-apply');
 check(S,'validLens.saved',[8,240],[server.lensDisplay.transcriptMaxLines,server.lensDisplay.hintTargetChars],'LOW','guard: valid integer lens values are saved','app.js:411-414');
 const snap=JSON.stringify(server.lensDisplay),sentR=p.calls.length;await click(p,'hc-reset');
 const rcalls=p.calls.slice(sentR);
 check(S,'hcReset.contextOnly',[true,0,snap],[rcalls.includes('contextReset'),rcalls.filter(c=>c&&c.lens!==undefined).length,JSON.stringify(server.lensDisplay)],'MED','"new context" must only reset conversation context, never lens/context settings','app.js:460');
}
async function scenarioApplyInFlight(){
 // v1.16: a wearer double-taps Apply on a slow link, or taps the context Apply while the lens save is still in flight (app.js:142 act() global busy flag).
 const S='S26-apply-in-flight';const storage=memoryStorage(),server=fakeServer();
 const p=openPage(storage,server);await p.ready();
 const type=(id,v)=>{const el=p.get(id);el.value=v;el.dispatchEvent({type:'input',target:el,bubbles:true});};
 const real=p.client.lensSettings;let release;const gate=()=>new Promise(r=>{release=r;});
 p.client.lensSettings=async(patch,reset)=>{await gate();return real(patch,reset);};
 type('ld-cap-lines','8');p.get('error').textContent='';
 const sent=p.calls.length,first=p.get('ld-apply').onclick(),second=p.get('ld-apply').onclick();await flush();
 const r1=release;r1&&r1();await first;await second;await flush();
 const posts=p.calls.slice(sent).filter(c=>c&&c.lens!==undefined).length;
 log(S,'double ld-apply: posts='+posts+' lines='+server.lensDisplay.transcriptMaxLines+' error='+JSON.stringify(String(p.get('error').textContent||'').slice(0,40)));
 check(S,'doubleTap.onePost',1,posts,'MED','a double tap must save once; a second POST with the stale version 409s and shows a reconnect error','app.js:142 busy guard');
 check(S,'doubleTap.saved',8,server.lensDisplay.transcriptMaxLines,'HIGH','the tapped value must be saved','app.js:447');
 check(S,'doubleTap.noError','',String(p.get('error').textContent||''),'LOW','a double tap raises no error','app.js:142');
 type('ld-cap-lines','6');type('hc-chars','500');p.get('error').textContent='';
 const sent2=p.calls.length,lens=p.get('ld-apply').onclick();await flush();
 const hcDisabled=!!p.get('hc-apply').disabled,ctx=p.get('hc-apply').onclick();await flush();
 const r2=release;r2&&r2();await lens;await ctx;await flush();
 const err=String(p.get('error').textContent||''),chars=server.lensDisplay.historyMaxChars;
 log(S,'hc-apply during ld-apply: hcDisabled='+hcDisabled+' historyMaxChars='+chars+' draft='+p.get('hc-chars').value+' error='+JSON.stringify(err.slice(0,40)));
 check(S,'otherApplyDuringSave.notSilentlyDropped',true,hcDisabled||chars===500||err.length>0,'LOW','a tap on another Apply while a save is in flight must be saved, blocked visibly, or explained - not silently ignored','app.js:142 act() returns early on busy');
 check(S,'otherApplyDuringSave.draftKept','500',p.get('hc-chars').value,'LOW','the untapped context draft stays in the field','app.js:442-444');
 p.client.lensSettings=real;
}
async function scenarioBusyGateStop(){
  // v1.17: act() busy flag is global (app.js:143-149). A wearer taps Stop while a slow lens save is pending, and taps Apply while a pairing request is pending.
  const S='S27-busy-gate-stop';const storage=memoryStorage(),server=fakeServer();
  const p=openPage(storage,server);await p.ready();
  const type=(id,v)=>{const el=p.get(id);el.value=v;el.dispatchEvent({type:'input',target:el,bubbles:true});};
  const real=p.client.lensSettings;let release;
  p.client.lensSettings=async(patch,reset)=>{await new Promise(r=>{release=r;});return real(patch,reset);};
  type('ld-cap-lines','7');p.get('error').textContent='';
  const sent=p.calls.length,lens=p.get('ld-apply').onclick();await flush();
  const stop=p.get('stop').onclick();await flush();
  const stoppedDuring=p.calls.slice(sent).includes('captureStop');
  release&&release();await lens;await stop;await flush();
  const stoppedAfter=p.calls.slice(sent).includes('captureStop');
  log(S,'stop during ld-apply: stoppedDuring='+stoppedDuring+' stoppedAfter='+stoppedAfter+' lines='+server.lensDisplay.transcriptMaxLines+' error='+JSON.stringify(String(p.get('error').textContent||'').slice(0,40)));
  check(S,'stopDuringSave.captureStopped',true,stoppedAfter,'MED','Stop (mic off) must never be dropped by the shared busy gate; a pending lens save must not keep the microphone running','app.js:143-149 act() busy return vs :373 stop handler');
  check(S,'stopDuringSave.saveStillApplied',7,server.lensDisplay.transcriptMaxLines,'LOW','the in-flight save still lands','app.js:454');
  p.client.lensSettings=real;
  const realPair=p.client.pairingCode;let releasePair;
  p.client.pairingCode=async()=>{await new Promise(r=>{releasePair=r;});return realPair();};
  type('ld-cap-lines','6');p.get('error').textContent='';
  const pair=p.get('pair').onclick();await flush();
  const ld=p.get('ld-apply').onclick();await flush();
  const errPair=String(p.get('error').textContent||'');
  releasePair&&releasePair();await pair;await ld;await flush();
  log(S,'ld-apply during pairing: error='+JSON.stringify(errPair.slice(0,40)));
  check(S,'applyDuringPair.noticeNotSaveSpecific',false,/저장 중/.test(errPair),'LOW','the busy notice must describe the real in-flight work (pairing), not claim a save is running','app.js:69 settings_busy text vs :143-149 shared act()');
  p.client.pairingCode=realPair;
}
async function scenarioSegmentCacheRestoreShape(){
  // v1.18: the restore path (app.js:231) accepts any finite cached segment 0..60, but the server (DisplayRelay.java:47) and the Apply button (app.js:382) allow only 0 or integer 5..60.
  // A legacy/corrupt cache (segment 3 or 2.5) is replayed into every NEW server session -> 400 invalid_segment_seconds -> error shown, and confirmedAssistId (:232) is never recorded, so it repeats on every reload.
  const S='S28-segment-cache-restore-shape';
  for(const bad of [3,2.5]){
    const storage=memoryStorage(),server=fakeServer();
    storage.setItem(KEY,JSON.stringify({hints:true,segment:bad}));
    const p=openPage(storage,server);await p.ready('99999999-0000-4000-8000-000000000028');await flush();await flush();
    const relayTries=p.calls.filter(c=>c&&typeof c==='object'&&'relay' in c).map(c=>c.relay);
    const err=String(p.get('error').textContent||'');const st=p.stored();
    log(S,'cached segment='+bad+' relayTries='+JSON.stringify(relayTries)+' error='+JSON.stringify(err.slice(0,40))+' confirmedAssistId='+JSON.stringify(st.confirmedAssistId||null)+' server.hints='+server.hintsEnabled);
    check(S,'seg'+bad+'.noInvalidReplay',[],relayTries,'MED','a cached segment the server rejects (only 0 or integer 5..60) must not be replayed into a new session','app.js:231 vs DisplayRelay.java:47 / app.js:382');
    check(S,'seg'+bad+'.noErrorOnOpen','',err,'MED','opening the settings screen must not show invalid_segment_seconds caused by a stale cache','app.js:231/:236 reportError');
    check(S,'seg'+bad+'.sessionConfirmed',true,!!st.confirmedAssistId,'LOW','a rejected segment replay skips confirmedAssistId (:232) so the replay+error repeats on every reload','app.js:231-232');
    check(S,'seg'+bad+'.hintsStillRestored',true,server.hintsEnabled,'HIGH','valid cached hints must still be restored even when the cached segment is bad','app.js:230');
  }
}
async function scenarioRestoreChainPartialFailure(){
  // v1.19: new server session, cache {hints:true,segment:10}. client.hints rejects once (429 display_rate_limited).
  // app.js:232 awaits hints first; the throw skips :233 relaySettings, so the cached segment is never replayed this session (settingsApplied :224 stays true).
  const S='S29-restore-chain-partial-failure';
  const storage=memoryStorage(),server=fakeServer();
  storage.setItem(KEY,JSON.stringify({hints:true,segment:10}));
  const p=openPage(storage,server);const realHints=p.client.hints;let hintTries=0;
  p.client.hints=async e=>{hintTries++;p.calls.push({hints:e});throw Object.assign(Error('display_rate_limited'),{status:429,code:'display_rate_limited'});};
  await p.ready('99999999-0000-4000-8000-000000000029');await flush();await flush();
  const relayTries=p.calls.filter(c=>c&&typeof c==='object'&&'relay' in c).map(c=>c.relay);
  const err=String(p.get('error').textContent||'');const st=p.stored();
  log(S,'hints 429 on restore: hintTries='+hintTries+' relayTries='+JSON.stringify(relayTries)+' server.segment='+server.relay.segmentSeconds+' error='+JSON.stringify(err.slice(0,40))+' confirmedAssistId='+JSON.stringify(st.confirmedAssistId||null));
  check(S,'hintsFail.segmentStillReplayed',10,server.relay.segmentSeconds,'MED','a failed hints restore must not silently drop the independent cached segment replay for the whole session','app.js:232-233 single await chain, :224 settingsApplied once');
  check(S,'hintsFail.errorShown',true,err.length>0,'LOW','the restore failure must be visible to the wearer','app.js:238 reportError');
  check(S,'hintsFail.noRetryOn429',1,hintTries,'HIGH','never auto-retry on 401/403/429','app.js:223-238');
  check(S,'hintsFail.sessionNotConfirmed',false,!!st.confirmedAssistId,'MED','confirmedAssistId must not be recorded when part of the restore failed (else next reload adopts server defaults and the cached hints are lost)','app.js:234');
  p.client.hints=realHints;
}
async function scenarioHintsToggleConfirmsUnreconciled(){
  // v1.20: new server session, cache {hints:true,segment:10}. The segment replay (app.js:233) fails once (429), so confirmedAssistId is (correctly) not stored.
  // The wearer then taps the hints toggle: app.js:376 stores confirmedAssistId although the segment was never reconciled. On the next reload in the SAME session
  // the same-session branch (:227-230) adopts the server segment (0) into the cache, so the saved segment 10 is silently lost and never replayed again.
  const S='S30-hints-toggle-confirms-unreconciled';
  const storage=memoryStorage(),server=fakeServer(),aid='99999999-0000-4000-8000-000000000030';
  storage.setItem(KEY,JSON.stringify({hints:true,segment:10}));
  const a=openPage(storage,server);const realRelay=a.client.relaySettings;let relayTries=0;
  a.client.relaySettings=async(enabled,segment)=>{relayTries++;a.calls.push({relay:segment});throw Object.assign(Error('display_rate_limited'),{status:429,code:'display_rate_limited'});};
  await a.ready(aid);await flush();await flush();
  a.client.relaySettings=realRelay;
  const confirmedAfterRestore=!!a.stored().confirmedAssistId;
  await click(a,'hints');
  const confirmedAfterToggle=!!a.stored().confirmedAssistId;
  log(S,'segment replay 429 x'+relayTries+'; confirmedAfterRestore='+confirmedAfterRestore+' after hints tap='+confirmedAfterToggle+' server.hints='+server.hintsEnabled+' cache.segment='+a.stored().segment);
  const b=openPage(storage,server);await b.ready(aid);await flush();await flush();
  const st=b.stored();
  log(S,'reload same session: server.segment='+server.relay.segmentSeconds+' cache.segment='+JSON.stringify(st.segment)+' relayCallsOnReload='+JSON.stringify(b.calls.filter(c=>c&&typeof c==='object'&&'relay' in c).map(c=>c.relay)));
  check(S,'reload.cachedSegmentKept',10,st.segment,'MED','a hints tap must not mark the session reconciled while the cached segment replay failed; else the reload adopts server 0 and the saved segment is lost','app.js:376 saveSetting(confirmedAssistId) vs :227-230/:233');
  check(S,'reload.segmentReplayed',10,server.relay.segmentSeconds,'MED','the unreconciled cached segment must be replayed on the next reload in the same session','app.js:227-233');
  check(S,'noRetryOn429',1,relayTries,'HIGH','never auto-retry on 401/403/429','app.js:223-238');
}
async function scenarioCopyLensFailureFeedback(){
  // v1.21: copy-lens (app.js:371) is a LOCAL clipboard action wrapped in act() (default kind 'save').
  // (a) clipboard permission denied (NotAllowedError 'Write permission denied.') and (b) no clipboard API (insecure LAN http / old WebView -> TypeError)
  // both reach reportError (:71-73) as non-code messages -> request_failed -> 'check connection' text, although nothing network-related failed.
  // (c) a pending copy (OS permission prompt open) holds the global busy gate: a lens Apply tapped meanwhile is dropped with the 'saving' notice.
  const S='S31-copy-lens-failure-feedback';const generic=/연결 상태를 확인/;const addr='https://example.test/assets/display/meta/index.html#view='+'a'.repeat(64);
  for(const [label,nav] of [['denied',{clipboard:{writeText:async()=>{throw Object.assign(new Error('Write permission denied.'),{name:'NotAllowedError'});}}}],['noApi',{}]]){
    const storage=memoryStorage(),server=fakeServer();const p=openPage(storage,server,{nav});await p.ready('99999999-0000-4000-8000-000000000031');
    p.get('lens-address').value=addr;p.get('lens-link-note').textContent='';p.get('error').textContent='';
    let crashed='';try{await click(p,'copy-lens');}catch(e){crashed=String(e&&e.message||e);}
    const err=String(p.get('error').textContent||''),note=String(p.get('lens-link-note').textContent||'');
    log(S,label+': error='+JSON.stringify(err.slice(0,50))+' note='+JSON.stringify(note.slice(0,40))+(crashed?' crashed='+crashed:''));
    check(S,label+'.notConnectionMessage',false,generic.test(err),'MED','a clipboard failure is local; telling the wearer to check the connection sends them debugging the network instead of using Add-to-glasses or browser permission','app.js:371 act() -> :71-73 reportError request_failed');
    check(S,label+'.feedbackShown',true,(err+note).trim().length>0&&!/복사했습니다/.test(note),'LOW','a failed copy must be visible and must not claim the address was copied','app.js:371');
  }
  const storage=memoryStorage(),server=fakeServer();let release;
  const nav={clipboard:{writeText:async()=>{await new Promise(r=>{release=r;});}}};
  const p=openPage(storage,server,{nav});await p.ready('99999999-0000-4000-8000-000000000032');
  const type=(id,v)=>{const el=p.get(id);el.value=v;el.dispatchEvent({type:'input',target:el,bubbles:true});};
  p.get('lens-address').value=addr;type('ld-cap-lines','7');p.get('error').textContent='';
  const sent=p.calls.length,copy=p.get('copy-lens').onclick();await flush();
  const ld=p.get('ld-apply').onclick();await flush();
  const errBusy=String(p.get('error').textContent||'');
  release&&release();await copy;await ld;await flush();
  const posts=p.calls.slice(sent).filter(c=>c&&c.lens!==undefined).length;
  log(S,'ld-apply during pending copy: posts='+posts+' lines='+server.lensDisplay.transcriptMaxLines+' notice='+JSON.stringify(errBusy.slice(0,40)));
  check(S,'copyPending.noticeNotSaveSpecific',false,/저장 중/.test(errBusy),'LOW','a pending clipboard copy is not a save; the busy notice must not claim one is running','app.js:371 act() default kind save vs :148 settings_busy');
  check(S,'copyPending.applyNotDropped',true,posts===1&&server.lensDisplay.transcriptMaxLines===7,'LOW','a local clipboard copy (possibly waiting on an OS permission prompt) should not hold the shared busy gate and drop a lens Apply','app.js:145-153 act() global busy vs :371');
}
async function scenarioContextFileErrorFeedback(){
  // v1.22: background TXT picker (app.js:289-297). Wearer picks a Korean TXT saved in CP949 (legacy Windows default) -> TextDecoder('utf-8',{fatal:true}) :292 throws
  // TypeError 'The encoded data was not valid for encoding utf-8' -> reportError :71-73 non-code -> request_failed 'check connection'. The right text already exists: errorMessages.context_limit :65.
  // After any rejection the input keeps the picked file (value reset only on success :296) -> after re-saving the file as UTF-8, picking the same file fires no change event.
  const S='S32-context-file-error-feedback';const generic=/연결 상태를 확인/,utf8Hint=/UTF-8/;
  const mk=(name,bytes,size)=>({name,size:size??bytes.length,arrayBuffer:async()=>Uint8Array.from(bytes).buffer});
  const cases=[['cp949',mk('meeting-notes.txt',[0xC8,0xB8,0xC0,0xC7,0x20,0xB8,0xF1,0xC7,0xA5])],['utf16',mk('meeting-notes.txt',[0xFF,0xFE,0x5C,0xD6,0x00,0xAE])],['oversize',mk('meeting-notes.txt',[0x61],40000)],['utf8ok',mk('meeting-notes.txt',[...Buffer.from('회의 목표: 배터리 수명','utf8')])]];
  for(const [label,file] of cases){
    const storage=memoryStorage(),server=fakeServer();const p=openPage(storage,server);await p.ready('99999999-0000-4000-8000-000000000033');
    const bg=[];p.client.background=async t=>{bg.push(t);};const input=p.get('context-file');input.files=[file];input.value='C:\\fakepath\\'+file.name;
    p.get('error').textContent='';p.get('context-status').textContent='';let crashed='';
    try{await input.onchange({type:'change',target:input,preventDefault(){}});await flush();}catch(e){crashed=String(e&&e.message||e);}
    const err=String(p.get('error').textContent||''),status=String(p.get('context-status').textContent||'');
    log(S,label+': error='+JSON.stringify(err.slice(0,50))+' status='+JSON.stringify(status.slice(0,40))+' bg='+bg.length+' inputValue='+JSON.stringify(input.value)+(crashed?' crashed='+crashed:''));
    if(label==='utf8ok'){check(S,'utf8ok.backgroundSent',true,bg.length===1&&/준비됨/.test(status)&&!err,'MED','guard: a valid UTF-8 TXT must still be sent and confirmed','app.js:295');continue;}
    if(label!=='oversize')check(S,label+'.notConnectionMessage',false,generic.test(err),'MED','a TXT encoding problem is local; telling the wearer to check the connection hides the fix (save the file as UTF-8) that errorMessages.context_limit already states','app.js:292 TextDecoder fatal TypeError -> :71-73 request_failed vs :65 context_limit');
    if(label!=='oversize')check(S,label+'.utf8HintShown',true,utf8Hint.test(err),'LOW','the rejection text should name the UTF-8 requirement','app.js:65 context_limit');
    check(S,label+'.inputCleared',true,input.value==='','LOW','a rejected pick leaves the file selected; re-picking the same (re-saved) file then fires no change event and nothing happens','app.js:296 value reset only on success');
  }
}
(async()=>{
 const appSha=crypto.createHash('sha256').update(fs.readFileSync(APP)).digest('hex');
 const started=new Date();
 for(const fn of [scenarioRoundTrip,scenarioStaleLocalOverride,scenarioReset,scenarioNewDevice,scenarioPreset,scenarioHintsWithAutoVoice,scenarioHintFontResetCache,scenarioSegmentUiFromServer,scenarioRestartRestore,scenarioSameSessionAdopt,scenarioRangeValidation,scenarioConcurrentOverwrite,scenarioOfflineSaveFailure,scenarioDisplayResetStt,scenarioTranscriptAutohide,scenarioSttApplyRejected,scenarioDisplayResetAutoVoice,scenarioLens600Guard,scenarioSttCrossDevice,scenarioAutoVoiceDraftKept,scenarioSttDraftStaleCapture,scenarioSttApplyBeforeReady,scenarioSegmentCustomEmpty,scenarioAutoVoiceNumberInvalid,scenarioNumericInputStrictness,scenarioApplyInFlight,scenarioBusyGateStop,scenarioSegmentCacheRestoreShape,scenarioRestoreChainPartialFailure,scenarioHintsToggleConfirmsUnreconciled,scenarioCopyLensFailureFeedback,scenarioContextFileErrorFeedback]){
  try{await fn();}catch(e){anomaly(fn.name,'HARNESS','exception',null,String(e&&e.stack||e).split('\n').slice(0,3).join(' | '),'scenario crashed (harness or product)','r1-tester.cjs');}
 }
 const appShaAfter=crypto.createHash('sha256').update(fs.readFileSync(APP)).digest('hex');
 const result={tool:'display-r1-tester v1.22',startedAt:started.toISOString(),app:APP,appSha256:appSha,sourceStable:appSha===appShaAfter,networkCalls:0,
  scenarios:32,anomalies,counts:anomalies.reduce((a,x)=>(a[x.severity]=(a[x.severity]||0)+1,a),{}),steps};
 try{fs.mkdirSync(OUT,{recursive:true});}catch(_e){} // grokbot-20261018-mkdir: ENOENT on --out subdir (22 runs)
fs.writeFileSync(path.join(OUT,'R1_RESULT.json'),JSON.stringify(result,null,1));
 const md=['# R1 display settings user-simulation report',`run ${started.toISOString()} | app.js sha256 ${appSha.slice(0,12)} | sourceStable=${result.sourceStable} | network=0 | anomalies=${anomalies.length} ${JSON.stringify(result.counts)}`,'',
  '| sev | scenario | check | expected | actual | why | evidence |','|---|---|---|---|---|---|---|',
  ...anomalies.map(a=>`| ${a.severity} | ${a.scenario} | ${a.id} | ${JSON.stringify(a.expected)} | ${JSON.stringify(a.actual)} | ${a.why} | ${a.evidence} |`),'','## steps','```',...steps,'```'];
 fs.writeFileSync(path.join(OUT,'R1_REPORT.md'),md.join('\n'));
 console.log(JSON.stringify({anomalies:anomalies.length,counts:result.counts,sourceStable:result.sourceStable}));
 process.exitCode=anomalies.some(a=>a.severity==='HIGH'||a.severity==='HARNESS')?1:0;
})();
