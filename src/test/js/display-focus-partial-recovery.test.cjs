const {test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),Module=require('node:module');
const {createFlow}=require('../../../main/resources/static/assets/display/display-focus-flow.js');
// Same production projection fixture used by the frozen independent State oracle.
const fixture=path.join(__dirname,'display-focus-answer-presentation.test.cjs'),text=fs.readFileSync(fixture,'utf8'),at=text.indexOf('\ntest('),m=new Module(fixture,module);
m.filename=fixture;m.paths=Module._nodeModulePaths(path.dirname(fixture));m._compile(text.slice(0,at)+'\nmodule.exports={page};',fixture);const {page}=m.exports;
// Frame fields match the independent actual-State capture, SHA82ee10a1a937...
const old={active:true,serverInstanceId:'synthetic-server',activationId:'synthetic-activation',turnId:'old-turn',answerText:'Old answer.',answerVersion:1,stateVersion:9,answerComplete:true,answerPrefixStable:false,questionText:'Old question',phase:'PRESENTING',reason:'',renderReceiptTicket:'a'.repeat(64),renderTarget:'fold',draftText:'',idleRemainingMs:0,grounding:null};
const retained={...old,stateVersion:13,phase:'THINKING',renderReceiptTicket:null};
const partial={...retained,turnId:'new-turn',answerVersion:2,stateVersion:14,answerComplete:false,answerPrefixStable:true,questionText:'New question',answerText:'New partial sentence.'};
const failed={...old,stateVersion:15,phase:'WAITING',reason:'synthetic_provider_failed',renderReceiptTicket:null};
const fresh={...partial,turnId:'fresh-turn',stateVersion:20,questionText:'Fresh question',answerText:'Fresh answer.',reason:failed.reason};
const final={...fresh,stateVersion:21,answerComplete:true,answerPrefixStable:false,phase:'ANSWER_READY',reason:'',answerText:'Fresh answer. Final.',renderReceiptTicket:'b'.repeat(64)};
function prepare(target){
 const p=page(target);for(const f of [old,retained,partial]){p.update(f.answerText,f);p.run();}
 assert.equal(p.text(),partial.answerText,'new partial must actually be visible first');return p;
}
for(const target of ['fold','lens']){
 test(target+' explicit newer State failure restores prior body and question then accepts a fresh request',async()=>{
  const p=prepare(target);try{
   await new Promise(setImmediate);const before=p.calls.length;
   p.update(failed.answerText,failed);p.run();await new Promise(setImmediate);
   assert.equal(p.text(),old.answerText);assert.equal(p.question.textContent,old.questionText);assert.equal(p.question.dataset.turnId,old.turnId);
   assert.equal(p.calls.length,before,'restoration with no ticket must not acknowledge the old answer again');
   p.update(failed.answerText,failed);p.run();assert.equal(p.text(),old.answerText);
   p.update(partial.answerText,partial);p.run();assert.equal(p.text(),old.answerText,'older failed chunk cannot replace restored text');
   assert.equal(p.question.textContent,old.questionText);
   p.update(fresh.answerText,fresh);p.run();assert.equal(p.text(),fresh.answerText);
   p.update(final.answerText,final);p.run();await new Promise(setImmediate);assert.equal(p.text(),final.answerText);
   assert.equal(p.question.textContent,final.questionText);
   const finalReceipts=p.calls.filter(c=>c.detail.turnId===final.turnId);
   assert.equal(finalReceipts.length,target==='fold'?2:0,'fresh final still receives exactly its selected-surface receipts');
  }finally{p.dispose();}
 });
 test(target+' rejected retired body cannot leave a mismatched restored question beside the partial',()=>{
  const p=prepare(target);try{
   const invalid={...failed,answerText:'Altered old body.'};
   p.update(invalid.answerText,invalid);p.run();
   assert.equal(p.text(),partial.answerText,'unrecognized rollback body is never painted');
   assert.notEqual(p.question.textContent,old.questionText,'refused body must not paint its old question');
   p.update(final.answerText,final);p.run();assert.equal(p.text(),final.answerText);
  }finally{p.dispose();}
 });
 test(target+' first-request partial failure clears its body when there is no retained completed answer',()=>{
  const p=page(target);try{
   p.update(partial.answerText,partial);p.run();assert.equal(p.text(),partial.answerText);
   const empty={...failed,turnId:'',answerVersion:0,answerText:'',questionText:''};
   p.update('',empty);p.run();assert.notEqual(p.text(),partial.answerText);assert.equal(p.question.textContent,'');
  }finally{p.dispose();}
 });
}
function flowFixture(){
 const events=[],flow=createFlow({requestFrame:()=>1,cancelFrame(){},fitsLine:()=>true,onEvent:(name,detail)=>events.push({name,detail})});
 assert.equal(flow.accept(old),true);assert.equal(flow.accept(partial),true);return {flow,events};
}
test('ordinary retired-identity acceptance stays blocked even for a recover-shaped frame',()=>{
 const {flow}=flowFixture();try{assert.equal(flow.accept(failed),false);assert.ok(flow.state().key.includes('/new-turn/'));}finally{flow.dispose();}
});
test('an explicit empty failure clears recovery history before another partial starts',()=>{
 const {flow}=flowFixture();try{
  assert.equal(flow.accept({...failed,turnId:'',answerVersion:0,answerText:'',questionText:''}),true);
  assert.equal(flow.accept(fresh),true);const before=flow.state();
  assert.equal(flow.restore({...failed,stateVersion:22}),false,'cleared content must not be revived by a later request');
  assert.deepEqual(flow.state(),before);
 }finally{flow.dispose();}
});
test('explicit recovery rejects stale equal versions missing failure state changed text and unknown identities',()=>{
 const cases=[
  {...failed,stateVersion:13},{...failed,stateVersion:14},{...failed,phase:'ANSWER_READY'},
  {...failed,reason:''},{...failed,answerComplete:false},{...failed,renderReceiptTicket:'a'.repeat(64)},
  {...failed,answerText:'Changed historical body.'},{...failed,answerVersion:0},
  {...failed,turnId:'unknown-old-turn'}
 ];
 for(const value of cases){const {flow}=flowFixture();try{
  const before=flow.state();
  assert.equal(flow.restore(value),false,JSON.stringify(value));
  assert.deepEqual(flow.state(),before);
 }finally{flow.dispose();}}
});
test('explicit recovery cannot revive a snapshot after close or completed replacement',()=>{
 for(const boundary of ['close','complete']){const {flow}=flowFixture();try{
  if(boundary==='close')flow.accept(null);else flow.accept(final);
  const before=flow.state();
  assert.equal(flow.restore({...failed,stateVersion:22}),false,boundary);
  assert.deepEqual(flow.state(),before);
 }finally{flow.dispose();}}
});

