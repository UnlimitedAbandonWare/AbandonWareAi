const {test}=require('node:test');
const assert=require('node:assert/strict');
const {createLensReceiver,splitHintPages}=require('../../../main/resources/static/assets/display/meta/receiver.js');
const flush=()=>new Promise(setImmediate);

// A 3000-code-point Korean answer packaged the way the server ships detailPages (<=120 cp each).
const PTS=Array.from({length:3000},(_,i)=>String.fromCodePoint(0xAC00+(i%11172)));
const ANSWER=PTS.join('');
const PAGES=[];for(let i=0;i<PTS.length;i+=120)PAGES.push(PTS.slice(i,i+120).join(''));

function lensFixture(reply){
 const timers=new Map(),calls=[];let n=0,nowMs=1000;
 const receiver=createLensReceiver({token:'a'.repeat(64),now:()=>nowMs,setTimer(fn,ms){timers.set(++n,{fn,ms});return n;},clearTimer:id=>timers.delete(id),
  fetchImpl:async(url,opts)=>{calls.push({url,body:JSON.parse(opts.body)});return{ok:true,status:200,json:async()=>reply};}});
 return {receiver,timers,calls,async poll(){await receiver.poll();await flush();}};
}
function captionEl(){let store='';const el={scrollHeight:0,clientHeight:0};
 Object.defineProperty(el,'textContent',{get:()=>store,set:v=>{store=v;el.scrollHeight=Math.ceil(Array.from(v).length/18)*32.5;}});return el;}

test('a 3000-cp RAG answer reaches the lens in full via hintPages (head stays reachable)',async()=>{
 const f=lensFixture({conversation:'',hint:PAGES[0],hintId:'req-3000',hintPages:PAGES,display:{transcriptTtlMs:90000}});
 await f.poll();
 assert.equal(f.receiver.state.connection,'CONNECTED');
 assert.ok(Array.from(f.receiver.state.hint).length>1600,'the wearer-visible cue must reach beyond the first 1600 cp');
 assert.equal(f.receiver.state.hint,ANSWER,'hintPages join into the complete answer');
 const pages=splitHintPages(captionEl(),f.receiver.state.hint,11);
 assert.ok(pages.length>1,'measured lens paging applies to the full answer');
 assert.equal(pages.join(''),ANSWER,'paging loses nothing');
 f.receiver.dispose();
});

test('hintPages contract: malformed entries are rejected, absent field keeps legacy behaviour',async()=>{
 for(const bad of [{hintPages:'x'},{hintPages:[{p:1}]},{hintPages:['가'.repeat(121)]},{hintPages:Array.from({length:129},()=>'x')}]){
  const f=lensFixture({conversation:'',hint:'단문 힌트',hintId:'r',...bad});await f.poll();
  assert.equal(f.receiver.state.errorCode,'contract','malformed hintPages must fail the contract: '+JSON.stringify(Object.keys(bad)));
  f.receiver.dispose();
 }
 const f=lensFixture({conversation:'',hint:'단문 힌트',hintId:'r-legacy'});await f.poll();
 assert.equal(f.receiver.state.hint,'단문 힌트','legacy payload without hintPages unchanged');
 f.receiver.dispose();
});

// Native Edge trace:28px has clientHeight35 / scrollHeight36 for one line.
// Model CSSOM integer measurements, including the observed fractional font overhang.
function cssomBox(font,lines){
 let text='';const lh=font*1.25,columns=18,overhang=font===26?0:0.7;
 return {style:{font,lineHeight:lh},get textContent(){return text;},set textContent(v){text=v;},
  get clientHeight(){return Math.round(Math.min(lines,Math.max(1,Math.ceil(Array.from(text).length/columns)))*lh);},
  get scrollHeight(){return Math.ceil(Math.max(1,Math.ceil(Array.from(text).length/columns))*lh+overhang);},columns};
}
function withCssom(font,lines,run){
 const old=global.getComputedStyle;global.getComputedStyle=el=>({fontSize:String(font),lineHeight:String(el.style.lineHeight)});
 try{return run(cssomBox(font,lines));}finally{if(old===undefined)delete global.getComputedStyle;else global.getComputedStyle=old;}
}
for(const [font,lines]of [[26,11],[28,10],[30,8]]){
 test(font+'px integer CSSOM one-line answer fits one page',()=>withCssom(font,lines,el=>{
  assert.deepEqual(splitHintPages(el,'최신 핵심 답변입니다.',lines),['최신 핵심 답변입니다.']);
 }));
 test(font+'px exact configured line limit fits but a real additional line still splits',()=>{
  for(const maxLines of [4,lines,13])withCssom(font,maxLines,el=>{
   const exact='가'.repeat(el.columns*maxLines),overflow=exact+'나';
   assert.deepEqual(splitHintPages(el,exact,maxLines),[exact],'all configured lines remain usable');
   const pages=splitHintPages(el,overflow,maxLines);assert.ok(pages.length>1,'do not hide a real extra line');assert.equal(pages.join(''),overflow);
   for(const page of pages)assert.ok(Math.ceil(Array.from(page).length/el.columns)<=maxLines,'each page stays within the real line budget');
   for(const raw of ['가'.repeat(el.columns*maxLines*3+7),'const power = 2**3; values[0] = 1; ΔxΔp ≥ ħ/2; x_1 * x_2; '.repeat(20)]){
    const split=splitHintPages(el,raw,maxLines);assert.equal(split.join('').replace(/\s/g,''),raw.replace(/\s/g,''));
    for(const page of split)assert.ok(Math.ceil(Array.from(page).length/el.columns)<=maxLines);
   }
  });
 });
}


// All cut offsets use code points, including the whitespace boundary after emoji.
function normalizedPageSequence(raw,pages){
 let rest=String(raw).replace(/\s+/g,' ').trim();
 for(const page of pages){
  assert.ok(page.length>0);
  if(!rest.startsWith(page)){assert.ok(/^\s/.test(rest),'only page boundary whitespace may be omitted');rest=rest.trimStart();}
  assert.ok(rest.startsWith(page),'never lose, duplicate or reorder source characters');rest=rest.slice(page.length);
  assert.equal(Array.from(page).join(''),page);
  for(let i=0;i<page.length;i++){const c=page.charCodeAt(i);if(c>=0xd800&&c<=0xdbff){const next=page.charCodeAt(++i);assert.ok(next>=0xdc00&&next<=0xdfff,'complete surrogate pair');}else assert.ok(c<0xdc00||c>0xdfff,'no orphan low surrogate');}
 }
 assert.equal(rest.trim(),'','consume the entire normalized answer');
}
for(const [font,lines]of [[26,11],[28,10],[30,8]])test(font+'px emoji before whitespace never expands the measured fitting prefix',()=>withCssom(font,lines,el=>{
 const raw='🙂 핵심 설명과 일반 문장입니다. '.repeat(24)+'끝 안내도 보존하세요.';
 const pages=splitHintPages(el,raw,lines);normalizedPageSequence(raw,pages);
 for(const page of pages){el.textContent=page;const limit=Math.ceil(Math.min(el.clientHeight,font*1.25*lines)+.75);assert.ok(Math.ceil(Array.from(page).length/el.columns)<=lines&&el.scrollHeight<=limit,'every emitted page remains within measured maximum lines');}
}));
