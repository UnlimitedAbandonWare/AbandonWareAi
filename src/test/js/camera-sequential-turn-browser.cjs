'use strict';
// Test-only oracle. No replacement backend turn scheduler is implemented here.
const fs=require('node:fs'),path=require('node:path'),crypto=require('node:crypto'),assert=require('node:assert/strict');
const ROOT=path.resolve(__dirname,'../../..'),get=(k,d)=>{const i=process.argv.indexOf('--'+k);return i<0?d:process.argv[i+1];};
const mode=get('mode','selfcheck'),quietMs=Number(get('quiet-ms','4000')),label=get('label','current');
const OUT=path.resolve(get('out',path.join(ROOT,'output/playwright/sequential-'+Date.now())));
if(require.main===module){if(!OUT.startsWith(path.join(ROOT,'output/playwright')+path.sep))throw Error('output_must_be_under_output_playwright');
if(fs.existsSync(path.join(OUT,'RESULTS.json')))throw Error('fresh_output_required');fs.mkdirSync(OUT,{recursive:true});}
const sha=b=>crypto.createHash('sha256').update(b).digest('hex'),write=(n,v)=>fs.writeFileSync(path.join(OUT,n),JSON.stringify(v,null,2));
const checks=[],check=(name,actual,expected)=>checks.push({name,actual,expected,pass:require('node:util').isDeepStrictEqual(actual,expected)});
const result={scope:mode==='live'?'live_server_typed_final_and_synthetic_photo':mode==='trace'?'external_SUT_trace_audit':'oracle_selfcheck_only',mode,label,quietMs,startedUtc:new Date().toISOString(),oracleSha256:sha(fs.readFileSync(__filename)),checks,hardware:false,STT:false,TTS:false,productWrites:0,restart:0};
const progress=s=>{result.stage=s;write('PROGRESS.json',{stage:s,utc:new Date().toISOString()});console.log(s);};

function redactErrorText(error,limit=600){
 return String(error?.message||error)
  .replace(/https?:\/\/\S+|www\.\S+/gi,'[endpoint]')
  .replace(/\b(?:authorization|proxy-authorization|api[_ -]?key|client[_ -]?secret|(?:access|refresh)[_ -]?token|password)["']?\s*[:=]\s*(?:(?:Bearer|Basic)\s+)?(?:"[^"]*"|'[^']*'|[^\s;,]+)/gi,'[REDACTED]')
  .replace(/\b(?:Bearer|Basic)\s+[^\s;,]+/gi,'[REDACTED]')
  .replace(/\b(?:cookie|set-cookie)["']?\s*[:=]\s*(?:"[^"]*"|'[^']*'|[^\r\n]+)/gi,'[REDACTED]')
  .slice(0,limit);
}

// Shared by this CLI and its existing observation wrapper. No credentials or whole profile are persisted.
function createLaunchEvidence({file,channel,userDataDir,options,sourcePath}){
 if(!/^test-[a-f0-9]{16,32}$/.test(channel))throw Error('launch_evidence_test_channel_required');
 const record={schemaVersion:'test-browser-launch.v1',requestId:crypto.randomUUID(),requestedAtUtc:new Date().toISOString(),sourceSha256:sha(fs.readFileSync(sourcePath)),driverPid:Number.isSafeInteger(process.pid)?process.pid:null,
  request:{channel,expectedUserDataDir:userDataDir,browserChannel:options.channel,headless:options.headless===true,chromiumSandbox:options.chromiumSandbox===true,disableGpu:options.args?.includes('--disable-gpu')===true,timeoutMs:options.timeout},
  phase:'PREPARED',contextReturned:false,osCreationTime:null,processOwnership:'UNVERIFIED',terminateAllowed:false,processLog:{launchedPid:null,expectedDirMatched:false}};
 record.requestFingerprint=sha(JSON.stringify(record.request));let checksum;
 function save(first=false){
  if(!first&&sha(fs.readFileSync(file))!==checksum)throw Error('launch_evidence_integrity_failed');
  const bytes=Buffer.from(JSON.stringify(record,null,2)),target=first?file:file+'.'+crypto.randomBytes(6).toString('hex')+'.tmp';let fd;
  try{fd=fs.openSync(target,'wx',0o600);fs.writeFileSync(fd,bytes);fs.fsyncSync(fd);}finally{if(fd!==undefined)fs.closeSync(fd);}
  if(sha(fs.readFileSync(target))!==sha(bytes))throw Error('launch_evidence_readback_failed');
  if(!first)fs.renameSync(target,file);if(sha(fs.readFileSync(file))!==sha(bytes))throw Error('launch_evidence_readback_failed');checksum=sha(bytes);
 }
 save(true);
 return {requestId:record.requestId,returned(){record.phase='CONTEXT_RETURNED';record.contextReturned=true;record.returnedAtUtc=new Date().toISOString();save();},failed(error,contextReturned=false){
  const raw=String(error?.message||error),pids=[...new Set([...raw.matchAll(/<launched>\s+pid=(\d{1,10})/g)].map(m=>Number(m[1])).filter(n=>Number.isSafeInteger(n)&&n>0&&n<=2147483647))];
  const normalize=value=>path.normalize(value).toLowerCase(),dirs=[...raw.matchAll(/--user-data-dir=(?:"([^"]+)"|'([^']+)'|([^\s]+))/g)].map(m=>m[1]||m[2]||m[3]);
  record.phase=contextReturned?'POST_CONTEXT_EVIDENCE_FAILURE':'LAUNCH_FAILED';record.contextReturned=contextReturned;record.failedAtUtc=new Date().toISOString();
  record.failureClass=/Timeout\s+\d+ms\s+exceeded/.test(raw)?'LAUNCH_TIMEOUT':'LAUNCH_FAILED';
  record.processLog={launchedPid:pids.length===1?pids[0]:null,pidEvidence:pids.length>1?'AMBIGUOUS':pids.length?'SDK_LOG_ONLY':'ABSENT',expectedDirMatched:dirs.some(dir=>normalize(dir)===normalize(userDataDir)),cleanupMarkers:['<gracefully close start>','<process did exit:','<kill>'].filter(marker=>raw.includes(marker))};
  save();
 }};
}

function installSettingsSafety(ctx,{file,channel,request,origin='http://127.0.0.1:18180'}){
 const allowed=new Set(['enabled','utteranceQuietMs','followupIdleMs','wakeListenTimeoutMs','recallEnabled','rememberFactsEnabled','webSearchEnabled','snapshot.enabled','snapshot.cameraAllowed','snapshot.source','snapshot.lensMode']);
 if(!/^test-[a-f0-9]{16,32}$/.test(channel))throw Error('settings_guard_test_channel_required');
 let record=null,checksum=null,lastRead=null,applied=false,sent=false,internal=null,stopped=null,restoring=null,restoreResult=null,durable=false;
 const hash=b=>crypto.createHash('sha256').update(b).digest('hex');
 const identity=request=>{const b=request.postDataJSON();if(typeof b.assistId!=='string'||!b.assistId||b.assistId.length>128||!Number.isSafeInteger(b.epoch)||b.epoch<1||!/^[a-f0-9]{32}$/.test(b.clientId||''))throw Error('settings_connection_invalid');return hash(JSON.stringify([b.assistId,b.epoch,b.clientId]));};
 const same=(a,b)=>JSON.stringify(a)===JSON.stringify(b);
 const getPath=(value,key)=>key.split('.').reduce((v,k)=>v!=null&&Object.prototype.hasOwnProperty.call(v,k)?v[k]:undefined,value);
 const put=(value,key,item)=>{const keys=key.split('.');let at=value;for(const k of keys.slice(0,-1))at=at[k]||= {};at[keys.at(-1)]=item;};
 const code=error=>[401,403].includes(error?.status)||['event_owner_required','display_origin_required','unauthorized','forbidden'].includes(error?.code||error?.message)?'AUTH_DENIED':error?.status===429?'RATE_LIMITED':error?.status===409?'CONFLICT_409':'REQUEST_FAILED';
 function verify(){if(!checksum||hash(fs.readFileSync(file))!==checksum)throw Error('settings_journal_integrity_failed');}
 function persist(first=false){
  if(!first)verify();const bytes=Buffer.from(JSON.stringify(record,null,2)),target=first?file:file+'.'+crypto.randomBytes(6).toString('hex')+'.tmp';let fd;
  try{fd=fs.openSync(target,'wx',0o600);fs.writeFileSync(fd,bytes);fs.fsyncSync(fd);}finally{if(fd!==undefined)fs.closeSync(fd);}
  if(hash(fs.readFileSync(target))!==hash(bytes))throw Error('settings_journal_readback_failed');
  if(!first)fs.renameSync(target,file);
  if(hash(fs.readFileSync(file))!==hash(bytes))throw Error('settings_journal_readback_failed');checksum=hash(bytes);durable=true;
 }
 function stop(status){if([401,403].includes(status))stopped='AUTH_DENIED';else if(status===429)stopped='RATE_LIMITED';}
 const call=async(route,body={})=>{if(internal)throw Error('settings_guard_cleanup_busy');internal={route,body,claimed:false};try{return await request(route,body);}catch(error){const kind=code(error);if(['AUTH_DENIED','RATE_LIMITED'].includes(kind))stopped=kind;throw error;}finally{internal=null;}};
 function prepare(body,connectionHash){
  if(stopped||record||!lastRead)throw Error('settings_baseline_unavailable');
  const read=lastRead.body;if(connectionHash!==lastRead.identity||!Number.isSafeInteger(read.settingsVersion)||read.settingsVersion<0||body.settingsVersion!==read.settingsVersion||!/^[a-f0-9]{64}$/.test(read.cacheScope||''))throw Error('settings_baseline_scope_or_version_invalid');
  const planned={};
  function leaves(value,prefix=''){
   if(!value||typeof value!=='object'||Array.isArray(value))throw Error('settings_patch_invalid');
   for(const[k,v]of Object.entries(value)){
    const key=prefix+k;
    if(v&&typeof v==='object'&&!Array.isArray(v)){leaves(v,key+'.');continue;}
    if(!allowed.has(key)||!(v===null||typeof v==='boolean'||typeof v==='number'&&Number.isSafeInteger(v)||typeof v==='string'&&/^[A-Za-z][A-Za-z0-9_-]{0,47}$/.test(v)))throw Error('settings_patch_not_allowlisted');
    planned[key]=v;
   }
  }
  leaves(body.settings);if(!Object.keys(planned).length)throw Error('settings_patch_empty');
  const baseline={};for(const key of Object.keys(planned)){
   const value=getPath(read.settings,key);
   if(value===undefined||!(value===null||typeof value==='boolean'||typeof value==='number'&&Number.isSafeInteger(value)||typeof value==='string'&&/^[A-Za-z][A-Za-z0-9_-]{0,47}$/.test(value)))throw Error('settings_baseline_value_missing_or_unsafe');
   baseline[key]=value;
  }
  record={schemaVersion:'test-settings-journal.v1',channel,cacheScope:read.cacheScope,connectionHash,settingsVersion:read.settingsVersion,readMethod:'POST',readEndpoint:'/api/assist/display/focus/settings/read',readAtUtc:lastRead.atUtc,baseline,planned,changedKeys:Object.keys(planned).filter(k=>!same(planned[k],baseline[k])),phase:'BASELINED',restore:null};
  persist(true);
 }
 async function finish(status,ok){
  restoreResult={status,ok};if(record&&durable){record.restore=restoreResult;try{persist();}catch{restoreResult={status:'JOURNAL_RESULT_FAILED',ok:false};}}
  return restoreResult;
 }
 async function restoreOnce(){
  if(!applied)return finish(sent?'APPLY_UNCERTAIN':'NOT_APPLIED',!sent);
  if(stopped)return finish(stopped,false);
  try{
   verify();const current=await call('settings/read');
   if(current.cacheScope!==record.cacheScope)return finish('CONFLICT_SCOPE',false);
   const equal=values=>record.changedKeys.every(key=>same(getPath(current.settings,key),values[key]));
   if(equal(record.baseline))return finish('VERIFIED_ALREADY_RESTORED',true);
   if(current.settingsVersion!==record.appliedVersion)return finish('CONFLICT_VERSION',false);
   if(!equal(record.planned))return finish('CONFLICT_VALUES',false);
   const patch={};for(const key of record.changedKeys)put(patch,key,record.baseline[key]);
   const saved=await call('settings',{settingsVersion:current.settingsVersion,settings:patch});
   const checked=await call('settings/read');
   const ok=checked.cacheScope===record.cacheScope&&checked.settingsVersion===saved.settingsVersion&&record.changedKeys.every(key=>same(getPath(checked.settings,key),record.baseline[key]));
   return finish(ok?'VERIFIED_RESTORED':'VERIFY_FAILED',ok);
  }catch(error){return finish(code(error)==='REQUEST_FAILED'?'RESTORE_FAILED':code(error),false);}
 }
 const restore=()=>restoring||=restoreOnce();
 const summary=()=>({file,baselineDurable:durable,phase:stopped||record?.phase||'NOT_PREPARED',changedKeys:record?.changedKeys||[],settingsVersion:record?.settingsVersion,appliedVersion:record?.appliedVersion,restore:restoreResult});
 const register=ctx.route.bind(ctx);
 ctx.route=(pattern,handler,options)=>register(pattern,async(route,req)=>{
  const requestObject=route.request(),url=new URL(requestObject.url()),endpoint=url.pathname;
  if(url.origin!==origin)return handler(route,req);
  if(requestObject.method()==='POST'&&['/focus/settings/read','/focus/settings','/focus/close'].some(suffix=>endpoint.endsWith(suffix))&&requestObject.headers()['x-display-test-channel']!==channel){stopped='SCOPE_MISMATCH';return route.abort('failed');}
  if(requestObject.method()!=='POST')return handler(route,req);
  if(internal&&['/focus/settings/read','/focus/settings','/focus/close'].some(suffix=>endpoint.endsWith(suffix))){
   try{
    const body=requestObject.postDataJSON(),payload=Object.fromEntries(Object.entries(body).filter(([key])=>!['assistId','epoch','clientId'].includes(key)));
    if(!internal.claimed&&endpoint==='/api/assist/display/focus/'+internal.route&&identity(requestObject)===record.connectionHash&&same(payload,internal.body)){internal.claimed=true;return handler(route,req);}
   }catch{}
   return route.abort('failed');
  }
  if(endpoint.endsWith('/focus/close')){await restore();if(stopped)return route.abort('failed');return handler(route,req);}
  if(endpoint.endsWith('/focus/settings/read')){
   if(stopped)return route.abort('failed');
   try{const response=await route.fetch({timeout:10000,maxRetries:0,maxRedirects:0});stop(response.status());
    if(response.status()===200)lastRead={body:await response.json(),identity:identity(requestObject),atUtc:new Date().toISOString()};
    return route.fulfill({response});
   }catch{return route.abort('failed');}
  }
  if(!endpoint.endsWith('/focus/settings'))return handler(route,req);
  try{
   const body=requestObject.postDataJSON();prepare(body,identity(requestObject));
   if(!record.changedKeys.length){record.phase='NO_CHANGE';await finish('NOT_NEEDED',true);return route.fulfill({status:200,json:lastRead.body});}
   sent=true;const response=await route.fetch({timeout:10000,maxRetries:0,maxRedirects:0});stop(response.status());
   if(response.status()>=400){record.phase=stopped||(response.status()===409?'CONFLICT_409':'APPLY_FAILED');sent=false;persist();return route.fulfill({response});}
   const saved=await response.json();
   if(!Number.isSafeInteger(saved.settingsVersion)||saved.settingsVersion!==record.settingsVersion+1||!record.changedKeys.every(key=>same(getPath(saved.settings,key),record.planned[key])))throw Error('settings_apply_ack_invalid');
   applied=true;record.appliedVersion=saved.settingsVersion;record.phase='APPLIED';persist();return route.fulfill({response});
  }catch(error){if(record&&durable&&!applied){record.phase=sent?'APPLY_UNCERTAIN':'PREPARE_FAILED';try{persist();}catch{}}return route.abort('failed');}
 },options);
 ctx.on('response',response=>{if(new URL(response.url()).pathname.startsWith('/api/'))stop(response.status());});
 const close=ctx.close.bind(ctx);ctx.close=async(...args)=>{try{await restore();}finally{return close(...args);}};
 return {restore,summary,stop};
}

function auditTrace(trace){
 const failures=[],turns=new Map();let currentOutput=null,closed=false;
 const fail=(i,code)=>failures.push({index:i,code});
 if(![3000,4000,5000].includes(trace.quietMs))fail(-1,'invalid_quiet_boundary');
 const turn=k=>{if(!turns.has(k))turns.set(k,{voice:null,photo:null,submits:0,answers:0,notices:0,queued:false,resumed:false,done:false});return turns.get(k);};
 let previous=-Infinity;
 for(const [i,e]of (trace.events||[]).entries()){
  if(!Number.isFinite(e.atMs)||e.atMs<previous){fail(i,'non_monotonic_time');continue;}previous=e.atMs;
  const t=turn(e.turn||'none');
  if(e.type==='open'){closed=false;continue;}
  if(e.type==='voice_interim'||e.type==='voice_final'){
   t.voice={atMs:e.atMs,final:e.type==='voice_final',hash:e.textHash};
   if(currentOutput&&currentOutput!==e.turn&&!t.queued)fail(i,'next_input_not_explicitly_deferred');
  }
  if(e.type==='photo_ready'){if(!(e.bytes>0)||!e.photoHash)fail(i,'photo_identity_or_bytes_missing');t.photo={atMs:e.atMs,hash:e.photoHash};}
  if(e.type==='capture_notice'&&++t.notices>1)fail(i,'duplicate_capture_notice');
  if(e.type==='input_deferred'){t.queued=true;t.textHash=e.textHash;}
  if(e.type==='turn_resumed'){if(currentOutput)fail(i,'resume_before_output_done');t.resumed=true;}
  if(e.type==='model_submit'){
   if(closed)fail(i,'submit_after_close');if(!t.photo)fail(i,'model_before_photo');
   if(!(e.imageBytes>0))fail(i,'model_has_no_ready_image');
   if(t.voice&&!t.voice.final)fail(i,'model_before_final');
   const quietStart=Math.max(t.voice?.atMs??-Infinity,t.photo?.atMs??-Infinity);
   if(!Number.isFinite(quietStart)||e.atMs-quietStart<trace.quietMs)fail(i,'model_before_quiet');
   if(t.photo&&e.photoHash!==t.photo.hash)fail(i,'not_latest_pending_photo');
   if(t.voice&&e.questionHash!==t.voice.hash)fail(i,'submitted_question_not_collected_input');
   if(currentOutput&&currentOutput!==e.turn)fail(i,'model_before_previous_output_done');
   if(++t.submits>1)fail(i,'duplicate_logical_turn_submit');currentOutput=e.turn;
   if(!t.voice&&e.defaultSceneSummary!==true)fail(i,'photo_only_missing_default_summary');
  }
  if(e.type==='answer'){
   if(closed||!t.submits||currentOutput!==e.turn)fail(i,'answer_without_eligible_turn');
   if(++t.answers>1)fail(i,'duplicate_final_answer');currentOutput=e.turn;
  }
  if(e.type==='visible'&&(closed||currentOutput!==e.turn))fail(i,'stale_or_overlapping_visible_answer');
  if(e.type==='presentation_done'){
   if(t.done&&e.identityConfirmed===true)continue;
   if(currentOutput!==e.turn||e.identityConfirmed!==true||t.answers!==1)fail(i,'wrong_completion_identity');
   else {t.done=true;currentOutput=null;}
  }
  // Expiry never clears currentOutput. A later next-turn submit still requires an exact done event.
  if(e.type==='close'){closed=true;currentOutput=null;if(e.cameraMode!==false||e.liveTracks!==0)fail(i,'close_did_not_release_camera');}
  if(e.type==='failure'){if(e.pendingTurnPreserved!==true)fail(i,'failure_lost_pending_input');t.photo=null;if(currentOutput===e.turn)currentOutput=null;}
 }
 for(const [key,t]of turns)if(t.queued&&(!t.resumed||!t.submits)&&!(trace.closedWhileQueued&&trace.events.some(e=>e.type==='close')))fail(-1,'deferred_turn_lost:'+key);
 return {pass:failures.length===0,failures};
}
function selfcheck(){
 const base={quietMs:4000,events:[{atMs:0,type:'open',turn:'A'},{atMs:0,type:'voice_final',turn:'A',textHash:'q'},{atMs:0,type:'photo_ready',turn:'A',photoHash:'p',bytes:3},{atMs:4000,type:'model_submit',turn:'A',photoHash:'p',questionHash:'q',imageBytes:3},{atMs:4010,type:'answer',turn:'A'},{atMs:4020,type:'visible',turn:'A'},{atMs:5000,type:'presentation_done',turn:'A',identityConfirmed:true},{atMs:5001,type:'close',turn:'A',cameraMode:false,liveTracks:0}]};
 check('checker_accepts_eligible_sequence',auditTrace(base).pass,true);
 for(const ms of [3000,4000,5000]){const t=structuredClone(base);t.quietMs=ms;t.events[3].atMs=ms;for(let i=4;i<t.events.length;i++)t.events[i].atMs=ms+100*i;check('boundary_'+ms+'_exact',auditTrace(t).pass,true);t.events[3].atMs=ms-1;check('boundary_'+ms+'_minus_one_rejected',auditTrace(t).failures.some(x=>x.code==='model_before_quiet'),true);}
 for(const [name,edit,code]of [
  ['interim',t=>t.events[1].type='voice_interim','model_before_final'],
  ['missing_photo',t=>t.events.splice(2,1),'model_before_photo'],
  ['latest_photo',t=>t.events.splice(3,0,{atMs:1,type:'photo_ready',turn:'A',photoHash:'new',bytes:3}),'not_latest_pending_photo'],
  ['duplicate_notice',t=>t.events.splice(3,0,{atMs:1,type:'capture_notice',turn:'A'},{atMs:2,type:'capture_notice',turn:'A'}),'duplicate_capture_notice'],
  ['stale_visible',t=>t.events.push({atMs:6000,type:'visible',turn:'A'}),'stale_or_overlapping_visible_answer'],
  ['missing_model_image',t=>t.events[3].imageBytes=0,'model_has_no_ready_image'],
  ['lost_question',t=>t.events[3].questionHash='different','submitted_question_not_collected_input']
 ]){const t=structuredClone(base);edit(t);check('checker_rejects_'+name,auditTrace(t).failures.some(x=>x.code===code),true);}
 const busy={quietMs:4000,events:[...base.events.slice(0,4),{atMs:4001,type:'input_deferred',turn:'B'},{atMs:4001,type:'voice_final',turn:'B',textHash:'b'},{atMs:4001,type:'photo_ready',turn:'B',photoHash:'b',bytes:3},{atMs:8001,type:'model_submit',turn:'B',photoHash:'b',questionHash:'b',imageBytes:3}]};
 check('checker_rejects_second_model_while_first_is_processing',auditTrace(busy).failures.some(x=>x.code==='model_before_previous_output_done'),true);
 const ttl=structuredClone(busy);ttl.events.splice(4,0,{atMs:4000,type:'ttl_expired',turn:'A'});check('TTL_does_not_release_current_turn',auditTrace(ttl).failures.some(x=>x.code==='model_before_previous_output_done'),true);
 result.productAcceptance=false;result.note='Handcrafted traces test the checker only; never candidate GREEN.';
}

async function live(){
 if(![3000,4000,5000].includes(quietMs))throw Error('quiet_requires_3000_4000_5000');
 const scenario=get('scenario','output-queue');if(!['output-queue','quiet-boundary','photo-only','failure-close'].includes(scenario))throw Error('invalid_scenario');result.scenario=scenario;
 const ORIGIN=get('base-url','http://127.0.0.1:18180');if(!/^https?:\/\/(127\.0\.0\.1|localhost)(:\d+)?$/.test(ORIGIN))throw Error('explicit_loopback_test_server_required');
 const {chromium}=require(get('playwright','C:/Users/nninn/AppData/Local/npm-cache/_npx/e41f203b7505f1fb/node_modules/playwright'));
 // One dedicated test profile/channel prevents consuming the server's eight-channel/hour pool.
 const profileRoot='C:/Users/nninn/AppData/Local/Temp/demo1-sequential-oracle-s4-c64f68ea',marker=path.join(profileRoot,'owner.json');
 if(fs.existsSync(profileRoot)&&!fs.existsSync(marker)&&fs.readdirSync(profileRoot).length)throw Error('refuse_unowned_test_profile');fs.mkdirSync(profileRoot,{recursive:true});
 const profileMeta=fs.existsSync(marker)?JSON.parse(fs.readFileSync(marker,'utf8')):{owner:'camera-sequential-s4-c64f68ea',channel:'test-c64f68eac64f68ea'};
 if(profileMeta.owner!=='camera-sequential-s4-c64f68ea'||profileMeta.channel!=='test-c64f68eac64f68ea')throw Error('test_profile_owner_mismatch');
 while(profileMeta.lastEndedUtc&&Date.now()-Date.parse(profileMeta.lastEndedUtc)<65000){progress('dedicated_test_profile_cooldown');await new Promise(r=>setTimeout(r,Math.min(1000,65000-(Date.now()-Date.parse(profileMeta.lastEndedUtc)))));}
 fs.writeFileSync(marker,JSON.stringify(profileMeta));
 const channel=profileMeta.channel,http=[],observations=[],receipts=[],assets=[],start=Date.now();
  let browser,ctx,phone,lens,blocked=null,closed=false,settingsSaved=false,settingsSafety;
 const at=()=>Date.now()-start,safeError=e=>redactErrorText(e,500);
 const focus=async()=>phone.evaluate(()=>{const s=Seq.client.state,f=s.focus||{};return {ready:s.ready,producer:s.focusProducer,phase:f.phase,active:f.active,cameraMode:f.cameraMode,answerVersion:f.answerVersion,answerComplete:f.answerComplete,answerText:f.answerText||'',questionText:f.questionText||'',draftText:f.draftText||'',requestId:f.requestId||'',server:f.serverInstanceId,activation:f.activationId,anyGeneration:Seq.history.some(x=>['THINKING','ANSWER_READY','PRESENTING'].includes(x.phase)||x.answerVersion>(Seq.baseVersion||0)),command:s.focusControl?{...s.focusControl}:null};});
 const sample=async tag=>{const f=await focus();const o={tag,atMs:at(),phase:f.phase,active:f.active,cameraMode:f.cameraMode,answerVersion:f.answerVersion,answerChars:f.answerText.length,answerHash:sha(f.answerText),questionHash:sha(f.questionText),requestHash:sha(f.requestId),command:f.command?{kind:f.command.kind,trigger:f.command.trigger,requestHash:sha(f.command.requestId||''),captureHash:sha(f.command.captureId||'')}:null};observations.push(o);return f;};
 const until=async(fn,ms)=>{const end=Date.now()+ms;while(Date.now()<end){if(blocked)throw Error('auth_rate_stop');if(await fn())return true;await new Promise(r=>setTimeout(r,70));}return false;};
 const input=async text=>phone.evaluate(text=>Seq.client.focusRequest('input',{requestId:crypto.randomUUID(),text}),text);
 const Q_A='S4 sequential scene A. Read the visible label and describe the blue shape in two short sentences.',Q_B='S4 queued next question B. Describe only the visible number.';
 try{
   progress('launch_dedicated_test_sandbox_profile');
    const launchOptions={channel:'chrome',headless:true,chromiumSandbox:true,args:['--disable-gpu'],viewport:{width:412,height:915},serviceWorkers:'block',timeout:20000};
    const launchEvidence=createLaunchEvidence({file:path.join(OUT,'BROWSER-LAUNCH.json'),channel,userDataDir:path.join(profileRoot,'chrome-profile'),options:launchOptions,sourcePath:__filename});
    result.browserLaunch={requestId:launchEvidence.requestId,file:'BROWSER-LAUNCH.json'};
    try{ctx=await chromium.launchPersistentContext(path.join(profileRoot,'chrome-profile'),launchOptions);browser=ctx.browser();launchEvidence.returned();}
    catch(error){try{launchEvidence.failed(error,!!ctx);}catch{result.browserLaunchEvidenceWriteFailed=true;}throw error;}
   settingsSafety=installSettingsSafety(ctx,{file:path.join(OUT,'SETTINGS-JOURNAL.json'),channel,origin:ORIGIN,request:(route,body)=>phone.evaluate(({route,body})=>Seq.client.focusRequest(route,body),{route,body})});
  await ctx.route('**/*',r=>{const u=new URL(r.request().url());if(u.origin!==ORIGIN||blocked&&u.pathname.startsWith('/api/'))return r.abort();if(u.pathname==='/assets/display/app.js')return r.fulfill({contentType:'text/javascript',body:'// test composition initializes real client with a private test channel'});return r.continue();});
  ctx.on('response',async res=>{try{const req=res.request(),u=new URL(res.url());if(u.pathname.startsWith('/api/')){const row={path:u.pathname,status:res.status(),atMs:at()};http.push(row);if([401,403,429].includes(row.status))blocked=row;if(u.pathname.endsWith('/focus/rendered')){const b=req.postDataJSON();receipts.push({event:b.event,turnHash:sha(b.turnId||''),answerVersion:b.answerVersion,status:row.status,atMs:row.atMs});}}else if(req.method()==='GET'&&/\.(js|html)$/.test(u.pathname)&&u.pathname!='/assets/display/app.js')assets.push({path:u.pathname,status:res.status(),sha256:sha(await res.body())});}catch{}});
  phone=await ctx.newPage();await phone.goto(ORIGIN+'/assets/display/index.html?mode=phone-test&clientRole=test&channel='+channel,{waitUntil:'networkidle',timeout:20000});
  await phone.evaluate(async channel=>{const client=DisplayConversate.createClient({transcription:true,standalone:true,testChannel:channel,onChange:s=>{if(window.Seq){const f=s.focus||{};Seq.history.push({atUnixMs:Date.now(),phase:f.phase,answerVersion:f.answerVersion,requestId:f.requestId||''});if(Seq.history.length>256)Seq.history.shift();}}});window.Seq={client,history:[]};await client.reconnect({activate:true});},channel);
  const initial=await focus();check('normal_test_channel_producer',initial.ready&&initial.producer,true);
  const baseVersion=initial.answerVersion||0;result.baselineAnswerVersion=baseVersion;await phone.evaluate(v=>{Seq.baseVersion=v;},baseVersion);if(initial.active)throw Error('owned_test_profile_left_active_review_previous_outcome');
  if(blocked)throw Error('normal_owner_auth_denied');
  const saved=await phone.evaluate(async quiet=>{const r=await Seq.client.focusRequest('settings/read');return Seq.client.focusRequest('settings',{settingsVersion:r.settingsVersion,settings:{enabled:true,utteranceQuietMs:quiet,followupIdleMs:120000,wakeListenTimeoutMs:30000,recallEnabled:false,rememberFactsEnabled:false,webSearchEnabled:false,snapshot:{...r.settings.snapshot,enabled:false,cameraAllowed:true,source:'FOLD_REAR'}}});},quietMs);settingsSaved=true;check('live_quiet_setting_saved',saved.settings.utteranceQuietMs,quietMs);
  // Capability comes only from this private test profile's normal lens/link route. Never exported.
  const link=await phone.evaluate(()=>Seq.client.lensLink());
  lens=await ctx.newPage();await lens.setViewportSize({width:600,height:600});
  await lens.addInitScript(()=>{let api;Object.defineProperty(window,'NovaFocus',{configurable:true,get:()=>api,set:v=>{api=v;const create=v.createProjection;v.createProjection=opts=>{const p=create(opts),update=p.update;p.update=(f,...args)=>{window.__seqLastWire=f;if(f?.active&&f?.answerComplete&&f?.answerVersion>0&&!window.__seqOldFinal)window.__seqOldFinal=f;return update(f,...args);};window.__seqProjection=p;return p;};}});});
  await lens.goto(ORIGIN+'/assets/display/meta/index.html?clientRole=test&channel='+channel+'#view='+link.token,{waitUntil:'networkidle',timeout:20000});
  await phone.evaluate(()=>Seq.client.focusRequest('open',{kind:'CAMERA',renderTarget:'lens'}));
  if(scenario==='photo-only'){
   progress('photo_only_wait_for_automatic_capture_intent');const got=await until(async()=>!!(await focus()).command,quietMs+2000);check('bare_camera_mode_produces_one_photo_intent',got,true);
   result.coverage={photoOnlyCaptureIntent:true,photoOnlyAutomaticAnalysis:false};result.missingAcceptance=['photo_only_image_then_quiet_default_summary'];return;
  }
  progress('typed_final_equivalent_quiet_boundary');const inputStart=Date.now();await input(Q_A);await new Promise(r=>setTimeout(r,Math.max(0,quietMs-200-(Date.now()-inputStart))));
  let f=await sample('quiet_minus_200ms');check('no_render_before_ready_photo',receipts.filter(x=>x.event==='first_visible').length,0);check('no_answer_before_photo',f.answerVersion||0,baseVersion);check('no_model_before_photo',f.anyGeneration,false);
  const hasCommand=await until(async()=>!!(await focus()).command,1800);check('current_capture_intent_available',hasCommand,true);if(!hasCommand)throw Error('capture_command_missing');f=await sample('capture_intent_after_quiet');
  await phone.evaluate(()=>{Seq.command=Seq.client.state.focusControl;});
  const claim=await phone.evaluate(()=>{const c=Seq.command;return Seq.client.focusRequest('snapshot/claim',{requestId:c.requestId,captureId:c.captureId,source:'phone'});});check('single_capture_claim_granted',claim.granted,true);
  if(scenario==='failure-close'){
   progress('photo_failure_must_not_send_text_only_model');await phone.evaluate(()=>{const c=Seq.command;return Seq.client.focusRequest('snapshot/result',{requestId:c.requestId,captureId:c.captureId,source:'phone',error:'synthetic_photo_failure'});});
   await new Promise(r=>setTimeout(r,quietMs+1100));f=await sample('photo_failed_after_full_quiet');check('photo_failure_does_not_admit_model_or_answer',f.anyGeneration,false);result.missingAcceptance=['explicit_photo_retry_and_preserved_question','all_close_states'];return;
  }
  progress('submit_one_synthetic_ready_photo');
  const image=await phone.evaluate(()=>{const c=document.createElement('canvas');c.width=800;c.height=600;const x=c.getContext('2d');x.fillStyle='white';x.fillRect(0,0,800,600);x.fillStyle='#1658c5';x.fillRect(100,220,600,250);x.fillStyle='black';x.font='bold 64px sans-serif';x.fillText('S4 SEQUENTIAL 842',65,120);return c.toDataURL('image/jpeg',0.9).split(',')[1];});result.syntheticImage={sha256:sha(Buffer.from(image,'base64')),bytes:Buffer.from(image,'base64').length};
  const ack=await phone.evaluate(image=>{const c=Seq.command;return Seq.client.focusRequest('snapshot/result',{requestId:c.requestId,captureId:c.captureId,source:'phone',imageBase64:image,imageMediaType:'image/jpeg'});},image);check('image_accepted_once',ack,{accepted:true,duplicate:false});result.imageReadyAtMs=at();
  if(scenario==='quiet-boundary'){
   progress('photo_and_final_ready_post_photo_quiet_boundary');await new Promise(r=>setTimeout(r,quietMs-200));f=await sample('photo_ready_quiet_minus_200ms');check('no_model_before_max_voice_photo_quiet',f.anyGeneration,false);check('no_visible_answer_before_max_voice_photo_quiet',receipts.filter(x=>x.event==='first_visible').length,0);
   const admitted=await until(async()=>!!(await focus()).anyGeneration,3500);check('model_admitted_after_full_ready_quiet',admitted,true);result.coverage={typedFinal:true,postPhotoQuietBoundary:true,voiceInterim:false};result.missingAcceptance=['voice_interim_and_photo_pair','output_queue'];return;
  }
  const hasVisible=await until(async()=>receipts.some(x=>x.event==='first_visible'&&x.status===200),60000);check('actual_lens_first_visible_ack',hasVisible,true);if(!hasVisible)throw Error('actual_render_first_visible_missing');
  await lens.evaluate(()=>{window.__seqPaused=window.__seqProjection.togglePause();});check('actual_renderer_paused_without_done',await lens.evaluate(()=>window.__seqPaused),true);
  f=await sample('A_output_paused');result.firstRequestHash=sha(f.requestId);result.answerA={version:f.answerVersion,hash:sha(f.answerText),complete:f.answerComplete};
  const firstReceipt=receipts.find(x=>x.event==='first_visible'&&x.status===200);result.presentationA={turnHash:firstReceipt.turnHash,answerVersion:firstReceipt.answerVersion};
  await lens.screenshot({path:path.join(OUT,'A-output-paused-600.png')});
  check('one_new_answer_for_A',f.answerVersion,baseVersion+1);check('camera_mode_kept_during_output',f.cameraMode,true);
  const doneBefore=receipts.filter(x=>x.event==='presentation_done').length;check('pause_has_no_completion_receipt',doneBefore,0);
  progress('next_input_must_wait_for_actual_output_completion');await input(Q_B);await new Promise(r=>setTimeout(r,quietMs+1100));f=await sample('B_quiet_while_A_output_paused');
  const early=f.command?.requestId&&sha(f.command.requestId)!==result.firstRequestHash;check('B_capture_not_admitted_before_A_done',!!early,false);check('B_answer_not_visible_before_A_done',(f.answerVersion||0)>baseVersion+1,false);
  await lens.screenshot({path:path.join(OUT,'B-input-before-A-done-600.png')});
  if(early){result.observedRed='next_capture_admitted_while_previous_render_is_paused';result.missingAcceptance=['resume_after_actual_presentation_done'];return;}
  progress('resume_real_renderer_then_deferred_B');await lens.evaluate(()=>window.__seqProjection.togglePause());
  const hasDone=await until(async()=>receipts.some(x=>x.event==='presentation_done'&&x.status===200&&x.turnHash===firstReceipt.turnHash&&x.answerVersion===firstReceipt.answerVersion),20000);check('real_presentation_done_ack',hasDone,true);
  const resumed=await until(async()=>{const s=await focus();return !!s.command&&sha(s.command.requestId)!==result.firstRequestHash;},12000);check('deferred_B_resumes_once',resumed,true);
  if(resumed){f=await sample('B_resumed');result.deferredB={requestHash:sha(f.command.requestId),visibleQuestionHash:sha(f.questionText),visibleDraftHash:sha(f.draftText),questionPreservation:'NOT_PROVEN_BY_CAPTURE_ONLY'};check('B_uses_distinct_capture',sha(f.command.captureId)!==sha((await phone.evaluate(()=>Seq.command)).captureId),true);}
  result.missingAcceptance=['voice_interim_exact_ms_boundaries','latest_pending_photo_wins','capture_notice_once','all_failure_retry_and_close_states','deferred_B_question_at_model_boundary'];
 }finally{
  progress('close_only_owned_test_focus');
  if(phone&&!blocked)try{const v=await phone.evaluate(()=>Seq.client.focusRequest('close'));check('close_camera_mode_false',v.cameraMode,false);check('close_inactive',v.active,false);closed=true;}catch(e){result.closeError=safeError(e);}
  if(lens&&closed)try{const sawClose=await until(()=>lens.evaluate(()=>window.__seqLastWire?.active===false),2500);check('lens_observes_closed_wire',sawClose,true);if(sawClose){await lens.evaluate(()=>{if(window.__seqOldFinal)window.__seqProjection.update(window.__seqOldFinal,true,'CONNECTED');});const text=await lens.locator('#nova-answer').innerText();check('closed_scope_rejects_late_old_render',text,'');await lens.screenshot({path:path.join(OUT,'closed-after-stale-wire-600.png')});}}catch(e){result.lateRenderProbeError=safeError(e);}
  if(phone)try{result.stateHistory=await phone.evaluate(()=>Seq.history);result.stateHistory=result.stateHistory.map(x=>({atMs:x.atUnixMs-start,phase:x.phase,answerVersion:x.answerVersion,requestHash:sha(x.requestId)}));await phone.evaluate(()=>window.Seq?.client.dispose());}catch{}
   result.browserClosed=null;result.browserCleanupStatus='NO_CONTEXT_HANDLE';
   try{if(ctx){await ctx.close();if(browser?.isConnected())await browser.close();result.browserClosed=browser?!browser.isConnected():null;result.browserCleanupStatus=result.browserClosed?'CLOSED':'CONTEXT_CLOSED_BROWSER_UNCONFIRMED';}}catch(e){result.cleanupError=safeError(e);result.browserCleanupStatus='CLOSE_FAILED';}result.settingsSafety=settingsSafety?.summary();
  profileMeta.lastEndedUtc=new Date().toISOString();fs.writeFileSync(marker,JSON.stringify(profileMeta));result.dedicatedProfileReused=true;
  result.blocked=blocked;result.http=http;result.receipts=receipts;result.observations=observations;result.assets=assets;result.ownTestProfileSettingsSaved=settingsSaved;result.realUserProfileWrites=0;
 }
}

module.exports={installSettingsSafety,createLaunchEvidence,redactErrorText};
if(require.main===module)(async()=>{
 try{
  if(mode==='selfcheck')selfcheck();
  else if(mode==='trace'){
   const file=get('trace');if(!file)throw Error('trace_file_required');const bytes=fs.readFileSync(file),trace=JSON.parse(bytes);result.traceSha256=sha(bytes);result.SUT=trace.SUT||null;
   const sut=trace.SUT||{},sourceFile=typeof sut.sourcePath==='string'?path.resolve(sut.sourcePath):null;
   const allowed=sourceFile&&['novafocusstate.java','novafocusservice.java','display-focus-controls.js'].includes(path.basename(sourceFile).toLowerCase());
   const bound=allowed&&fs.existsSync(sourceFile)&&/^[a-f0-9]{64}$/.test(sut.sourceSha256||'')&&sha(fs.readFileSync(sourceFile))===sut.sourceSha256;
   check('trace_has_actual_SUT_source_binding',!!bound&&['live-server','source-java','source-browser'].includes(sut.kind),true);
   const scenarios=trace.scenarios||[trace],audits=scenarios.map(s=>({name:s.name||'unnamed',...auditTrace(s)}));result.traceFailures=audits;check('sequential_trace_contract',audits.every(x=>x.pass),true);
   const groups=scenarios.map(s=>{const g=new Map();for(const e of s.events||[]){if(!g.has(e.turn))g.set(e.turn,[]);g.get(e.turn).push(e);}return {s,turns:[...g.values()]};});
   const turns=groups.flatMap(x=>x.turns),has=(es,type)=>es.some(e=>e.type===type),model=es=>es.find(e=>e.type==='model_submit');
   const before=turns.some(es=>{const p=es.find(e=>e.type==='photo_ready'),v=es.find(e=>e.type==='voice_final');return p&&v&&p.atMs<v.atMs&&model(es);});
   const after=turns.some(es=>{const p=es.find(e=>e.type==='photo_ready'),v=es.find(e=>e.type==='voice_final');return p&&v&&p.atMs>v.atMs&&model(es);});
   const coverage={voiceInterim:turns.some(es=>has(es,'voice_interim')&&has(es,'voice_final')&&model(es)),photoReadiness:!!before&&!!after,
    photoOnly:turns.some(es=>!has(es,'voice_interim')&&!has(es,'voice_final')&&has(es,'photo_ready')&&model(es)?.defaultSceneSummary===true),
    latestPhoto:turns.some(es=>es.filter(e=>e.type==='photo_ready').length>1&&model(es)),oneNoticeAnswer:turns.some(es=>es.filter(e=>e.type==='capture_notice').length===1&&es.filter(e=>e.type==='answer').length===1),
    deferResume:turns.some(es=>has(es,'input_deferred')&&has(es,'turn_resumed')&&model(es)),
    lateOldAnswer:scenarios.some(s=>has(s.events,'late_result_arrived')&&has(s.events,'late_result_dropped')&&s.events.filter(e=>e.type==='observe'&&e.visibleTurn&&e.visibleAnswerHash).length>=2),
    failureRecovery:turns.some(es=>has(es,'failure')&&has(es,'retry_requested')&&model(es)),
    closeAllStates:['voice_wait','photo_wait','quiet_wait','model_busy','output_busy'].every(phase=>scenarios.some(s=>s.events.some(e=>e.type==='close'&&e.phase===phase&&e.cameraMode===false&&e.liveTracks===0)&&has(s.events,'late_result_dropped')))};
   for(const ms of [3000,4000,5000])coverage['quiet'+ms]=groups.some(({s,turns})=>s.quietMs===ms&&turns.some(es=>{const m=model(es),v=es.filter(e=>e.type==='voice_final').at(-1),p=es.filter(e=>e.type==='photo_ready').at(-1),start=Math.max(v?.atMs??-Infinity,p?.atMs??-Infinity);return m&&m.atMs===start+ms&&es.some(e=>e.type==='observe'&&e.atMs===start+ms-1&&e.generationCount===0);}));
   result.coverage=coverage;result.missingAcceptance=Object.keys(coverage).filter(k=>coverage[k]!==true);if(!bound)result.missingAcceptance.push('actual_SUT_source_binding');
  }else if(mode==='live')await live();else throw Error('invalid_mode');
 }catch(e){result.error=redactErrorText(e,600);}
 finally{
  result.endedUtc=new Date().toISOString();result.passed=checks.filter(x=>x.pass).length;result.failed=checks.filter(x=>!x.pass).length;
   result.pass=!result.error&&!result.blocked&&result.failed===0&&result.settingsSafety?.restore?.ok!==false;result.complete=result.pass&&!(result.missingAcceptance||[]).length&&mode!=='selfcheck';
  write('RESULTS.json',result);console.log(JSON.stringify({scope:result.scope,pass:result.pass,complete:result.complete,passed:result.passed,failed:result.failed,error:result.error,blocked:result.blocked,missingAcceptance:result.missingAcceptance}));
   process.exitCode=result.error||result.blocked||result.settingsSafety?.restore?.ok===false?2:result.failed?1:mode!=='selfcheck'&&!result.complete?2:0;
 }
})();
