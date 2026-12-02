const {test}=require('node:test');
const assert=require('node:assert/strict'),path=require('node:path');
const DIR=path.resolve(__dirname,'../../../main/resources/static/assets/display');
const DisplayCore=require(path.join(DIR,'display-core.js'));

function okRes(dto){return {ok:true,status:200,headers:{get:()=>null},json:async()=>dto};}
function makeClient(dto){const calls=[];
 const client=DisplayCore.createClient({fetchImpl:async()=>okRes(dto),
  setTimer:fn=>{calls.push(fn);return calls.length;},clearTimer:()=>{},now:()=>0});
 client.setMessage('질문');return client;}

test('sync 200 + generationTermination with empty content -> ERROR, never a silent empty RESULT',async()=>{
 const client=makeClient({content:'',sessionId:42,modelUsed:'m',
  generationTermination:{status:'terminated',reason:'provider_quota',hasText:false,partial:false}});
 await client.submit();await new Promise(setImmediate);
 assert.equal(client.state.phase,'ERROR');
 assert.equal(client.state.result,null,'no empty bubble may be stored as a result');
 assert.equal(client.state.error.code,'server-error');
 assert.equal(client.state.error.reasonCode,'provider_quota');
 assert.notEqual(client.state.error.code,'outcome-unknown');
});

test('sync 200 + generationTermination with partial text -> ERROR but partial kept and marked incomplete',async()=>{
 const client=makeClient({content:'partial answer text',sessionId:7,modelUsed:'m',
  generationTermination:{status:'incomplete',reason:'max_tokens',hasText:true,partial:true}});
 await client.submit();await new Promise(setImmediate);
 assert.equal(client.state.phase,'ERROR');
 assert.ok(client.state.result,'partial text must stay visible');
 assert.equal(client.state.result.answer,'partial answer text');
 assert.equal(client.state.result.incomplete,true,'partial result must be marked incomplete');
 assert.equal(client.state.error.reasonCode,'max_tokens');
 assert.equal(client.state.sessionId,7);
});

test('sync plain 200 without generationTermination -> RESULT unchanged',async()=>{
 const client=makeClient({content:'full answer',sessionId:9,modelUsed:'m',evidence:[]});
 await client.submit();await new Promise(setImmediate);
 assert.equal(client.state.phase,'RESULT');
 assert.equal(client.state.error,null);
 assert.equal(client.state.result.answer,'full answer');
 assert.equal(client.state.result.incomplete,undefined);
});
