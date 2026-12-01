const {test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),Module=require('node:module');
const {publicText}=require('../../../main/resources/static/assets/display/display-focus-flow.js');
const file=path.resolve(__dirname,'display-focus-answer-presentation.test.cjs'),source=fs.readFileSync(file,'utf8'),at=source.indexOf('\ntest('),fixture=new Module(file,module);
assert.ok(at>0);fixture.filename=file;fixture.paths=Module._nodeModulePaths(path.dirname(file));fixture._compile(source.slice(0,at)+'\nmodule.exports={page};',file);
const {page}=fixture.exports,C='전원을 분리하세요.',S='젖은 손으로 만지지 마세요.',D='SYNTHETIC_PRIVATE_9',P='SNAPSHOT_ERROR is printed on this display. ',flush=()=>new Promise(setImmediate);
const diagnostics=[
 'TRACE_JSON: '+D+'.','TRACE_HTML = '+D+';','**TRACE_JSON**: '+D+'.','grounding: null.','grounding = null;',
 'evidence_needed: missing proof.','evidence_needed: missing proof;',
 'TRACE_JSON: {"nested":{"value":"'+D+'. still private"}}',
 'TRACE_JSON: ["'+D+'.",{"value":2.5}]','TRACE_HTML: "'+D+'. still private"',
 'TRACE_JSON: '+JSON.stringify({value:'escaped "'+D+'."'}),
 'TRACE_JSON: '+D+' grounding: null.','TRACE_JSON: '+D,'TRACE_JSON: synthetic internal status.'
];
for(const diagnostic of diagnostics)test('bounded mixed assignment preserves both sides: '+diagnostic,()=>{
 for(const complete of [false,true]){
  const text=P+C+' '+diagnostic+' '+S+' 가격은 확인되지 않았습니다. https://fixture.invalid/private';
  const out=publicText(text,complete);
  for(const expected of [P.trim(),C,S,'가격은 확인되지 않았습니다.'])assert.ok(out.includes(expected),out);
  assert.doesNotMatch(out,/TRACE_JSON|TRACE_HTML|grounding\s*[:=]|evidence_needed|SYNTHETIC_PRIVATE_9|still private|missing proof|synthetic internal status|https?:\/\//);
  assert.equal(publicText(out,complete),out,'projection is idempotent');
 }
});
test('ordinary technical words, model numbers and price caveats remain literal',()=>{
 const text=P+'C++17, 2**3, a[0], 220V. TRACE_JSON이라는 표시를 읽었습니다. grounding은 접지입니다. 사진 표기 12,900원은 독립 검증된 가격이 아닙니다. '+S;
 assert.equal(publicText(text,true),text);assert.equal(publicText(text,false),text);
});
test('multi-line structured value preserves the following safety sentence',()=>{
 const out=publicText(C+' TRACE_JSON: {\n"value":"'+D+'. private"\n}\n'+S,true);
 assert.ok(out.includes(C));assert.ok(out.includes(S));assert.doesNotMatch(out,/TRACE_JSON|SYNTHETIC_PRIVATE_9|private/);
});
test('a single partial poll preserves core and masks URLs at every diagnostic-key boundary',()=>{
 for(const diagnostic of ['TRACE_JSON: '+D+'.','grounding: null.','evidence_needed: missing proof.'])for(let i=0;i<=diagnostic.length;i++){
  const out=publicText(P+C+' https://fixture.invalid/private '+diagnostic.slice(0,i),false);
  assert.ok(out.includes(C),'prefix '+diagnostic.slice(0,i)+' -> '+out);
  assert.doesNotMatch(out,/TRACE_JSON|grounding\s*:|evidence_needed|SYNTHETIC_PRIVATE_9|missing proof|https?:\/\/|fixture\.invalid/);
 }
});
for(const target of ['fold','lens'])for(const diagnostic of ['TRACE_JSON: '+D+'.','grounding: null.','evidence_needed: missing proof.','TRACE_JSON: {"value":"'+D+'. private"}']){
 test(target+' every growing diagnostic prefix preserves core without exposing assignment: '+diagnostic,async()=>{
  const p=page(target),prefix=P+C+' ';let version=0;try{
   for(let i=0;i<=diagnostic.length;i++){
    p.update(prefix+diagnostic.slice(0,i),{renderTarget:target,stateVersion:++version,answerComplete:false,answerPrefixStable:true,renderReceiptTicket:null});p.run(20000);
    const out=p.text();assert.ok(out.includes(C),out);assert.doesNotMatch(out,/TRACE_JSON|grounding\s*:|evidence_needed|SYNTHETIC_PRIVATE_9|missing proof|private/);
    assert.equal(p.calls.filter(x=>x.name==='presentation_done').length,0);
   }
   p.update(prefix+diagnostic+' '+S,{renderTarget:target,stateVersion:++version,answerComplete:false,answerPrefixStable:true,renderReceiptTicket:null});p.run();assert.ok(p.text().includes(S));
   p.update(prefix+diagnostic+' '+S,{renderTarget:target,stateVersion:++version,answerComplete:true,answerPrefixStable:true});p.run();await flush();await flush();
   assert.ok(p.text().includes(C));assert.ok(p.text().includes(S));assert.equal(p.calls.filter(x=>x.name==='presentation_done').length,1);
  }finally{p.dispose();}
 });
}
