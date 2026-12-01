const {test}=require('node:test');
const assert=require('node:assert/strict');
// End-to-end contract: a cue-card JSON shaped like the post-D3BB1AB2B86D server
// output (LensText.hint = first <=120cp page, hintPages = head-first <=128 x
// <=120cp) is fed through receiver.js polling (contract check + head-first
// join) into splitHintPages' measured-band paging and the '\uD78C\uD2B8 n/N'
// status indicator. RED on the pre-81CB70C5DBF2 receiver (24-page guard dumps
// the remainder into one oversized page), GREEN after it (128-guard + measured
// tail chunks). RECEIVER_JS env overrides the module under test.
const MOD=process.env.RECEIVER_JS||'../../../main/resources/static/assets/display/meta/receiver.js';
const {mount,createLensReceiver,splitHintPages}=require(MOD);
const flush=()=>new Promise(setImmediate);
const CUE='힌트';

// Korean prose-like answer of exactly `cp` code points (space every ~19 cp).
function koreanAnswer(cp){
 const unit=Array.from({length:16},(_,i)=>String.fromCodePoint(0xAC00+i*97)).join('')+'. ';
 let pts=[];while(pts.length<cp)pts=pts.concat(Array.from(unit));
 return pts.slice(0,cp).join('').trimEnd();
}
// Mirror of ConversateAnswerPipeline.detailPages: <=120 cp per page, head first.
function detailPages(text){const pts=Array.from(text),pages=[];
 for(let i=0;i<pts.length;i+=120)pages.push(pts.slice(i,i+120).join(''));return pages;}
// LensText JSON the way DisplayConversateController.java:350 emits it after the
// detailPages patch: hint carries page 1 (<=120cp), hintPages carries all pages.
function cueJson(cp){
 const answer=koreanAnswer(cp),pages=detailPages(answer);
 return {answer,pages,payload:{conversation:'',hint:pages[0],hintId:'req-cue-'+cp,
  hintExpiresAt:Date.now()+60000,conversationExpiresAt:0,display:{autoPageMs:0},
  processing:false,hintPages:pages}};
}
// Same polling harness as display-lens-hint-pages.test.cjs.
function lensFixture(reply){
 const timers=new Map(),calls=[];let n=0,nowMs=1000;
 const receiver=createLensReceiver({token:'a'.repeat(64),now:()=>nowMs,setTimer(fn,ms){timers.set(++n,{fn,ms});return n;},clearTimer:id=>timers.delete(id),
  fetchImpl:async(url,opts)=>{calls.push({url,body:JSON.parse(opts.body)});return{ok:true,status:200,json:async()=>reply};}});
 return {receiver,calls,async poll(){await receiver.poll();await flush();}};
}
// Measured element stub: 18 cp per 32.5px line (same model as page-bound-fit).
function captionEl(){let store='';const el={scrollHeight:0,clientHeight:0};
 Object.defineProperty(el,'textContent',{get:()=>store,set:v=>{store=String(v);el.scrollHeight=Math.ceil(Array.from(store).length/18)*32.5;}});return el;}
const LINES=11,BAND=11*32.5+0.75;

for(const cp of [8000,12000]){
 test(`cue detailPages ${cp}cp: server JSON passes the lens contract, joined head-first`,async()=>{
  const {answer,pages,payload}=cueJson(cp);
  const f=lensFixture(payload);
  await f.poll();
  assert.equal(f.calls[0].url,'/api/assist/display/lens/text');
  assert.equal(f.receiver.state.errorCode,'','server cue card must pass the hintPages contract (<=128 x <=120cp)');
  assert.equal(f.receiver.state.connection,'CONNECTED');
  assert.equal(f.receiver.state.hint,answer,'hintPages join delivers the complete answer, not a <=1180 tail-kept hint');
  assert.ok(f.receiver.state.hint.startsWith(answer.slice(0,32)),'joined hint reaches the lens head-first');
  assert.ok(pages.length<=128&&pages.every(p=>Array.from(p).length<=120),'server page shape honored');
  f.receiver.dispose();
 });
}

for(const cp of [8000,12000]){
 test(`cue detailPages ${cp}cp: every measured page fits the band, nothing dropped`,async()=>{
  const {answer,payload}=cueJson(cp);
  const f=lensFixture(payload);
  await f.poll();
  const el=captionEl();
  const out=splitHintPages(el,f.receiver.state.hint,LINES);
  assert.ok(out.length>1,cp+'cp answer must paginate');
  const bad=[];out.forEach((p,i)=>{el.textContent=p;if(el.scrollHeight>BAND)bad.push('page'+(i+1)+'='+Array.from(p).length+'cp '+el.scrollHeight+'px');});
  assert.deepEqual(bad,[],cp+'cp -> '+bad.length+' oversized page(s) of '+out.length+': '+bad.slice(0,4).join(', '));
  const norm=answer.replace(/\s+/g,' ').trim();
  assert.ok(norm.startsWith(out[0]),'rendered page 1 starts with the answer head');
  assert.equal(out.join(' ').replace(/\s+/g,''),norm.replace(/\s+/g,''),'paging drops no code point');
  f.receiver.dispose();
 });
}

test('cue detailPages 8000cp end-to-end: mounted lens shows head page with '+CUE+' n/N indicator',async()=>{
 const {answer,payload}=cueJson(8000);
 const listeners={};
 const mkel=(id,ch=0)=>{let store='';const el={id,hidden:false,clientHeight:ch,scrollHeight:0,dataset:{},style:{setProperty(){}},classList:{toggle(){}},parentNode:null};
  Object.defineProperty(el,'textContent',{get:()=>store,set:v=>{store=String(v);el.scrollHeight=Math.ceil(Array.from(store).length/18)*32.5;}});return el;};
 const els={hint:mkel('hint'),transcript:mkel('transcript'),status:mkel('status',21)},stage=mkel('stage',582);
 const doc={hidden:false,querySelector:s=>s==='.stage'?stage:null,getElementById:id=>els[id]||null,querySelectorAll:()=>[],
  addEventListener:(t,f)=>{listeners[t]=f;},removeEventListener(){}};
 const g=globalThis,keep={};
 for(const k of ['window','document','location','getComputedStyle','fetch','addEventListener'])keep[k]=g[k];
 g.window=g;g.document=doc;g.location={search:'',hash:'#view='+'a'.repeat(64)+'&preview=1',reload(){}};
 g.getComputedStyle=()=>({lineHeight:'32.5px',fontSize:'26px',paddingTop:'14px',paddingBottom:'14px',rowGap:'10px'});
 g.fetch=async()=>({ok:true,status:200,json:async()=>payload});
 g.addEventListener=()=>{};
 let rx;
 try{
  rx=mount();
  for(let i=0;i<500&&rx.state.connection!=='CONNECTED';i++)await flush();
  assert.equal(rx.state.connection,'CONNECTED');
  assert.equal(rx.state.hint,answer,'cue card reaches the lens whole');
  const norm=answer.replace(/\s+/g,' ').trim();
  assert.ok(norm.startsWith(els.hint.textContent),'lens page 1 is the answer head, got: '+JSON.stringify(els.hint.textContent.slice(0,24)));
  assert.ok(els.hint.scrollHeight<=BAND,'page 1 fits the measured band');
  const m=new RegExp('^'+CUE+' 1/(\\d+)$').exec(els.status.textContent);
  assert.ok(m,'status row shows '+CUE+' 1/N, got: '+JSON.stringify(els.status.textContent));
  const shownN=+m[1];
  const expected=splitHintPages(captionEl(),rx.state.hint,LINES);
  assert.equal(shownN,expected.length,'indicator N equals the rendered page count');
  // Walk every rendered page through the real key path: each must fit the band.
  const key=()=>({key:'ArrowRight',preventDefault(){},target:{tagName:'DIV',isContentEditable:false,closest:()=>null}});
  const bad=[];
  for(let i=2;i<=shownN;i++){listeners.keydown(key());
   if(els.status.textContent!==CUE+' '+i+'/'+shownN){bad.push('indicator@'+i+'='+JSON.stringify(els.status.textContent));break;}
   if(els.hint.scrollHeight>BAND){bad.push('page'+i+'='+Array.from(els.hint.textContent).length+'cp '+els.hint.scrollHeight+'px');}}
  assert.deepEqual(bad,[],'walked '+shownN+' pages: '+bad.slice(0,4).join(', '));
 }finally{try{rx?.dispose();}catch{}for(const k of Object.keys(keep))if(keep[k]===undefined)delete g[k];else g[k]=keep[k];}
});
