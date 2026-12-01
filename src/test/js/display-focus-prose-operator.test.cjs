const {test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),Module=require('node:module');
const file=path.resolve(__dirname,'display-focus-answer-presentation.test.cjs'),source=fs.readFileSync(file,'utf8'),at=source.indexOf('\ntest('),fixture=new Module(file,module);assert.ok(at>0);fixture.filename=file;fixture.paths=Module._nodeModulePaths(path.dirname(file));fixture._compile(source.slice(0,at)+'\nmodule.exports={page};',file);const {page}=fixture.exports;
const flush=()=>new Promise(setImmediate);
for(const target of ['fold','lens']){
 for(const tail of ['계산은 2**3입니다.','계산은 2**(3)입니다.','계산은 base**power입니다.','계산은 2.**3입니다.','수식은 α**β입니다.','문자열 "**literal**"을 그대로 두세요.','코드는 const value = 2**3; 입니다.'])test(target+' recognized prose continuation preserves '+tail,async()=>{
  const p=page(target),expected='중요합니다. '+tail;try{
   p.update('**중요합니다.',{renderTarget:target,answerComplete:false,answerPrefixStable:true,renderReceiptTicket:null});p.run();assert.equal(p.text(),'중요합니다.');
   p.update('**'+expected,{renderTarget:target,stateVersion:2,answerComplete:false,answerPrefixStable:true,renderReceiptTicket:null});p.run();assert.equal(p.text(),expected,'the later literal operator is not an emphasis closer');
   p.update(expected,{renderTarget:target,stateVersion:3,answerComplete:true,renderReceiptTicket:'a'.repeat(64)});p.run();await flush();await flush();assert.equal(p.text(),expected,'correct plain final is accepted');assert.equal(p.calls.filter(x=>x.name==='presentation_done').length,1);
  }finally{p.dispose();}
 });
 test(target+' a whole recognized prose-token closer preserves following code and final',async()=>{const p=page(target),expected='중요합니다. 계산은 2**3입니다. "**literal**"을 보존하세요.';try{
  p.update('**중요합니다.',{renderTarget:target,answerComplete:false,answerPrefixStable:true,renderReceiptTicket:null});p.run();
  p.update('**중요합니다.** 계산은 2**3입니다. "**literal**"을 보존하세요.',{renderTarget:target,stateVersion:2,answerComplete:false,answerPrefixStable:true,renderReceiptTicket:null});p.run();assert.equal(p.text(),expected);
  p.update(expected,{renderTarget:target,stateVersion:3,answerComplete:true,renderReceiptTicket:'a'.repeat(64)});p.run();await flush();await flush();assert.equal(p.text(),expected);assert.equal(p.calls.filter(x=>x.name==='presentation_done').length,1);
 }finally{p.dispose();}});
}
