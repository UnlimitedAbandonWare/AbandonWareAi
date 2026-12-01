'use strict';
// Synthetic /chat smoke on fresh non-persistent contexts. Never exports auth state.
const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');
const {spawnSync} = require('node:child_process');
const {chromium} = require('playwright');
const {selectModel} = require('../../scripts/browser_model_select');
const {SendBudget, guardGenerationRoute, safeMetadata, ownedTrace} =
  require('../../scripts/chat_rag_golden_browser');
const root = path.resolve(__dirname, '../..');
const out = path.join(root, 'data/agent-handoff/codex-autonomy/codex-rag-hybrid-eval-c4a7085e/demo');
const publicRun = process.argv.includes('--public');
const execute = process.argv.includes('--live');
const attachmentOnly = process.argv.includes('--attachment-only');
const sessionsArg = process.argv.indexOf('--sessions');
const sessions = publicRun ? 1 : sessionsArg >= 0 ? Number(process.argv[sessionsArg+1]) : 5;
if(!Number.isInteger(sessions)||sessions<1||sessions>5) throw Error('invalid_session_count');
const questionsArg=process.argv.indexOf('--questions');
const questions=publicRun||attachmentOnly?1:questionsArg>=0?Number(process.argv[questionsArg+1]):4;
if(publicRun && attachmentOnly) throw Error('public_attachment_not_supported');
if(!Number.isInteger(questions)||questions<1||questions>4) throw Error('invalid_question_count');
const labelArg=process.argv.indexOf('--label');
const label=labelArg>=0?process.argv[labelArg+1]:(publicRun?'public':'local');
if(!/^[a-z0-9-]{1,50}$/.test(label)) throw Error('invalid_evidence_label');
const base = publicRun ? 'https://abandonwareai.kro.kr' : 'http://127.0.0.1:18180';
const prompts = ['안녕?', 'Java의 HashMap과 TreeMap의 차이를 간단히 설명해 줘.',
  '첨부 문서의 프로젝트 코드명과 첫 시연일을 출처와 함께 설명해 줘.',
  '방금 설명한 코드명과 시연일을 한 줄로 다시 말해 줘.'];
const hash = value => value ? crypto.createHash('sha256').update(String(value)).digest('hex').slice(0,12) : null;
function policy(args) {
  const p = spawnSync('python', ['-B', path.join(root,'scripts/test_model_policy.py'), ...args],
    {cwd:root, encoding:'utf8'});
  return JSON.parse(p.stdout.trim().split('\n').at(-1));
}
function save(report) {
  fs.mkdirSync(out,{recursive:true});
  fs.writeFileSync(path.join(out,label+'.json'),JSON.stringify(report,null,2));
}
async function main() {
  const resolved = policy(['resolve','--base',base,'--purpose','quality']);
  if (resolved.verdict !== 'RESOLVED') throw Error('model_policy_unresolved');
  const report = {base,requestedModel:resolved.selected,sessionsPlanned:sessions,rows:[],
    freshContexts:0,restoredAuthState:false,authStateExported:false,rawBodiesSaved:false,
    plannedSends:sessions*questions,networkPosts:0,publicPosts:0,abortedPosts:0,
    limitedDemo:true,notCovered:['six_to_ten_questions_per_session','resume_grounding','unknown_answer']};
  save(report);
  if (!execute) { console.log(JSON.stringify({verdict:'DRY_RUN',model:resolved.selected,
    plannedSends:report.plannedSends})); return; }
  const budget = new SendBudget(publicRun?1:20), blocked=[];
  const browser = await chromium.launch({channel:'msedge',headless:true});
  let stopAll=false;
  try {
    for(let session=0;session<sessions && !stopAll;session++) {
      const context = await browser.newContext({viewport:{width:1360,height:950}});
      report.freshContexts++;
      await context.addInitScript(({parser})=>{
        const parse = (0,eval)('('+parser+')');
        const original=window.fetch.bind(window);
        window.__evalStreams=[];
        window.fetch=async(...args)=>{
          const response=await original(...args);
          if(new URL(response.url).pathname==='/api/chat/stream') {
            window.__evalStreams.push(response.clone().text().then(body=>parse(body,{}))
              .catch(()=>({captureFailed:true})));
          }
          return response;
        };
      },{parser:safeMetadata.toString().replace('Buffer.byteLength(body)','new TextEncoder().encode(body).length')});
      const network=[];
      await context.route('**/api/chat/**',async route=>{
        const r=route.request(), endpoint=new URL(r.url()).pathname;
        if(r.method()==='POST' && /^\/api\/chat\/(stream|sync)$/.test(endpoint)) {
          const allowed=policy(['budget','--run','rag-hybrid-eval-c4a7085e']);
          if(allowed.verdict!=='OK') {stopAll=true; report.abortedPosts++; return route.abort('blockedbyclient');}
          policy(['record','--agent','codex-rag-hybrid-eval','--purpose','quality',
            '--run','rag-hybrid-eval-c4a7085e','--model',resolved.selected,'--code','attempt']);
          report.networkPosts++; if(publicRun) report.publicPosts++;
        }
        return guardGenerationRoute(route,budget,blocked);
      });
      const page=await context.newPage();
      page.on('response',r=>{
        if(r.request().method()==='POST' && /\/api\/chat\/(stream|sync)$/.test(new URL(r.url()).pathname)) {
          network.push({status:r.status(),requestHash:hash(r.headers()['x-request-id']||r.headers()['x-trace-id'])});
          if([401,403,429].includes(r.status())) stopAll=true;
        }
      });
      try {
        await page.goto(base+'/chat',{waitUntil:'domcontentloaded'});
        await page.locator('#newChatBtn').click();
        await page.waitForFunction(()=>document.querySelector('#modelSelect')?.options.length>1);
        await selectModel(page,resolved.selected);
        await page.locator('#modelSelectionMode').selectOption('strict');
        await page.locator('#searchModeSelect').selectOption('OFF');
        await page.locator('#useRagToggle').setChecked(false);
        const count=questions;
        for(let offset=0;offset<count && !stopAll;offset++) {
          const turn=attachmentOnly?2:offset;
          if(turn===2) {
            await page.locator('#useRagToggle').setChecked(true);
            await page.locator('#attachInput').setInputFiles(path.join(root,'docs/demo/fixtures/interview-rag/A_project_codename.md'));
            await page.waitForFunction(()=>[...document.querySelectorAll('#attachList .attach-chip')]
              .every(c=>!c.textContent.includes('업로드 중')),null,{timeout:20000});
            if(await page.locator('#attachList .attach-chip.error').count()) throw Error('attachment_upload_failed');
          }
          const before=await page.locator('[data-message-role="assistant"]').count();
          const netBefore=network.length;
          const captureFrom=await page.evaluate(()=>window.__evalStreams.length);
          const row={session:session+1,turn:turn+1,httpStatus:null,reasonCode:null,requestHash:null,
            firstBodyMs:null,totalMs:null,terminalObserved:false};
          const start=Date.now();
          await page.locator('#messageInput').fill((publicRun?'[codex-demo] ':'')+prompts[turn]);
          await page.locator('#sendBtn').click();
          try {
            await page.waitForFunction(n=>{
              const all=document.querySelectorAll('[data-message-role="assistant"]'),last=all[all.length-1];
              return all.length>n && (last?.dataset.streamFirstAnswerMs!=null || last?.dataset.failureKind);
            },before,{timeout:90000});
            const first=await page.locator('[data-message-role="assistant"]').last()
              .getAttribute('data-stream-first-answer-ms');
            row.firstBodyMs=first==null?null:Number(first);
            await page.waitForFunction(()=>{
              const stop=document.querySelector('#stopBtn');
              return !stop || stop.hidden || getComputedStyle(stop).display==='none';
            },null,{timeout:90000});
            row.terminalObserved=true;
            const metadata=await page.evaluate(async from=>Object.assign({},
              ...await Promise.all(window.__evalStreams.slice(from))),captureFrom);
            const answer=await page.locator('[data-message-role="assistant"]').last()
              .evaluate(el=>el.dataset.ariaText||'');
            row.empty=!answer.trim();row.bodyHeld=/응답 본문을 보류|HOLD/.test(answer);
            row.unavailable=/Information unavailable|backend_unavailable|모델 공급자|확인 불가/.test(answer);
            row.reasonCode=metadata.reasonCode||await page.locator('[data-message-role="assistant"]').last()
              .getAttribute('data-failure-code')||null;row.observedModel=metadata.observedModel||null;
            row.observedProvider=metadata.observedProvider||null;
            row.sessionHash=hash(metadata.sessionId);row.traceTurnId=metadata.traceTurnId||null;
            row.sourceShown=await page.locator('[data-message-role="assistant"]').last().locator('.evidence-rail a').count()>0;
            row.expectedFixturePresent=turn>=2?answer.includes('은하수-7')&&answer.includes('2026-10-15'):null;
            const trace=await ownedTrace(context,base,metadata);
            row.traceMatched=trace.matched;row.traceReason=trace.reason;
            row.releaseReason=trace.diagnostics?.['finalAnswer.releaseReason']||null;
            row.traceDiagnostics=trace.diagnostics||{};
            if(trace.matched) {
              const extra=await context.request.get(base+'/api/chat/sessions/'+metadata.sessionId+
                '/traces/turn_'+metadata.traceTurnId+'/html?format=json');
              if(extra.ok()) {
                const value=await extra.json(), diagnostic=value.diagnostics||{};
                if(value.traceTurnId===metadata.traceTurnId) {
                  for(const key of ['finalAnswer.evidenceReleaseRequired','finalAnswer.verificationOutcomeKnown',
                    'finalAnswer.verificationAcceptedForMemory','finalAnswer.verificationStatus',
                    'factVerifier.meta.status','factVerifier.classifier.status','factVerifier.terminalStage',
                    'factVerifier.terminalReason','factVerifier.judgeUnavailable',
                    'factVerifier.input.evidenceChars','factVerifier.input.memoryChars'])
                    if(['string','number','boolean'].includes(typeof diagnostic[key]))row.traceDiagnostics[key]=diagnostic[key];
                }
              }
            }
            row.requestHash=row.requestHash||hash(await page.locator('[data-message-role="assistant"]').last().getAttribute('data-stream-request-id'));
            row.verdict=row.empty||row.bodyHeld||row.unavailable||row.expectedFixturePresent===false?'FAIL':'OBSERVED';
            const modelCheck=policy(['check','--selected',resolved.selected,'--observed',row.observedModel||'']);
            row.modelCheck=modelCheck.verdict;
            if(modelCheck.verdict!=='OK') row.verdict='FAIL';
            if(/quota|unauthorized|forbidden|rate_limit|auth_failed/.test(row.reasonCode||'')) stopAll=true;
          } catch(error) {
            row.verdict='FAIL';row.errorClass=error.name;stopAll=true;
            if(await page.locator('#stopBtn').isVisible()) {
              await page.locator('#stopBtn').click().catch(()=>{});
            }
          }
          row.totalMs=Date.now()-start;
          const net=network.slice(netBefore).at(-1);
          row.httpStatus=net?.status??null;row.requestHash=net?.requestHash||row.requestHash;
          if(row.httpStatus!==200||!row.terminalObserved) row.verdict='FAIL';
          else if(row.verdict==='OBSERVED' && (!row.traceMatched||!row.requestHash)) row.verdict='NOT_PROVEN';
          if(row.verdict==='FAIL') stopAll=true;
          report.rows.push(row);
          const evidenceReason=row.reasonCode||row.verdict;
          policy(['record','--agent','codex-rag-hybrid-eval','--purpose','quality',
            '--run','rag-hybrid-eval-c4a7085e','--model',resolved.selected,
            '--code',String(row.httpStatus||evidenceReason),'--kind','check']);
          fs.mkdirSync(out,{recursive:true});
          await page.screenshot({path:path.join(out,`${label}-${session+1}-${turn+1}.png`),fullPage:false});
          save(report);
          console.log(JSON.stringify(row));
        }
      } finally {await context.close();}
    }
  } finally {
    report.networkPosts=budget.used;report.blockedReasons=blocked;
    report.verdict=report.rows.some(r=>r.verdict==='FAIL')?'FAIL':
      report.rows.length!==report.plannedSends||report.rows.some(r=>r.verdict==='NOT_PROVEN')?'NOT_PROVEN':'PASS';
    save(report);await browser.close();
    if(report.verdict!=='PASS') process.exitCode=1;
  }
}
main().catch(error=>{console.log(JSON.stringify({verdict:'FAIL',errorClass:error.name,reason:error.message.split('\n')[0].slice(0,100)}));process.exitCode=1;});
