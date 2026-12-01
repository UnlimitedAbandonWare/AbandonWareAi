const {test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),Module=require('node:module');
const {publicText}=require('../../../main/resources/static/assets/display/display-focus-flow.js');
const file=path.resolve(__dirname,'display-focus-answer-presentation.test.cjs'),source=fs.readFileSync(file,'utf8'),at=source.indexOf('\ntest('),fixture=new Module(file,module);
assert.ok(at>0);fixture.filename=file;fixture.paths=Module._nodeModulePaths(path.dirname(file));fixture._compile(source.slice(0,at)+'\nmodule.exports={page};',file);
const {page}=fixture.exports,CORE='합성 충전기의 전원을 분리하세요.',SAFE='젖은 손으로 플러그를 만지지 마세요.',flush=()=>new Promise(setImmediate);
const prose='SNAPSHOT_ERROR is printed on this display. '+CORE+' '+SAFE;
for(const complete of [false,true]){
 test('snapshot prose preserves exact meaning in '+(complete?'final':'partial')+' public text',()=>{
  assert.equal(publicText(prose,complete),prose);
  assert.equal(publicText('사진에는 SNAPSHOT_ERROR 표시가 있습니다. '+CORE+' '+SAFE,complete),'사진에는 SNAPSHOT_ERROR 표시가 있습니다. '+CORE+' '+SAFE);
 });
 test('snapshot machine controls and unrelated diagnostics remain hidden in '+(complete?'final':'partial'),()=>{
  for(const control of ['SNAPSHOT_ERROR: SYNTHETIC_PRIVATE_9','SNAPSHOT_ERROR = SYNTHETIC_PRIVATE_9','SNAPSHOT_ERROR | SYNTHETIC_PRIVATE_9','SNAPSHOT_ERROR','SNAPSHOT_USABLE: 1 | synthetic','SNAPSHOT_UNUSABLE: 0 | synthetic','provider_failed','evidence_needed: 실시간 정보']){
   const out=publicText(CORE+'\n'+control+'\n'+SAFE,complete);
   assert.ok(out.includes(CORE),out);assert.ok(out.includes(SAFE),out);
   assert.doesNotMatch(out,/SNAPSHOT_|SYNTHETIC_PRIVATE_9|provider_failed|evidence_needed/);
  }
 });
 test('URL masking preserves snapshot explanation and safety in '+(complete?'final':'partial'),()=>{
  const out=publicText(prose+' https://fixture.invalid/locator',complete);
  assert.ok(out.includes(CORE));assert.ok(out.includes(SAFE));assert.doesNotMatch(out,/https?:\/\/|fixture\.invalid/);
 });
}
for(const target of ['fold','lens']){
 test(target+' rendered snapshot explanation grows from partial to final and completes once',async()=>{
  const p=page(target);let version=0;try{
   const stages=['SNAP','SNAPSHOT_','SNAPSHOT_ERROR','SNAPSHOT_ERROR is printed on this display. ',prose];
   for(const text of stages){
    p.update(text,{renderTarget:target,stateVersion:++version,answerComplete:false,answerPrefixStable:true,renderReceiptTicket:null});p.run();
    assert.equal(p.calls.filter(x=>x.name==='presentation_done').length,0);
   }
   assert.equal(p.text(),prose);
   p.update(prose,{renderTarget:target,stateVersion:++version,answerComplete:true,answerPrefixStable:true});p.run();await flush();await flush();
   assert.equal(p.text(),prose);assert.equal(p.calls.filter(x=>x.name==='presentation_done').length,1);
  }finally{p.dispose();}
 });
 test(target+' control prefix never becomes rendered private payload before safe final',async()=>{
  const p=page(target);let version=0;try{
   for(const text of ['SNAP','SNAPSHOT_','SNAPSHOT_ERROR','SNAPSHOT_ERROR:','SNAPSHOT_ERROR: SYNTHETIC_PRIVATE_9']){
    p.update(text,{renderTarget:target,stateVersion:++version,answerComplete:false,answerPrefixStable:true,renderReceiptTicket:null});p.run();
    assert.doesNotMatch(p.text(),/SNAPSHOT_|SYNTHETIC_PRIVATE_9/);assert.equal(p.calls.filter(x=>x.name==='presentation_done').length,0);
   }
   p.update('SNAPSHOT_ERROR: SYNTHETIC_PRIVATE_9\n'+CORE+' '+SAFE,{renderTarget:target,stateVersion:++version,answerComplete:true});p.run();await flush();await flush();
   assert.ok(p.text().includes(CORE));assert.ok(p.text().includes(SAFE));assert.doesNotMatch(p.text(),/SNAPSHOT_|SYNTHETIC_PRIVATE_9/);
   assert.equal(p.calls.filter(x=>x.name==='presentation_done').length,1);
  }finally{p.dispose();}
 });
}
