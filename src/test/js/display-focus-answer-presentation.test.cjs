const {test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');
const root=process.env.FOCUS_TEST_ROOT||path.resolve(__dirname,'../../..');
const {createProjection}=require(path.join(root,'main/resources/static/assets/display/display-focus.js'));
const base={active:true,phase:'ANSWER_READY',serverInstanceId:'synthetic-boot',activationId:'synthetic-activation',turnId:'synthetic-turn',stateVersion:1,answerVersion:1,draftText:'',questionText:'synthetic question',answerText:'',idleRemainingMs:0,renderTarget:'fold',renderReceiptTicket:'a'.repeat(64)};
function page(target='fold'){
 const frames=new Map(),calls=[];let seq=0,time=0;
 const doc={hidden:false,createElement(){return {style:{},children:[],textContent:'',appendChild(n){n.parent=this;this.children.push(n);},get lastElementChild(){return this.children.at(-1);},remove(){if(this.parent)this.parent.children=this.parent.children.filter(n=>n!==this);}};}};
 const answer=doc.createElement('div');answer.ownerDocument=doc;const panel={},status={},question={dataset:{}};
 const projection=createProjection({host:{},document:doc,target,panel,status,question,answer,requestFrame:fn=>{frames.set(++seq,fn);return seq;},cancelFrame:id=>frames.delete(id),fitsLine:()=>true,receipt:async(name,detail)=>calls.push({name,detail})});
 return {projection,answer,panel,status,question,calls,text:()=>answer.children.length?answer.children.map(n=>n.textContent).join('\n'):(answer.textContent||''),
  update(answerText,extra={}){const input={...base,answerText,...extra},before=JSON.stringify(input);const accepted=projection.update(input);assert.equal(JSON.stringify(input),before);return accepted;},
  run(ms=20000){for(let i=0;i<ms;i+=20){time+=20;const work=[...frames.values()];frames.clear();work.forEach(fn=>fn(time));}},dispose:()=>projection.dispose()};
}
const flush=()=>new Promise(setImmediate);
test('public plain Fold Focus body is displayed without a second Markdown interpretation',()=>{
 const p=page();try{p.update('핵심 설명\n위치와 운동량의 불확정성에는 한계가 있습니다.\nΔx Δp ≥ ħ/2');p.run();
  assert.equal(p.text(),'핵심 설명\n위치와 운동량의 불확정성에는 한계가 있습니다.\nΔx Δp ≥ ħ/2');
 }finally{p.dispose();}
});
test('public plain code, mathematical symbols and literal emphasis survive unchanged',()=>{
 const p=page();try{p.update('안내\n공식 안내\nconst x = "**literal** [주소 생략]";\nΔx Δp ≥ ħ/2, x_1 * x_2, A+B, x < 5.');p.run();
  assert.equal(p.text(),'안내\n공식 안내\nconst x = "**literal** [주소 생략]";\nΔx Δp ≥ ħ/2, x_1 * x_2, A+B, x < 5.');
 }finally{p.dispose();}
});
test('Lens text is not reinterpreted even when the wire receipt target is Fold',async()=>{
 const p=page('lens'),body='### literal\n**literal** x_1 * x_2';try{p.update(body,{renderTarget:'fold'});p.run();await flush();assert.equal(p.text(),body);assert.equal(p.calls.length,0);}finally{p.dispose();}
});
test('a raw partial-to-final prefix keeps its current rendering and completes once',async()=>{
 const p=page();try{p.update('**핵심',{answerComplete:false,answerPrefixStable:true,renderReceiptTicket:null});p.run(800);
  p.update('**핵심**입니다.',{stateVersion:2,answerComplete:true,answerPrefixStable:false});p.run(3000);await flush();await flush();
  assert.equal(p.text(),'**핵심**입니다.');assert.equal(p.calls.filter(e=>e.name==='presentation_done').length,1);
 }finally{p.dispose();}
});
test('an empty formatted nonempty new answer clears stale body and does not acknowledge the new turn',async()=>{
 const p=page();try{p.update('previous completed answer');p.run();await flush();await flush();const count=p.calls.length;
  p.update('https://example.invalid/source',{turnId:'synthetic-next',stateVersion:2,answerVersion:2,renderReceiptTicket:'b'.repeat(64)});p.run();await flush();
  assert.equal(p.text(),'표시할 답변 본문이 없습니다.');assert.match(p.status.textContent,/답변 본문 없음/);assert.equal(p.calls.length,count);
 }finally{p.dispose();}
});
test('a genuinely empty active snapshot retains the previous answer',()=>{
 const p=page();try{p.update('previous completed answer');p.run();p.update('',{turnId:'synthetic-next',stateVersion:2,answerVersion:2});p.run();assert.equal(p.text(),'previous completed answer');}finally{p.dispose();}
});
test('repeated complete-first polls do not replay or duplicate receipts',async()=>{
 const p=page();try{p.update('**핵심 답변**');p.run();await flush();await flush();const count=p.calls.length;
  for(let i=0;i<4;i++){p.update('**핵심 답변**',{stateVersion:i+2});p.run(500);}await flush();
  assert.equal(p.text(),'**핵심 답변**');assert.equal(p.calls.length,count);assert.equal(p.calls.filter(e=>e.name==='presentation_done').length,1);
 }finally{p.dispose();}
});
test('the two real entry pages load the existing local Markdown lexer before Focus',()=>{
 for(const name of ['index.html','meta/index.html']){
  const file=path.join(root,'main/resources/static/assets/display',name),html=fs.readFileSync(file,'utf8');
  const scripts=[...html.matchAll(/<script\b[^>]*src="([^"]+)"[^>]*>/g)].map(m=>m[1]);
  const parser=scripts.findIndex(s=>s.includes('/marked-18.0.14.min.js')),focus=scripts.findIndex(s=>s.startsWith(name.startsWith('meta/')?'../display-focus.js':'display-focus.js'));
  assert.ok(parser>=0&&parser<focus,name+' must load its local lexer before Focus');
  assert.ok(fs.existsSync(path.resolve(path.dirname(file),scripts[parser].split('?')[0])));
 }
});

for(const target of ['fold','lens'])test(target+' ordinary answer omits a bare web URL and preserves safety and mathematical text',()=>{
 const p=page(target);try{p.update('불확실한 정보입니다. https://example.invalid/source\n안전 수칙을 확인하세요. Δx Δp ≥ ħ/2, x_1 * x_2.',{renderTarget:target});p.run();
  assert.equal(p.text(),'불확실한 정보입니다. \n안전 수칙을 확인하세요. Δx Δp ≥ ħ/2, x_1 * x_2.');
 }finally{p.dispose();}
});
test('URL-only answers show factual absence without acknowledging a body that was not displayed',async()=>{
 for(const target of ['fold','lens']){const p=page(target);try{p.update('https://example.invalid/source',{renderTarget:target});p.run();await flush();assert.equal(p.text(),'표시할 답변 본문이 없습니다.');assert.equal(p.calls.length,0);}finally{p.dispose();}}
});
test('public projected uncertainty and safety text remains literal',()=>{
 const p=page();try{const body='공식 발표 전 루머·유출·예상에 기반한 미확정 정보입니다.\n아직 확정되지 않았습니다. 안전 수칙을 확인하세요. Δx Δp ≥ ħ/2.';p.update(body);p.run();assert.equal(p.text(),body);}finally{p.dispose();}
});
test('an unsafe legacy partial URL is held without false receipts and a new safe turn can recover',async()=>{
 const p=page();try{p.update('prefix https://example.invalid/source',{answerComplete:false,answerPrefixStable:true});p.run();await flush();
  // [WHY 2026-10-25] Under the 0-URL core summary contract (nova-grounded-followup-20261025-c4044a38)
  // a stable partial prefix is still shown with the unsafe URL stripped ("prefix "), so the
  // two-stage receipt contract applies: first_visible=1 as soon as the safe prefix renders,
  // presentation_done stays 0 — it only fires when the completed answer finishes rendering.
  assert.equal(p.text().includes('https://'),false);assert.equal(p.calls.filter(e=>e.name==='first_visible').length,1);assert.equal(p.calls.filter(e=>e.name==='presentation_done').length,0);
 p.update('safe next answer',{turnId:'safe-next',stateVersion:2,answerVersion:2});p.run();await flush();await flush();assert.equal(p.text(),'safe next answer');assert.equal(p.calls.filter(e=>e.name==='presentation_done').length,1);
 }finally{p.dispose();}
});
test('a no-body notice is replaced cleanly by the next valid answer',()=>{
 const p=page();try{p.update('https://example.invalid/source');p.run();assert.equal(p.text(),'표시할 답변 본문이 없습니다.');p.update('next answer',{turnId:'next',stateVersion:2,answerVersion:2});p.run();assert.equal(p.text(),'next answer');}finally{p.dispose();}
});
test('ordinary discussion of Plan and Guard is not deleted as if it were diagnostics',()=>{
 const p=page();try{p.update('Plan은 계획이며 Guard는 보호 조건입니다. A+B, C++17, x < 5.');p.run();assert.equal(p.text(),'Plan은 계획이며 Guard는 보호 조건입니다. A+B, C++17, x < 5.');}finally{p.dispose();}
});
