'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');
const {run,summarize}=require('./mrbd_focus_browser.cjs');
const args=process.argv.slice(2),value=name=>args[args.indexOf(name)+1];
if(!args.includes('--root')||!args.includes('--out'))throw Error('Required --root ROOT --out OUT');
(async()=>{
  const out=path.resolve(value('--out'));
  const exit=await run(path.resolve(value('--root')),out,args.includes('--playwright')?value('--playwright'):undefined,{faults:true});
  const result=JSON.parse(fs.readFileSync(path.join(out,'results.json'),'utf8'));
  const assertions=result.results.map(row=>({case:row.case,expected:row.faultExpectedVerdict,actual:row.verdict,pass:row.faultExpectedVerdict===row.verdict,paint:row.measure.paintEvidence?.status,accessibility:row.measure.accessibilityEvidence?.status}));
  assert.equal(result.results.length,10);
  assert.equal(exit,1,'Raw visual verdicts must keep injected faults as failures');
  assert.equal(result.unexpectedRequests.length,0);assert.equal(result.pageErrors.length,0);
  const unknownVerdictSummary=summarize([{verdict:'UNRECOGNIZED'}],[],[],1);
  fs.writeFileSync(path.join(out,'fault-assertions.json'),JSON.stringify({assertions,unknownVerdictSummary,kind:'OFFLINE_FAULT_DETECTOR_VALIDATION',officialSimulator:'NOT_RUN',physicalGlasses:'NOT_RUN'},null,2));
  assert.ok(assertions.every(row=>row.pass),JSON.stringify(assertions));
  assert.equal(unknownVerdictSummary.result,'FAIL');
  console.log('FAULT_ASSERTIONS_PASS '+assertions.length);
})().catch(error=>{console.error(error.stack);process.exitCode=1;});
