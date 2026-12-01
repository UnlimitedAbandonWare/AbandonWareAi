'use strict';
// Synthetic control over the saved preimage and current complete product module.
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const crypto=require('node:crypto');
const root=path.resolve(__dirname,'../..');
const source='main/resources/static/assets/display/display-focus-flow.js';
const before='data/agent-handoff/codex-autonomy/nova-render-flow-audit-20261015/source-01/before/0.bin';
function witness(relative,answerComplete){
 const bytes=fs.readFileSync(path.join(root,relative)),box={module:{exports:{}}};
 vm.runInNewContext(bytes.toString('utf8'),box,{filename:relative});
 let now=0,id=0,paint;
 const pending=new Map(),events=[];
 const flow=box.module.exports.createFlow({
  requestFrame(fn){pending.set(++id,fn);return id;},cancelFrame(id){pending.delete(id);},
  fitsLine:text=>text.length<=2,settings:{maxVisibleLines:4,autoFadeEnabled:false},
  onPaint(value){paint=value;},
  onEvent(name){events.push({name,atMs:now,lines:Array.from(paint.lines),offset:paint.offset});}
 });
 flow.accept({active:true,serverInstanceId:'synthetic',activationId:'synthetic',turnId:'synthetic',
  stateVersion:1,answerVersion:1,answerText:'12345678.',answerComplete,answerPrefixStable:true});
 for(let t=0;t<1200;t+=20){now+=20;const calls=Array.from(pending.values());pending.clear();calls.forEach(fn=>fn(now));}
 const first=name=>events.find(e=>e.name===name)||null;
 const useful=first('first_useful_visible');
 assert.equal(events.filter(e=>e.name==='first_useful_visible').length,1);
 assert.equal(events.filter(e=>e.name==='presentation_done').length,answerComplete?1:0);
 return {source:relative,sha256:crypto.createHash('sha256').update(bytes).digest('hex'),answerComplete,
  firstVisible:first('first_visible'),firstUseful:useful,presentationDone:first('presentation_done'),
  firstUsefulInsideViewport:useful.lines.length<=4};
}
const cases=[false,true].map(answerComplete=>{
 const baseline=witness(before,answerComplete),current=witness(source,answerComplete);
 assert.equal(baseline.firstUsefulInsideViewport,false);
 assert.equal(current.firstUsefulInsideViewport,true);
 assert.equal(baseline.firstVisible.atMs,current.firstVisible.atMs);
 assert.equal(baseline.presentationDone?.atMs,current.presentationDone?.atMs);
 return {baseline,current};
});
console.log(JSON.stringify({scope:'synthetic fake-RAF product-module control',frameMs:20,viewportLines:4,
 lineCharacters:2,cases,physicalDevice:'NOT_RUN',servedBuild:'NOT_RUN',providerLatencyMs:null,speedupMs:null}));
