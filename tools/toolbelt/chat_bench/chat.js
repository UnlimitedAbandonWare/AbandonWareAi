import { browser } from 'k6/browser';
import exec from 'k6/execution';
import { check, sleep } from 'k6';
import { Trend, Counter } from 'k6/metrics';
const questions = JSON.parse(open('./questions.json'));
const firstBody = new Trend('first_assistant_body_ms', true);
const answerTime = new Trend('answer_elapsed_ms', true);
const observed = new Counter('observed_cases');
const requested = Number(__ENV.TB_REQUESTS || 10);
const vus = Number(__ENV.TB_CONCURRENCY || 1);
const caseIndices = JSON.parse(__ENV.TB_CASE_INDICES || 'null');
async function prepareRag(page) {
  await page.evaluate(() => { const settings=document.getElementById('useRagToggle').closest('details'); if(settings) settings.open=true; });
  await page.locator('#useRagToggle').check();
}
export const options = {
  scenarios: {ui: {executor:'shared-iterations', vus, iterations:requested,
    maxDuration:'30m', options:{browser:{type:'chromium'}}}},
  thresholds: {checks:['rate==1']},
  summaryTrendStats: ['count','avg','min','med','max','p(50)','p(95)'],
};
export function setup() {
  if (__ENV.TB_BASE !== 'http://127.0.0.1:18180' || requested < 1 || requested > 60 ||
      vus < 1 || vus > 5 || !__ENV.TB_STREAM_PROBE) throw new Error('loopback request budget refused');
}
export default async function () {
  const iteration = exec.scenario.iterationInTest;
  const index = caseIndices ? caseIndices[iteration] : iteration;
  const q = questions[index % questions.length];
  const row = {case:index+1, kind:q.kind, freshContext:true, status:'FAIL', firstBodyMs:null,
    completed:false, httpStatus:null, attachmentSentCount:0, chatPosts:0};
  const context = await browser.newContext();
  let page = null;
  let sent = null;
  try {
    await context.addInitScript(__ENV.TB_STREAM_PROBE);
    page = await context.newPage();
    page.on('request', request => {
      if (request.url().split('?')[0] !== __ENV.TB_BASE+'/api/chat/stream' || request.method() !== 'POST') return;
      row.chatPosts++;
      try {const p=JSON.parse(request.postData()); row.attachmentSentCount=Array.isArray(p.attachmentIds)?p.attachmentIds.length:0;
        row.ragRequested=p.useRag===true;} catch {}
    });
    await page.goto(__ENV.TB_BASE+'/chat', {waitUntil:'domcontentloaded', timeout:15000});
    if (__ENV.TB_PREFLIGHT==='1') {
      for (const selector of ['#messageInput','#sendBtn','#attachInput','#useRagToggle']) {
        if (await page.locator(selector).count()!==1) throw new Error('chat-control-missing');
      }
      await prepareRag(page);
      row.status='NOT_RUN'; row.reasonCode='browser-ready'; return;
    }
    if (q.attachment) {
      await page.evaluate(file => {
        const transfer=new DataTransfer(); transfer.items.add(new File([file.content],file.name,{type:'text/plain'}));
        const input=document.getElementById('attachInput'); input.files=transfer.files;
        input.dispatchEvent(new Event('change',{bubbles:true}));
      }, q.attachment);
      await page.waitForFunction(() => {const chips=Array.from(document.querySelectorAll('#attachList .attach-chip'));
        return chips.length===1 && !chips[0].classList.contains('error') && !chips[0].querySelector('button').disabled;}, {timeout:30000});
      row.attachmentUploaded=true;
    }
    if (q.kind==='rag' || q.kind==='attachment') await prepareRag(page);
    await page.locator('#messageInput').fill(q.message);
    await page.evaluate(() => {window.__tbBaseline=new Set(document.querySelectorAll('.message.assistant')); window.__tbSent=performance.now();});
    sent=Date.now();
    await page.locator('#sendBtn').click();
    const deadline=sent+120000;
    while (Date.now()<deadline) {
      const state=await page.evaluate(() => {
        const nodes=Array.from(document.querySelectorAll('.message.assistant:not([data-pending-placeholder]):not([data-state="pending"])'))
          .filter(n=>!window.__tbBaseline.has(n));
        const text=nodes.map(n=>{const c=n.cloneNode(true); c.querySelectorAll('.message-debug-fx,[data-wait-progress]').forEach(x=>x.remove()); return c.textContent;}).join('\n').trim();
        return {bodyPresent:!!text, atMs:performance.now()-window.__tbSent,
          holdObserved:/\bHOLD\b|응답.*보류/i.test(text), backendUnavailableObserved:text.includes('backend_unavailable'),
          completed:!document.getElementById('messageInput').disabled};
      });
      if (state.bodyPresent && row.firstBodyMs===null) row.firstBodyMs=Math.round(state.atMs*100)/100;
      Object.assign(row,{completed:state.completed,holdObserved:state.holdObserved,backendUnavailableObserved:state.backendUnavailableObserved});
      if (state.bodyPresent && state.completed) break;
      sleep(0.1);
    }
    const streams=await page.evaluate(() => window.__tbStreams || []);
    row.reasonCodes=[...new Set(streams.flatMap(s=>s.reasonCodes))];
    const stream=streams[0] || {};
    row.httpStatus=stream.httpStatus || null;
    row.requestId=stream.requestId || (stream.requestIds || [])[0] || null;
    row.backendUnavailableObserved ||= row.reasonCodes.includes('backend_unavailable');
    row.status=row.firstBodyMs!==null && row.completed && row.httpStatus===200 && !row.holdObserved &&
      !row.backendUnavailableObserved && (q.kind!=='attachment' || row.attachmentSentCount>0) ? 'OBSERVED':'FAIL';
  } catch (error) {
    row.failureClass=/^[A-Za-z]{1,80}$/.test(error.name || '')?error.name:'browser-probe';
  }
  finally {
    row.elapsedMs=sent===null?null:Date.now()-sent;
    if (row.firstBodyMs!==null) firstBody.add(row.firstBodyMs,{kind:q.kind});
    if (row.elapsedMs!==null) answerTime.add(row.elapsedMs,{kind:q.kind});
    observed.add(1);
    check(row,{'completed assistant body or explicit preflight':r=>r.status==='OBSERVED' ||
      (__ENV.TB_PREFLIGHT==='1' && r.reasonCode==='browser-ready')});
    console.log('TB_CASE '+JSON.stringify(row));
    if (page) await page.close();
    await context.close();
  }
}
export function handleSummary(data) {
  const metrics={};
  for (const name of ['first_assistant_body_ms','answer_elapsed_ms','observed_cases','checks']) metrics[name]=data.metrics[name] || null;
  const path=__ENV.TB_PREFLIGHT==='1'?'../artifacts/k6-preflight-metrics.json':'../artifacts/k6-metrics.json';
  return {[path]:JSON.stringify({surface:'/chat',
    metricMeaning:'Fresh-context UI first generated assistant body and request completion, milliseconds; no transport TTFB substitution',metrics},null,2)};
}
