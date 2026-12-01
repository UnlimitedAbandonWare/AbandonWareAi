'use strict';
const test=require('node:test'),assert=require('node:assert/strict'),path=require('node:path');
const {judgeFocus,summarize,loadGate,buildCases}=require('./mrbd_focus_browser.cjs');
const args=process.argv.slice(2),root=path.resolve(args.includes('--root')?args[args.indexOf('--root')+1]:path.join(__dirname,'..'));
const {judge}=loadGate(root);
const evaluate=(c,m)=>args.includes('--baseline')?judge(c,m):judgeFocus(c,m,judge);
const el=text=>({text,box:{x:20,y:20,b:60,r:580},scrollH:40,clientH:40,scrollW:560,clientW:560,lineH:20,overflowY:'visible'});
const m=(answer='current',extra={})=>({viewport:{w:600,h:600},doc:{scrollW:600,scrollH:600},stage:{scrollH:600,clientH:600,inner:{top:0,bottom:600,left:0,right:600}},els:{'nova-focus':el(''),...(answer===null?{}:{'nova-answer':el(answer)}),...extra},visibleText:answer||'',paintEvidence:{status:'PASS'},accessibilityEvidence:{status:'PASS'}});
const high=f=>f.some(x=>x.sev==='HIGH');
test('missing core answer cannot pass geometry-only inspection',()=>assert.ok(high(evaluate({expect:{answer:'current'}},m(null)))));
test('old answer cannot satisfy replacement expectation',()=>assert.ok(high(evaluate({expect:{answer:'new'}},m('old')))));
test('quiet answer rejects visible question and settings',()=>assert.ok(high(evaluate({expect:{answer:'current',quiet:true}},m('current',{'nova-question':el('PRIVATE_QUESTION')})))));
test('first pending reply cannot claim an unrelated answer',()=>assert.ok(high(evaluate({expect:{pending:true}},m('unrelated',{'nova-status':el('Preparing')})))));
test('reconnect must not leave Focus visible',()=>assert.ok(high(evaluate({expect:{hiddenFocus:true}},m()))));
test('URL and diagnostic text cannot appear on lens',()=>assert.ok(high(evaluate({expect:{answer:'https://example.invalid'}},m('https://example.invalid')))));
test('core answer alone passes',()=>assert.equal(high(evaluate({expect:{answer:'current',quiet:true}},m())),false));
test('pending status without answer passes',()=>assert.equal(high(evaluate({expect:{pending:true}},m(null,{'nova-status':el('Preparing')}))),false));
test('explicit keepalive retains previous answer while pending',()=>assert.equal(high(evaluate({expect:{answer:'current',retainedPending:true}},m('current',{'nova-status':el('Preparing')}))),false));
test('projected empty answer cannot pass without an explanation',()=>assert.ok(high(evaluate({expect:{notice:true}},m(null)))));
test('text at zero opacity is not a visible answer',()=>{const value=m();value.answerVisible=false;assert.ok(high(evaluate({expect:{answer:'current'}},value)));});
test('geometry overflow remains a failure',()=>{const value=m();value.doc.scrollH=620;assert.ok(high(evaluate({expect:{answer:'current'}},value)));});
test('case/frame ids are unique and include every requested transition',()=>{
  const cases=buildCases(),ids=cases.flatMap(c=>c.frames.map(f=>c.id+'/'+f.id));
  assert.equal(new Set(ids).size,ids.length);
  for(const id of ['core-answer','replace-and-stale','empty-keepalive','empty-initial','empty-projected-answer','private-projection','disconnect-recovery','cancel'])assert.ok(cases.some(c=>c.id===id));
});
test('summary fails closed on missing frames, late page errors and unexpected requests',()=>{
  assert.equal(summarize([],[],[],0).result,'FAIL');
  assert.equal(summarize([],[],[],1).result,'FAIL');
  assert.equal(summarize([{verdict:'PASS'}],['late error'],[],1).result,'FAIL');
  assert.equal(summarize([{verdict:'PASS'}],[],[{reason:'UNEXPECTED_REQUEST'}],1).result,'FAIL');
  assert.equal(summarize([{verdict:'PASS'}],[],[],1).result,'PASS');
});
test('unknown, missing and null verdicts fail closed without changing WARN policy',()=>{
  for(const row of [{verdict:'UNRECOGNIZED'},{},null]) {
    const result=summarize([row],[],[],1);
    assert.equal(result.result,'FAIL');assert.equal(result.unknownVerdicts,1);assert.equal(result.classifiedFrames,result.observedFrames);
  }
  assert.equal(summarize([{verdict:'WARN'}],[],[],1).result,'PASS');
});
test('visible DOM text without glyph-pixel evidence cannot pass',()=>{
  for(const status of ['FAIL','UNKNOWN','NOT_RUN',undefined]) {
    const value=m();value.paintEvidence={status};assert.ok(high(evaluate({expect:{answer:'current'}},value)));
  }
});
test('visible pixels without accessibility answer exposure cannot pass',()=>{
  const value=m();value.accessibilityEvidence={status:'FAIL',reason:'ARIA_HIDDEN_ANCESTOR'};
  assert.ok(high(evaluate({expect:{answer:'current'}},value)));
});
