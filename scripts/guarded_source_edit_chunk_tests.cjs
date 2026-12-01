'use strict';
const {test} = require('node:test');
const assert = require('node:assert/strict');
const {spawn} = require('node:child_process');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const {guardedSourceEdit} = require(process.env.GUARDED_SOURCE_UNDER_TEST || './guarded_source_edit.js');

// This finite child only emits stdout. The pipe read event acknowledges the first
// write before the child emits the rest; no line framing or synthetic split occurs.
const emitter = `const text=process.argv[1],cut=Number(process.argv[2]);
let finished=false;
function finish(){if(finished)return;finished=true;clearTimeout(timer);
process.stdout.write(text.slice(cut),()=>process.exit(0));}
const timer=setTimeout(finish,1000);
process.stdin.once('data',finish);
process.stdout.write(text.slice(0,cut));`;

async function nativeChunks(text, cut) {
  const argv = ['-e', emitter, text, String(cut)];
  const child = spawn(process.execPath, argv, {windowsHide:true,stdio:['pipe','pipe','pipe']});
  const chunks = [];
  let stderr = '', acknowledged = false;
  child.stdout.setEncoding('utf8');
  child.stdout.on('data', data => {
    chunks.push(data);
    if (!acknowledged) { acknowledged=true; child.stdin.end('continue\n'); }
  });
  child.stderr.on('data', data => { stderr+=data; });
  const exit = await new Promise((resolve,reject)=>{child.once('error',reject);child.once('close',resolve);});
  assert.equal(exit,0,'finite stdout child must exit naturally with code0');
  assert.equal(stderr,'');
  assert.ok(chunks.length>=2,'native stdout data events must expose at least two chunks');
  assert.equal(chunks.join(''),text,'native pipe must preserve exact producer bytes');
  console.log(JSON.stringify({nativeExit:exit,chunkLengths:chunks.map(x=>Buffer.byteLength(x)),cut,
    producer:process.execPath,producerArgv:argv,joinedJsonValid:!!JSON.parse(text)}));
  return chunks;
}

async function exercise(mode) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(),'awx-chunk-fixture-'));
  const target = path.join(dir,'target.txt');
  fs.writeFileSync(target,'old');
  const root=dir.replace(/\\/g,'/');
  const options={root,manifest:root+'/targets.json',topic:'chunk-fixture',owner:'mock-owner',
    patch:'*** Begin Patch\n*** Update File: target.txt\n@@\n-old\n+new\n*** End Patch\n'};
  if(mode==='resume') Object.assign(options,{task:'resume-task',resume:{beforePath:root+'/before.json',
    beforeSha256:'d'.repeat(64),goalRevision:'g1',planRevision:'1'}});
  const receipt={schema:'awx.source-edit-acquired.v1',acquired:true,topic:options.topic,root,taskId:options.task||'',
    leaseId:'c'.repeat(32),fingerprint:'a'.repeat(64),manifestHash:'b'.repeat(64),writePaths:['target.txt']};
  const proof={resumeAllowed:true,status:'APPLY',inputDigest:'e'.repeat(64),leaseId:receipt.leaseId,fingerprint:receipt.fingerprint};
  const text=JSON.stringify(mode==='resume'?proof:receipt)+'\n';
  const cut=mode==='whole-before-yield'?text.length-1:100;
  let edits=0,releases=0,gateCalls=0;
  const pending=new Map();
  let nextSession=1;
  try {
    const chunks=await nativeChunks(text,cut);
    function stream(){const session=nextSession++;pending.set(session,chunks.slice(1));
      return {session_id:session,exit_code:null,output:chunks[0]};}
    const tools={
      exec_command:async({cmd})=>{
        if(cmd.includes(' -Action begin ')) return mode==='resume'?{exit_code:0,output:JSON.stringify(receipt)+'\n'}:stream();
        if(cmd.includes('lease_resume_check.py')){gateCalls++;return stream();}
        if(cmd.includes(' -Action end ')) releases++;
        return {exit_code:0,output:''};
      },
      write_stdin:async({session_id})=>{
        const queue=pending.get(session_id);assert.ok(queue?.length,'read only a pending mock tool stream');
        const output=queue.shift();
        return queue.length?{session_id,exit_code:null,output}:{exit_code:0,output};
      },
      apply_patch:async patch=>{
        assert.equal(patch,options.patch);
        // The only write exercised by the helper is this freshly allocated fixture.
        assert.equal(path.dirname(target),dir);
        fs.writeFileSync(target,'new');edits++;
        return {exit_code:0};
      }
    };
    const result=await guardedSourceEdit(tools,options);
    assert.equal(result.status,'applied');
    assert.equal(result.beginExitCode,0);assert.equal(result.verifyExitCode,0);
    assert.equal(result.releaseExitCode,0);assert.equal(result.released,true);
    assert.equal(edits,1);assert.equal(releases,1);
    assert.equal(fs.readFileSync(target,'utf8'),'new');
    if(mode==='resume') assert.equal(gateCalls,2);
  } finally {
    fs.unlinkSync(target);
    fs.rmdirSync(dir);
  }
}

test('native stdout chunks preserve an acquisition JSON line split inside a string',()=>exercise('begin'));
test('native stdout chunks preserve both resume gate JSON responses',()=>exercise('resume'));
test('native stdout complete JSON before a yielded newline remains accepted',()=>exercise('whole-before-yield'));
