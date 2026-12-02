'use strict';
const fs=require('node:fs'),path=require('node:path'),crypto=require('node:crypto'),assert=require('node:assert/strict');
const ROOT=process.env.CHAT_SERVICE_ROOT||path.resolve(__dirname,'../../..'),OUT=process.env.CHAT_SERVICE_OUT||path.join(ROOT,'output','playwright','chat-native-service-recovery');
const helperFile=path.join(ROOT,'src','test','js','chat-native-error-actions.browser.cjs'),helperSource=fs.readFileSync(helperFile,'utf8'),boundary=helperSource.indexOf('\nconst cases=[');assert.ok(boundary>0);
process.env.CHAT_ERROR_ROOT=ROOT;process.env.CHAT_ERROR_OUT=OUT;
const {fixture,launch,delay,pins,start,reject}=Function('require','__dirname',helperSource.slice(0,boundary)+';return {fixture,launch,delay,pins,start,reject};')(require,path.dirname(helperFile));
const sha=file=>crypto.createHash('sha256').update(fs.readFileSync(file)).digest('hex');
const sourcePaths=['main/resources/static/js/chat.js','main/resources/static/js/chat-settings-bridge.js','src/test/js/chat-native-gate-scenarios.browser.cjs','src/test/js/chat-native-error-actions.browser.cjs'];
const before=Object.fromEntries(sourcePaths.map(rel=>[rel,sha(path.join(ROOT,rel))]));
const cases=[
 ...[{code:'backend_unavailable',status:503},{code:'quota_exceeded',status:429}].map(({code,status})=>({name:'service_status_action_'+code,run:async h=>{
  const draft='synthetic service recovery draft';await start(h,draft);const notice=await reject(h,code,status),readsBefore=h.stats.api.filter(url=>url==='GET /api/chat/ui-heartbeat').length;await notice.locator('button').click();
  assert.equal(await h.page.locator('#debugHeartbeatBar').isVisible(),true,'service recovery must reveal the diagnostic read result through all closed ancestors');
  const end=Date.now()+2500;while(h.stats.api.filter(url=>url==='GET /api/chat/ui-heartbeat').length<=readsBefore&&Date.now()<end)await delay(15);assert.ok(h.stats.api.filter(url=>url==='GET /api/chat/ui-heartbeat').length>readsBefore,'explicit service action requests only mocked read status');
  assert.equal((await h.measure()).input,draft);assert.equal(h.stats.streams.length,1,'service check must not regenerate response');await h.closeSettings();await h.page.locator('#messageInput').press('Enter');await h.streamCount(2);assert.equal(h.stats.streams[1].body.message,draft);assert.equal(h.stats.streams[1].body.model,'fixture:c');await h.complete(1);
 }})),
 {name:'csrf_refresh_preserves_draft_without_automatic_retry',run:async h=>{
  const draft='synthetic csrf recovery draft';await start(h,draft);const notice=await reject(h,'csrf_invalid',403),navigation=h.page.waitForEvent('domcontentloaded');await notice.locator('button').click();await navigation;await h.settled();await h.open();assert.equal((await h.measure()).input,draft,'actual reload restores exact recovery draft');assert.equal(h.stats.streams.length,1,'reload must not auto-submit preserved draft');
  await h.page.locator('#sendBtn').click();await h.streamCount(2);assert.equal(h.stats.streams[1].body.message,draft);assert.equal(h.stats.streams[1].body.model,'fixture:c');await h.complete(1);
 }},
 {name:'forbidden_session_new_chat_preserves_draft_and_forgets_owner',run:async h=>{
  const draft='synthetic denied-session draft';await start(h,draft);const notice=await reject(h,'session_forbidden',403);await notice.locator('button').click();await h.open();assert.equal((await h.measure()).input,draft);assert.equal(await h.page.evaluate(()=>sessionStorage.getItem('chat.currentSessionId')),null);assert.equal(h.stats.streams.length,1,'new chat action must not submit automatically');
  const model=(await h.measure()).model;await h.page.locator('#messageInput').press('Enter');await h.streamCount(2);assert.equal(h.stats.streams[1].body.message,draft);assert.equal(h.stats.streams[1].body.sessionId,undefined,'new request cannot reuse denied session');assert.equal(h.stats.streams[1].body.model,model);await h.complete(1);assert.equal(h.stats.api.some(url=>url.includes('/cancel')),false,'no Stop/cancel path exercised');
 }}
];
(async()=>{
 fs.mkdirSync(path.join(OUT,'output','playwright'),{recursive:true});const browser=await launch(),results=[];let browserEvidence;
 try{for(const spec of cases){
  const h=await fixture(browser,{existing:true});browserEvidence??={version:browser.version(),userAgent:await h.page.evaluate(()=>navigator.userAgent),fixture:path.join(ROOT,'src/test/js/chat-native-gate-scenarios.browser.cjs'),helper:helperFile,helperSha:sha(helperFile),origin:'http://127.0.0.1:49173',serverListenerCreated:false};const result={name:spec.name,status:'NOT_RUN'};
  try{await spec.run(h);result.status='PASS';}catch(error){result.status='FAIL';result.error=error.message;}
  result.measure=await h.measure();result.mockBodies=h.stats.streams.map(stream=>stream.body);result.mockApiRequests=h.stats.api;result.unexpectedRequests=h.stats.unexpected;result.preferenceWrites=h.stats.preferences.filter(item=>item.method!=='GET').length;result.pageErrors=h.stats.errors;
  if(result.unexpectedRequests.length||result.preferenceWrites||result.pageErrors.length||result.measure.rejections.length){result.status='FAIL';result.additionalFailure='unexpected mutation/network/page error';}
  await h.page.screenshot({path:path.join(OUT,'output','playwright',spec.name+'.png')});results.push(result);console.log(JSON.stringify(result));fs.writeFileSync(path.join(OUT,'partial-results.json'),JSON.stringify({results,browserEvidence},null,2)+'\n');for(const stream of h.stats.streams)stream.done.resolve();await h.context.close();
 }}finally{await browser.close();}
 const after=Object.fromEntries(sourcePaths.map(rel=>[rel,sha(path.join(ROOT,rel))]));assert.deepEqual(after,before);
 const receipt={runId:'native-chat-service-recovery-'+crypto.randomUUID(),atUtc:new Date().toISOString(),browserEvidence,chatSourceSha:sha(process.env.CHAT_ERROR_SOURCE_OVERRIDE||path.join(ROOT,'main/resources/static/js/chat.js')),sourceBefore:before,sourceAfter:after,browserResourcePins:pins,results,realBackendAPI:'NOT_RUN',production18180:'NOT_RUN',serverCjsAccess:'NOT_RUN'};fs.writeFileSync(path.join(OUT,'results.json'),JSON.stringify(receipt,null,2)+'\n');console.log(JSON.stringify({runId:receipt.runId,pass:results.filter(r=>r.status==='PASS').length,fail:results.filter(r=>r.status==='FAIL').length}));process.exitCode=results.every(r=>r.status==='PASS')?0:1;
})().catch(error=>{console.error(error.stack);process.exitCode=3;});
