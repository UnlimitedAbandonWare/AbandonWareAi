'use strict';
const fs=require('node:fs'),path=require('node:path'),crypto=require('node:crypto'),assert=require('node:assert/strict');
const ROOT=process.env.CHAT_SCENARIO_ROOT||path.resolve(__dirname,'../../..');
const OUT=process.env.CHAT_SCENARIO_OUT||path.join(ROOT,'output','playwright','chat-native-gate-scenarios');
const {chromium}=require(path.join(ROOT,'var','input-verify','node_modules','playwright-core'));
const ORIGIN='http://127.0.0.1:49173',STATIC=path.join(ROOT,'main','resources','static');
const rows=['a','b','c'].map((id,index)=>({id:'fixture:'+id,modelId:'fixture:'+id,provider:'Fixture',selectable:true,status:'configured',defaultChoice:index===0}));
const pref={revision:1,hash:null,defaultsVersion:'fixture-v1',sources:{},overrides:{},effective:{model:'fixture:b',modelSelectionMode:'strict'},factoryDefaults:{},ownerScopeId:null};
const delay=ms=>new Promise(resolve=>setTimeout(resolve,ms)),sha=bytes=>crypto.createHash('sha256').update(bytes).digest('hex');
const cache=new Map(),pins={};
function readFile(file){if(!cache.has(file)){const actual=process.env.CHAT_SCENARIO_BRIDGE_PATH&&file===path.join(STATIC,'js','chat-settings-bridge.js')?process.env.CHAT_SCENARIO_BRIDGE_PATH:file;const bytes=fs.readFileSync(actual);cache.set(file,bytes);pins[path.relative(ROOT,file).replaceAll('\\','/')]=sha(bytes);}return cache.get(file);}
const mime=file=>({'.html':'text/html','.js':'application/javascript','.css':'text/css','.svg':'image/svg+xml','.png':'image/png','.woff':'font/woff','.woff2':'font/woff2','.ico':'image/x-icon','.json':'application/json'})[path.extname(file)]||'application/octet-stream';
const deferred=()=>{let resolve;const promise=new Promise(r=>resolve=r);return{promise,resolve};};
async function launch(){for(const channel of ['msedge','chrome']){try{return await chromium.launch({headless:true,channel});}catch(error){console.log('launch '+channel+': '+String(error.message).split('\n')[0]);}}return chromium.launch({headless:true});}
async function fixture(browser,{existing=false,prefsMode='success',catalogMode='success'}={}){
  const context=await browser.newContext({viewport:{width:1280,height:800}}),page=await context.newPage();page.setDefaultTimeout(5000);
  const stats={streams:[],preferences:[],catalog:[],unexpected:[],api:[],errors:[],rejections:[]},prefsHold=deferred(),catalogHold=deferred();
  let currentPrefs=prefsMode,currentCatalog=catalogMode;
  await context.addInitScript(({existing})=>{
    if(existing){sessionStorage.setItem('chat.currentSessionId','991');sessionStorage.setItem('chat.controlSettings',JSON.stringify({model:'fixture:c',modelSelectionMode:'strict',searchMode:'OFF',useRag:false,source:'user'}));}
    window.addEventListener('unhandledrejection',event=>{(window.__fixtureRejections||=[]).push(String(event.reason?.message||event.reason));});
  },{existing});
  page.on('pageerror',error=>stats.errors.push(error.message));
  await page.route('**/*',async route=>{
    const request=route.request(),url=new URL(request.url());
    if(url.origin!==ORIGIN||url.port==='18180'){stats.unexpected.push({method:request.method(),origin:url.origin,path:url.pathname});await route.abort('blockedbyclient');return;}
    const json=(status,body)=>route.fulfill({status,contentType:'application/json',body:JSON.stringify(body)});
    if(url.pathname.startsWith('/api/')){
      stats.api.push(request.method()+' '+url.pathname);
      if(url.pathname==='/api/chat/stream'){const done=deferred();stats.streams.push({body:request.postDataJSON(),route,done});await done.promise;return;}
      if(url.pathname==='/api/settings/preferences'){
        stats.preferences.push({method:request.method()});
        if(request.method()!=='GET')return json(409,{code:'unexpected_preference_write'});
        if(currentPrefs==='pending')await prefsHold.promise;
        return currentPrefs==='failure'?json(503,{code:'fixture_unavailable'}):json(200,pref);
      }
      if(url.pathname==='/api/chat/models'||url.pathname==='/api/chat/models/recheck'){
        stats.catalog.push({path:url.pathname});if(currentCatalog==='pending')await catalogHold.promise;
        return currentCatalog==='failure'?json(503,{code:'fixture_unavailable'}):json(200,rows);
      }
      if(url.pathname==='/api/chat/sessions')return json(200,[]);
      if(url.pathname==='/api/chat/sessions/991')return json(200,{id:991,found:true,messages:[],turnTraces:[],settings:{model:'fixture:c',modelSelectionMode:'strict',searchMode:'OFF',useRag:false}});
      if(url.pathname==='/api/chat/state')return json(200,{persisted:false,attachable:false});
      if(url.pathname==='/api/chat/ack')return json(200,{acknowledged:true});
      if(url.pathname==='/api/chat/ui-heartbeat')return json(200,{status:'ok'});
      return json(404,{code:'fixture_unregistered'});
    }
    let file=url.pathname==='/chat'?path.join(ROOT,'main','resources','templates','chat-ui.html'):path.resolve(STATIC,'.'+decodeURIComponent(url.pathname));
    if(file!==path.join(ROOT,'main','resources','templates','chat-ui.html')&&!file.startsWith(STATIC+path.sep)){stats.unexpected.push({path:url.pathname});await route.abort('blockedbyclient');return;}
    if(!fs.existsSync(file)||!fs.statSync(file).isFile())return route.fulfill({status:404,body:'fixture static missing'});
    await route.fulfill({status:200,contentType:mime(file),body:readFile(file)});
  });
  await page.goto(ORIGIN+'/chat',{waitUntil:'domcontentloaded',timeout:15000});
  await page.locator('#messageInput').waitFor();
  const h={context,page,stats,prefs(value){currentPrefs=value;prefsHold.resolve();},catalog(value){currentCatalog=value;catalogHold.resolve();},
    async settled(){await page.waitForFunction(()=>document.querySelector('#modelSelect')?.dataset.awxModelCatalogHydrated==='true',null,{timeout:7000});await delay(30);},
    async open(){await page.waitForFunction(()=>document.querySelector('#modelSelect')?.dataset.awxSettingsReady==='ready'&&!document.querySelector('#messageInput')?.disabled,null,{timeout:7000});},
    async picker(){const outer=page.locator('details.answer-tools').first();if(await outer.getAttribute('open')===null)await outer.locator(':scope > summary').click();const settings=page.locator('details.response-settings');if(await settings.getAttribute('open')===null)await settings.locator(':scope > summary').click();await page.locator('#modelBrowserTrigger').click();},
    async closeSettings(){const outer=page.locator('details.answer-tools').first();if(await outer.getAttribute('open')!==null)await outer.locator(':scope > summary').click();},
    async choose(id){await h.picker();await page.locator('.model-choice-select[data-model-id="'+id+'"]').click();await h.closeSettings();},
    async refresh(value){currentCatalog=value;await h.picker();await page.locator('[data-model-refresh]').click();await page.waitForFunction(()=>!document.querySelector('[data-model-refresh]')?.disabled,null,{timeout:7000});await page.locator('[data-model-close]').click();await h.closeSettings();},
    async streamCount(count,timeout=2500){await page.waitForFunction(()=>true);const end=Date.now()+timeout;while(stats.streams.length<count&&Date.now()<end)await delay(20);assert.equal(stats.streams.length,count,'native handler must issue expected mocked stream POST count');},
    async complete(index=0){const stream=stats.streams[index];await stream.route.fulfill({status:200,contentType:'text/event-stream',body:'event: final\ndata: '+JSON.stringify({data:'synthetic completed answer'})+'\n\n'});stream.done.resolve();await page.waitForFunction(()=>!document.querySelector('#messageInput')?.disabled,null,{timeout:7000});},
    async fail(index=0){const stream=stats.streams[index];await stream.route.fulfill({status:503,contentType:'application/json',body:JSON.stringify({code:'backend_unavailable'})});stream.done.resolve();await page.waitForFunction(()=>!document.querySelector('#messageInput')?.disabled,null,{timeout:7000});},
    async measure(){return page.evaluate(()=>({model:document.querySelector('#modelSelect')?.value,mode:document.querySelector('#modelSelectionMode')?.value,ready:document.querySelector('#modelSelect')?.dataset.awxSettingsReady,input:document.querySelector('#messageInput')?.value,inputDisabled:document.querySelector('#messageInput')?.disabled,sendDisabled:document.querySelector('#sendBtn')?.disabled,rejections:window.__fixtureRejections||[]}));}};
  return h;
}
const cases={
  existing_catalog_first_complete_failure:async h=>{
    await h.settled();await h.page.locator('#messageInput').fill('synthetic first');await h.open();await h.page.locator('#sendBtn').click();await h.streamCount(1);
    await h.choose('fixture:b');assert.equal((await h.measure()).sendDisabled,true);await h.page.keyboard.press('Enter');await h.page.locator('#sendBtn').click({force:true});await delay(60);assert.equal(h.stats.streams.length,1,'busy native events cannot duplicate stream');
    await h.complete();assert.equal((await h.measure()).input,'');await h.page.locator('#messageInput').fill('synthetic second');await h.page.locator('#messageInput').press('Enter');await h.streamCount(2);await h.fail(1);assert.equal((await h.measure()).input,'synthetic second');
    await h.page.locator('#sendBtn').click();await h.streamCount(3);await h.complete(2);h.prefs('success');
  },
  existing_pref_failure_catalog_recovery:async h=>{
    await h.settled();await h.open();await h.refresh('failure');assert.equal((await h.measure()).sendDisabled,true);await h.refresh('success');await h.choose('fixture:b');await h.open();
    await h.page.locator('#messageInput').fill('synthetic recovered');await h.page.locator('#messageInput').press('Enter');await h.streamCount(1);await h.complete();assert.equal(h.stats.streams[0].body.model,'fixture:b');
  },
  fresh_pref_failure_explicit_catalog_recovery:async h=>{
    await h.settled();await h.choose('fixture:b');await h.open();const mode=(await h.measure()).mode;await h.refresh('failure');await h.refresh('success');assert.equal((await h.measure()).mode,mode,'catalog refresh retains explicit selection mode');
    await h.page.locator('#messageInput').fill('synthetic recovered fresh');await h.page.locator('#sendBtn').click();await h.streamCount(1);assert.equal(h.stats.streams[0].body.model,'fixture:b');await h.complete();
  },
  fresh_pending_preferences_native_capture:async h=>{
    await h.settled();await h.page.locator('#messageInput').fill('synthetic pending defaults');await h.page.locator('#sendBtn').click({force:true});await h.page.locator('#messageInput').press('Enter');await delay(100);assert.equal(h.stats.streams.length,0,'actual capture must block pending fresh defaults');
    h.prefs('success');await h.open();await h.page.locator('#sendBtn').click();await h.streamCount(1);assert.equal(h.stats.streams[0].body.model,'fixture:b');await h.complete();
  }
};
(async()=>{
  fs.mkdirSync(path.join(OUT,'output','playwright'),{recursive:true});const browser=await launch(),results=[];
  try{for(const [name,body]of Object.entries(cases)){
    const options=name.startsWith('existing_catalog_first')?{existing:true,prefsMode:'pending'}:name.startsWith('existing_')?{existing:true,prefsMode:'failure'}:name.includes('fresh_pending')?{prefsMode:'pending'}:{prefsMode:'failure'};
    const h=await fixture(browser,options),run={name,options,status:'NOT_RUN'};
    try{await body(h);run.status='PASS';}catch(error){run.status='FAIL';run.error=error.message;}
    run.measure=await h.measure();run.counts={mockStreamPosts:h.stats.streams.length,preferenceWrites:h.stats.preferences.filter(p=>p.method!=='GET').length,unexpectedRequests:h.stats.unexpected.length};run.pageErrors=h.stats.errors;run.mockApiRequests=h.stats.api;
    if(run.counts.preferenceWrites||run.counts.unexpectedRequests||run.pageErrors.length||run.measure.rejections.length){run.status='FAIL';run.additionalFailure='unexpected mutation/network/page error';}
    await h.page.screenshot({path:path.join(OUT,'output','playwright',name+'.png')});results.push(run);fs.writeFileSync(path.join(OUT,'partial-results.json'),JSON.stringify({results,pins},null,2)+'\n');console.log(JSON.stringify(run));
    for(const stream of h.stats.streams){stream.done.resolve();}await h.context.close();
  }}finally{await browser.close();}
  const receipt={runId:'native-scenarios-'+crypto.randomUUID(),atUtc:new Date().toISOString(),browser:'headless Chromium-family native DOM',realApi:'NOT_RUN',allRequestsIntercepted:true,results,pins};fs.writeFileSync(path.join(OUT,'results.json'),JSON.stringify(receipt,null,2)+'\n');console.log(JSON.stringify({runId:receipt.runId,pass:results.filter(r=>r.status==='PASS').length,fail:results.filter(r=>r.status==='FAIL').length}));process.exitCode=results.every(r=>r.status==='PASS')?0:1;
})().catch(error=>{console.error(error.stack);process.exitCode=3;});
