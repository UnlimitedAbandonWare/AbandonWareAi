const {test}=require('node:test'),assert=require('node:assert/strict');
const {createFlow,publicText}=require('../../../main/resources/static/assets/display/display-focus-flow.js');
const {createProjection}=require('../../../main/resources/static/assets/display/display-focus.js');
const base={active:true,phase:'THINKING',serverInstanceId:'boot',activationId:'a',turnId:'t',stateVersion:1,answerVersion:1,draftText:'',questionText:'Question',answerText:'Core answer.',idleRemainingMs:0,renderTarget:'fold',answerComplete:false,answerPrefixStable:true};
function fixture(projection=false){
 let now=0,id=0;const frames=new Map(),events=[],paints=[];
 const doc={hidden:false,createElement(tag){const n={tagName:tag.toUpperCase(),style:{},children:[],attributes:[],textContent:'',ownerDocument:doc,appendChild(c){c.parent=this;this.children.push(c);},append(...cs){cs.forEach(c=>this.appendChild(c));},replaceChildren(...cs){this.children=[];this.append(...cs);},remove(){if(this.parent)this.parent.children=this.parent.children.filter(c=>c!==this);},get lastElementChild(){return this.children.at(-1);}};if(tag==='template')Object.defineProperty(n,'innerHTML',{set(){this.content={querySelectorAll:()=>[]};}});return n;}};
 const element=doc.createElement('div');
 const opts={host:{},document:doc,element,answer:element,target:'fold',requestFrame(fn){frames.set(++id,fn);return id;},cancelFrame(i){frames.delete(i);},fitsLine:()=>true,onEvent:(name,detail)=>events.push({name,detail}),onPaint:p=>paints.push(p),receipt:async(name,detail)=>events.push({name,detail}),retainAfterPresentation:true};
 const client=projection?createProjection(opts):createFlow(opts);
 const read=n=>(n.textContent||'')+n.children.map(read).join('');
 return {client,events,paints,text:()=>read(element),update:s=>projection?client.update(s):client.accept(s),run(ms=5000){for(let t=0;t<ms;t+=20){now+=20;const fs=[...frames.values()];frames.clear();fs.forEach(fn=>fn(now));}}};
}
for(const suffix of ['[Plan:{"secret":"PRIVATE"}]','[Mode:{"secret":"PRIVATE"}]','search_snippets: PRIVATE','api_key: PRIVATE','<think>PRIVATE</think>','<analysis>PRIVATE</analysis>','Authorization: Bearer PRIVATE','sk-fixture-placeholder']){
 test('private envelope stays hidden at every chunk boundary: '+suffix.split(':')[0],()=>{
  for(let i=1;i<=suffix.length;i++)assert.equal(publicText('Core answer.\n'+suffix.slice(0,i),false).trim(),'Core answer.','boundary '+i);
  assert.equal(publicText('Core answer.\n'+suffix,true).trim(),'Core answer.');
 });
}
test('URL prefixes never expose locator bytes and retain surrounding answer',()=>{
 const url='https://private.example/path';
 for(let i=1;i<=url.length;i++)assert.equal(publicText('Core answer.\n'+url.slice(0,i),false).trim(),'Core answer.');
 assert.equal(publicText('Core answer.\n'+url+'\nTail.',true).trim(),'Core answer.\nTail.');
});
test('retired activation delta cannot clear the current answer even with a newer state version',()=>{
 const f=fixture();f.update(base);f.run();f.update({...base,activationId:'b',turnId:'new',stateVersion:2,answerText:'Current answer.'});f.run();
 assert.equal(f.update({...base,stateVersion:3}),false);assert.equal(f.text(),'Current answer.');
});
test('retired server delta cannot clear a newer server answer',()=>{
 const f=fixture();f.update(base);f.run();f.update({...base,serverInstanceId:'new-boot',stateVersion:1,answerText:'Current answer.'});f.run();
 assert.equal(f.update({...base,stateVersion:99}),false);assert.equal(f.text(),'Current answer.');
});
test('phone grounded partial waits for final and preserves final answer without replay',async()=>{
 const f=fixture(true),grounding={originalText:'PRIVATE original',model:'fixture',metadata:{searchEntryPoint:{renderedContent:'<div>PRIVATE snippet</div>'},groundingChunks:[],groundingSupports:[]}};
 f.update({...base,grounding});f.run();await new Promise(setImmediate);
 assert.equal(f.events.some(e=>e.name==='presentation_done'),false);assert.equal(f.text(),'Core answer.');
 f.update({...base,grounding,stateVersion:2,answerText:'Core answer. Tail preserved.',answerComplete:true,renderReceiptTicket:'a'.repeat(64)});f.run(10000);await new Promise(setImmediate);
 assert.equal(f.text(),'Core answer. Tail preserved.');assert.equal(f.events.filter(e=>e.name==='presentation_done').length,1);
 f.update({...base,grounding,stateVersion:3,answerText:'Core answer. Tail preserved.',answerComplete:true,renderReceiptTicket:'a'.repeat(64)});f.run();await new Promise(setImmediate);
 assert.equal(f.events.filter(e=>e.name==='presentation_done').length,1);assert.equal(f.text(),'Core answer. Tail preserved.');
});
for(const target of ['lens','fold'])test(target+' URL-bearing cumulative answer keeps safe body and final retention',()=>{
 const f=fixture(true);f.update({...base,renderTarget:target,answerText:'Core answer. https://private.example/path'});f.run();assert.equal(f.text().trim(),'Core answer.');
 f.update({...base,renderTarget:target,stateVersion:2,answerText:'Core answer. https://private.example/path Tail preserved.',answerComplete:true});f.run(10000);
 assert.equal(f.text().trim(),'Core answer.  Tail preserved.');assert.ok(!f.text().includes('private.example'));
});
for(const target of ['lens','fold'])for(const change of [{activationId:'new-a'},{serverInstanceId:'new-boot'}])test(target+' projection ignores retired scope before advancing its state clock '+Object.keys(change)[0],()=>{
 const f=fixture(true);f.update({...base,renderTarget:target});f.run();
 const current={...base,...change,renderTarget:target,stateVersion:2,answerText:'Current answer.'};f.update(current);f.run();
 f.update({...base,renderTarget:target,stateVersion:99});
 f.update({...current,stateVersion:3,answerText:'Current answer. Tail preserved.',answerComplete:true});f.run(10000);
 assert.equal(f.text(),'Current answer. Tail preserved.');
});
