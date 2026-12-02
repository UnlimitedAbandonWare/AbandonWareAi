'use strict';
// Offline quality oracle: inspect candidate text without rewriting it.
const {test}=require('node:test'),assert=require('node:assert/strict');
const fs=require('node:fs'),path=require('node:path'),crypto=require('node:crypto');
const root=path.resolve(__dirname,'../../..');
const fixture=JSON.parse(fs.readFileSync(path.join(root,'src/test/fixtures/photo-answer-quality-r6.json'),'utf8'));
const {createProjection}=require(path.join(root,'main/resources/static/assets/display/display-focus.js'));
const {createFlow,segment}=require(path.join(root,'main/resources/static/assets/display/display-focus-flow.js'));
const sha=file=>crypto.createHash('sha256').update(fs.readFileSync(file)).digest('hex');
const output=process.env.PHOTO_R6_OUT,bridgePath=process.env.PHOTO_R6_BACKEND;
const bridge=bridgePath?JSON.parse(fs.readFileSync(bridgePath,'utf8')):null;
const actual=c=>{assert.ok(bridge,'set PHOTO_R6_BACKEND to fresh Java projection receipt');return bridge.cases.find(row=>row.id===c.id).text;};
function oracle(c,text){
 const errors=[];
 if(!text.trim())errors.push('empty_body');
 if(/https?:\/\/|www\./i.test(text))errors.push('url_exposed');
 if(/^\s{0,3}#{1,6}\s|\*\*[^*\n]+\*\*|\x60{3}|!\[[^\]]*\]|\[[^\]]*\]\(/m.test(text))errors.push('markdown_exposed');
 if(/^\s*(?:SNAPSHOT_(?:UN)?USABLE|TRACE_(?:JSON|HTML)|tool[_ ](?:call|result)|evidence_needed)\s*[:=]/im.test(text))errors.push('internal_state_exposed');
 for(const keep of c.mustKeep||[])if(!text.includes(keep))errors.push('content_missing:'+keep);
 for(const warning of c.safety||[])if(!text.includes(warning))errors.push('safety_missing');
 if(c.requiresUncertainty&&!/미확인|확인[^\n]*(?:어렵|없)|확정할 수 없|근거가 부족/.test(text))errors.push('uncertainty_missing');
 const norm=s=>s.replace(/[,\s]/g,'').replace(/^₩/,'').replace(/원$/,'');
 const prices=text.match(/(?:₩|\$)\s*\d[\d,.]*|\d[\d,]*(?:\.\d+)?\s*(?:원|KRW|USD|달러)/gi)||[];
 for(const price of prices)if(!(c.allowedPrices||[]).some(p=>norm(p)===norm(price)))errors.push('unsupported_price');
 return [...new Set(errors)];
}
const base=(c,target='lens')=>({active:true,phase:'ANSWER_READY',serverInstanceId:'synthetic-boot',
 activationId:'synthetic-activation',turnId:c.id,stateVersion:1,answerVersion:1,draftText:'',
 questionText:c.question,answerText:actual(c),idleRemainingMs:0,renderTarget:target,
 renderReceiptTicket:'a'.repeat(64),answerComplete:true,answerPrefixStable:false,
 presentation:{sequentialTextEnabled:true,charIntervalMs:50,maxVisibleLines:6,autoFadeEnabled:false,tailHoldMs:5000,fadeMs:400}});
function page(target){
 let now=0,id=0;const frames=new Map(),calls=[];
 const doc={hidden:false,createElement(){return {style:{},children:[],textContent:'',appendChild(n){n.parent=this;this.children.push(n);},get lastElementChild(){return this.children.at(-1);},remove(){this.parent.children=this.parent.children.filter(n=>n!==this);}};}};
 const answer=doc.createElement('div');answer.ownerDocument=doc;
 const projection=createProjection({host:{},document:doc,target,panel:{},status:{},question:{dataset:{}},answer,
 requestFrame:fn=>{frames.set(++id,fn);return id;},cancelFrame:n=>frames.delete(n),fitsLine:()=>true,receipt:async(name)=>calls.push(name)});
 const text=()=>answer.children.map(n=>n.textContent).join('\n')||answer.textContent,paints=[];
 return {projection,calls,paints,text,
 run(ms){for(let t=0;t<ms;t+=20){now+=20;const work=[...frames.values()];frames.clear();work.forEach(fn=>fn(now));if(work.length)paints.push(text());}}};
}
test('all six requested categories use synthetic assigned ground truth',()=>{
 assert.equal(fixture.syntheticOnly,true);
 for(const category of ['price-table','description','product-name','unclear-photo','no-photo','general-question'])
  assert.ok(fixture.cases.some(c=>c.category===category),category);
});
for(const c of fixture.cases)test('positive oracle / '+c.id,()=>assert.deepEqual(oracle(c,c.expected),[]));
for(const n of fixture.negativeControls)test('negative control / '+n.id,()=>{
 const c=fixture.cases.find(c=>c.id===n.caseId),before=n.candidate;
 assert.ok(oracle(c,n.candidate).includes(n.mustReject));assert.equal(n.candidate,before);
});
test('fresh backend receipt bound to current source and fixture bytes',{skip:!bridge},()=>{
 for(const [file,digest] of Object.entries(bridge.sources))assert.equal(sha(path.join(root,file)),digest,file+' drifted');
 assert.equal(bridge.providerCalls,0);assert.equal(bridge.cameraCalls,0);assert.equal(bridge.priceSearchCalls,0);
});
for(const c of fixture.cases)for(const target of ['fold','lens'])test('real backend -> '+target+' / '+c.id,{skip:!bridge},async()=>{
 assert.equal(actual(c),c.expected,c.id+' backend projection');assert.deepEqual(oracle(c,actual(c)),[]);
 const f=page(target),snapshot=base(c,target),before=JSON.stringify(snapshot);
 try{
  assert.equal(f.projection.update(snapshot),true);f.run(120000);await new Promise(setImmediate);await new Promise(setImmediate);
  // Flow intentionally retains the final six-line window. Earlier content must
  // have appeared in the presentation, rather than all remaining in final DOM.
  if(c.id==='long-safety-tail'){
   for(const keep of c.mustKeep)assert.ok(f.paints.some(paint=>paint.includes(keep)),target+' never presented '+keep);
   assert.ok(f.text().includes(c.safety[0]));
  }else{assert.equal(f.text(),c.expected);assert.deepEqual(oracle(c,f.text()),[]);}
  assert.equal(JSON.stringify(snapshot),before);
  assert.equal(f.calls.filter(name=>name==='presentation_done').length,1);
 }finally{f.projection.dispose();}
});
test('long answer scrolls all glyphs through its final safety instruction',{skip:!bridge},()=>{
 const c=fixture.cases.find(c=>c.id==='long-safety-tail'),text=actual(c),frames=new Map(),paints=[],events=[];
 let id=0,now=0;
 const flow=createFlow({requestFrame:fn=>{frames.set(++id,fn);return id;},cancelFrame:n=>frames.delete(n),
 fitsLine:s=>segment(s).units.length<=16,onPaint:p=>paints.push(p),onEvent:name=>events.push(name)});
 flow.accept(base(c));for(let t=0;t<120000;t+=20){now+=20;const work=[...frames.values()];frames.clear();work.forEach(fn=>fn(now));}
 assert.equal(flow.state().index,segment(text).units.length);assert.equal(flow.state().remaining,0);
 assert.ok(paints.every(p=>p.lines.length<=7));assert.ok(paints.some(p=>p.lines.join('').includes('마지막 안전 안내')));
 assert.equal(events.filter(name=>name==='presentation_done').length,1);flow.dispose();
});
test('미확인 qualifier cannot excuse an invented price',()=>{
 const c=fixture.cases.find(c=>c.id==='product-name-no-price');
 assert.ok(oracle(c,c.expected+' 예상 가격은 39,900원입니다.').includes('unsupported_price'));
});
test('real Meta page / synthetic answers / 600x600',{skip:process.env.PHOTO_R6_BROWSER!=='1'},async()=>{
 assert.ok(bridge&&output,'fresh backend and owned output required');
 const pw=require(path.join(root,'var/input-verify/node_modules/playwright-core'));
 const browser=await pw.chromium.launch({headless:true,executablePath:'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',args:['--disable-gpu']});
 const origin='http://photo-r6.invalid',staticRoot=path.join(root,'main/resources/static'),rows=[];
 const mime={'.html':'text/html; charset=utf-8','.js':'text/javascript; charset=utf-8','.css':'text/css','.svg':'image/svg+xml','.woff2':'font/woff2','.png':'image/png'};
 fs.mkdirSync(path.join(output,'shots'),{recursive:true});let current,unexpected=0,writes=0;
 const context=await browser.newContext({viewport:{width:600,height:600}});
 await context.route('**/*',async route=>{
  const req=route.request(),u=new URL(req.url());
  if(u.origin!==origin){unexpected++;return route.abort();}
  if(u.pathname==='/api/assist/display/lens/text')return route.fulfill({status:200,contentType:'application/json',body:JSON.stringify({
   ended:false,expired:false,conversation:'',hint:'',text:'',focus:{...base(current),presentation:{...base(current).presentation,sequentialTextEnabled:false}},
   display:{transcriptFontPx:26,hintFontPx:26,transcriptMaxLines:4,hintPageLines:11}})});
  // lens/text uses POST for its read capability. It is fulfilled entirely in
  // this route and never reaches a server. Other POST requests are unexpected.
  if(req.method()!=='GET'){writes++;return route.fulfill({status:204,body:''});}
  if(u.pathname.startsWith('/api/'))return route.fulfill({status:204,body:''});
  const file=path.resolve(staticRoot,'.'+decodeURIComponent(u.pathname));
  if(!file.startsWith(staticRoot+path.sep)||!fs.existsSync(file)||fs.statSync(file).isDirectory())return route.fulfill({status:404,body:''});
  return route.fulfill({status:200,contentType:mime[path.extname(file)]||'application/octet-stream',body:fs.readFileSync(file)});
 });
 try{
  for(const c of fixture.cases.filter(c=>!process.env.PHOTO_R6_CASE||c.id===process.env.PHOTO_R6_CASE)){
   current=c;const p=await context.newPage();let pageErrors=0;p.on('pageerror',()=>pageErrors++);
   try{
    await p.goto(origin+'/assets/display/meta/index.html#view='+'a'.repeat(64)+'&preview=1',{waitUntil:'load'});
    await p.locator('#nova-focus').waitFor({state:'visible',timeout:10000});
    await p.waitForFunction(()=>document.querySelector('#nova-answer')?.textContent.trim().length>0,{},{timeout:10000});
    await p.evaluate(()=>document.fonts.ready);
    let safetySeen=false,allVisible=true,v,firstOverflow=null;
    for(let i=0;i<(c.id==='long-safety-tail'?150:5);i++){
     await p.waitForTimeout(100);
     v=await p.evaluate(()=>{
      const answer=document.querySelector('#nova-answer'),r=answer.getBoundingClientRect(),textRects=[];
      const walker=document.createTreeWalker(answer,NodeFilter.SHOW_TEXT);let n;
      while((n=walker.nextNode())){
       // A pre-wrap trailing space has a layout rect outside the row but paints
       // no glyph. Measure non-whitespace glyphs, retaining every visible mark.
       const last=n.textContent.trimEnd().length;if(!last)continue;
       const range=document.createRange();range.setStart(n,0);range.setEnd(n,last);
       for(const q of range.getClientRects())if(q.width&&q.height)textRects.push({left:q.left,right:q.right,top:q.top,bottom:q.bottom,text:n.textContent});
      }
      return {text:answer.textContent,visible:textRects.every(q=>q.left>=r.left-1&&q.right<=r.right+1&&q.top>=r.top-1&&q.bottom<=r.bottom+1),
       overflow:textRects.filter(q=>q.left<r.left-1||q.right>r.right+1||q.top<r.top-1||q.bottom>r.bottom+1),
       box:{left:r.left,right:r.right,top:r.top,bottom:r.bottom},pageW:document.documentElement.scrollWidth,pageH:document.documentElement.scrollHeight};
     });
     allVisible&&=v.visible;safetySeen||=(c.safety||[]).every(s=>v.text.includes(s));
     if(!v.visible&&!firstOverflow)firstOverflow=v.overflow;
    }
    rows.push({id:c.id,box:v.box,visibleGlyphsInside:allVisible,firstOverflow,safetySeen,
     qualityErrors:oracle(c,v.text).filter(e=>!e.startsWith('content_missing:')&&e!=='safety_missing'),pageW:v.pageW,pageH:v.pageH,pageErrors});
    await p.screenshot({path:path.join(output,'shots',c.id+'.png'),clip:{x:0,y:0,width:600,height:600}});
   }finally{await p.close();}
  }
 }finally{await context.close();await browser.close();}
 fs.writeFileSync(path.join(output,'browser-results.json'),JSON.stringify({scope:'real_meta_page_synthetic_api',hardwareRenderedObserved:false,
  priceSearchCalls:0,unexpectedNetworkCount:unexpected,writeRequestCount:writes,sources:bridge.sources,rows},null,2));
 assert.equal(unexpected,0);assert.equal(writes,0);
 for(const row of rows){
  assert.equal(row.pageErrors,0,row.id);assert.equal(row.pageW,600,row.id);assert.equal(row.pageH,600,row.id);
  assert.equal(row.visibleGlyphsInside,true,row.id+' glyph clipping');
  assert.ok(row.box.left>=-1&&row.box.right<=601&&row.box.top>=-1&&row.box.bottom<=601,row.id+' bounds');
  assert.deepEqual(row.qualityErrors,[],row.id);assert.equal(row.safetySeen,true,row.id+' safety must be presented');
 }
});
module.exports={oracle};

