'use strict';
const fs=require('node:fs'),path=require('node:path'),crypto=require('node:crypto'),assert=require('node:assert/strict');
const ROOT=process.env.SETTINGS_BOUNDARY_ROOT||path.resolve(__dirname,'../../..'),OUT=process.env.SETTINGS_BOUNDARY_OUT||path.join(ROOT,'output','playwright','settings-native-lifecycle'),ORIGIN='http://127.0.0.1:49173';
const fixtureFile=path.join(ROOT,'src','test','js','chat-native-gate-scenarios.browser.cjs'),fixtureSource=fs.readFileSync(fixtureFile,'utf8'),boundary=fixtureSource.indexOf('\n(async()=>{');assert.ok(boundary>0);
process.env.CHAT_SCENARIO_ROOT=ROOT;process.env.CHAT_SCENARIO_OUT=OUT;delete process.env.CHAT_SCENARIO_BRIDGE_PATH;
const {fixture,launch,delay,pins}=Function('require','__dirname',fixtureSource.slice(0,boundary)+';return {fixture,launch,delay,pins};')(require,path.dirname(fixtureFile));
const sha=file=>crypto.createHash('sha256').update(fs.readFileSync(file)).digest('hex'),clone=value=>JSON.parse(JSON.stringify(value));
const sourcePaths=['main/resources/templates/settings.html','main/resources/static/js/settings-page.js','main/resources/static/js/chat-settings-bridge.js','src/test/js/chat-native-gate-scenarios.browser.cjs'];
const before=Object.fromEntries(sourcePaths.map(rel=>[rel,sha(path.join(ROOT,rel))]));
const OLD='synthetic saved instructions',FIRST='synthetic submitted instructions',LATER='synthetic later instructions';
async function settingsFixture(browser){
 const h=await fixture(browser),page=h.page;
 if(process.env.SETTINGS_PAGE_SOURCE_OVERRIDE)await page.route(ORIGIN+'/js/settings-page.js',route=>route.fulfill({status:200,contentType:'application/javascript',body:fs.readFileSync(process.env.SETTINGS_PAGE_SOURCE_OVERRIDE)}));
 let revision=10,overrides={model:'fixture:c',modelSelectionMode:'strict',customInstructions:OLD};
 const factoryDefaults={model:'fixture:a',modelSelectionMode:'preferred',customInstructions:'synthetic factory instructions',useRag:true,searchMode:'AUTO',executionMode:'AUTO'};
 const mock={reads:[],patches:[],heldReads:[],heldPatches:[],holdNextRead:false,holdNextPatch:false,failNextPatch:false};
 function snapshot(){return {revision,hash:crypto.createHash('sha256').update(JSON.stringify({revision,overrides})).digest('hex'),defaultsVersion:'fixture-v1',sources:Object.fromEntries(Object.keys({...factoryDefaults,...overrides}).map(key=>[key,Object.hasOwn(overrides,key)?'USER':'FACTORY'])),overrides:clone(overrides),factoryDefaults:clone(factoryDefaults),effective:{...factoryDefaults,...clone(overrides)},ownerScopeId:'f'.repeat(64)};}
 await page.route(ORIGIN+'/settings',route=>route.fulfill({status:200,contentType:'text/html',body:fs.readFileSync(path.join(ROOT,'main','resources','templates','settings.html'))}));
 await page.route(ORIGIN+'/api/settings',route=>route.fulfill({status:403,contentType:'application/json',body:JSON.stringify({code:'fixture_no_admin'})}));
 await page.route(ORIGIN+'/api/settings/preferences',async route=>{
  const json=(status,body)=>route.fulfill({status,contentType:'application/json',body:JSON.stringify(body)}),request=route.request();
  if(request.method()==='GET'){
   const value=snapshot(),read={value};mock.reads.push(read);
   if(mock.holdNextRead){mock.holdNextRead=false;await new Promise(resolve=>mock.heldReads.push({release:async()=>{await json(200,value);resolve();}}));return;}
   await json(200,value);return;
  }
  if(request.method()!=='PATCH')throw new Error('unexpected mock preference method');
  const body=request.postDataJSON(),entry={body,status:'pending'};mock.patches.push(entry);
  async function commit(){if(mock.failNextPatch){mock.failNextPatch=false;entry.status=503;await json(503,{code:'fixture_unavailable'});return;}const current=snapshot();if(body.expectedRevision!==revision||body.expectedHash!==current.hash){entry.status=409;await json(409,{code:'fixture_revision_conflict'});return;}
   for(const key of body.unset||[])delete overrides[key];Object.assign(overrides,body.set);revision++;entry.status=200;await json(200,snapshot());}
  if(mock.holdNextPatch){mock.holdNextPatch=false;await new Promise(resolve=>mock.heldPatches.push({release:async()=>{await commit();resolve();}}));return;}
  await commit();
 });
 page.on('dialog',dialog=>dialog.accept());
 await page.goto(ORIGIN+'/settings',{waitUntil:'domcontentloaded'});
 const text=page.locator('[data-preference="customInstructions"]');await text.waitFor();await page.waitForFunction(old=>document.querySelector('[data-preference="customInstructions"]')?.value===old,OLD,{timeout:7000});
 async function patchCount(count){const end=Date.now()+2500;while(mock.patches.length<count&&Date.now()<end)await delay(15);assert.equal(mock.patches.length,count);}
 async function settle(){await page.waitForFunction(()=>!document.querySelector('#local-save')?.disabled||document.querySelector('[data-preference="customInstructions"]')?.getAttribute('aria-invalid')==='false',null,{timeout:7000});await delay(30);}
 return {...h,page,text,mock,snapshot,patchCount,settle,async type(value){await text.fill(value);},async save(){await page.locator('#local-save').click();},async status(){return page.locator('#local-status').textContent();},async measure(){return page.evaluate(()=>({text:document.querySelector('[data-preference="customInstructions"]')?.value,dirty:document.querySelector('[data-preference="customInstructions"]')?.getAttribute('aria-invalid'),saveDisabled:document.querySelector('#local-save')?.disabled,resetDisabled:document.querySelector('#local-reset')?.disabled,undoHidden:document.querySelector('#local-undo')?.hidden,status:document.querySelector('#local-status')?.textContent,activePreference:document.activeElement?.dataset?.preference,rejections:window.__fixtureRejections||[]}));}};
}
let successfulResetStatus=null;
const cases={
 before_blur_input_save_reload:async h=>{
  await h.type(FIRST);await h.text.press('Home');await h.text.pressSequentially('prefix ');assert.equal((await h.measure()).activePreference,'customInstructions');assert.equal((await h.measure()).saveDisabled,false,'native textarea input must enable Save before blur');assert.equal(h.mock.patches.length,0);
  const typed='prefix '+FIRST;assert.equal(await h.text.inputValue(),typed);await h.save();await h.patchCount(1);await h.settle();assert.equal(h.mock.patches[0].body.set.customInstructions,typed);assert.equal(h.snapshot().overrides.customInstructions,typed);
  await h.page.reload({waitUntil:'domcontentloaded'});await h.page.waitForFunction(value=>document.querySelector('[data-preference="customInstructions"]')?.value===value,typed,{timeout:7000});assert.equal((await h.measure()).dirty,'false');
 },
 delayed_save_later_text_and_second_save:async h=>{
  await h.type(FIRST);h.mock.holdNextPatch=true;await h.save();await h.patchCount(1);await h.type(LATER);assert.equal((await h.measure()).saveDisabled,true,'pending Save remains disabled even after later native input');await h.mock.heldPatches[0].release();await h.settle();
  assert.equal(h.snapshot().overrides.customInstructions,FIRST);assert.equal(await h.text.inputValue(),LATER);assert.equal((await h.measure()).dirty,'true');assert.equal((await h.measure()).saveDisabled,false);await h.save();await h.patchCount(2);await h.settle();assert.equal(h.snapshot().overrides.customInstructions,LATER);
 },
 delayed_reset_retains_later_input_and_explicit_save:async h=>{
  await h.type(FIRST);h.mock.holdNextPatch=true;await h.page.locator('#local-reset').click();await h.patchCount(1);await h.type(LATER);await h.mock.heldPatches[0].release();await h.settle();
  assert.equal(Object.hasOwn(h.snapshot().overrides,'customInstructions'),false);assert.equal(await h.text.inputValue(),LATER);assert.equal((await h.measure()).dirty,'true');assert.equal((await h.measure()).saveDisabled,false);assert.equal(h.mock.patches.length,1,'late draft not auto-saved');await h.save();await h.patchCount(2);await h.settle();assert.equal(h.snapshot().overrides.customInstructions,LATER);
 },
 stale_reload_after_verified_save_does_not_roll_back:async h=>{
  h.mock.holdNextRead=true;await h.page.locator('#local-reload').click();const end=Date.now()+2500;while(!h.mock.heldReads.length&&Date.now()<end)await delay(15);assert.equal(h.mock.heldReads.length,1);
  await h.type(FIRST);await h.save();await h.patchCount(1);await h.settle();await h.mock.heldReads[0].release();await delay(60);assert.equal(await h.text.inputValue(),FIRST);assert.equal((await h.measure()).dirty,'false');
  await h.type(LATER);await h.save();await h.patchCount(2);await h.settle();assert.equal(h.snapshot().overrides.customInstructions,LATER);
 },
 failed_reset_retries_and_preserves_existing_undo:async h=>{
  await h.type(FIRST);h.mock.failNextPatch=true;await h.page.locator('#local-reset').click();await h.patchCount(1);await delay(60);assert.equal(h.mock.patches[0].status,503);assert.equal(await h.text.inputValue(),FIRST);assert.equal(h.snapshot().overrides.customInstructions,OLD);assert.equal((await h.measure()).resetDisabled,false,'failed Reset must permit explicit retry');
  await h.page.locator('#local-reset').click();await h.patchCount(2);await h.page.waitForFunction(()=>!document.querySelector('#local-undo')?.hidden,null,{timeout:7000});successfulResetStatus=await h.status();assert.equal(await h.text.inputValue(),'');assert.equal((await h.measure()).resetDisabled,false);
  await h.page.locator('#local-undo').click();await h.patchCount(3);await h.page.waitForFunction(old=>document.querySelector('[data-preference="customInstructions"]')?.value===old,OLD,{timeout:7000});assert.equal(h.snapshot().overrides.customInstructions,OLD);
 },
 reset_stays_single_flight_until_verified_readback:async h=>{
  h.mock.holdNextRead=true;await h.page.locator('#local-reset').click();await h.patchCount(1);const end=Date.now()+2500;while(!h.mock.heldReads.length&&Date.now()<end)await delay(15);assert.equal(h.mock.heldReads.length,1);const disabledDuringReadback=(await h.measure()).resetDisabled;
  await h.page.locator('#local-reset').click({force:true});await delay(40);const attempts=h.mock.patches.length;await h.mock.heldReads[0].release();await h.page.waitForFunction(()=>!document.querySelector('#local-undo')?.hidden,null,{timeout:7000});
  assert.equal(attempts,1,'Reset readback verification must still reject duplicate native mutation');assert.equal(disabledDuringReadback,true,'Reset remains disabled until verified GET completes');assert.equal((await h.measure()).resetDisabled,false);
 },
 repeated_reset_has_one_pending_mutation_and_success_status:async h=>{
  h.mock.holdNextPatch=true;await h.page.locator('#local-reset').click();await h.patchCount(1);await h.page.locator('#local-reset').click({force:true});await delay(50);const attempts=h.mock.patches.length;
  await h.mock.heldPatches[0].release();await delay(100);assert.equal(attempts,1,'native repeated Reset must not race a second preference mutation');assert.equal(Object.hasOwn(h.snapshot().overrides,'customInstructions'),false);assert.equal((await h.measure()).undoHidden,false);assert.equal((await h.status()).includes('실패'),false,'successful Reset status must not be replaced by its duplicate conflict');assert.notEqual(successfulResetStatus,null);assert.equal(await h.status(),successfulResetStatus,'same successful Reset status as explicit retry control');
 }
};
(async()=>{
 fs.mkdirSync(path.join(OUT,'output','playwright'),{recursive:true});const browser=await launch(),results=[];let browserEvidence;
 try{for(const[name,run]of Object.entries(cases)){
  const h=await settingsFixture(browser);browserEvidence??={version:browser.version(),userAgent:await h.page.evaluate(()=>navigator.userAgent),fixture:fixtureFile,fixtureSha:sha(fixtureFile),origin:ORIGIN,serverListenerCreated:false};const result={name,status:'NOT_RUN'};
  try{await run(h);result.status='PASS';}catch(error){result.status='FAIL';result.error=error.message;}
  result.measure=await h.measure();result.mockPatches=h.mock.patches;result.mockSaved=h.snapshot();result.unexpectedRequests=h.stats.unexpected;result.pageErrors=h.stats.errors;
  if(result.unexpectedRequests.length||result.pageErrors.length||result.measure.rejections.length){result.status='FAIL';result.additionalFailure='unexpected network/page error';}
  await h.page.screenshot({path:path.join(OUT,'output','playwright',name+'.png')});results.push(result);console.log(JSON.stringify(result));fs.writeFileSync(path.join(OUT,'partial-results.json'),JSON.stringify({results,browserEvidence},null,2)+'\n');await h.context.close();
 }}finally{await browser.close();}
 const after=Object.fromEntries(sourcePaths.map(rel=>[rel,sha(path.join(ROOT,rel))]));assert.deepEqual(after,before);
 const receipt={settingsSourceSha:sha(process.env.SETTINGS_PAGE_SOURCE_OVERRIDE||path.join(ROOT,'main/resources/static/js/settings-page.js')),runId:'settings-native-boundaries-'+crypto.randomUUID(),atUtc:new Date().toISOString(),browserEvidence,settingsTemplateSha:before['main/resources/templates/settings.html'],sourceBefore:before,sourceAfter:after,browserResourcePins:pins,results,realBackendAPI:'NOT_RUN',production18180:'NOT_RUN',serverCjsAccess:'NOT_RUN'};fs.writeFileSync(path.join(OUT,'results.json'),JSON.stringify(receipt,null,2)+'\n');console.log(JSON.stringify({runId:receipt.runId,pass:results.filter(r=>r.status==='PASS').length,fail:results.filter(r=>r.status==='FAIL').length}));process.exitCode=results.every(r=>r.status==='PASS')?0:1;
})().catch(error=>{console.error(error.stack);process.exitCode=3;});
