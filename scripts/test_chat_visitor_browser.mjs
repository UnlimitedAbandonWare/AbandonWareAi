import test from 'node:test';
import assert from 'node:assert/strict';
import { parseSseFrames, completedTurn } from './virtual_chat_browser_driver.mjs';
import { loadChromium } from './chat_public_browser_verify.mjs';
import { visibleDocumentMarkers, boundDocumentMarkers, collectFinal, isVisitorStream, visitorOutcome } from './chat_visitor_browser.mjs';
import * as visitor from './chat_visitor_browser.mjs';

test('time the first visible prefix of the bound answer and ignore diagnostics and superseded drafts', () => {
  const samples = [{ms:11,text:'검색 중'}, {ms:50,text:'잘못된 초안'}, {ms:200,text:'회의가'}, {ms:401,text:'회의가 연기됐어요.'}];
  const result = {bound:true,visible:'회의가 연기됐어요.',renderMs:420};
  assert.equal(visitor.firstVisibleBodyMs(samples,result),200);
  assert.equal(visitor.firstVisibleBodyMs(samples,{...result,bound:false}),null);
  assert.equal(visitor.firstVisibleBodyMs(samples,{...result,visible:'[웹 검색 미확인 · 일반 지식 참고]'}),null);
  assert.equal(visitor.firstVisibleBodyMs([{ms:119,text:'351'}],{...result,visible:'351'}),119);
  assert.equal(visitor.firstVisibleBodyMs(samples,{...result,visible:'다른 답'}),null);
});

test('withheld answers have no first body time even when the notice matches', () => {
  const visible = 'evidence_needed: insufficient evidence';
  const samples = [{ms:13,text:visible}];
  const time = facts => visitor.firstVisibleBodyMs(samples, {bound:true,renderMs:19,visible,facts});
  assert.equal(time({'finalAnswer.releaseAllowed':false}),null);
  assert.equal(time({'finalAnswer.releaseStatus':'HOLD'}),null);
  assert.equal(time({'finalAnswer.presentationHeld':true}),null);
  const partial = '납기 19일, 담당자 미기재';
  assert.equal(visitor.firstVisibleBodyMs([{ms:17,text:partial}], {
    bound:true,renderMs:19,visible:partial,facts:{'finalAnswer.releaseAllowed':true,'finalAnswer.releaseStatus':'UNVERIFIED'}
  }),17);
});

test('distinguish provider receipts, planner counts and unavailable measurements', () => {
  const absent = {};
  collectFinal(absent, {data:'ok', executionTrace:{facts:{'prompt.webCount':0}}});
  assert.equal(absent.agentCalls, null);
  assert.equal(absent.webAttempts, null);
  assert.equal(absent.webAttemptObserved, null);
  const row = {clientAttemptObserved:true, providerAttemptId:'fixture-id'};
  const turn = {};
  collectFinal(turn, {data:'ok', executionTrace:{searches:[row], facts:{'rag.dynamic.agentCalls':0}},
    pipelineSnapshot:{agentWebSearch:{providers:[row,{...row,providerReceiptObserved:true}]}}});
  assert.equal(turn.agentCalls, 0);
  assert.equal(turn.distinctAttemptLowerBound, 1);
  assert.equal(turn.providerReceiptObserved, true);
  assert.equal(turn.webAttempts, null);
  assert.ok(!JSON.stringify(turn).includes('fixture-id'));
});

test('only visible controls of the current answer with matching data-role and text count', async () => {
  const browser = await loadChromium().launch({channel:'msedge', headless:true});
  try {
    const page = await browser.newPage();
    const span = (id, label, attr='') =>
      `<span class="answer-citation" data-marker="[D${id}]"><button data-role="inline-citation" ${attr}>[D${label}]</button></span>`;
    await page.setContent(`${span(4,4)}<article>${span(1,1)}${span(2,2,'hidden')}${span(3,7)}</article>`);
    assert.deepEqual(await visibleDocumentMarkers(page.locator('article')), ['[D1]']);
  } finally {
    await browser.close();
  }
});

test('document citation controls count once only on exact wire marker match', () => {
  const docs = [{marker:'D1'}, {marker:'D2'}];
  assert.equal(boundDocumentMarkers(docs, ['[D1]', '[D1]', '[D9]']), 1);
  assert.equal(boundDocumentMarkers(docs, ['[D3]', 'D1']), 0);
  assert.equal(boundDocumentMarkers([], ['[D2]']), 0);
});

test('visitor matches same-origin default trace query, excludes reattach and other origins', () => {
  const origin = 'http://127.0.0.1:18193';
  const url = origin + '/api/chat/stream';
  assert.ok(isVisitorStream(url + '?debug=true', origin, 'POST'));
  assert.ok(isVisitorStream(url, origin, 'POST'));
  assert.ok(!isVisitorStream(url + '?attach=true', origin, 'POST'));
  assert.ok(!isVisitorStream(url, origin + '1', 'POST'));
  assert.ok(!isVisitorStream(url, origin, 'GET'));
});

test('a fallback label or previous bubble cannot count as a real model observation', () => {
  const ok = {http:200, posts:1, completed:true, bound:true, answer:'ok', visible:'ok',
    model:'example', evidenceCount:0, visibleEvidence:0};
  assert.equal(visitorOutcome(ok), 'observed');
  assert.equal(visitorOutcome({...ok,model:'agent-debug:fallback:evidence'}), 'model_unobserved');
  assert.equal(visitorOutcome({...ok,bound:false}), 'render_missing');
  assert.equal(visitorOutcome({...ok,posts:2}), 'request_count');
  assert.equal(visitorOutcome({...ok,http:403}), 'access_boundary');
});

const final = 'event: final\ndata: {"type":"final","traceTurnId":7,"data":"answer"}\n\n';
const wire = {closed:true, httpStatus:200};
test('only one completed current terminal event can count', () => {
  const done = (body, stream = wire) => completedTurn(parseSseFrames(body), stream, false);
  assert.equal(done(final), true);
  assert.equal(done(final + final), false);
  assert.equal(done(final.trimEnd()), false);
  assert.equal(done(final + 'event: error\ndata: {"type":"error"}\n\n'), false);
  assert.equal(done('data: {"type":"status","cancelled":true}\n\n' + final), false);
  assert.equal(done(final, {...wire, closed:false}), false);
  assert.equal(done(final, {...wire, httpStatus:429}), false);
  assert.equal(completedTurn(parseSseFrames(final), wire, true), false);
});
