// plan5d: offline unit contract for NovaFocus.receiptSender ->
// POST /api/assist/display/focus/rendered. The mount/client/projection tests
// stub or only count receipt sends; this file pins the transport contract.
// AWX_FOCUS_MODULE overrides the module under test (mutation proof only).
const {test}=require('node:test'),assert=require('node:assert/strict');
const NovaFocus=require(process.env.AWX_FOCUS_MODULE||'../../../main/resources/static/assets/display/display-focus.js');

const DETAIL={serverInstanceId:'srv-fixture',activationId:'act-fixture',turnId:'turn-fixture',answerVersion:7,renderReceiptTicket:'a'.repeat(64)};
const BODY_KEYS=['activationId','answerVersion','event','renderReceiptTicket','serverInstanceId','turnId'];

function harness(fetchImpl){
 const timers=new Map(),calls=[];let seq=0;
 const host={AbortController,
  setTimeout(fn,ms){timers.set(++seq,{fn,ms});return seq;},
  clearTimeout(id){timers.delete(id);},
  fetch:fetchImpl||(async(url,opts)=>{calls.push({url,opts});return {ok:true,status:200};})};
 return {host,timers,calls};
}

test('receipt POSTs to /focus/rendered with the JSON fetch contract and exact 6-key body',async()=>{
 const h=harness(),send=NovaFocus.receiptSender(h.host);
 await send('first_visible',{...DETAIL,requestId:'must-not-ship',captureId:'must-not-ship',source:'watch',lensMode:'ASK'});
 assert.equal(h.calls.length,1);
 const {url,opts}=h.calls[0];
 assert.equal(url,'/api/assist/display/focus/rendered');
 assert.equal(opts.method,'POST');
 assert.equal(opts.credentials,'same-origin');
 assert.equal(opts.cache,'no-store');
 assert.equal(opts.headers['Content-Type'],'application/json');
 assert.equal(opts.headers['X-Display-Client'],'1');
 assert.ok(opts.signal instanceof AbortSignal);
 const body=JSON.parse(opts.body);
 assert.deepEqual(Object.keys(body).sort(),[...BODY_KEYS].sort());
 assert.equal(body.event,'first_visible');
 assert.equal(body.serverInstanceId,DETAIL.serverInstanceId);
 assert.equal(body.activationId,DETAIL.activationId);
 assert.equal(body.turnId,DETAIL.turnId);
 assert.equal(body.answerVersion,DETAIL.answerVersion);
 assert.equal(body.renderReceiptTicket,DETAIL.renderReceiptTicket);
 assert.equal(h.timers.size,0);
});

test('first_visible and presentation_done bodies differ only in the event field',async()=>{
 const h=harness(),send=NovaFocus.receiptSender(h.host);
 await send('first_visible',DETAIL);
 await send('presentation_done',DETAIL);
 assert.equal(h.calls.length,2);
 const first=JSON.parse(h.calls[0].opts.body),done=JSON.parse(h.calls[1].opts.body);
 assert.equal(first.event,'first_visible');
 assert.equal(done.event,'presentation_done');
 delete first.event;delete done.event;
 assert.deepEqual(first,done);
});

test('non-OK response rejects with focus_receipt_unconfirmed',async()=>{
 const h=harness(async()=>({ok:false,status:503})),send=NovaFocus.receiptSender(h.host);
 await assert.rejects(()=>send('first_visible',DETAIL),{message:'focus_receipt_unconfirmed'});
});

test('abort timer is armed at 4000ms and firing it aborts the in-flight send',async()=>{
 let signal;
 const h=harness((url,opts)=>{signal=opts.signal;return new Promise((resolve,reject)=>{
  opts.signal.addEventListener('abort',()=>reject(Object.assign(new Error('The operation was aborted'),{name:'AbortError'})));
 });});
 const send=NovaFocus.receiptSender(h.host);
 const pending=send('first_visible',DETAIL);
 assert.equal(h.timers.size,1);
 const [{fn,ms}]=[...h.timers.values()];
 assert.equal(ms,4000);
 assert.equal(signal.aborted,false);
 fn();
 assert.equal(signal.aborted,true);
 await assert.rejects(pending,{name:'AbortError'});
 assert.equal(h.timers.size,0);
});

test('a settled send still clears the abort timer',async()=>{
 const h=harness(),send=NovaFocus.receiptSender(h.host);
 await send('presentation_done',DETAIL);
 assert.equal(h.timers.size,0);
});
