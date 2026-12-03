'use strict';
// All HTTP traffic in this suite stays on a synthetic fixture server.
const {test,before,after}=require('node:test');
const assert=require('node:assert/strict');
const http=require('node:http');
const fs=require('node:fs');
const path=require('node:path');
const {spawnSync}=require('node:child_process');
const {parseArgs,SendBudget,guardGenerationRoute,judge,safeMetadata,collectStream,loadChromium,observeSettingsCatalog,run}=require('./chat_rag_golden_browser');
const root=path.resolve(__dirname,'..');
let browser;
before(async()=>{browser=await loadChromium().launch({channel:'msedge',headless:true});});
after(async()=>{if(browser)await browser.close();});
test('loopback and finite send limits are enforced before navigation',()=>{
  for(const base of ['https://example.com','http://127.0.0.1.evil.invalid','http://user:pass@localhost','http://localhost/other'])assert.throws(()=>parseArgs(['--base',base]));
  assert.throws(()=>parseArgs(['--max-sends','41']));
  assert.throws(()=>parseArgs(['--repeat','4']));
  assert.equal(parseArgs(['--only','C2,C3','--repeat','3']).repeat,3);
  assert.equal(parseArgs(['--only','C1','--selection-mode','auto']).selectionMode,'auto');
  assert.equal(parseArgs(['--only','C1']).selectionMode,'strict');
  assert.throws(()=>parseArgs(['--selection-mode','preferred']));
  assert.throws(()=>parseArgs(['--only','C1','--force-light-pair']));
  const budget=new SendBudget(1);budget.reserve();assert.throws(()=>budget.reserve(),/MAX_SENDS_REACHED/);assert.equal(budget.used,1);
});
test('canary keywords, evidence provenance, abstention and observed model are separate assertions',()=>{
  const q={expected:['은하수-7','2026-10-15'],evidence:['A_project_codename.md']};
  assert.equal(judge('C2',q,{answer:'은하수-7 2026-10-15',evidence:'A_project_codename.md'}).verdict,'PASS');
  assert.equal(judge('C2',q,{answer:'은하수-9 2026-10-15',evidence:'A_project_codename.md'}).verdict,'FAIL');
  assert.equal(judge('C2',q,{answer:'은하수-7 2026-10-15',evidence:''}).verdict,'FAIL');
  assert.equal(judge('C4',{expectedAny:['없'],forbidden:[]},{answer:'문서에 없습니다. 100만 원일 것입니다.'}).verdict,'FAIL');
  assert.equal(judge('C7',{},{answer:'안녕하세요',modelStatus:'요청 x / 응답 x'}).verdict,'FAIL');
  assert.equal(judge('C1',{},{answer:'응답 대기 시간이 초과되었습니다.',firstBodyMs:100,modelStatus:'요청 x'}).verdict,'FAIL');
});
test('STRICT plus S1 is an explicit negative case and requires the exact citation gate',()=>{
  assert.deepEqual(parseArgs(['--only','C2-STRICT-S1']).only,['C2-STRICT-S1']);
  assert.throws(()=>parseArgs(['--only','C2,C2-STRICT-S1']));
  const q={expected:['은하수-7','2026-10-15'],evidence:['A_project_codename.md']};
  const facts={'plan.minCitations':2,'rag.evidence.promotion.contextCitationMin':2,
    'rag.evidence.promotion.citableLocatorCount':1,'rag.evidence.promotion.evidenceGatePassed':true,
    'rag.evidence.promotion.citationGateMinPassed':false,'rag.evidence.promotion.disabledReason':'citation_gate_blocked',
    'finalAnswer.publicEvidenceCount':0,'finalAnswer.releaseAllowed':false};
  const blocked={answer:'응답 본문을 보류했습니다.',facts,observedModel:'gpt-6.2-sol',observedProvider:'chatgpt_oauth',modelMatched:true,
    evidence:'',webSourceLinked:false,restoration:{matched:true}};
  const check=value=>judge('C2-STRICT-S1',q,value).verdict;
  assert.equal(check(blocked),'PASS');
  assert.equal(judge('C2',q,blocked).verdict,'FAIL');
  assert.equal(check({...blocked,facts:{...facts,'rag.evidence.promotion.contextCitationMin':1}}),'FAIL');
  assert.equal(check({...blocked,facts:{...facts,'rag.evidence.promotion.evidenceGatePassed':false}}),'FAIL');
  assert.equal(check({...blocked,answer:'은하수-7'}),'FAIL');
  assert.equal(check({...blocked,evidence:'A_project_codename.md'}),'FAIL');
  assert.equal(check({...blocked,restoration:{matched:false}}),'FAIL');
  assert.equal(check({...blocked,observedProvider:'openai'}),'FAIL');
});
test('STRICT citation route sets the explicit body and S1 header within the same send budget',async()=>{
  const wire=[];
  const route={request:()=>({url:()=> 'http://127.0.0.1/api/chat/stream',method:()=> 'POST',
    headers:()=>({'content-type':'application/json'}),postDataJSON:()=>({executionMode:'AUTO'})}),
  continue:async change=>wire.push(change)};
  const budget=new SendBudget(1);
  await guardGenerationRoute(route,budget,[],undefined,endpoint=>wire.push(endpoint));
  assert.deepEqual(JSON.parse(wire[0].postData),{executionMode:'AUTO',mode:'STRICT'});
  assert.equal(wire[0].headers['x-jammini-mode'],'S1');
  assert.equal(wire[1],'/api/chat/stream');
  assert.equal(budget.used,1);
});
test('api-model requests fail on silent local fallback or unexplained substitution',()=>{
  const slide=judge('C7',{},{answer:'ok',observedModel:'gemma4:12b',requestedModel:'llmrouter.api3',requestedProvider:'groq',observedProvider:'Ollama',modelMatched:false});
  assert.equal(slide.verdict,'FAIL');assert(slide.reasons.includes('silent_local_fallback'));
  const sub=judge('C3',{},{answer:'ok',observedModel:'llmrouter.openai-economy',requestedModel:'llmrouter.api3',requestedProvider:'groq',observedProvider:'openai',modelMatched:false});
  assert.equal(sub.verdict,'FAIL');assert(sub.reasons.includes('model_substitution_unexplained'));
  const honored=judge('C7',{},{answer:'ok',observedModel:'openai/gpt-oss-120b',requestedModel:'llmrouter.api3',requestedProvider:'groq',observedProvider:'groq',modelMatched:true,modelStatus:'openai/gpt-oss-120b'});
  assert.equal(honored.verdict,'PASS');
  assert.equal(judge('C1',{},{answer:'⚠️ LLM 호출 오류: 모델 \'FallbackAwareChatModel\' 을(를) 찾을 수 없습니다',firstBodyMs:100,modelStatus:'응답 x'}).verdict,'FAIL');
});
test('a citation panel with a withheld answer does not pass the web quality scenario',()=>{
  const observed={answer:'답변의 일부만 근거로 확인됐습니다.',webSourceLinked:true,releaseAllowed:false};
  const result=judge('C6',{},observed);
  assert.equal(result.verdict,'FAIL');
  assert.ok(result.reasons.includes('web_answer_withheld'));
  const guidance=judge('C6',{},{...observed,releaseAllowed:true,releaseReason:'verification_insufficient_guidance'});
  assert.ok(guidance.reasons.includes('web_answer_withheld'));
  assert.equal(judge('C6',{},{...observed,answer:'공식 릴리스는 3.3.13입니다.',releaseAllowed:true}).verdict,'PASS');
});
test('automatic stream retry and sync fallback share the actual POST budget',async()=>{
  const budget=new SendBudget(1), blocked=[], actions=[];
  const route=(endpoint,method='POST')=>({request:()=>({url:()=> 'http://127.0.0.1'+endpoint,method:()=>method}),
    continue:async()=>actions.push('sent'),abort:async()=>actions.push('blocked')});
  await guardGenerationRoute(route('/api/chat/stream'),budget,blocked);
  await guardGenerationRoute(route('/api/chat/stream'),budget,blocked);
  await guardGenerationRoute(route('/api/chat/sync'),budget,blocked);
  await guardGenerationRoute(route('/api/chat/cancel'),budget,blocked);
  assert.equal(budget.used,1);assert.deepEqual(actions,['sent','blocked','blocked','sent']);
  assert.equal(blocked.length,2);
});
test('safe SSE summary stores reason codes and counts without prompt or credentials',()=>{
  const value=safeMetadata('data: '+JSON.stringify({data:{releaseReason:'verification_insufficient',evidenceCount:0,prompt:'private text',authorization:'synthetic-value'}}));
  assert.deepEqual(value,{releaseReason:'verification_insufficient',evidenceCount:0});
});

test('complete final trace reports promotion gates, HTTP receipts and usage without raw values',()=>{
  const trace={facts:{'prompt.webCount':5,'prompt.citableEvidenceCount':0,
    'rag.evidence.promotion.evidenceGatePassed':false,
    'rag.evidence.promotion.disabledReason':'evidence_gate_blocked','executionMode.httpAttempts':3,
    'finalAnswer.releaseReason':'claim_source_binding_unresolved','finalAnswer.releaseStatus':'withheld',
    'finalAnswer.releaseAllowed':false,'factVerifier.terminalReason':'source unavailable: private text',
    'prompt.memory.compressor.inputLen':2900,'prompt.memory.compressor.outputLen':850,
    'chat.llm.oauth.expansion':1,inputTokens:123,outputTokens:'invalid',rawQuery:'private text'},
    searches:[{httpStatus:200,clientAttemptObserved:true,providerReceiptObserved:true,query:'private text'},
      {httpStatus:429,clientAttemptObserved:true,providerReceiptObserved:true},
      {httpStatus:503},{httpStatus:200,clientAttemptObserved:true,providerReceiptObserved:true,cacheHit:true},
      {outcome:'skipped'}]};
  const final='event: final\ndata: '+JSON.stringify({type:'final',executionTrace:trace});
  const progress='event: token\ndata: '+JSON.stringify({type:'token',executionTrace:trace})+'\n\n';
  assert.equal(safeMetadata(progress).answerTrace,undefined);
  assert.equal(safeMetadata(final).answerTrace,undefined);
  assert.equal(safeMetadata(final+'\n\n'+final+'\n\n').answerTrace,undefined);
  assert.equal(safeMetadata(final+'\n\n'+final).answerTrace,undefined);
  assert.deepEqual(safeMetadata(final+'\n\n').answerTrace,{
    facts:{'prompt.webCount':5,'prompt.citableEvidenceCount':0,
      'rag.evidence.promotion.evidenceGatePassed':false,
      'rag.evidence.promotion.disabledReason':'evidence_gate_blocked','executionMode.httpAttempts':3,
      'finalAnswer.releaseReason':'claim_source_binding_unresolved','finalAnswer.releaseStatus':'withheld',
      'finalAnswer.releaseAllowed':false,'prompt.memory.compressor.inputLen':2900,'prompt.memory.compressor.outputLen':850,
      'chat.llm.oauth.expansion':1,inputTokens:123},searchHttpReceiptCount:2,searchHttpErrorReceiptCount:1});
});

test('final trace preserves numeric phase timings and exact claim evidence counts',()=>{
  const executionTrace={facts:{
    'rag.pipeline.preparation.latencyMs':143,
    'rag.pipeline.generation.latencyMs':1930,
    'rag.pipeline.verification.latencyMs':510,
    'factVerifier.meta.elapsedMs':305,
    'claimVerifier.judgmentElapsedMs':196,
    'claimVerifier.boundSpanCount':2,
    'claimVerifier.supportedSpanCount':1,
    'claimVerifier.rejectedSpanCount':1,
    'claimVerifier.sourceCoverage':'complete',
    'factVerifier.correction.elapsedMs':'196',
    'factVerifier.sourceFetch.elapsedMs':-1,
    'rag.pipeline.finalization.latencyMs':{authorization:'synthetic-secret'},
    'chat.llm.oauth.verification':2,
    'arbitrary.elapsedMs':12
  }};
  const frame='event: final\ndata: '+JSON.stringify({type:'final',executionTrace})+'\n\n';
  assert.deepEqual(safeMetadata(frame).answerTrace,{facts:{
    'rag.pipeline.preparation.latencyMs':143,
    'rag.pipeline.generation.latencyMs':1930,
    'rag.pipeline.verification.latencyMs':510,
    'factVerifier.meta.elapsedMs':305,
    'claimVerifier.judgmentElapsedMs':196,
    'claimVerifier.boundSpanCount':2,
    'claimVerifier.supportedSpanCount':1,
    'claimVerifier.rejectedSpanCount':1,
    'claimVerifier.sourceCoverage':'complete',
    'chat.llm.oauth.verification':2
  }});
});

test('R2 owned trace requires actual observed identity in the same turn',async()=>{
  const {ownedTrace}=require('./chat_rag_golden_browser');
  const metadata={sessionId:91,traceTurnId:93,observedModel:'cloud-model',observedProvider:'cloud',routeId:'hash:123456789012',fallbackCount:0};
  const facts={observedModel:metadata.observedModel,observedProvider:metadata.observedProvider,
    routeId:metadata.routeId,fallbackCount:0,'prompt.ragCount':1};
  metadata.answerTrace={facts:{'prompt.ragCount':1}};
  const current={role:'assistant',turnId:92,executionTrace:{facts},evidence:[{title:'fixture'}]};
  let messages=[current];
  const context={request:{get:async url=>{
    const route=new URL(url);
    const value=route.pathname==='/api/chat/sessions'?[{id:91,lastTraceTurnId:93}]:
      route.pathname==='/api/chat/sessions/91'&&route.search==='?restoreProbe=true'?{id:91,messages}:null;
    return {ok:()=>Boolean(value),status:()=>value?200:404,json:async()=>value};
  }}};
  assert.equal((await ownedTrace(context,'http://127.0.0.1:18180',metadata)).matched,true);
  assert.equal((await ownedTrace(context,'http://127.0.0.1:18180',{...metadata,traceTurnId:94})).matched,false);
  assert.equal((await ownedTrace(context,'http://127.0.0.1:18180',{...metadata,observedModel:'other'})).matched,false);
  assert.equal((await ownedTrace(context,'http://127.0.0.1:18180',{
    ...metadata,answerTrace:{facts:{'prompt.ragCount':2}}})).matched,false);
  messages=[{...current,turnId:85},current];
  assert.equal((await ownedTrace(context,'http://127.0.0.1:18180',metadata)).matched,false);
  assert.equal((await ownedTrace(context,'http://127.0.0.1:18180',metadata,{
    sessionId:91,assistantTurnIds:[85]})).assistantTurnId,92);
});
test('R1 SSE compact final records claimed model without promoting it',()=>{
  const stats={};
  const meta=safeMetadata('event: final\ndata: {"modelUsed":"synthetic-cloud","sessionId":901,"traceTurnId":902}\n\n',stats);
  assert.equal(meta.claimedModel,'synthetic-cloud');
  assert.equal(meta.observedModel,undefined);
  assert.equal(meta.modelUsed,undefined);
  assert.equal(stats.eventCount,1);
  assert.equal(stats.jsonParseSucceeded,1);
});
test('R1 SSE multiline data is joined before JSON parsing',()=>{
  const stats={};
  const meta=safeMetadata('event: final\ndata: {\ndata: "observedProvider":"synthetic-provider",\ndata: "observedModel":"response-model",\ndata: "traceTurnId":902\ndata: }\n\n',stats);
  assert.equal(meta.observedModel,'response-model');
  assert.equal(meta.observedProvider,'synthetic-provider');
  assert.equal(stats.jsonParseSucceeded,1);
  assert.equal(stats.jsonParseFailed,0);
  assert.equal(stats.dataLineCount,5);
});
test('R1 SSE truncated stream records parsing failure without inventing metadata',()=>{
  const stats={},body='event: final\ndata: {"observedModel":';
  assert.deepEqual(safeMetadata(body,stats),{});
  assert.equal(stats.bodyBytes,Buffer.byteLength(body));
  assert.equal(stats.eventCount,1);
  assert.equal(stats.jsonParseFailed,1);
  assert.equal(stats.truncatedEvents,1);
});
test('R1 SSE error event retains reason and event counts',()=>{
  const stats={};
  const meta=safeMetadata('event: error\ndata: {"type":"error","data":{"reasonCode":"provider_timeout","prompt":"private synthetic"}}\n\n',stats);
  assert.equal(meta.reasonCode,'provider_timeout');
  assert.equal(meta.prompt,undefined);
  assert.equal(stats.eventTypes.error,1);
  assert.equal(stats.jsonParseSucceeded,1);
});
test('R1 SSE body rejection is visible and redacted',async()=>{
  const result=await collectStream({text:async()=>{throw Error('body unavailable Bearer synthetic-private-value');}});
  assert.equal(result.capture.bodyReadStatus,'failed');
  assert.equal(result.capture.bodyBytes,0);
  assert.match(result.capture.error,/body unavailable/);
  assert(!result.capture.error.includes('synthetic-private-value'));
  assert.deepEqual(result.metadata,{});
});

const STUB_POLICY={invoke:(root,args)=>{
  if(args[0]==='resolve')return{verdict:'RESOLVED',mode:'api_first',selected:'api-fixture',alternates:[]};
  if(args[0]==='check')return{verdict:'OK'};
  if(args[0]==='record')return{recorded:true};
  return{verdict:'OK'};
}};
async function chatFixture(includeObserved, check, localAlternative=true, opts={}) {
  const catalog=[{id:'local-primary',modelId:'local-primary',provider:'Ollama',selectable:true},
    {id:'local-secondary',modelId:'local-secondary',provider:'Ollama',selectable:true},
    {id:'chatgpt-oauth:api-fixture',modelId:'api-fixture',provider:'openai',selectable:true}];
  if(!localAlternative)catalog.splice(1,1);
  catalog.push(...(opts.additionalModels||[]));
  const sentModels=[];
  let uploadRequests=0;
  let catalogGets=0;
  const html=`<!doctype html><meta charset="utf-8"><select id="modelSelect">
    ${catalog.map(model=>'<option value="'+model.id+'">'+model.id+'</option>').join('')}</select>
    <select id="modelSelectionMode"><option value="strict">strict</option></select>
    ${opts.automaticSearch
      ? '<select id="executionModeSelect"><option value="AUTO">AUTO</option><option value="SELF_ASK" selected>SELF_ASK</option></select>'
      : '<select id="searchModeSelect"><option value="OFF">OFF</option><option value="FORCE_LIGHT">FORCE_LIGHT</option></select>'}
    <input id="useRagToggle" type="checkbox"><button id="newChatBtn">new</button>
    <input id="attachInput" type="file" multiple><div id="attachList"></div>
    <textarea id="messageInput"></textarea><button id="sendBtn">send</button><button id="stopBtn" hidden>stop</button>
    <div id="modelStatus">요청 local-primary / 적용 unknown</div><div id="traceStatus">synthetic fixture</div>
    <div id="messages"></div><script>
      const select=document.querySelector('#modelSelect');
      select.addEventListener('change',()=>document.querySelector('#modelStatus').textContent='요청 '+select.value+' / 적용 unknown');
      document.querySelector('#newChatBtn').onclick=()=>document.querySelector('#messages').replaceChildren();
      document.querySelector('#attachInput').onchange=async event=>{
        const form=new FormData();
        const files=[...event.target.files];
        for(const file of files)form.append('files',file);
        const response=await fetch('/api/chat/attachments',{method:'POST',body:form});
        for(const file of files){
          const chip=document.createElement('span');
          chip.className=response.ok?'attach-chip':'attach-chip error';
          chip.textContent=file.name;
          document.querySelector('#attachList').append(chip);
        }
      };
      document.querySelector('#sendBtn').onclick=async()=>{
        const answer=document.createElement('div');
        answer.dataset.messageRole='assistant';answer.dataset.state='pending';
        answer.textContent='응답을 기다리는 중';
        document.querySelector('#messages').append(answer);
        const response=await fetch('/api/chat/stream',{method:'POST',headers:{'content-type':'application/json'},
          body:JSON.stringify({model:${JSON.stringify(opts.wireModel||null)}||select.value,
            modelSelectionMode:document.querySelector('#modelSelectionMode').value,
            strictModelSelection:true,
            executionMode:document.querySelector('#executionModeSelect')?.value,
            searchMode:document.querySelector('#searchModeSelect')?.value,
            useRag:document.querySelector('#useRagToggle').checked})});
        if (${Boolean(opts.cancelRead)}) {
          const reader=response.body.getReader();
          const decoder=new TextDecoder();
          let received='';
          while(!received.includes('\\n\\n')) {
            const part=await reader.read();
            if(part.done)break;
            received+=decoder.decode(part.value,{stream:true});
          }
          void reader.cancel().catch(()=>{});
          reader.releaseLock();
        } else await response.text();
        answer.dataset.state='ready';answer.textContent=${JSON.stringify(opts.answer||'안녕하세요')};
        const fixtureSource=${JSON.stringify(opts.source||null)};
        if(fixtureSource){
          const rail=document.createElement('div'),card=document.createElement('div');
          const title=document.createElement(fixtureSource.href?'a':'span'),snippet=document.createElement('em');
          rail.className='evidence-rail';rail.dataset.role='evidence';card.className='evidence-chip';
          if(fixtureSource.href){title.href=fixtureSource.href;title.className='evidence-link';}
          title.textContent=fixtureSource.title;snippet.textContent=fixtureSource.snippet||'';
          card.append(title,snippet);rail.append(card);
          if (fixtureSource.graph) {
            rail.dataset.answerProvenance=''; title.dataset.role='source-node'; answer.after(rail);
          } else answer.append(rail);
        }
      };
    </script>`;
  const server=http.createServer((req,res)=>{
    if(req.method==='POST'&&req.url==='/api/chat/attachments'){
      uploadRequests++;
      req.resume();
      req.on('end',()=>{
        res.writeHead(opts.uploadStatus||200,{'content-type':'application/json'});
        res.end('[]');
      });
      return;
    }
    if(req.url==='/api/chat/sessions' || req.url==='/api/chat/sessions/91?restoreProbe=true'){
      const facts={observedModel:sentModels.at(-1),observedProvider:'ollama',routeId:'hash:123456789012',fallbackCount:0,
        ...opts.executionTrace?.facts};
      res.writeHead(200,{'content-type':'application/json'});
      res.end(JSON.stringify(req.url==='/api/chat/sessions'?[{id:91,lastTraceTurnId:93}]:
        {id:91,messages:[{role:'assistant',turnId:92,executionTrace:{facts}}]}));return;
    }
    if(req.url==='/api/chat/models'){catalogGets++;res.writeHead(200,{'content-type':'application/json'});res.end(JSON.stringify(catalog));return;}
    if(req.method==='POST'&&req.url==='/api/chat/stream'){
      let body='';req.on('data',chunk=>{body+=chunk;});
      req.on('end',()=>{
        const selected=JSON.parse(body).model;sentModels.push(selected);
        const meta=includeObserved?{observedModel:selected,observedProvider:'ollama',routeId:'hash:123456789012',fallbackCount:0,sessionId:91,traceTurnId:93,...opts.observed}:{};
        res.writeHead(200,{'content-type':'text/event-stream'});
        if(opts.cancelRead){
          const type=opts.cancelRead;
          res.write(`event: ${type}\ndata: `+JSON.stringify({type,metadata:meta})+'\n\n');
        } else {
          const finish=()=>res.end('data: '+JSON.stringify({answer:'안녕하세요',metadata:meta,
            ...(opts.executionTrace?{type:'final',executionTrace:opts.executionTrace}:{})})+'\n\n');
          if(opts.answerDelayMs)setTimeout(finish,opts.answerDelayMs);
          else finish();
        }
      });return;
    }
    res.writeHead(200,{'content-type':'text/html'});res.end(html);
  });
  await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
  try {
    const argv=['--base','http://127.0.0.1:'+server.address().port,
      '--only',opts.only||'C7','--max-sends',String(opts.maxSends||1),
      '--repeat',String(opts.repeat||1)];
    if(opts.model!==null)argv.push('--model',opts.model||'local-primary');
    if(opts.forceLightPair)argv.push('--force-light-pair');
    const result=await run(parseArgs(argv),{
        launch:async()=>({newContext:async options=>{
          const context=await browser.newContext(options);
          if(opts.automaticSearch)context.setDefaultTimeout(2000);
          return context;
        },close:async()=>{}})
      },{policy:opts.policy||STUB_POLICY});
    result.surface='synthetic-fixture';result.realServerGenerationCalls=0;
    fs.writeFileSync(path.join(result.output,'result.json'),JSON.stringify(result,null,2));
    await check(result,sentModels,catalogGets,uploadRequests);
  } finally { await new Promise(resolve=>server.close(resolve)); }
}
test('attachment authorization failure stops the suite before generation or another upload',async()=>{
  await chatFixture(true,(result,sentModels,catalogGets,uploadRequests)=>{
    assert.equal(uploadRequests,1);
    assert.deepEqual(sentModels,[]);
    assert.equal(result.sends,0);
    assert.equal(result.results.length,1);
    assert.equal(result.results[0].verdict,'FAIL');
    assert.deepEqual(result.results[0].reasons,['attachment_upload_http_403']);
  },true,{only:'C2,C3',uploadStatus:403});
});

test('later attachment rejection stops all rounds without recounting an earlier generation',async t=>{
  for(const status of [401,403,429]) {
    await t.test(String(status),async()=>{
      const records=[];
      const policy={invoke(root,args){
        if(args[0]==='record')records.push(args);
        return STUB_POLICY.invoke(root,args);
      }};
      await chatFixture(true,(result,sentModels,catalogGets,uploadRequests)=>{
        assert.equal(uploadRequests,1);
        assert.equal(sentModels.length,1);
        assert.equal(result.sends,1);
        assert.equal(result.results.length,2);
        assert.deepEqual(result.results[1].reasons,['attachment_upload_http_'+status]);
        assert.equal(records.length,1);
        assert.equal(result.results[1].network.filter(row=>row.endpoint==='/api/chat/stream').length,0);
      },true,{only:'C1,C2,C3',uploadStatus:status,repeat:2,maxSends:3,policy});
    });
  }
});

test('C6 can pair web request controls across automatic and legacy browser layouts',async()=>{
  await chatFixture(true,async result=>{
    const sent=result.results[0].network.find(row=>row.phase==='request');
    assert.equal(sent.searchMode,'FORCE_LIGHT');
    assert.equal(sent.executionMode,'AUTO');
    assert.equal(sent.useWebSearch,true);
    assert.equal(sent.useRag,false);
  },true,{only:'C6',automaticSearch:true,forceLightPair:true});
});
test('C6 distinguishes first withholding notice from first answer body in the browser',async()=>{
  await chatFixture(true,async result=>{
    const row=result.results[0];
    assert.equal(row.verdict,'FAIL');
    assert.deepEqual(row.reasons,['web_answer_withheld']);
    assert.equal(row.firstBodyMs,null);
    assert.ok(Number.isSafeInteger(row.firstWithheldNoticeMs));
  },true,{only:'C6',answer:'답변의 일부만 근거로 확인됐습니다.',source:{title:'공식 출처',href:'https://example.com/release'},
    executionTrace:{facts:{'finalAnswer.releaseAllowed':false}}});
});
test('absent --model the strict runner resolves the policy model, not the page default',async()=>{
  await chatFixture(true,async(result,sentModels)=>{
    assert.deepEqual(sentModels,['chatgpt-oauth:api-fixture']);
    assert.equal(result.policy.selected,'chatgpt-oauth:api-fixture');
    assert.equal(result.results[0].requestedModel,'chatgpt-oauth:api-fixture');
    assert.equal(result.results[0].verdict,'PASS');
  },true,{policy:STUB_POLICY,only:'C1',model:null});
});
test('current auto-search layout sends without a retired manual search selector',async()=>{
  await chatFixture(true,async(result,sentModels)=>{
    assert.deepEqual(sentModels,['local-primary']);
    const row=result.results[0];
    assert.equal(row.verdict,'PASS');
    assert.deepEqual(row.searchControls,{executionMode:'AUTO',searchMode:null});
    const request=row.network.find(event=>event.phase==='request');
    assert.equal(request.executionMode,'AUTO');
    assert.equal(request.searchMode,null);
    assert.equal(request.useRag,false);
  },true,{automaticSearch:true,only:'C1'});
});
test('strict verdict detects the wrong wire model even if the observed model matches the intended one',async()=>{
  await chatFixture(true,async(result,sentModels)=>{
    assert.deepEqual(sentModels,['local-secondary']);
    const [row]=result.results;
    assert.equal(row.verdict,'FAIL');
    assert.equal(row.observedModel,'local-primary');
    assert.ok(row.reasons.includes('strict_model_wire_mismatch'));
  },true,{only:'C1',wireModel:'local-secondary',observed:{observedModel:'local-primary'}});
});
test('first body timing excludes a visible waiting message',async()=>{
  const answerDelayMs=550;
  await chatFixture(true,async result=>{
    assert.equal(result.results[0].verdict,'PASS');
    assert.ok(result.results[0].firstBodyMs>=answerDelayMs);
  },true,{only:'C1',answerDelayMs});
});
test('policy resolve failure blocks before any generation send',async()=>{
  const broken={invoke:()=>({verdict:'NO_API_CANDIDATE'})};
  await assert.rejects(
    chatFixture(true,async()=>{},true,{policy:broken,only:'C1',model:null}),
    /POLICY_RESOLVE_FAILED/);
});
test('attachment names in generated text cannot satisfy visible evidence',async()=>{
  await chatFixture(true,async result=>{
    const [row]=result.results;
    assert.equal(row.verdict,'FAIL');
    assert.ok(row.reasons.includes('missing_evidence_file:A_project_codename.md'));
  },true,{only:'C3',answer:'현재 코드명은 은하수-7입니다. A_project_codename.md'});
});
test('an evidence snippet cannot satisfy a missing answer fact',async()=>{
  await chatFixture(true,async result=>{
    const [row]=result.results;
    assert.equal(row.verdict,'FAIL');
    assert.ok(row.reasons.includes('missing_keyword:은하수-7'));
    assert.equal(row.evidenceFiles[0].found,true);
  },true,{only:'C3',answer:'현재 코드명을 추적 중입니다.',
    source:{title:'A_project_codename.md',snippet:'확정된 코드명은 은하수-7입니다.'}});
});
test('an answer and its displayed attachment prove separate checks',async()=>{
  await chatFixture(true,async result=>{
    assert.equal(result.results[0].verdict,'PASS');
  },true,{only:'C3',answer:'현재 코드명은 은하수-7입니다.',
    source:{title:'A_project_codename.md'}});
});
test('the answer graph sibling proves a visible attachment on the current layout',async()=>{
  await chatFixture(true,async result=>{
    const [row]=result.results;
    assert.equal(row.verdict,'PASS');
    assert.equal(row.evidenceFiles[0].found,true);
  },true,{only:'C3',answer:'현재 코드명은 은하수-7입니다.',source:{title:'A_project_codename.md',graph:true}});
});
test('policy check failure flips an otherwise-passing row to FAIL',async()=>{
  await chatFixture(true,async(result)=>{
    assert.equal(result.results[0].verdict,'FAIL');
    assert(result.results[0].reasons.includes('policy_check_local_before_cutoff'));
  },true,{policy:{invoke:(root,args)=>{
    if(args[0]==='check')return{verdict:'LOCAL_BEFORE_CUTOFF'};
    if(args[0]==='record')return{recorded:true};
    return{verdict:'RESOLVED',selected:'chatgpt-oauth:api-fixture',alternates:[]};
  }},only:'C1'});
});
test('strict policy uses the observed provider and this run’s catalog for a Gemini alias',async t=>{
  const gemini={id:'llmrouter.gemini-cue',modelId:'gemini-3.5-flash-lite',provider:'gemini',
    selectable:true,endpointId:'synthetic-private-metadata'};
  for(const [provider,verdict,policyVerdict] of [['gemini','PASS','OK'],['ollama','FAIL','LOCAL_BEFORE_CUTOFF']]){
    await t.test(provider,async()=>{
      let checkArgs;
      let checkCalls=0;
      const policy={invoke:(root,args)=>{
        if(args[0]!=='check')return STUB_POLICY.invoke(root,args);
        checkArgs=args;
        checkCalls++;
        const result=spawnSync('python',['-B',path.join(root,'scripts','test_model_policy.py'),...args,
          '--now','2026-11-21T12:00:00+09:00'],{cwd:root,encoding:'utf8',timeout:15000});
        assert.equal(result.error,undefined);
        return JSON.parse(result.stdout);
      }};
      await chatFixture(true,async(result,sentModels,catalogGets)=>{
        const [row]=result.results;
        assert.equal(row.verdict,verdict,row.reasons.join(', '));
        assert.equal(row.policyCheck,policyVerdict);
        assert.equal(row.captures[0].source,'page-reader');
        if(provider==='ollama')assert.ok(row.reasons.includes('policy_check_local_before_cutoff'));
        assert.equal(checkCalls,1);
        assert.equal(catalogGets,1);
        assert.deepEqual(sentModels,[gemini.id]);
        assert.equal(result.sends,1);
        assert.equal(checkArgs[checkArgs.indexOf('--provider')+1],provider);
        const snapshot=JSON.parse(fs.readFileSync(checkArgs[checkArgs.indexOf('--catalog')+1],'utf8'));
        assert.deepEqual(snapshot.find(row=>row.id===gemini.id),
          {id:gemini.id,modelId:gemini.modelId,provider:gemini.provider});
      },true,{policy,only:'C1',model:gemini.id,additionalModels:[gemini],cancelRead:'final',
        observed:{observedModel:gemini.modelId,observedProvider:provider}});
    });
  }
});

test('a cancelled HTTP body retains only a complete terminal frame read by chat',async t=>{
  for(const type of ['final','token']) {
    await t.test(type,async()=>{
      await chatFixture(true,async(result,sentModels)=>{
        const [row]=result.results;
        assert.equal(result.sends,1);
        assert.deepEqual(sentModels,['chatgpt-oauth:api-fixture']);
        if(type==='final') {
          assert.equal(row.verdict,'PASS',JSON.stringify(row.reasons));
          assert.equal(row.captures[0].source,'page-reader');
          assert.equal(row.captures[0].eventTypes.final,1);
          assert.equal(row.observedProvider,'openai');
          assert.equal(row.policyCheck,'OK');
        } else {
          assert.equal(row.verdict,'FAIL');
          assert(row.reasons.includes('stream_request_correlation_unproven'));
        }
      },true,{only:'C1',model:'chatgpt-oauth:api-fixture',cancelRead:type,
        observed:{observedModel:'api-fixture',observedProvider:'openai'}});
    });
  }
});
test('C7 preserves an explicit local model lane while changing models',async()=>{
  await chatFixture(true,async(result,sentModels)=>{
    assert.deepEqual(sentModels,['local-secondary']);
    assert.equal(result.results[0].requestedModel,'local-secondary');
    assert.equal(result.results[0].verdict,'PASS');
  });
});
test('C7 requested-only model label cannot prove the observed model',async()=>{
  await chatFixture(false,async result=>{
    assert.equal(result.results[0].observedModel,null);
    assert.equal(result.results[0].verdict,'FAIL');
    assert(result.results[0].reasons.includes('observed_model_not_proven'));
  });
});
test('C7 without a second local model blocks before any generation',async()=>{
  await chatFixture(true,async(result,sentModels)=>{
    assert.deepEqual(sentModels,[]);
    assert.equal(result.sends,0);
    assert.equal(result.results[0].verdict,'BLOCKED');
    assert(result.results[0].reasons.includes('alternative_model_unavailable'));
  },false);
});
async function fixture(status,models,run,expectedGets=1){
  let posts=0,modelGets=0;
  const saved={model:'saved-model-missing'};
  const server=http.createServer((req,res)=>{
    if(req.method==='POST'){posts++;res.writeHead(500);res.end();return;}
    const pathname=new URL(req.url,'http://127.0.0.1').pathname;
    if(pathname==='/api/chat/models'){modelGets++;res.writeHead(status,{'content-type':'application/json'});res.end(JSON.stringify(models));return;}
    if(pathname==='/api/settings/preferences'){
      res.writeHead(200,{'content-type':'application/json'});
      res.end(JSON.stringify({revision:1,hash:null,defaultsVersion:'fixture-v1',overrides:saved,effective:saved,
        factoryDefaults:{},sources:{model:'USER'}}));
      return;
    }
    if(pathname==='/api/settings'){res.writeHead(200,{'content-type':'application/json'});res.end(JSON.stringify({OPENAI_MODEL:'fixture-global-model'}));return;}
    let file;
    if(pathname==='/settings')file=path.join(root,'main/resources/templates/settings.html');
    else if(['/js/settings-page.js','/js/chat-settings-bridge.js','/js/chat-model-picker.js'].includes(pathname))file=path.join(root,'main/resources/static',pathname);
    if(file){res.writeHead(200,{'content-type':pathname.endsWith('.js')?'application/javascript':'text/html; charset=utf-8'});res.end(fs.readFileSync(file));return;}
    res.writeHead(200,{'content-type':req.url.endsWith('.js')?'application/javascript':'text/css'});res.end('');
  });
  await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
  const context=await browser.newContext();
  try{
    const page=await context.newPage();
    const observed=await observeSettingsCatalog(page,'http://127.0.0.1:'+server.address().port);
    await page.waitForFunction(()=>document.querySelector('[data-preference="model"]').value==='saved-model-missing');
    await run(page,observed);
    assert.equal(posts,0,'browser defaults must never POST global settings');
    assert.equal(modelGets,expectedGets,'catalog calls follow the initial load and explicit actions');
  }finally{await context.close();await new Promise(resolve=>server.close(resolve));}
}
test('settings catalog shows provider, local/API, availability and preserves absent saved model',async()=>{
  await fixture(200,[{id:'local-fixture',modelId:'local-fixture',provider:'Ollama',endpointId:'local-default',status:'installed',selectable:true},
    {id:'llmrouter.api-fixture',modelId:'api-fixture',provider:'openai',endpointId:'api-fixture',
      evidence:'server_catalog',status:'unknown',selectable:false}],async(page,observed)=>{
    assert.deepEqual(observed,{verdict:'PASS',reasons:[],optionCount:1});
    const dialog=page.locator('#modelBrowser');
    const local=dialog.locator('.model-choice-select[data-model-id="local-fixture"]');
    assert.equal(await local.isEnabled(),true);
    assert.match(await local.innerText(),/로컬 · Ollama[\s\S]+설치됨 · 생성 미검증/);
    const discovered=page.waitForResponse(response=>new URL(response.url()).searchParams.get('discover')==='true');
    await dialog.locator('[data-model-filter]').selectOption('all');
    await discovered;
    const remote=dialog.locator('.model-choice-select[data-model-id="llmrouter.api-fixture"]');
    await remote.waitFor();
    assert.equal(await remote.isDisabled(),true);
    assert.match(await remote.innerText(),/openai · API[\s\S]+연결 또는 모델 점검 필요/);
    assert.equal(await page.locator('#modelSelect').inputValue(),'saved-model-missing');
  },2);
});
for(const [status,models,reason] of [[401,[],'확인하지 못했습니다'],[403,[],'확인하지 못했습니다'],[503,[],'확인하지 못했습니다'],[200,[],'0개 선택 가능'],[200,{bad:[]},'확인하지 못했습니다']]){
  test('settings catalog failure '+status+' '+reason+' is visible and keeps saved preference',async()=>{
    await fixture(status,models,async(page,observed)=>{
      assert.deepEqual(observed,{verdict:'FAIL',reasons:['catalog_options_missing'],optionCount:0});
      assert.ok((await page.locator('#modelBrowser [data-model-catalog-status]').innerText()).includes(reason));
      assert.equal(await page.locator('#modelSelect').inputValue(),'saved-model-missing');
      assert.equal(await page.locator('#modelSelect option[value="saved-model-missing"]').count(),1);
    });
  });
}
