'use strict';
const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const os=require('node:os');
const path=require('node:path');
const {guardedSourceEdit}=require(process.env.GUARDED_SOURCE_UNDER_TEST || './guarded_source_edit.js');
// Replay exact captured API values; the captured path is text, never opened.
const realSuccess={};
const realFailure="apply_patch verification failed: Failed to find expected lines in C:\\Users\\nninn\\AppData\\Local\\Temp\\guarded-edit-result-20261024-e743b0a1\\api-target.txt:\nthis-line-does-not-exist";

async function exercise(value, thrown=false, mutate=false) {
  const dir=fs.mkdtempSync(path.join(os.tmpdir(),'awx-edit-result-'));
  const target=path.join(dir,'target.txt'); fs.writeFileSync(target,'old');
  const root=dir.replace(/\\/g,'/');
  const options={root,manifest:root+'/targets.json',topic:'result-fixture',owner:'mock-owner',
    patch:'*** Begin Patch\n*** Update File: target.txt\n@@\n-old\n+new\n*** End Patch\n'};
  const receipt={schema:'awx.source-edit-acquired.v1',acquired:true,topic:options.topic,root,taskId:'',
    leaseId:'c'.repeat(32),fingerprint:'a'.repeat(64),manifestHash:'b'.repeat(64),writePaths:['target.txt']};
  let edits=0,releases=0;
  let result,error;
  try {
    try { result=await guardedSourceEdit({
      exec_command:async({cmd})=>{
        if(cmd.includes(' -Action end ')) releases++;
        return {exit_code:0,output:cmd.includes(' -Action begin ')?JSON.stringify(receipt)+'\n':''};
      },
      apply_patch:async patch=>{
        assert.equal(patch,options.patch); edits++;
        if(mutate) { assert.equal(path.dirname(target),dir); fs.writeFileSync(target,'new'); }
        if(thrown) throw value;
        return value;
      }
    },options); } catch(e) { error=e; }
    return {result,error,edits,releases,text:fs.readFileSync(target,'utf8')};
  } finally { fs.unlinkSync(target); fs.rmdirSync(dir); }
}

test('actual API resolved empty object stays successful; only Temp fixture changes',async()=>{
  const r=await exercise(realSuccess,false,true);
  assert.equal(r.error,undefined);assert.equal(r.result.status,'applied');
  assert.equal(r.result.editOutcome,'success');assert.equal(r.result.editExitCode,null);
  assert.equal(r.result.released,true);assert.equal(r.text,'new');assert.equal(r.edits,1);assert.equal(r.releases,1);
});
for(const [name,value,outcome,message] of [
  ['synthetic nonzero exit',{exit_code:7,output:'fixture context did not match'},'failed','fixture context did not match'],
  ['synthetic MCP error',{isError:true,content:[{type:'text',text:'fixture patch rejected'}]},'failed','fixture patch rejected'],
  ['synthetic explicit denial',{isError:true,status:'denied',content:[{type:'text',text:'fixture edit denied'}]},'denied','fixture edit denied'],
]) test(name+' preserves exit, message, original cause and release result',async()=>{
  const r=await exercise(value);
  assert.ok(r.error instanceof Error);assert.match(r.error.message,new RegExp(message));
  assert.strictEqual(r.error.cause,value);
  assert.equal(r.error.editResult.editOutcome,outcome);
  assert.equal(r.error.editResult.editExitCode,value.exit_code??null);
  assert.equal(r.error.editResult.released,true);assert.equal(r.error.editResult.releaseExitCode,0);
  assert.equal(r.error.editResult.status,'hold');assert.notEqual(r.error.editResult.editCompleted,true);
  assert.equal(r.text,'old');assert.equal(r.edits,1);assert.equal(r.releases,1);
});
test('actual API thrown verification text survives; absent exit remains unknown',async()=>{
  const r=await exercise(realFailure,true);
  assert.ok(r.error instanceof Error);assert.equal(r.error.message,realFailure);
  assert.strictEqual(r.error.cause,realFailure);assert.equal(r.error.editResult.editOutcome,'unknown');
  assert.equal(r.error.editResult.editExitCode,null);assert.equal(r.error.editResult.released,true);
  assert.equal(r.text,'old');assert.equal(r.edits,1);assert.equal(r.releases,1);
});
test('synthetic transport exception remains UNKNOWN even after a possible Temp write',async()=>{
  const original=new Error('fixture transport disconnected');
  const r=await exercise(original,true,true);
  assert.strictEqual(r.error,original);assert.equal(r.error.message,'fixture transport disconnected');
  assert.equal(r.error.editResult.editOutcome,'unknown');assert.equal(r.error.editResult.editExitCode,null);
  assert.equal(r.error.editResult.status,'hold');assert.notEqual(r.error.editResult.editCompleted,true);
  assert.equal(r.error.editResult.released,true);assert.equal(r.text,'new');assert.equal(r.edits,1);assert.equal(r.releases,1);
});
