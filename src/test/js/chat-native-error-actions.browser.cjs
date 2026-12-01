'use strict';
const fs=require('node:fs'),path=require('node:path'),crypto=require('node:crypto'),assert=require('node:assert/strict');
const ROOT=process.env.CHAT_ERROR_ROOT||path.resolve(__dirname,'../../..'),OUT=process.env.CHAT_ERROR_OUT||path.join(ROOT,'output','playwright','chat-native-error-actions');
const fixtureFile=path.join(ROOT,'src','test','js','chat-native-gate-scenarios.browser.cjs'),fixtureSource=fs.readFileSync(fixtureFile,'utf8'),boundary=fixtureSource.indexOf('\n(async()=>{');assert.ok(boundary>0);
process.env.CHAT_SCENARIO_ROOT=ROOT;process.env.CHAT_SCENARIO_OUT=OUT;delete process.env.CHAT_SCENARIO_BRIDGE_PATH;
// Reuse the approved fixture unchanged. Preview may substitute only this task's
// chat.js bytes when the fixture reads that exact source; no URL/server changes.
const fixtureFs=Object.create(fs);fixtureFs.readFileSync=(file,...options)=>fs.readFileSync(process.env.CHAT_ERROR_SOURCE_OVERRIDE&&path.resolve(String(file))===path.join(ROOT,'main','resources','static','js','chat.js')?process.env.CHAT_ERROR_SOURCE_OVERRIDE:file,...options);
const fixtureRequire=name=>name==='node:fs'?fixtureFs:require(name);
const {fixture,launch,delay,pins}=Function('require','__dirname',fixtureSource.slice(0,boundary)+';return {fixture,launch,delay,pins};')(fixtureRequire,path.dirname(fixtureFile));
const sha=file=>crypto.createHash('sha256').update(fs.readFileSync(file)).digest('hex');
const sourcePaths=['main/resources/static/js/chat.js','main/resources/static/js/chat-settings-bridge.js','main/resources/static/js/chat-model-picker.js','src/test/js/chat-native-gate-scenarios.browser.cjs'];
const before=Object.fromEntries(sourcePaths.map(rel=>[rel,sha(path.join(ROOT,rel))]));
async function start(h,text){await h.settled();await h.open();await h.page.locator('#messageInput').fill(text);await h.page.locator('#sendBtn').click();await h.streamCount(1);}
async function reject(h,code,status=400,headers={}){
 const stream=h.stats.streams[0];await stream.route.fulfill({status,contentType:'application/json',headers,body:JSON.stringify({reasonCode:code,content:'synthetic private error sentinel'})});stream.done.resolve();
 await h.page.locator('.chat-failure-notice').last().waitFor();await h.page.waitForFunction(()=>!document.querySelector('#messageInput')?.disabled,null,{timeout:7000});
 const notice=h.page.locator('.chat-failure-notice').last();assert.equal((await notice.textContent()).includes('synthetic private error sentinel'),false);assert.equal(h.stats.streams.length,1,'failure must not auto-generate retry');return notice;
}
const cases=[
 ...['chat_retrieval_budget_exceeded','chat_provider_budget_exceeded'].map(code=>({name:'search_settings_recovery_'+code,run:async h=>{
  const draft='synthetic budget draft';await start(h,draft);const notice=await reject(h,code);assert.equal((await h.measure()).input,draft);await notice.locator('button').click();
  const control=h.page.locator('#searchModeSelect');assert.equal(await control.isVisible(),true,'recovery must reveal the actual search setting through all closed details ancestors');assert.equal(await control.evaluate(node=>document.activeElement===node),true,'search setting must receive native focus');
  await control.selectOption('OFF');await h.closeSettings();await h.page.locator('#sendBtn').click();await h.streamCount(2);assert.equal(h.stats.streams[1].body.searchMode,'OFF');assert.equal(h.stats.streams[1].body.model,'fixture:c');await h.complete(1);
 }})),
 {name:'model_unavailable_recovery_native_picker',run:async h=>{
  const draft='synthetic unavailable model';await start(h,draft);const notice=await reject(h,'model_unavailable',503);await notice.locator('button').click();assert.equal(await h.page.locator('#modelBrowser').isVisible(),true,'model recovery must expose native picker');
  await h.page.locator('.model-choice-select[data-model-id="fixture:b"]').click();await h.closeSettings();assert.equal((await h.measure()).input,draft);await h.page.locator('#messageInput').press('Enter');await h.streamCount(2);assert.equal(h.stats.streams[1].body.model,'fixture:b');assert.equal(h.stats.streams[1].body.strictModelSelection,true);await h.complete(1);
 }},
 {name:'admission_retry_wait_changed_draft_and_duplicate_guard',run:async h=>{
  const draft='synthetic rate limited draft';await start(h,draft);const notice=await reject(h,'chat_rate_limited',429,{'Retry-After':'2'}),retry=notice.locator('button');assert.equal((await h.measure()).input,draft);assert.equal(await retry.isDisabled(),true,'Retry-After blocks native early click');
  await retry.click({force:true});assert.equal(h.stats.streams.length,1);await h.page.waitForFunction(()=>!document.querySelector('.chat-failure-notice button')?.disabled,null,{timeout:5000});
  await h.page.locator('#messageInput').fill('synthetic changed draft');await retry.click();await delay(50);assert.equal(h.stats.streams.length,1,'historical retry cannot resend a changed draft');
  await h.page.locator('#messageInput').fill(draft);await retry.click();await h.streamCount(2);await retry.click({force:true});await delay(50);assert.equal(h.stats.streams.length,2,'busy retry must not generate duplicate');assert.equal(h.stats.streams[1].body.message,draft);assert.equal(h.stats.streams[1].body.model,'fixture:c');await h.complete(1);
 }}
];
(async()=>{
 fs.mkdirSync(path.join(OUT,'output','playwright'),{recursive:true});const browser=await launch(),results=[];let browserEvidence;
 try{for(const spec of cases){
  const h=await fixture(browser,{existing:true});browserEvidence??={version:browser.version(),userAgent:await h.page.evaluate(()=>navigator.userAgent),fixture:fixtureFile,fixtureSha:sha(fixtureFile),origin:'http://127.0.0.1:49173',serverListenerCreated:false};const result={name:spec.name,status:'NOT_RUN'};
  try{await spec.run(h);result.status='PASS';}catch(error){result.status='FAIL';result.error=error.message;}
  result.measure=await h.measure();result.mockBodies=h.stats.streams.map(stream=>stream.body);result.unexpectedRequests=h.stats.unexpected;result.preferenceWrites=h.stats.preferences.filter(item=>item.method!=='GET').length;result.pageErrors=h.stats.errors;
  if(result.unexpectedRequests.length||result.preferenceWrites||result.pageErrors.length||result.measure.rejections.length){result.status='FAIL';result.additionalFailure='unexpected mutation/network/page error';}
  await h.page.screenshot({path:path.join(OUT,'output','playwright',spec.name+'.png')});results.push(result);console.log(JSON.stringify(result));fs.writeFileSync(path.join(OUT,'partial-results.json'),JSON.stringify({results,browserEvidence},null,2)+'\n');for(const stream of h.stats.streams)stream.done.resolve();await h.context.close();
 }}finally{await browser.close();}
 const after=Object.fromEntries(sourcePaths.map(rel=>[rel,sha(path.join(ROOT,rel))]));assert.deepEqual(after,before);
 const receipt={runId:'native-chat-error-actions-'+crypto.randomUUID(),atUtc:new Date().toISOString(),browserEvidence,chatSourceSha:sha(process.env.CHAT_ERROR_SOURCE_OVERRIDE||path.join(ROOT,'main/resources/static/js/chat.js')),sourceBefore:before,sourceAfter:after,browserResourcePins:pins,results,realBackendAPI:'NOT_RUN',production18180:'NOT_RUN',serverCjsAccess:'NOT_RUN'};fs.writeFileSync(path.join(OUT,'results.json'),JSON.stringify(receipt,null,2)+'\n');console.log(JSON.stringify({runId:receipt.runId,pass:results.filter(r=>r.status==='PASS').length,fail:results.filter(r=>r.status==='FAIL').length}));process.exitCode=results.every(r=>r.status==='PASS')?0:1;
})().catch(error=>{console.error(error.stack);process.exitCode=3;});
