'use strict';
// Independent cross-product tests. No fetch, model, server, real account or storage.
// Each test names its actual boundary; TODOs require source-owner contracts.
const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const os=require('node:os');
const {spawnSync}=require('node:child_process');
const Flow=require('../../../main/resources/static/assets/display/display-focus-flow.js');
const {createProjection}=require('../../../main/resources/static/assets/display/display-focus.js');
const fixture=require('./fixtures/cross-surface-policy.json');
const mainSource=fs.readFileSync(path.resolve(__dirname,'../../../main/resources/static/js/chat.js'),'utf8');

function mainFilter(){
  const start=mainSource.indexOf('\nfunction filterAssistantReasoningChunk(');
  assert.notEqual(start,-1,'main chat must retain an explicit private-reasoning boundary');
  const rest=mainSource.slice(start+1);
  const end=/\n(?:async\s+)?function\s|\n(?:const|let|var|class)\s/.exec(rest);
  const context=vm.createContext({assistantReasoningStates:new WeakMap()});
  vm.runInContext(end?rest.slice(0,end.index):rest,context);
  const assistant={};
  return (text,final=false)=>context.filterAssistantReasoningChunk(text,assistant,final);
}

function flowHarness(presentation=fixture.presentation){
  let id=0,now=0;
  const frames=new Map(),events=[],paints=[];
  const flow=Flow.createFlow({settings:{...presentation},fitsLine:()=>true,
    requestFrame(fn){frames.set(++id,fn);return id;},cancelFrame(key){frames.delete(key);},
    onEvent:(name,detail)=>events.push({name,detail,at:now}),onPaint:view=>paints.push(view)});
  return {flow,events,paints,run(ms=2000){for(let t=0;t<ms;t+=20){now+=20;const work=[...frames.values()];frames.clear();work.forEach(fn=>fn(now));}}};
}

function snapshot(text,version=1,complete=false,extra={}){
  return {active:true,phase:complete?'ANSWER_READY':'THINKING',serverInstanceId:'fixture-boot',
    activationId:'fixture-activation',turnId:'fixture-turn',stateVersion:version,answerVersion:1,
    answerText:text,questionText:'Synthetic question',draftText:'',idleRemainingMs:0,answerComplete:complete,
    // Renderer contract: this synthetic server publication certifies its prefix.
    // The provider -> publication adapter remains a separate pending test below.
    answerPrefixStable:true,presentation:{...fixture.presentation},renderTarget:'lens',...extra};
}

function projectionHarness(target){
  let id=0,now=0;
  const frames=new Map(),receipts=[];
  const doc={hidden:false,createElement(){return {style:{},children:[],textContent:'',remove(){
    if(this.parent)this.parent.children=this.parent.children.filter(node=>node!==this);
  },appendChild(node){node.parent=this;this.children.push(node);},get lastElementChild(){return this.children.at(-1);}};}};
  const answer=doc.createElement();answer.ownerDocument=doc;
  const projection=createProjection({host:{setTimeout:()=>0,clearTimeout(){}},document:doc,target,
    panel:{},status:{},draft:{},answer,requestFrame(fn){frames.set(++id,fn);return id;},
    cancelFrame:key=>frames.delete(key),fitsLine:()=>true,receipt:async(name,detail)=>receipts.push({name,detail})});
  const text=node=>(node.textContent||'')+(node.children||[]).map(text).join('');
  return {projection,receipts,text:()=>text(answer),run(ms=2000){for(let t=0;t<ms;t+=20){now+=20;const work=[...frames.values()];frames.clear();work.forEach(fn=>fn(now));}}};
}

function noPrivateDisplay(text,where){
  assert.doesNotMatch(text,/https?:|www\.|example\.invalid|policy-test|reason_code|provider_timeout|TRACE_JSON|searchSnippet|SYNTHETIC_SEARCH_SNIPPET/i,where);
}

test('same answer: display publication hides locators/snippets/diagnostics; main filter keeps safe sources and diagnostic',()=>{
  const original=JSON.stringify(fixture);
  const display=Flow.publicText(fixture.answer,true);
  noPrivateDisplay(display,'complete display publication');
  assert.ok(display.includes(fixture.core),'final core must survive');
  const main=mainFilter()(fixture.answer,true);
  assert.ok(main.includes(fixture.core));
  assert.ok(main.includes(fixture.sourceUrl));
  assert.ok(main.includes(fixture.safeDiagnostic));
  assert.equal(JSON.stringify(fixture),original,'projection must not mutate shared input');
});

test('cumulative URL/diagnostic split at every character stays private before completion and retains final core',()=>{
  const before=JSON.stringify(fixture);
  for(let length=1;length<fixture.answer.length;length++){
    const rendered=Flow.publicText(fixture.answer.slice(0,length),false);
    noPrivateDisplay(rendered,'cumulative input length '+length);
  }
  assert.ok(Flow.publicText(fixture.answer,true).includes(fixture.core));
  assert.equal(JSON.stringify(fixture),before);
});

test('main chunk filter keeps split URL/diagnostic and suppresses split private reasoning at every boundary',()=>{
  const input=fixture.core+'\n<think>'+fixture.reasoningMarker+'</think>\n'+fixture.sourceUrl+'\n'+fixture.safeDiagnostic;
  for(let cut=1;cut<input.length;cut++){
    const consume=mainFilter();
    const early=consume(input.slice(0,cut));
    assert.ok(!early.includes(fixture.reasoningMarker),'early private reasoning at '+cut);
    const final=early+consume(input.slice(cut),true);
    assert.ok(!final.includes(fixture.reasoningMarker));
    assert.ok(final.includes(fixture.core));assert.ok(final.includes(fixture.sourceUrl));assert.ok(final.includes(fixture.safeDiagnostic));
  }
});

test('actual flow shows a nonterminal prefix before completion; final full core and completion survive',()=>{
  const f=flowHarness();
  try{
    assert.equal(f.flow.accept(snapshot(fixture.earlyAnswer)),true);f.run();
    assert.ok(f.flow.state().lines.join('').includes('Check the train time.'));
    assert.equal(f.events.filter(row=>row.name==='presentation_done').length,0);
    assert.equal(f.flow.accept(snapshot(fixture.core,2,true)),true);f.run();
    assert.equal(f.flow.state().lines.join(''),fixture.core);
    assert.equal(f.events.filter(row=>row.name==='presentation_done').length,1);
  }finally{f.flow.dispose();}
});

for(const target of ['lens','fold'])test('actual '+target+' projection progressively renders sanitized cumulative snapshots and preserves final core',async()=>{
  // A server publication adapter must sanitize wire text first. This is explicitly
  // renderer evidence, not a provider stream or raw server-payload guarantee.
  const f=projectionHarness(target),original=JSON.stringify(fixture);
  try{
    assert.equal(f.projection.update(snapshot(fixture.earlyAnswer,1,false,{renderTarget:target})),true);f.run();
    await new Promise(setImmediate);
    assert.ok(f.text().includes('Check the train time.'));
    assert.equal(f.receipts.filter(row=>row.name==='presentation_done').length,0);
    const finalText=Flow.publicText(fixture.answer,true);
    assert.equal(f.projection.update(snapshot(finalText,2,true,{renderTarget:target,renderReceiptTicket:'f'.repeat(64)})),true);f.run();
    await new Promise(setImmediate);
    assert.ok(f.text().includes(fixture.core));noPrivateDisplay(f.text(),target);
    assert.equal(f.receipts.filter(row=>row.name==='presentation_done').length,1);
    assert.equal(JSON.stringify(fixture),original);
  }finally{f.projection.dispose();}
});

test('display flow settings mutation cannot mutate caller settings or a second flow',()=>{
  const config={...fixture.presentation};
  const one=flowHarness(config),two=flowHarness(config),before=JSON.stringify(config);
  try{
    one.flow.accept(snapshot('First display.',1,true,{presentation:{...config,charIntervalMs:160}}));
    two.flow.accept(snapshot('Second display.',1,true));one.run();two.run();
    assert.equal(one.flow.state().lines.join(''),'First display.');assert.equal(two.flow.state().lines.join(''),'Second display.');
    assert.equal(JSON.stringify(config),before);
    const main=mainFilter()(fixture.answer,true);assert.ok(main.includes(fixture.sourceUrl));
  }finally{one.flow.dispose();two.flow.dispose();}
});

test('actual ASR assembler retains final/quiet gating and followup text independently of renderer progress',()=>{
  // A fresh compiler output isolates this check from Gradle and other lanes.
  const output=fs.mkdtempSync(path.join(os.tmpdir(),'demo1-s7-policy-asr-'));
  const inputs=[path.resolve(__dirname,'../../../main/java/com/example/lms/assist/NovaFocusTurnAssembler.java'),
    path.join(__dirname,'fixtures/CrossSurfaceUtteranceProbe.java')];
  const compile=spawnSync('javac',['-encoding','UTF-8','-d',output,...inputs],{encoding:'utf8',timeout:30000});
  assert.ifError(compile.error);assert.equal(compile.status,0,compile.stderr);
  const run=spawnSync('java',['-cp',output,'CrossSurfaceUtteranceProbe'],{encoding:'utf8',timeout:10000});
  assert.ifError(run.error);assert.equal(run.status,0,run.stderr);
  assert.match(run.stdout,/checks=6/);
});

test('provider delta -> server -> lens/phone pre-final timing contract',{todo:fixture.pendingIntegration.providerStreaming},()=>{});
test('main/display persistent setting isolation through actual endpoints',{todo:fixture.pendingIntegration.serverIsolation},()=>{});
test('ASR interim + final/quiet wait -> first model call, preserving CAMERA and followup mode',{todo:fixture.pendingIntegration.utteranceWait},()=>{});
test('both products remove synthetic credentials and private reasoning at server publication',{todo:fixture.pendingIntegration.globalSecrecy},()=>{});
