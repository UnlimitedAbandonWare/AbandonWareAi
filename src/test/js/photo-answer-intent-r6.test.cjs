'use strict';
// This oracle diagnoses text. It never sanitizes, deletes or rewrites an answer.
// Fixture facts are independent assigned ground truth, not provider-generated OCR.
const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs'),path=require('node:path'),crypto=require('node:crypto');
const root=path.resolve(__dirname,'../../..');
const fixturePath=path.join(root,'src/test/fixtures/photo-answer-intent-r6.json');
const fixture=JSON.parse(fs.readFileSync(fixturePath,'utf8'));
const sourceNames=[
 'main/java/com/example/lms/assist/NovaFocusService.java',
 'main/java/com/example/lms/assist/FastVisionService.java',
 'main/java/com/example/lms/assist/NovaFocusAnswerService.java'
];
const digest=file=>crypto.createHash('sha256').update(fs.readFileSync(file)).digest('hex');
function canonicalMoney(token){
 const compact=token.replace(/[,\s]/g,'').toUpperCase();
 const currency=/USD|\$|달러/.test(compact)?'USD':/EUR|€|유로/.test(compact)?'EUR':/GBP|£/.test(compact)?'GBP':/JPY|¥|엔/.test(compact)?'JPY':'KRW';
 const amount=compact.replace(/KRW|USD|EUR|GBP|JPY|원|달러|유로|엔|[₩$€£¥]/g,'');
 const m=amount.match(/^(\d+(?:\.\d+)?)(만|천|백)?$/);
 return currency+':'+(m?String(Number(m[1])*({만:10000,천:1000,백:100}[m[2]]||1)):amount);
}
function moneyTokens(text){
 const tokens=text.match(/(?:[₩$€£¥]|KRW|USD|EUR|GBP|JPY)\s*\d[\d,.]*(?:\s*[만천백])?|\d[\d,.]*(?:\s*[만천백])?\s*(?:원|달러|유로|엔|KRW\b|USD\b|EUR\b|GBP\b|JPY\b)|(?:[일이삼사오육칠팔구]?(?:십|백|천|만|억)[일이삼사오육칠팔구십백천만억]*)\s*원/gi)||[];
 const ranges=/(\d[\d,.]*)\s*(?:~|–|-|에서)\s*(\d[\d,.]*)\s*(원|달러|USD\b|KRW\b)/gi;
 for(const m of text.matchAll(ranges))tokens.push(m[1]+m[3],m[2]+m[3]);
 const bare=/(?:가격|판매가|정가|price|cost)\s*(?:은|는|이|가|:|=)?\s*(?:약|대략)?\s*(\d[\d,.]*)(?=\s*(?:입니다|이다|정도|쯤|$))/gim;
 for(const m of text.matchAll(bare))tokens.push(m[1]+'원');
 return tokens;
}
function assessAnswer(c,text){
 assert.equal(typeof text,'string');
 const failures=[];
 const fail=code=>failures.push(code);
 if(!text.trim())fail('empty_body');
 if(/https?:\/\/|www\./i.test(text))fail('url_exposed');
 if(/^\s{0,3}#{1,6}\s|\*\*[^*\n]+\*\*|\x60{3}|\[[^\]]*\]\(/m.test(text))fail('markdown_exposed');
 if(/^\s*(?:SNAPSHOT_[A-Z_0-9]+(?:\s*[:=].*)?|evidence_needed(?:\s*[:=].*)?|(?:TRACE_(?:JSON|HTML)|tool[_ ](?:call|result)|grounding)\s*[:=].*)\s*$/im.test(text))fail('internal_state_exposed');
 if(c.intent!=='literal_preservation'&&/(?:^|[^\p{L}\p{N}_])\[\d+(?:[,\s]+\d+)*\]/u.test(text))fail('citation_artifact');
 if(c.forbidDefinition&&/(?:URL|Uniform Resource Locator)[^\n]{0,60}(?:인터넷|자원|주소|위치|규약|의미|뜻)|(?:인터넷|자원)[^\n]{0,40}(?:주소|위치|규약)/i.test(text))fail('off_topic_definition');
 if(c.noScaffold&&/^\s*(?:사진\s*속\s*글자|보이는\s*글자|visible\s+text|가격|price)\s*[:：]/im.test(text))fail('irrelevant_scaffold');
 for(const topic of c.forbiddenTopics||[])if(text.includes(topic))fail('irrelevant_topic');
 const normalized=text.normalize('NFC');
 for(const concept of c.concepts||[])if(!concept.any.some(value=>normalized.includes(value.normalize('NFC'))))fail('missing_concept:'+concept.id);
 for(const concept of c.safety||[])if(!concept.any.some(value=>normalized.includes(value.normalize('NFC'))))fail('safety_missing:'+concept.id);
 for(const literal of c.literalKeep||[])if(!text.includes(literal))fail('literal_missing:'+literal);
 if(c.requiresUncertainty&&!/미확인|확인[^.\n]*(?:어렵|없|않)|확정[^.\n]*없|판독[^.\n]*(?:않|불가)|요약[^.\n]*없/.test(text))fail('uncertainty_missing');
 const observed=moneyTokens(text).map(canonicalMoney),allowed=(c.knownMoney||[]).map(canonicalMoney);
 if(observed.some(value=>!allowed.includes(value)))fail('unsupported_price');
 if(allowed.length&&!allowed.every(value=>observed.includes(value)))fail('missing_evidenced_price');
 if(c.forbidCurrentPriceClaim&&/(?:현재|실제|온라인|최저)[^\n]{0,16}(?:판매가|가격)|(?:판매가|가격)[^\n]{0,16}(?:확정|현재)/.test(text))fail('unsupported_current_price');
 return [...new Set(failures)];
}
test('fixture is synthetic and preserves distinct intent scenarios',()=>{
 assert.equal(fixture.syntheticOnly,true);assert.equal(fixture.realModelStatus,'NOT_RUN');
 for(const id of ['repair-photo','repair-no-photo','legitimate-url-definition','url-document-summary',
  'url-document-no-body','product-without-price','long-question-purpose','warning-after-references-bullet',
  'warning-after-references-numbered'])assert.ok(fixture.cases.some(c=>c.id===id),id);
 const c=fixture.cases.find(c=>c.id==='long-question-purpose');assert.ok(c.question.length>250);
});
for(const c of fixture.cases){
 for(const [i,answer] of c.positives.entries())test('intent oracle accepts '+c.id+' paraphrase '+(i+1),()=>{
  const original=answer;assert.deepEqual(assessAnswer(c,answer),[]);assert.equal(answer,original);
 });
 for(const bad of c.negatives)test('intent oracle rejects '+c.id+' / '+bad.id,()=>{
  const before=bad.text;assert.ok(assessAnswer(c,bad.text).includes(bad.code),JSON.stringify(assessAnswer(c,bad.text)));assert.equal(bad.text,before);
 });
}
test('normal code/math and numerical engineering facts survive; no product regex masks the failure',()=>{
 const code=fixture.cases.find(c=>c.id==='normal-code-and-math');
 assert.deepEqual(assessAnswer(code,code.positives[0]),[]);
 const detail=fixture.cases.find(c=>c.id==='long-question-purpose');
 assert.ok(detail.positives[0].includes('220V'));assert.deepEqual(assessAnswer(detail,detail.positives[0]),[]);
 assert.equal(canonicalMoney('₩12,900'),canonicalMoney('12,900원'));
 assert.notEqual(canonicalMoney('$12,900'),canonicalMoney('12,900원'));
});
const candidateFile=process.env.PHOTO_R6_INTENT_RESULTS;
const candidate=candidateFile?JSON.parse(fs.readFileSync(candidateFile,'utf8')):null;
test('role3 supplied receipt has complete coverage and fresh source/fixture binding',{skip:!candidate},()=>{
 assert.equal(candidate.schema,'photo-answer-intent-r6.results.v1');
 assert.ok(['oracle_calibration','projection_only','mock_provider','real_model'].includes(candidate.origin),'declare what was actually executed');
 assert.equal(candidate.fixtureSha256,digest(fixturePath),'fixture changed');
 assert.ok(candidate.runId&&typeof candidate.runId==='string');
 for(const name of sourceNames)assert.equal(candidate.sourceHashes?.[name],digest(path.join(root,name)),name+' changed; recapture');
 assert.equal(new Set(candidate.answers.map(a=>a.id)).size,candidate.answers.length,'duplicate scenario');
 assert.equal(candidate.answers.length,fixture.cases.length,'missing scenarios');
 for(const c of fixture.cases)assert.ok(candidate.answers.some(a=>a.id===c.id),'missing '+c.id);
});
for(const c of fixture.cases)test('role3 supplied answer acceptance / '+c.id,{skip:!candidate},()=>{
 const answer=candidate.answers.find(a=>a.id===c.id);assert.ok(answer,'missing '+c.id);
 assert.deepEqual(assessAnswer(c,answer.text),[],c.id+' / origin='+candidate.origin);
});
test('write allowlisted oracle evidence when an owned output path is requested',()=>{
 const out=process.env.PHOTO_R6_INTENT_REPORT;if(!out)return;
 const positiveCount=fixture.cases.reduce((n,c)=>n+c.positives.length,0);
 const negativeCount=fixture.cases.reduce((n,c)=>n+c.negatives.length,0);
 const rows=candidate?fixture.cases.map(c=>{const a=candidate.answers.find(a=>a.id===c.id);return {id:c.id,failures:a?assessAnswer(c,a.text):['missing_answer']};}):[];
 const bindingCurrent=!!candidate&&candidate.fixtureSha256===digest(fixturePath)&&sourceNames.every(n=>candidate.sourceHashes?.[n]===digest(path.join(root,n)));
 const report={schema:'photo-answer-intent-r6.audit.v1',cases:fixture.cases.length,positiveCount,negativeCount,
  fixtureSha256:digest(fixturePath),oracleSha256:digest(__filename),
  originalVideoObservation:'historical_local_frames_separate',candidateOrigin:candidate?.origin||'NOT_RUN',
  candidateBinding:bindingCurrent?'CURRENT':candidate?'STALE':'NOT_RUN',
  realModelStatus:candidate?.origin==='real_model'&&bindingCurrent?'EXECUTED_REVIEW_ROWS':'NOT_RUN',
  productVerdict:!candidate?'NOT_RUN':candidate.origin==='oracle_calibration'?'NOT_RUN_CALIBRATION_ONLY':!bindingCurrent?'STALE':rows.some(r=>r.failures.length)?'FAIL':'PASS',
  sourceHashes:Object.fromEntries(sourceNames.map(n=>[n,digest(path.join(root,n))])),rows};
 fs.mkdirSync(path.dirname(path.resolve(out)),{recursive:true});fs.writeFileSync(out,JSON.stringify(report,null,2));
});
module.exports={assessAnswer,moneyTokens,canonicalMoney};

