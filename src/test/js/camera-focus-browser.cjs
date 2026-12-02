'use strict';
// Synthetic fixture only. No storage state, cookies, HAR, tokens or raw receipt bodies are saved.
const fs=require('node:fs'),path=require('node:path'),crypto=require('node:crypto');
const {chromium}=require('playwright');
const [portText,outputText,mode]=process.argv.slice(2),port=Number(portText),output=path.resolve(outputText||'.');
if(!/^1819[0-9]$/.test(portText)||!['accepted','stale'].includes(mode)||!output.startsWith(path.resolve('data/agent-handoff/codex-autonomy')+path.sep))throw Error('fixture_arguments_invalid');
const origin='http://127.0.0.1:'+port,expected='synthetic photo answer';
const sha=text=>crypto.createHash('sha256').update(text).digest('hex');
const within=(promise,ms,reason)=>{
 let timer;return Promise.race([promise,new Promise((_,reject)=>{timer=setTimeout(()=>reject(Object.assign(Error('fixture bounded wait'),{code:reason})),ms);})]).finally(()=>clearTimeout(timer));
};
(async()=>{
 let browser,context,success=false,stage='launch';
 const result={mode,driverSha256:sha(fs.readFileSync(__filename)),scope:'real_edge_dom_same_service_synthetic_binding',hardwareRenderedObserved:false,providerWireObserved:false,receiptBodyObserved:false,receipts:[],pageErrorCount:0,unexpectedNetworkCount:0};
 const started=Date.now(),progress=name=>{stage=name;fs.writeFileSync(path.join(output,mode+'-progress.json'),JSON.stringify({mode,stage,elapsedMs:Date.now()-started,parsedReceipts:result.receipts.length,driverSha256:result.driverSha256}));};
 try{
  progress('launch');
  browser=await chromium.launch({channel:'msedge',headless:true,timeout:15000});
  progress('context');
  context=await browser.newContext({viewport:{width:850,height:650}});
  await context.route('**/*',async route=>{
   const request=route.request(),url=new URL(request.url());
   if(url.origin!==origin){result.unexpectedNetworkCount++;await route.abort();return;}
   if(mode==='stale'&&url.pathname==='/api/assist/display/focus/rendered'){
    const body=JSON.parse(request.postData());body.answerVersion+=1;
    await route.continue({postData:JSON.stringify(body)});return;
   }
   await route.continue();
  });
  const page=await context.newPage();
  page.on('pageerror',()=>{result.pageErrorCount++;});
  const responses=[];
  page.on('response',response=>{
   if(new URL(response.url()).pathname==='/api/assist/display/focus/rendered')responses.push((async()=>{
    // Production receiptSender validates status only. The test bridge exposes
    // actual service.rendered outcome in allowlisted headers; Java checks it too.
    const headers=response.headers();
    // Event names and status/reason only; all authority/identity fields remain in memory.
    const event=JSON.parse(response.request().postData()).event;
    result.receipts.push({event:['first_visible','presentation_done'].includes(event)?event:'invalid',httpStatus:response.status(),received:headers['x-test-receipt-accepted']==='true',reasonCode:headers['x-test-reason-code']==='focus_receipt_stale'?'focus_receipt_stale':null});
   })().catch(error=>{result.receiptFailureCode=typeof error.code==='string'&&/^[A-Z0-9_]+$/.test(error.code)?error.code:'RECEIPT_BODY_UNREADABLE';}));
  });
  progress('navigation');
  const main=await page.goto(origin+'/#view='+'a'.repeat(64),{waitUntil:'domcontentloaded',timeout:15000});
  progress('dom');
  result.documentHttpStatus=main.status();
  await page.locator('#nova-focus').waitFor({state:'visible',timeout:12000});
  await page.waitForFunction(value=>document.getElementById('nova-answer').textContent===value,expected,{timeout:12000});
  result.domVisible=await page.locator('#nova-answer').isVisible();
  const body=await page.locator('#nova-answer').textContent();
  result.finalBodyHash=sha(body);result.finalBodyChars=body.length;result.finalBodyMatches=body===expected;
  const paint=await page.locator('#nova-answer').evaluate(answer=>{
   const paintable=()=>{
    const box=answer.getBoundingClientRect();
    if(box.width<=0||box.height<=0||box.bottom<=0||box.right<=0||box.top>=innerHeight||box.left>=innerWidth)return false;
    for(let node=answer;node;node=node.parentElement){const style=getComputedStyle(node);if(Number(style.opacity)<=0||style.display==='none'||style.visibility!=='visible')return false;}
    return true;
   };
   const normal=paintable(),value=answer.style.getPropertyValue('opacity'),priority=answer.style.getPropertyPriority('opacity');
   answer.style.setProperty('opacity','0','important');const zeroOpacityRejected=!paintable();
   answer.style.setProperty('opacity',value,priority);return {normal,zeroOpacityRejected};
  });
  result.domPaintable=paint.normal;result.zeroOpacityRejected=paint.zeroOpacityRejected;
  await page.screenshot({path:path.join(output,mode+'-synthetic-dom.png')});
  const deadline=Date.now()+10000;
  progress('receipts_before_wait');
  while(Date.now()<deadline){
   await within(Promise.all(responses),Math.min(3000,Math.max(1,deadline-Date.now())),'RECEIPT_WAIT_TIMEOUT');
   progress('receipts_after_wait');
   if(result.receiptFailureCode)break;
   if(mode==='stale'?result.receipts.some(r=>r.httpStatus===409):result.receipts.filter(r=>r.received&&r.httpStatus===200).length===2)break;
   await page.waitForTimeout(25);
  }
  await within(Promise.all(responses),3000,'RECEIPT_WAIT_TIMEOUT');
  const receiptsOkay=mode==='stale'
   ?result.receipts.length>0&&result.receipts.every(r=>r.httpStatus===409&&!r.received&&r.reasonCode==='focus_receipt_stale')
   :result.receipts.length===2&&result.receipts.every(r=>r.httpStatus===200&&r.received)&&result.receipts.map(r=>r.event).join(',')==='first_visible,presentation_done';
  success=result.documentHttpStatus===200&&result.domVisible&&result.domPaintable&&result.zeroOpacityRejected&&result.finalBodyMatches&&receiptsOkay&&!result.receiptFailureCode&&result.pageErrorCount===0&&result.unexpectedNetworkCount===0;
  // The actual production pagehide handler owns receiver/animation disposal.
  await page.evaluate(()=>dispatchEvent(new Event('pagehide')));
 }catch(error){
  result.failedStage=stage;result.failureReason=error instanceof Error&&error.name==='TimeoutError'?'fixture_timeout':/distribution.*not found|executable.*not found|Executable.*doesn't exist/i.test(error.message)?'edge_discovery_missing':/Target page, context or browser has been closed/.test(error.message)?'browser_closed_during_launch':'fixture_driver_failure';
  result.errorName=error.name;result.errorCode=typeof error.code==='string'&&/^[A-Z0-9_]+$/.test(error.code)?error.code:null;
  result.errorMessageHash=sha(String(error.message));
 }
 finally{
  if(context){progress('context_close');await within(context.close(),5000,'CONTEXT_CLOSE_TIMEOUT');result.freshContextClosed=true;}
  if(browser){progress('browser_close');await within(browser.close(),5000,'BROWSER_CLOSE_TIMEOUT');result.browserClosed=true;}
  result.pass=success;progress('done');
  fs.writeFileSync(path.join(output,mode+'-browser.json'),JSON.stringify(result,null,2));
  process.stdout.write(JSON.stringify({mode,pass:success,receiptResponses:result.receipts.length,pageErrorCount:result.pageErrorCount})+'\n');
  if(!success)process.exitCode=1;
 }
})().catch(()=>{process.stdout.write('{"pass":false,"reasonCode":"fixture_cleanup_failed"}\n');process.exitCode=1;});
