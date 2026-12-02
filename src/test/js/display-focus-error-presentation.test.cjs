const {test}=require('node:test'),assert=require('node:assert/strict');
const {createProjection,closeReasonText,CLOSE_REASONS}=require('../../../main/resources/static/assets/display/display-focus.js');
const FRIENDLY='요청을 완료하지 못했습니다. 잠시 후 다시 말씀해 주세요.';
const base={active:true,phase:'WAITING',serverInstanceId:'synthetic-boot',activationId:'synthetic-act',turnId:'retained-turn',stateVersion:15,answerVersion:1,draftText:'',questionText:'이전 질문',answerText:'복원된 답변입니다.',answerComplete:true,idleRemainingMs:0,renderTarget:'fold',renderReceiptTicket:null,reason:'synthetic_provider_failed'};
function fixture(target='fold',throws=false){
 const panel={},status={},question={dataset:{}},diagnostics=[],timers=new Map();let id=0;
 const host={setTimeout(fn,ms){timers.set(++id,{fn,ms});return id;},clearTimeout:i=>timers.delete(i)};
 const projection=createProjection({host,document:{hidden:false},target,panel,status,question,reasonText:closeReasonText,
  requestFrame:()=>1,cancelFrame(){},fitsLine:()=>true,diagnostic:(name,detail)=>{diagnostics.push({name,detail});if(throws)throw Error('synthetic_debug_sink_failure');}});
 return {projection,panel,status,question,diagnostics,timers};
}
test('unknown public failure text is useful and never interpolates raw reason codes',()=>{
 for(const code of ['synthetic_provider_failed','focus_stream_cancelled','new_reason','focus_model_unmapped_extra']){
  assert.equal(closeReasonText(code),FRIENDLY);assert.equal(closeReasonText(code).includes(code),false);
 }
 assert.equal(closeReasonText('<private error payload>'),FRIENDLY);
});
test('all existing known close mappings preserve their exact user-facing explanation',()=>{
 for(const [code,text]of Object.entries(CLOSE_REASONS))assert.equal(closeReasonText(code),text,code);
});
for(const target of ['fold','lens'])for(const code of ['synthetic_provider_failed','focus_stream_cancelled']){
 test(target+' controls-compatible reason callback hides '+code+' and preserves developer reason',()=>{
  const f=fixture(target),input={...base,renderTarget:target,reason:code},before=JSON.stringify(input);
  try{
   assert.equal(f.projection.update(input),true);
   assert.ok(f.status.textContent.includes(FRIENDLY));assert.equal(f.status.textContent.includes(code),false);
   assert.ok(f.diagnostics.some(x=>x.detail.cause==='server_reason:'+code),'raw reason preserved only in developer diagnostics');
   assert.equal(JSON.stringify(input),before,'the original reason payload is not changed');
   f.projection.update({...input,stateVersion:16,phase:'ANSWER_READY',reason:'',turnId:'fresh-turn',answerVersion:2,answerText:'다음 정상 답변'});
   assert.equal(f.status.textContent.includes(FRIENDLY),false);assert.equal(f.status.textContent.includes(code),false);
   assert.ok(f.diagnostics.some(x=>x.detail.cause==='server_reason:'+code));
  }finally{f.projection.dispose();}
 });
}
test('unknown terminal failure stays readable and retains the raw reason in existing terminal diagnostics',()=>{
 const f=fixture();try{
  f.projection.update({...base,reason:''});
  f.projection.update({...base,active:false,stateVersion:16,phase:'ARMED',answerText:'',reason:'new_reason'});
  assert.ok(f.status.textContent.includes(FRIENDLY));assert.equal(f.status.textContent.includes('new_reason'),false);
  assert.ok(f.diagnostics.some(x=>x.detail.cause==='server_inactive:new_reason'));
  assert.equal(f.panel.hidden,false);
 }finally{f.projection.dispose();}
});
test('a failing developer diagnostic sink cannot turn a recovery notice into a UI exception',()=>{
 const f=fixture('fold',true);try{
  assert.doesNotThrow(()=>f.projection.update(base));assert.ok(f.status.textContent.includes(FRIENDLY));
  assert.equal(f.status.textContent.includes(base.reason),false);
 }finally{f.projection.dispose();}
});

