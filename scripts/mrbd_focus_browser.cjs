'use strict';
// Focus-only browser regression. Reuses the existing MRBD geometry functions;
// every request is fulfilled/aborted in Chromium, without starting a server.
const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');

const normal = text => String(text || '').replace(/\s+/g, ' ').trim();
function loadGate(root) {
  const src = fs.readFileSync(path.join(root, 'scripts/mrbd_visual_gate.cjs'), 'utf8');
  const measureStart = src.indexOf('async function measure(');
  const judgeStart = src.indexOf('\nfunction judge(');
  const runStart = src.indexOf('\n(async () => {', judgeStart);
  if (measureStart < 0 || judgeStart < 0 || runStart < 0) throw Error('MRBD_FUNCTION_BOUNDARY_CHANGED');
  return new Function(src.slice(measureStart, runStart) + '\nreturn {measure, judge};')();
}

function judgeFocus(c, m, geometryJudge) {
  const findings = geometryJudge(c, m);
  const add = (rule, detail) => findings.push({sev: 'HIGH', rule, detail});
  const e = c.expect || {}, E = m.els || {};
  const answer = normal(E['nova-answer']?.text);
  const surface = normal(m.visibleText);
  if (e.answer !== undefined) {
    if (!E['nova-focus'] || !answer || m.answerVisible === false) add('FOCUS_ANSWER_MISSING', 'Expected answer is empty or hidden');
    else if (answer !== normal(e.answer)) add('FOCUS_ANSWER_MISMATCH', 'Visible answer differs from the expected current answer');
  }
  if (e.answer !== undefined || e.notice) {
    if (m.paintEvidence?.status !== 'PASS') add('FOCUS_PAINT_UNPROVEN', m.paintEvidence?.reason || 'No visible glyph-pixel evidence');
    if (m.accessibilityEvidence?.status !== 'PASS') add('FOCUS_ACCESSIBILITY_UNPROVEN', m.accessibilityEvidence?.reason || 'No answer accessibility-tree evidence');
  }
  if (e.pending) {
    if (!normal(E['nova-status']?.text) && !normal(E.status?.text)) add('FOCUS_PENDING_MISSING', 'Empty/pending output needs a visible status');
    if (answer) add('FOCUS_PENDING_STALE', 'Pending new turn still shows an earlier answer');
  }
  if (e.retainedPending && !normal(E['nova-status']?.text)) add('FOCUS_PENDING_MISSING', 'Retained prior output needs an explicit pending status');
  if (e.notice && (!answer || !normal(E['nova-status']?.text))) add('FOCUS_EMPTY_NOTICE_MISSING', 'A projected empty answer needs a visible explanation');
  if (e.hiddenFocus && E['nova-focus']) add('FOCUS_NOT_HIDDEN', 'Focus must be hidden for this connection/activation state');
  if (e.quiet) for (const id of ['nova-status','nova-question','nova-draft','hint','transcript','status']) {
    if (normal(E[id]?.text)) add('FOCUS_NONANSWER_VISIBLE', id + ' remains visible beside the answer');
  }
  for (const marker of e.forbidden || []) {
    if (surface.includes(marker)) add('FOCUS_STALE_OR_PRIVATE', 'A forbidden fixture marker is visible');
  }
  if (/https?:\/\/|www\.|\b(?:trace_json|trace_html|reason_code|disabled_reason|search_snippets|api_key|access_token|client_secret)\b/i.test(surface)) {
    add('FOCUS_PRIVATE_VISIBLE', 'URL or diagnostic marker is visible on the lens');
  }
  return findings;
}

function summarize(results, pageErrors, unexpectedRequests, expectedFrames) {
  const counts=Object.fromEntries(['PASS','WARN','FAIL'].map(k=>[k,results.filter(r=>r?.verdict===k).length]));
  const unknownVerdicts=results.filter(r=>!r||!['PASS','WARN','FAIL'].includes(r.verdict)).length;
  return {counts,unknownVerdicts,classifiedFrames:Object.values(counts).reduce((n,count)=>n+count,unknownVerdicts),expectedFrames,observedFrames:results.length,result:!expectedFrames||results.length!==expectedFrames||unknownVerdicts||counts.FAIL||pageErrors.length||unexpectedRequests.length?'FAIL':'PASS'};
}

// This probes the real rendered subtree. It does not infer visibility from a
// container center or replace the page with an idealized text picture.
async function measurePaint(page, selector, artifacts) {
  const target=page.locator(selector);
  const geometry=await target.evaluate(el=>{
    const rects=[],risks=[],clipped=[];
    const walker=document.createTreeWalker(el,NodeFilter.SHOW_TEXT);
    const segmenter=new Intl.Segmenter(undefined,{granularity:'grapheme'});
    let node;
    while((node=walker.nextNode())) {
      for(const part of segmenter.segment(node.textContent||'')) {
        if(!part.segment.trim())continue;
        const range=document.createRange();range.setStart(node,part.index);range.setEnd(node,part.index+part.segment.length);
        for(const r of range.getClientRects()) {
          if(r.width<=0||r.height<=0)continue;
          const rect={x:r.left,y:r.top,r:r.right,b:r.bottom};rects.push(rect);
          if(r.left<0||r.top<0||r.right>innerWidth||r.bottom>innerHeight)clipped.push('VIEWPORT');
          for(let p=node.parentElement;p;p=p.parentElement) {
            const s=getComputedStyle(p),b=p.getBoundingClientRect();
            if(s.clipPath!=='none'||s.maskImage!=='none'||s.clip!=='auto')risks.push('CSS_CLIP_OR_MASK');
            if(s.filter!=='none'||s.mixBlendMode!=='normal')risks.push('CSS_FILTER_OR_BLEND');
            if(['hidden','clip','scroll','auto'].includes(s.overflowX)&&(r.left<b.left+p.clientLeft-1||r.right>b.left+p.clientLeft+p.clientWidth+1))clipped.push('ANCESTOR_OVERFLOW_X');
            if(['hidden','clip','scroll','auto'].includes(s.overflowY)&&(r.top<b.top+p.clientTop-1||r.bottom>b.top+p.clientTop+p.clientHeight+1))clipped.push('ANCESTOR_OVERFLOW_Y');
          }
          if(rects.length>1024)return {rects:[],risks:['GLYPH_BUDGET_EXCEEDED'],clipped:[]};
        }
      }
    }
    // Include pointer-events:none covers in hit testing without changing paint.
    const style=document.createElement('style');style.textContent='* { pointer-events:auto !important; }';document.head.append(style);
    let testedPixels=0,occludedPixels=0;
    try {
      outer: for(const r of rects)for(let y=Math.max(0,Math.ceil(r.y));y<Math.min(innerHeight,Math.floor(r.b));y++)for(let x=Math.max(0,Math.ceil(r.x));x<Math.min(innerWidth,Math.floor(r.r));x++) {
        const hit=document.elementFromPoint(x+0.5,y+0.5);testedPixels++;
        if(!hit||!el.contains(hit)){occludedPixels++;break outer;}
      }
    } finally {style.remove();}
    return {rects,risks:[...new Set(risks)],clipped:[...new Set(clipped)],testedPixels,occludedPixels};
  });
  const original=await page.screenshot({clip:{x:0,y:0,width:600,height:600}});
  const marker='data-awx-focus-paint-probe';
  const previous=await target.getAttribute(marker);
  await target.evaluate((el,name)=>el.setAttribute(name,''),marker);
  let style,masked;
  try {
    // Suppress glyph paint only: layout, backgrounds, borders and covers remain.
    const rule='['+marker+'],['+marker+'] *,['+marker+']::before,['+marker+']::after,['+marker+'] *::before,['+marker+'] *::after';
    // Preserve currentColor backgrounds/borders and text decorations. Removing
    // those would falsely count an underline as evidence of readable glyphs.
    style=await page.addStyleTag({content:rule+'{-webkit-text-fill-color:transparent!important;text-shadow:none!important}'});
    masked=await page.screenshot({clip:{x:0,y:0,width:600,height:600}});
  } finally {
    if(style)await style.evaluate(el=>el.remove());
    await target.evaluate((el,{name,value})=>value===null?el.removeAttribute(name):el.setAttribute(name,value),{name:marker,value:previous});
  }
  const restored=await page.screenshot({clip:{x:0,y:0,width:600,height:600}});
  if(artifacts) {
    fs.mkdirSync(artifacts.dir,{recursive:true});
    for(const [name,bytes] of [['visible',original],['text-masked',masked],['restored',restored]])fs.writeFileSync(path.join(artifacts.dir,artifacts.id+'-'+name+'.png'),bytes);
  }
  const pixel=await page.evaluate(async ({before,masked,after,rects})=>{
    async function rgba(encoded) {
      const img=new Image();img.src='data:image/png;base64,'+encoded;await img.decode();
      const canvas=document.createElement('canvas');canvas.width=img.width;canvas.height=img.height;
      const ctx=canvas.getContext('2d',{willReadFrequently:true});ctx.drawImage(img,0,0);return ctx.getImageData(0,0,img.width,img.height).data;
    }
    const [a,b,c]=await Promise.all([rgba(before),rgba(masked),rgba(after)]);
    const delta=(left,right,i)=>Math.max(Math.abs(left[i]-right[i]),Math.abs(left[i+1]-right[i+1]),Math.abs(left[i+2]-right[i+2]));
    let changedPixels=0,unstablePixels=0,unpaintedGlyphs=0;
    for(const r of rects) {
      let glyphPixels=0;
      for(let y=Math.max(0,Math.floor(r.y));y<Math.min(600,Math.ceil(r.b));y++)for(let x=Math.max(0,Math.floor(r.x));x<Math.min(600,Math.ceil(r.r));x++) {
        const i=(y*600+x)*4;
        if(delta(a,b,i)>12){glyphPixels++;changedPixels++;}
        if(delta(a,c,i)>12)unstablePixels++;
      }
      if(glyphPixels===0)unpaintedGlyphs++;
    }
    return {changedPixels,unstablePixels,unpaintedGlyphs,glyphRects:rects.length};
  },{before:original.toString('base64'),masked:masked.toString('base64'),after:restored.toString('base64'),rects:geometry.rects});
  let status='PASS',reason='GLYPH_PIXELS_OBSERVED';
  if(!pixel.glyphRects||pixel.unpaintedGlyphs||geometry.clipped.length){status='FAIL';reason='GLYPHS_ABSENT_OR_CLIPPED';}
  else if(geometry.occludedPixels){status='UNKNOWN';reason='GLYPH_REGION_OCCLUDED';}
  else if(geometry.risks.length||pixel.unstablePixels){status='UNKNOWN';reason=geometry.risks[0]||'PAINT_CHANGED_DURING_PROBE';}
  return {status,reason,...pixel,...geometry,artifacts:artifacts?artifacts.id:null};
}

async function measureFocus(page, measure, artifacts) {
  const m=await measure(page),answer=page.locator('#nova-answer');
  m.visibleText=await page.locator('.stage').innerText();
  m.answerVisible=await answer.evaluate(el=>el.checkVisibility({checkOpacity:true,checkVisibilityCSS:true})&&!!el.textContent.trim());
  m.productPath=await page.evaluate(()=>({path:location.pathname,mount:'view-preview',preview:new URLSearchParams(location.hash.slice(1)).get('preview')==='1',hasView:new URLSearchParams(location.hash.slice(1)).has('view')}));
  if(m.els['nova-answer']&&normal(m.els['nova-answer'].text)) {
    try{m.paintEvidence=await measurePaint(page,'#nova-answer',artifacts);}catch(error){m.paintEvidence={status:'UNKNOWN',reason:'PAINT_PROBE_ERROR',error:error.message};}
    if(typeof answer.ariaSnapshot!=='function')m.accessibilityEvidence={status:'NOT_RUN',reason:'ARIA_SNAPSHOT_UNAVAILABLE'};
    else {
      const hidden=await answer.evaluate(el=>{for(let p=el;p;p=p.parentElement)if(p.getAttribute('aria-hidden')==='true')return true;return false;});
      const snapshot=await answer.ariaSnapshot();
      const squash=text=>normal(text).replace(/\s+/g,'').replace(/["']/g,'');
      const exposed=squash(snapshot.replace(/^\s*-\s+text:\s*/gm,''));
      const textExposed=!!exposed&&exposed.includes(squash(m.els['nova-answer'].text));
      m.accessibilityEvidence={status:!hidden&&textExposed?'PASS':'FAIL',reason:hidden?'ARIA_HIDDEN_ANCESTOR':!exposed?'EMPTY_ACCESSIBILITY_TREE':textExposed?'ANSWER_TEXT_IN_ACCESSIBILITY_TREE':'ANSWER_TEXT_NOT_EXPOSED',snapshot};
    }
  }
  return m;
}

function buildCases() {
  const display = {transcriptFontPx:26,hintFontPx:26,transcriptMaxLines:8,hintPageLines:13,transcriptTtlMs:100000,hintTtlMs:100000,autoPageMs:0,hintTargetChars:1100};
  const focus = (text, over = {}) => ({active:true,phase:'PRESENTING',stateVersion:1,serverInstanceId:'focus-fixture-server',activationId:'focus-fixture-activation',turnId:'turn-1',draftText:'PRIVATE_DRAFT',questionText:'PRIVATE_QUESTION',answerText:text,answerVersion:1,answerComplete:true,idleRemainingMs:60000,renderTarget:'lens',gesture:{enabled:false},presentation:{sequentialTextEnabled:false,charIntervalMs:80,maxVisibleLines:8,autoFadeEnabled:false,tailHoldMs:15000,fadeMs:400},...over});
  const frame = (id, text, over = {}, expect = {}) => ({id,payload:{conversation:'',hint:'',display,focus:focus(text,over)},expect});
  const quiet = answer => ({answer,quiet:true,forbidden:['PRIVATE_DRAFT','PRIVATE_QUESTION']});
  const a='첫 번째 답변입니다.';
  const b='새 답변입니다. 일정은 화요일 오후 세 시입니다.';
  const clean='핵심 답변입니다. 회의는 세 시입니다.';
  return [
    {id:'core-answer',frames:[frame('answer',clean,{},quiet(clean))]},
    {id:'replace-and-stale',frames:[
      frame('initial',a,{},quiet(a)),
      frame('replacement',b,{stateVersion:2,turnId:'turn-2',answerVersion:2}, {...quiet(b),forbidden:[a,'PRIVATE_DRAFT','PRIVATE_QUESTION']}),
      frame('stale-state',a,{}, {...quiet(b),forbidden:[a]}),
      frame('new-activation',clean,{stateVersion:3,activationId:'activation-2',turnId:'turn-3',answerVersion:3},quiet(clean)),
      frame('retired-activation',a,{stateVersion:99}, {...quiet(clean),forbidden:[a,b]})
    ]},
    // Deliberate product contract: genuinely empty active polls retain completed
    // text. This is distinct from a new nonempty answer projected to nothing.
    {id:'empty-keepalive',frames:[
      frame('initial',a,{},quiet(a)),
      frame('pending','',{phase:'THINKING',stateVersion:2,turnId:'turn-2',answerVersion:2},{answer:a,retainedPending:true}),
      frame('ready',b,{stateVersion:3,turnId:'turn-2',answerVersion:2},quiet(b))
    ]},
    {id:'empty-initial',frames:[frame('pending','',{phase:'THINKING'},{pending:true})]},
    {id:'empty-projected-answer',frames:[
      frame('initial',a,{},quiet(a)),
      frame('notice','https://example.invalid/source',{stateVersion:2,turnId:'turn-2',answerVersion:2},{notice:true,forbidden:[a,'example.invalid']})
    ]},
    {id:'private-projection',frames:[frame('projected','<analysis>PRIVATE_ANALYSIS</analysis>\n핵심 답변입니다. https://example.invalid/source\n회의는 세 시입니다.',{}, {...quiet(clean),forbidden:['PRIVATE_ANALYSIS','example.invalid']})]},
    {id:'disconnect-recovery',frames:[
      frame('initial',a,{},quiet(a)),
      {id:'network-lost',networkError:true,expect:{hiddenFocus:true,forbidden:[a]}},
      frame('recovered',b,{stateVersion:2,turnId:'turn-2',answerVersion:2}, {...quiet(b),forbidden:[a]})
    ]},
    {id:'cancel',frames:[frame('initial',a,{},quiet(a)),frame('closed','',{active:false,phase:'OFF',stateVersion:2},{hiddenFocus:true,forbidden:[a]})]}
  ];
}

function buildFaultCases() {
  const frame=buildCases()[0].frames[0];
  return [
    ['positive',()=>{},'PASS'],
    ['opacity-control',()=>{document.getElementById('nova-answer').style.opacity='0';},'FAIL'],
    ['clip-path',()=>{document.getElementById('nova-answer').style.clipPath='inset(50%)';},'FAIL'],
    ['opaque-cover',()=>{const c=document.createElement('div');c.id='independent-opaque-cover';Object.assign(c.style,{position:'fixed',inset:'0',zIndex:'2147483647',background:'black'});document.body.append(c);},'FAIL'],
    ['aria-hidden',()=>{document.getElementById('nova-answer').setAttribute('aria-hidden','true');},'FAIL'],
    ['aria-parent-hidden',()=>{document.getElementById('nova-focus').setAttribute('aria-hidden','true');},'FAIL'],
    ['pointerless-cover',()=>{const c=document.createElement('div');Object.assign(c.style,{position:'fixed',inset:'0',zIndex:'2147483647',background:'black',pointerEvents:'none'});document.body.append(c);},'FAIL'],
    ['partial-clip',()=>{document.getElementById('nova-answer').style.clipPath='inset(0 50% 0 0)';},'FAIL'],
    ['transparent-glyphs',()=>{document.getElementById('nova-answer').style.color='black';},'FAIL'],
    ['decorated-invisible-glyphs',()=>{Object.assign(document.getElementById('nova-answer').style,{color:'black',background:'black',textDecorationLine:'underline',textDecorationColor:'white'});},'FAIL']
  ].map(([id,mutate,expectedVerdict])=>({id,expectedVerdict,frames:[{...frame,id,mutate}]}));
}

async function run(root, out, playwrightPath, options={}) {
  const {measure, judge} = loadGate(root);
  let pw;
  for (const candidate of [playwrightPath,path.join(root,'var/input-verify/node_modules/playwright-core'),'playwright-core','playwright'].filter(Boolean)) {
    try { pw=require(candidate);break; } catch { /* installed candidates only */ }
  }
  if (!pw) throw Error('SETUP_NOT_RUN_NO_INSTALLED_PLAYWRIGHT');
  const staticRoot=path.join(root,'main/resources/static');
  const origin='http://focus-fixture.invalid';
  const results=[],requests=[],sources=new Map(),pageErrors=[],unexpectedRequests=[];
  fs.mkdirSync(path.join(out,'shots'),{recursive:true});
  const launch={headless:true,args:['--disable-gpu','--hide-scrollbars','--font-render-hinting=none']};
  const chrome='C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe';
  if(fs.existsSync(chrome))launch.executablePath=chrome;
  const browser=await pw.chromium.launch(launch),browserVersion=browser.version(),cases=options.faults?buildFaultCases():buildCases();
  try {
    for(const c of cases) {
      const ctx=await browser.newContext({viewport:{width:600,height:600},deviceScaleFactor:1,locale:'ko-KR',timezoneId:'Asia/Seoul',serviceWorkers:'block'});
      let current=c.frames[0],polls=0;
      const unexpected=[],errors=[];
      const page=await ctx.newPage();
      page.on('pageerror',e=>errors.push(e.message));
      await ctx.route('**/*', async route=>{
        const req=route.request(),u=new URL(req.url());
        if(u.origin!==origin) {const item={case:c.id,path:u.pathname,reason:'EXTERNAL_REQUEST'};unexpected.push(item);unexpectedRequests.push(item);return route.abort();}
        if(u.pathname==='/api/assist/display/lens/text'&&req.method()==='POST') {
          const body=req.postDataJSON();
          if(body?.preview!==true||body?.token!=='a'.repeat(64)) {const item={case:c.id,path:u.pathname,reason:'NON_PREVIEW_REQUEST'};unexpected.push(item);unexpectedRequests.push(item);return route.abort();}
          requests.push({case:c.id,frame:current.id,method:'POST',path:u.pathname,fixture:true});
          polls++;
          if(current.networkError)return route.abort('failed');
          return route.fulfill({status:200,contentType:'application/json',body:JSON.stringify(current.payload)});
        }
        if(u.pathname.startsWith('/api/')||req.method()!=='GET') {const item={case:c.id,path:u.pathname,reason:'UNEXPECTED_REQUEST'};unexpected.push(item);unexpectedRequests.push(item);return route.abort();}
        const file=path.resolve(staticRoot,'.'+decodeURIComponent(u.pathname));
        const ext=path.extname(file);
        if(!file.startsWith(staticRoot+path.sep)||!['.html','.js','.css','.woff2'].includes(ext)||!fs.existsSync(file)||!fs.statSync(file).isFile()) {
          const item={case:c.id,path:u.pathname,reason:'UNEXPECTED_STATIC_REQUEST'};unexpected.push(item);unexpectedRequests.push(item);return route.abort();
        }
        const bytes=fs.readFileSync(file);
        sources.set(path.relative(root,file).replace(/\\/g,'/'),crypto.createHash('sha256').update(bytes).digest('hex'));
        const mime={'.html':'text/html; charset=utf-8','.js':'text/javascript; charset=utf-8','.css':'text/css','.woff2':'font/woff2'};
        return route.fulfill({status:200,contentType:mime[ext],body:bytes});
      });
      try {
        await page.goto(origin+'/assets/display/meta/index.html#view='+'a'.repeat(64)+'&preview=1',{waitUntil:'load'});
        for(let i=0;i<c.frames.length;i++) {
          const oldPolls=i===0?0:polls;
          current=c.frames[i];
          const deadline=Date.now()+10000;
          while(polls<=oldPolls&&Date.now()<deadline)await page.waitForTimeout(25);
          if(polls<=oldPolls)throw Error('FOCUS_POLL_NOT_OBSERVED');
          // Real browser animation and layout; never manufacture presentation events.
          await page.evaluate(()=>document.fonts.ready);
          await page.waitForTimeout(current.settleMs||600);
          if(current.mutate)await page.evaluate(current.mutate);
          const m=await measureFocus(page,measure,{dir:path.join(out,'paint'),id:c.id+'-'+current.id});
          const findings=judgeFocus({...current,overlay:!current.networkError},m,judge);
          for(const error of errors) findings.push({sev:'HIGH',rule:'PAGE_ERROR',detail:error});
          for(const item of unexpected) findings.push({sev:'HIGH',rule:item.reason,detail:item.path});
          const shot='shots/'+c.id+'-'+current.id+'.png';
          await page.screenshot({path:path.join(out,shot),clip:{x:0,y:0,width:600,height:600}});
          results.push({case:c.id,frame:current.id,...(c.expectedVerdict?{faultExpectedVerdict:c.expectedVerdict}:{}),verdict:findings.some(f=>f.sev==='HIGH')?'FAIL':findings.length?'WARN':'PASS',findings,shot,measure:m});
          console.log(c.id+'/'+current.id+' '+results.at(-1).verdict);
        }
      } finally {pageErrors.push(...errors.map(error=>({case:c.id,error})));await ctx.close();}
    }
  } finally {await browser.close();}
  const result={evidenceKind:'BROWSER_SIMULATION',officialSimulator:'NOT_RUN',live18180:'NOT_RUN',physicalGlasses:'NOT_RUN',browserVersion,viewport:{width:600,height:600},externalRequests:unexpectedRequests.filter(r=>r.reason==='EXTERNAL_REQUEST').length,unexpectedRequests,requests,sources:Object.fromEntries(sources),pageErrors,results,...summarize(results,pageErrors,unexpectedRequests,cases.reduce((n,c)=>n+c.frames.length,0))};
  fs.writeFileSync(path.join(out,'results.json'),JSON.stringify(result,null,2));
  console.log(JSON.stringify({result:result.result,counts:result.counts,out}));
  return result.result==='PASS'?0:1;
}

module.exports={loadGate,judgeFocus,summarize,measurePaint,measureFocus,buildCases,buildFaultCases,run};
if(require.main===module) {
  const args=process.argv.slice(2),value=name=>args[args.indexOf(name)+1];
  if(!args.includes('--root')||!args.includes('--out'))throw Error('Usage: node mrbd_focus_browser.cjs --root ROOT --out OUT');
  run(path.resolve(value('--root')),path.resolve(value('--out')),args.includes('--playwright')?value('--playwright'):undefined,{faults:args.includes('--faults')}).then(code=>{process.exitCode=code;}).catch(error=>{console.error(error.stack);process.exitCode=2;});
}
