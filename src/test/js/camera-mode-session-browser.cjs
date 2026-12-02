'use strict';
// Test-only browser composition. Product modules are byte-exact; app/relay composition is synthetic.
const fs=require('node:fs'),path=require('node:path'),crypto=require('node:crypto');
const ROOT=path.resolve(__dirname,'../../..'),STATIC=path.join(ROOT,'main/resources/static');
const arg=name=>{const i=process.argv.indexOf('--'+name);return i<0?null:process.argv[i+1];};
const OUT=path.resolve(arg('out')||path.join(ROOT,'output/playwright/camera-session-'+Date.now()));
if(!OUT.startsWith(path.join(ROOT,'output/playwright')+path.sep))throw Error('test_output_must_be_under_output_playwright');
if(fs.existsSync(path.join(OUT,'RESULTS.json')))throw Error('test_output_exists_choose_fresh_path');
const PLAYWRIGHT=arg('playwright')||'C:/Users/nninn/AppData/Local/npm-cache/_npx/e41f203b7505f1fb/node_modules/playwright';
const {chromium}=require(PLAYWRIGHT),ORIGIN='http://127.0.0.1:49598';
const channel=arg('channel')||'chrome';if(!['chrome','msedge'].includes(channel))throw Error('installed_browser_channel_required');
const scenario=arg('scenario')||'camera';if(!['camera','aliases'].includes(scenario))throw Error('test_scenario_invalid');
const sha=bytes=>crypto.createHash('sha256').update(bytes).digest('hex');
const inputs=new Map(),assertions=[],stages=[],results={scope:'synthetic_browser_components_only',scenario,channel,chromiumSandbox:true,hardware:false,backendWakeParser:false,provider:false,operatingRequests:0,unexpectedNetwork:0};
fs.mkdirSync(OUT,{recursive:true});
let completed=false;
const progress=stage=>{results.stage=stage;fs.writeFileSync(path.join(OUT,'PROGRESS.json'),JSON.stringify({stage,utc:new Date().toISOString(),pid:process.pid}));};
process.on('exit',()=>{if(!completed){fs.writeFileSync(path.join(OUT,'INCOMPLETE.json'),JSON.stringify({stage:results.stage,assertions:assertions.length,pass:false}));process.exitCode=2;}});
function freeze(dir){for(const entry of fs.readdirSync(dir,{withFileTypes:true})){const p=path.join(dir,entry.name);if(entry.isDirectory())freeze(p);else if(/\.(js|html|css|png|webmanifest)$/.test(entry.name))inputs.set('/'+path.relative(STATIC,p).replaceAll('\\','/'),fs.readFileSync(p));}}
freeze(path.join(STATIC,'assets/display'));
inputs.set('/js/vendor/chat/marked-18.0.14.min.js',fs.readFileSync(path.join(STATIC,'js/vendor/chat/marked-18.0.14.min.js')));
const baseline=[...inputs].map(([url,bytes])=>({path:'main/resources/static'+url,sha256:sha(bytes)}));
fs.writeFileSync(path.join(OUT,'INPUTS.json'),JSON.stringify({oracleSha256:sha(fs.readFileSync(__filename)),inputs:baseline},null,2));
const check=(name,actual,expected)=>{assertions.push({name,pass:actual===expected,actual,expected});};
const within=(work,ms,label)=>{let timer;return Promise.race([work,new Promise((_,reject)=>{timer=setTimeout(()=>reject(Object.assign(Error(label),{code:label})),ms);})]).finally(()=>clearTimeout(timer));};
const settings={enabled:true,wakeWord:'노바',cameraWakeWord:'데빈',utteranceQuietMs:1200,followupIdleMs:20000,wakeListenTimeoutMs:8000,answerLengthChars:400,presentation:{},snapshot:{enabled:false,source:'FOLD_REAR',cameraAllowed:true}};
let persistedSettings=structuredClone(settings),settingsVersion=1;
// Only device acquisition is substituted. Real video/canvas, JPEG encode and product snapshotter run.
function mediaFixture(){
  const stats={opens:0,stops:0,streams:[],frame:0};
  function paint(canvas,n){const c=canvas.getContext('2d');c.fillStyle=['#537dc2','#c26a53','#53aa7b'][n%3];c.fillRect(0,0,480,320);c.fillStyle='white';c.font='30px sans-serif';c.fillText('SYNTHETIC OBJECT '+n,25,80);c.fillRect(30+n*20,130,100,110);c.fillStyle='black';c.fillText(n>0?'12,000 KRW':'TEST FIXTURE',170,210);}
  Object.defineProperty(navigator,'mediaDevices',{configurable:true,value:{
    enumerateDevices:async()=>[{kind:'videoinput',deviceId:'synthetic-rear-camera'}],
    getUserMedia:async constraints=>{
      if(constraints.audio||!constraints.video)throw Error('fixture_video_only');
      const canvas=document.createElement('canvas');canvas.width=480;canvas.height=320;paint(canvas,stats.frame);
      const stream=canvas.captureStream(4),track=stream.getVideoTracks()[0],stop=track.stop.bind(track);
      track.getSettings=()=>({facingMode:'environment',width:480,height:320});track.stop=()=>{if(track.readyState!=='ended')stats.stops++;stop();};
      stats.opens++;stats.streams.push({canvas,stream});return stream;
    }
  }});
  window.CameraSessionFixture={nextFrame:n=>{stats.frame=n;for(const s of stats.streams)paint(s.canvas,n);},stats:()=>({opens:stats.opens,stops:stats.stops,live:stats.streams.flatMap(s=>s.stream.getTracks()).filter(t=>t.readyState==='live').length})};
}
function phoneBridge(config){
  const settings=config.settings,uploads=[],calls=[];let controls,version=0,closed=false,focus=null;
  const state={assistId:'11111111-1111-4111-8111-111111111111',epoch:1,ready:true,connection:'READY',focusProducer:true,focusControl:null};
  const baseFocus=(n,phase,answer='')=>({active:!closed&&phase!=='OFF',serverInstanceId:'synthetic-server',activationId:'synthetic-camera-session',turnId:'synthetic-turn-'+n,stateVersion:++version,phase,questionText:'합성 물체 질문 '+n,draftText:'',answerText:answer,answerVersion:n+1,answerComplete:phase==='ANSWER_READY',idleRemainingMs:20000,renderTarget:'lens',cameraMode:!closed&&phase!=='OFF'&&n<3,diagnosticUrl:'https://fixture.invalid/internal',imageUrl:'data:image/jpeg;base64,SYNTHETIC_ONLY',internalDiagnostic:'Plan=internal Mode=CAMERA Aux=fixture Guard=private'});
  const update=()=>{state.focus=focus;controls.update(state);};
  const client={state,focusRequest:async(route,body={})=>{
    calls.push(route);
    if(route==='settings/read')return fetch('/fixture/settings').then(r=>r.json());
    if(route==='settings')return fetch('/fixture/settings',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}).then(r=>r.json());
    if(route==='snapshot/claim')return {claimed:true,granted:true};
    if(route==='snapshot/result'){
      if(body.imageBase64){uploads.push({bytes:Math.floor(body.imageBase64.length*3/4),mime:body.imageMediaType,image:body.imageBase64});
        const n=uploads.length-1,answer=n===0?'검은 합성 물체의 형태와 표면을 확인했습니다.':n===1?'합성 가격표에 12,000원이 보입니다.':'표시 가격은 12,000원이며 실거래가는 확인하지 않았습니다.';
        state.focusControl=null;focus=baseFocus(n,'ANSWER_READY',answer);setTimeout(update,0);
      }return {accepted:true};
    }
    if(route==='close'){closed=true;focus=baseFocus(4,'OFF');setTimeout(update,0);return {accepted:true};}
    return {accepted:true,settingsVersion:1,settings,turns:[]};
  }};
  const ready=()=>{document.getElementById('app').classList.add('phone');controls=NovaFocusControls.mount({host:window,document,client});focus=baseFocus(0,'OFF');state.focus=focus;controls.update(state);
    window.CameraModeScenario={
      question:n=>{CameraSessionFixture.nextFrame(n);focus=baseFocus(n,'SNAPSHOT');state.focusControl={kind:'snapshot',trigger:n===0?'camera_wake':'camera_followup',source:'FOLD_REAR',requestId:'synthetic-request-'+n,captureId:'synthetic-capture-'+n,expiresInMs:12000,claimed:false};update();},
      nova:()=>{state.focusControl=null;focus=baseFocus(3,'LISTENING');focus.cameraMode=false;update();},
      close:()=>controls.close(),
      read:()=>({focus,uploads:uploads.map(u=>({bytes:u.bytes,mime:u.mime})),uploadImages:uploads.map(u=>u.image),calls:[...calls],media:CameraSessionFixture.stats()}),
      dispose:()=>controls.dispose()
    };
  };
  if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',ready,{once:true});else ready();
}
function lensBridge(){
  const ready=()=>{const projection=NovaFocus.createProjection({host:window,document,target:'lens',panel:document.getElementById('nova-focus'),status:document.getElementById('nova-status'),draft:document.getElementById('nova-draft'),question:document.getElementById('nova-question'),answer:document.getElementById('nova-answer'),receipt:()=>{}});
    window.CameraLensScenario={render:focus=>projection.update(focus,true,'READY'),dispose:()=>projection.dispose()};};
  if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',ready,{once:true});else ready();
}
const phoneScript='('+phoneBridge.toString()+')('+JSON.stringify({settings})+');',lensScript='('+lensBridge.toString()+')();';
const scriptSwap=(text,name,replacement)=>text.replace(new RegExp('(<script\\b[^>]*src=["\\\'])[^"\\\']*'+name+'\\.js[^"\\\']*(["\\\'][^>]*>\\s*</script>)','i'),'$1'+replacement+'$2');
async function routeAll(route){
  const req=route.request(),url=new URL(req.url());
  if(url.origin!==ORIGIN){results.unexpectedNetwork++;return route.abort();}
  if(url.pathname==='/fixture/phone.js')return route.fulfill({contentType:'text/javascript',body:phoneScript});
  if(url.pathname==='/fixture/lens.js')return route.fulfill({contentType:'text/javascript',body:lensScript});
  if(url.pathname==='/fixture/settings'){
    if(req.method()==='POST'){const body=JSON.parse(req.postData());persistedSettings=structuredClone(body.settings);settingsVersion++;}
    return route.fulfill({contentType:'application/json',body:JSON.stringify({settingsVersion,settings:persistedSettings})});
  }
  const bytes=inputs.get(url.pathname);
  if(bytes&&req.method()==='GET'){
    let body=bytes;if(url.pathname==='/assets/display/index.html')body=Buffer.from(scriptSwap(bytes.toString(),'app','/fixture/phone.js'));
    if(url.pathname==='/assets/display/meta/index.html')body=Buffer.from(scriptSwap(bytes.toString(),'receiver','/fixture/lens.js'));
    const ext=path.extname(url.pathname),type={'.js':'text/javascript','.html':'text/html','.css':'text/css','.png':'image/png','.webmanifest':'application/manifest+json'}[ext];
    return route.fulfill({status:200,contentType:type,body});
  }
  if(url.pathname.startsWith('/api/'))return route.fulfill({status:200,contentType:'application/json',body:'{"accepted":true,"models":[]}'});
  results.unexpectedNetwork++;return route.abort();
}
async function until(page,condition,label,timeout=9000){progress(label);await page.waitForFunction(condition,null,{timeout});stages.push(label);}
let browser,phoneContext,lensContext,phone,lens;
(async()=>{
  try{
    progress('launch_sandboxed_browser');
    browser=await chromium.launch({channel,headless:true,chromiumSandbox:true,args:['--disable-gpu'],timeout:20000});
    progress('create_isolated_contexts');
    phoneContext=await within(browser.newContext({viewport:{width:412,height:915},serviceWorkers:'block'}),12000,'PHONE_CONTEXT_TIMEOUT');lensContext=await within(browser.newContext({viewport:{width:600,height:600},serviceWorkers:'block'}),12000,'LENS_CONTEXT_TIMEOUT');
    for(const context of [phoneContext,lensContext])await context.route('**/*',routeAll);
    await phoneContext.addInitScript(mediaFixture);phone=await within(phoneContext.newPage(),12000,'PHONE_PAGE_TIMEOUT');lens=await within(lensContext.newPage(),12000,'LENS_PAGE_TIMEOUT');
    await phone.goto(ORIGIN+'/assets/display/index.html',{waitUntil:'domcontentloaded'});await lens.goto(ORIGIN+'/assets/display/meta/index.html',{waitUntil:'domcontentloaded'});
    await until(phone,()=>!!window.CameraModeScenario,'phone_fixture_ready');await until(lens,()=>!!window.CameraLensScenario,'lens_fixture_ready');
    if(scenario==='aliases'){
      progress('alias_open_settings');await phone.locator('#advanced-settings > summary').click({timeout:5000});await phone.locator('#nova-settings > summary').click({timeout:5000});
      const editor=phone.locator('#nf-camera-aliases'),aliases=['보여줘','비전','살펴봐'];
      progress('alias_edit_second_and_third');
      for(let n=0;n<aliases.length;n++){await phone.locator('#nf-camera-alias-new').fill(aliases[n]);await phone.locator('#nf-camera-alias-add').click({timeout:5000});if(n===1)check('second_alias_ui_added',(await editor.inputValue()).split('\n').length,2);if(n===2)check('third_alias_ui_added',(await editor.inputValue()).split('\n').length,3);}
      check('three_alias_rows_in_add_ui',(await phone.locator('#nf-camera-alias-list li > span').allTextContents()).join('\n'),aliases.join('\n'));
      progress('alias_click_save');await phone.locator('#nf-save').click({timeout:5000});await until(phone,()=>CameraModeScenario.read().calls.includes('settings'),'alias_save_request');await phone.waitForTimeout(100);
      check('three_aliases_in_actual_ui_save_payload',JSON.stringify(persistedSettings.cameraAliases),JSON.stringify(aliases));
      await phone.reload({waitUntil:'domcontentloaded'});await until(phone,()=>!!window.CameraModeScenario,'alias_reload');await phone.waitForTimeout(100);
      progress('alias_reopen_after_reload');await phone.locator('#advanced-settings > summary').click({timeout:5000});await phone.locator('#nova-settings > summary').click({timeout:5000});
      check('aliases_survive_reload_via_synthetic_settings_transport',await phone.locator('#nf-camera-aliases').inputValue(),aliases.join('\n'));
      check('legacy_camera_wake_preserved',await phone.locator('#nf-camera-wake').inputValue(),'데빈');check('alias_edit_does_not_capture_camera',(await phone.evaluate(()=>CameraModeScenario.read())).media.opens,0);
      await phone.locator('#nf-camera-aliases').scrollIntoViewIfNeeded();await phone.screenshot({path:path.join(OUT,'phone-camera-aliases-reloaded.png')});fs.writeFileSync(path.join(OUT,'UI-SAVED-CAMERA-ALIASES.json'),JSON.stringify({cameraWakeWord:persistedSettings.cameraWakeWord,cameraAliases:persistedSettings.cameraAliases},null,2));results.aliasUiPass=assertions.length===7&&assertions.every(x=>x.pass);results.missingAcceptance=['real_backend_recognition_of_each_saved_alias'];return;
    }
    await phone.waitForTimeout(100);let row=await phone.evaluate(()=>CameraModeScenario.read());check('no_capture_before_explicit_wake',row.media.opens,0);
    for(let n=0;n<3;n++){
      await phone.evaluate(n=>{window.__expectedIndex=n;},n);
      await phone.evaluate(n=>CameraModeScenario.question(n),n);
      try{await until(phone,()=>CameraModeScenario.read().uploads.length>window.__expectedIndex,'upload_'+n,6000);}catch{}
      // The fixture index is set only by the driver, never by a product callback.
      row=await phone.evaluate(()=>CameraModeScenario.read());
      if(row.uploads.length!==n+1){await phone.waitForTimeout(300);row=await phone.evaluate(()=>CameraModeScenario.read());}
      check('question_'+n+'_one_upload',row.uploads.length,n+1);check('question_'+n+'_same_camera_stream',row.media.opens,1);check('question_'+n+'_camera_kept_live',row.media.live,1);
      await lens.evaluate(f=>CameraLensScenario.render(f),row.focus);let complete=false;
      if(row.focus.answerComplete===true)try{await lens.waitForFunction(expected=>document.getElementById('nova-answer').textContent.replace(/\s/g,'')===expected.replace(/\s/g,''),row.focus.answerText,{timeout:7000});complete=true;}catch{}
      const text=await lens.locator('#nova-answer').innerText();check('question_'+n+'_lens_answer_present',complete&&row.focus.answerComplete===true&&text.trim().length>0,true);check('question_'+n+'_no_url_or_internal_marker',/https?:|data:image|blob:|SYNTHETIC_ONLY|Plan=|Aux=|Guard=|WebFailSoft/.test(text),false);
      if(n===0){const count=row.uploads.length;await phone.waitForTimeout(500);check('idle_does_not_upload_frames',(await phone.evaluate(()=>CameraModeScenario.read())).uploads.length,count);}
    }
    row=await phone.evaluate(()=>CameraModeScenario.read());check('three_distinct_fresh_frames',new Set(row.uploadImages.map(sha)).size,3);
    await phone.screenshot({path:path.join(OUT,'phone-camera-session.png')});await lens.screenshot({path:path.join(OUT,'lens-camera-answer.png')});
    await phone.evaluate(()=>CameraModeScenario.nova());await phone.waitForTimeout(100);row=await phone.evaluate(()=>CameraModeScenario.read());check('nova_releases_camera',row.media.live,0);check('nova_does_not_capture_again',row.media.opens,1);check('nova_voice_state',row.focus.phase,'LISTENING');
    await phone.evaluate(()=>CameraModeScenario.close());await phone.waitForTimeout(100);row=await phone.evaluate(()=>CameraModeScenario.read());check('close_releases_all_camera_tracks',row.media.live,0);check('no_settings_or_takeover_request',row.calls.some(x=>/settings$|takeover|activate/.test(x)),false);
    check('no_operating_network',results.unexpectedNetwork,0);
  }catch(error){results.failure={name:error.name,code:/^[A-Z0-9_]+$/.test(error.code||'')?error.code:null,messageHash:sha(String(error.message)),stage:results.stage};if(phone)try{await within(phone.screenshot({path:path.join(OUT,'phone-failure.png')}),3000,'FAILURE_SHOT_TIMEOUT');}catch{}}
  finally{
    progress('cleanup');
    try{if(phone)await phone.evaluate(()=>window.CameraModeScenario?.dispose());if(lens)await lens.evaluate(()=>window.CameraLensScenario?.dispose());}catch{}
    results.cleanupErrors=0;for(const context of [phoneContext,lensContext])if(context)try{await within(context.close(),5000,'CONTEXT_CLOSE_TIMEOUT');}catch{results.cleanupErrors++;}if(browser)try{await within(browser.close(),5000,'BROWSER_CLOSE_TIMEOUT');}catch{results.cleanupErrors++;}
    results.completedUtc=new Date().toISOString();results.browserClosed=!!browser&&results.cleanupErrors===0;results.assertions=assertions;results.stages=stages;results.pass=assertions.length===(scenario==='camera'?24:7)&&assertions.every(x=>x.pass)&&!results.failure&&results.cleanupErrors===0&&!results.missingAcceptance?.length;
    results.sourceDrift=baseline.filter(x=>sha(fs.readFileSync(path.join(ROOT,x.path)))!==x.sha256).map(x=>x.path);
    fs.writeFileSync(path.join(OUT,'RESULTS.json'),JSON.stringify(results,null,2));
    completed=true;
    console.log(JSON.stringify({pass:results.pass,passCount:assertions.filter(x=>x.pass).length,failCount:assertions.filter(x=>!x.pass).length,failure:results.failure||null,results:path.relative(ROOT,path.join(OUT,'RESULTS.json'))}));if(!results.pass)process.exitCode=results.failure||results.cleanupErrors||results.missingAcceptance?.length?2:1;
  }
})().catch(error=>{console.error(JSON.stringify({fatal:error.name,messageHash:sha(String(error.message))}));process.exitCode=2;});
