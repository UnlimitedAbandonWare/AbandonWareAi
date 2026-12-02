'use strict';
const fs=require('node:fs'),path=require('node:path'),crypto=require('node:crypto'),assert=require('node:assert/strict');
const ROOT=process.env.CHAT_RETRY_UPLOAD_ROOT||path.resolve(__dirname,'../../..'),OUT=process.env.CHAT_RETRY_UPLOAD_OUT||path.join(ROOT,'output','playwright','chat-native-retry-upload'),ORIGIN='http://127.0.0.1:49173';
const helperFile=path.join(ROOT,'src','test','js','chat-native-error-actions.browser.cjs'),helperSource=fs.readFileSync(helperFile,'utf8'),boundary=helperSource.indexOf('\nconst cases=[');assert.ok(boundary>0,'approved error fixture helper boundary');
process.env.CHAT_ERROR_ROOT=ROOT;process.env.CHAT_ERROR_OUT=OUT;
const {fixture,launch,delay,pins,start,reject}=Function('require','__dirname',helperSource.slice(0,boundary)+';return {fixture,launch,delay,pins,start,reject};')(require,path.dirname(helperFile));
const sha=file=>crypto.createHash('sha256').update(fs.readFileSync(file)).digest('hex');
const sourcePaths=['main/resources/static/js/chat.js','main/resources/static/js/chat-settings-bridge.js','src/test/js/chat-native-gate-scenarios.browser.cjs','src/test/js/chat-native-error-actions.browser.cjs'];
const before=Object.fromEntries(sourcePaths.map(rel=>[rel,sha(path.join(ROOT,rel))]));
async function prepareUpload(h){
 const uploads=[];await h.page.route(ORIGIN+'/api/chat/attachments',async route=>{
  assert.equal(route.request().method(),'POST');assert.ok(route.request().headers()['content-type'].startsWith('multipart/form-data;'));
  await new Promise(resolve=>uploads.push({reply:async success=>{await route.fulfill({status:success?200:503,contentType:'application/json',body:JSON.stringify(success?[{id:'fixture-upload-1',name:'synthetic-upload.txt'}]:{reasonCode:'fixture_upload_unavailable'})});resolve();}}));
 });
 const chooser=h.page.waitForEvent('filechooser');await h.page.locator('#attachBtn').click();await(await chooser).setFiles({name:'synthetic-upload.txt',mimeType:'text/plain',buffer:Buffer.from('synthetic local mock attachment')});
 const end=Date.now()+2500;while(!uploads.length&&Date.now()<end)await delay(15);assert.equal(uploads.length,1);assert.equal(await h.page.locator('.attach-remove').isDisabled(),true,'actual upload is pending');return uploads;
}
async function finishUpload(h,uploads,success){await uploads[0].reply(success);await h.page.waitForFunction(()=>document.querySelector('.attach-remove')?.disabled===false,null,{timeout:5000});}
async function initialError(h){const draft='synthetic preserved retry draft';await start(h,draft);const notice=await reject(h,'chat_rate_limited',429,{'Retry-After':'0'}),retry=notice.locator('button');await h.page.waitForFunction(()=>!document.querySelector('.chat-failure-notice button')?.disabled,null,{timeout:5000});return{draft,retry};}
async function resend(h,retry,draft,attached){
 assert.equal((await h.measure()).input,draft);assert.equal(await retry.isDisabled(),false,'Retry remains usable after an upload-blocked admission attempt');assert.equal(h.stats.streams.length,1,'upload completion must not auto-retry');
 await retry.click();await h.streamCount(2);assert.equal(h.stats.streams[1].body.message,draft);assert.equal(h.stats.streams[1].body.model,'fixture:c');assert.equal(h.stats.streams[1].body.strictModelSelection,true);
 if(attached)assert.deepEqual(h.stats.streams[1].body.attachmentIds,['fixture-upload-1']);else assert.equal(h.stats.streams[1].body.attachmentIds,undefined);
 await retry.click({force:true});await delay(40);assert.equal(h.stats.streams.length,2,'accepted retry still consumes action and blocks duplicate');await h.complete(1);
}
const cases=[
 {name:'retry_after_pending_upload_success',run:async h=>{
  const{draft,retry}=await initialError(h),uploads=await prepareUpload(h);await retry.click();await delay(40);assert.equal(h.stats.streams.length,1,'main Send rejects pending upload');await finishUpload(h,uploads,true);await resend(h,retry,draft,true);
 }},
 {name:'retry_after_pending_upload_failure_and_user_removal',run:async h=>{
  const{draft,retry}=await initialError(h),uploads=await prepareUpload(h);await retry.click();await delay(40);assert.equal(h.stats.streams.length,1);await finishUpload(h,uploads,false);assert.equal(await h.page.locator('.attach-chip.error').count(),1);await h.page.locator('.attach-remove').click();await resend(h,retry,draft,false);
 }},
 {name:'completed_upload_before_first_retry_stays_allowed',run:async h=>{
  const{draft,retry}=await initialError(h),uploads=await prepareUpload(h);await finishUpload(h,uploads,true);await resend(h,retry,draft,true);
 }},
 {name:'completed_upload_keeps_changed_draft_retry_guard',run:async h=>{
  const{draft,retry}=await initialError(h),uploads=await prepareUpload(h);await h.page.locator('#messageInput').fill('synthetic different draft');await finishUpload(h,uploads,true);await retry.click();await delay(40);assert.equal(h.stats.streams.length,1,'historical retry cannot send modified draft');assert.equal(await retry.isDisabled(),false,'rejected changed draft does not consume Retry');await h.page.locator('#messageInput').fill(draft);await resend(h,retry,draft,true);
 }}
];
(async()=>{
 fs.mkdirSync(path.join(OUT,'output','playwright'),{recursive:true});const browser=await launch(),results=[];let browserEvidence;
 try{for(const spec of cases){
  const h=await fixture(browser,{existing:true});browserEvidence??={version:browser.version(),userAgent:await h.page.evaluate(()=>navigator.userAgent),fixture:path.join(ROOT,'src/test/js/chat-native-gate-scenarios.browser.cjs'),helper:helperFile,helperSha:sha(helperFile),origin:ORIGIN,serverListenerCreated:false};const result={name:spec.name,status:'NOT_RUN'};
  try{await spec.run(h);result.status='PASS';}catch(error){result.status='FAIL';result.error=error.message;}
  result.measure=await h.measure();result.mockBodies=h.stats.streams.map(stream=>stream.body);result.unexpectedRequests=h.stats.unexpected;result.preferenceWrites=h.stats.preferences.filter(item=>item.method!=='GET').length;result.pageErrors=h.stats.errors;
  if(result.unexpectedRequests.length||result.preferenceWrites||result.pageErrors.length||result.measure.rejections.length){result.status='FAIL';result.additionalFailure='unexpected mutation/network/page error';}
  await h.page.screenshot({path:path.join(OUT,'output','playwright',spec.name+'.png')});results.push(result);console.log(JSON.stringify(result));fs.writeFileSync(path.join(OUT,'partial-results.json'),JSON.stringify({results,browserEvidence},null,2)+'\n');for(const stream of h.stats.streams)stream.done.resolve();await h.context.close();
 }}finally{await browser.close();}
 const after=Object.fromEntries(sourcePaths.map(rel=>[rel,sha(path.join(ROOT,rel))]));assert.deepEqual(after,before);
 const receipt={runId:'native-chat-retry-upload-'+crypto.randomUUID(),atUtc:new Date().toISOString(),browserEvidence,chatSourceSha:sha(process.env.CHAT_ERROR_SOURCE_OVERRIDE||path.join(ROOT,'main/resources/static/js/chat.js')),sourceBefore:before,sourceAfter:after,browserResourcePins:pins,results,realBackendAPI:'NOT_RUN',production18180:'NOT_RUN',serverCjsAccess:'NOT_RUN'};fs.writeFileSync(path.join(OUT,'results.json'),JSON.stringify(receipt,null,2)+'\n');console.log(JSON.stringify({runId:receipt.runId,pass:results.filter(r=>r.status==='PASS').length,fail:results.filter(r=>r.status==='FAIL').length}));process.exitCode=results.every(r=>r.status==='PASS')?0:1;
})().catch(error=>{console.error(error.stack);process.exitCode=3;});
