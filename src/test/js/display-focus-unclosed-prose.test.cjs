const {test}=require('node:test'),assert=require('node:assert/strict');
const {createProjection}=require('../../../main/resources/static/assets/display/display-focus.js');
const base={active:true,phase:'ANSWER_READY',serverInstanceId:'synthetic-boot',activationId:'a',turnId:'t',stateVersion:1,answerVersion:1,draftText:'',questionText:'synthetic question',answerText:'',idleRemainingMs:0,renderReceiptTicket:null};
function fixture(target){
 const frames=new Map(),calls=[];let n=0,time=0;
 const doc={hidden:false,createElement(){return {style:{},children:[],textContent:'',appendChild(v){v.parent=this;this.children.push(v);},get lastElementChild(){return this.children.at(-1);},remove(){if(this.parent)this.parent.children=this.parent.children.filter(v=>v!==this);}};}};
 const answer=doc.createElement('div');answer.ownerDocument=doc;
 const projection=createProjection({host:{},document:doc,target,panel:{},status:{},question:{dataset:{}},answer,requestFrame:fn=>{frames.set(++n,fn);return n;},cancelFrame:id=>frames.delete(id),fitsLine:()=>true,receipt:async(name,detail)=>calls.push({name,detail})});
 return {calls,update(text,extra={}){const view={...base,renderTarget:target,answerText:text,...extra},before=JSON.stringify(view);projection.update(view);assert.equal(JSON.stringify(view),before,'original View/diagnostic source preserved');},run(){for(let i=0;i<20000;i+=20){time+=20;const work=[...frames.values()];frames.clear();work.forEach(fn=>fn(time));}},text:()=>answer.children.map(v=>v.textContent).join('\n')||answer.textContent,dispose:()=>projection.dispose()};
}
for(const target of ['fold','lens']){
 test(target+' cleans the reproduced unfinished prose sentence at first partial',()=>{const p=fixture(target);try{p.update('**중요합니다.',{answerComplete:false,answerPrefixStable:true});p.run();assert.equal(p.text(),'중요합니다.');}finally{p.dispose();}});
 for(const final of ['중요합니다. 다음 문장입니다.','**중요합니다.** 다음 문장입니다.'])test(target+' keeps cleaned stream prefix through '+(final.startsWith('**')?'closed':'plain')+' final',async()=>{const p=fixture(target);try{
  p.update('**중요합니다.',{answerComplete:false,answerPrefixStable:true});p.run();assert.equal(p.text(),'중요합니다.');
  p.update('**중요합니다. 다음',{stateVersion:2,answerComplete:false,answerPrefixStable:true});p.run();assert.equal(p.text(),'중요합니다. 다음');
  p.update(final,{stateVersion:3,answerComplete:true,renderReceiptTicket:'a'.repeat(64)});p.run();await new Promise(setImmediate);await new Promise(setImmediate);assert.equal(p.text(),'중요합니다. 다음 문장입니다.');assert.equal(p.calls.filter(x=>x.name==='presentation_done').length,1);
 }finally{p.dispose();}});
 test(target+' leaves public code math quoted and balanced literal text intact',()=>{const p=fixture(target);try{
  const bodies=['2**3','"**literal**"','"**중요합니다."','`**중요합니다.`','```text\n**중요합니다.\n```','**kwargs','**x + y.','**α β.','**literal** x_1 * x_2','**핵심 답변**','\\**중요합니다.'];
  for(let i=0;i<bodies.length;i++){p.update(bodies[i],{turnId:'literal-'+i,stateVersion:i+1,answerVersion:i+1,answerComplete:true});p.run();assert.equal(p.text(),bodies[i]);}
 }finally{p.dispose();}});
 test(target+' cannot rewrite an already observed ambiguous raw prefix',()=>{const p=fixture(target);try{p.update('**핵심',{answerComplete:false,answerPrefixStable:true});p.run();p.update('**핵심입니다.',{stateVersion:2,answerComplete:false,answerPrefixStable:true});p.run();assert.equal(p.text(),'**핵심입니다.');}finally{p.dispose();}});
 test(target+' cleans complete-first prose without replay and rejects a stale or changed same-key prefix',async()=>{const p=fixture(target);try{p.update('**중요합니다.',{answerComplete:false,answerPrefixStable:true});p.run();p.update('**다른 내용입니다.',{stateVersion:2,answerComplete:false,answerPrefixStable:true});p.run();assert.equal(p.text(),'중요합니다.');p.update('**중요합니다. 다음',{stateVersion:1,answerComplete:false,answerPrefixStable:true});p.run();assert.equal(p.text(),'중요합니다.');p.update('**새 문장입니다.',{turnId:'next',stateVersion:3,answerVersion:2,answerComplete:true,renderReceiptTicket:'b'.repeat(64)});p.run();await new Promise(setImmediate);assert.equal(p.text(),'새 문장입니다.');p.update('**새 문장입니다.',{turnId:'next',stateVersion:4,answerVersion:2,answerComplete:true,renderReceiptTicket:'b'.repeat(64)});p.run();await new Promise(setImmediate);assert.equal(p.calls.filter(x=>x.name==='presentation_done').length,1);}finally{p.dispose();}});
}
