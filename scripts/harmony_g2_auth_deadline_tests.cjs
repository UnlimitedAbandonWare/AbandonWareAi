const {test}=require('node:test');
const assert=require('node:assert/strict');
const {createAuthChecker}=require('../main/resources/static/assets/g2-connect/connection.js');
const flush=()=>new Promise(setImmediate);
const response=(status=200)=>({status,headers:{get:()=> 'application/json'},
  json:async()=>({schemaVersion:'awx.g2.auth-url.v1',phase:'READY'})});
function fixture(fetchImpl){
  const timers=new Map(),signals=[],states=[];let next=0,calls=0;
  const checker=createAuthChecker({actualOrigin:'https://abandonwareai.kro.kr',AbortController,
    setTimer(fn,ms){timers.set(++next,{fn,ms});return next;},clearTimer(n){timers.delete(n);},
    onChange:s=>states.push(s),fetchImpl(...args){calls++;signals.push(args[1].signal);return fetchImpl(...args);}});
  return {checker,timers,signals,states,get calls(){return calls;},
    expire(){assert.equal(timers.size,1,'one bounded deadline');[...timers.values()][0].fn();}};
}
for(const blocked of ['fetch','body'])test('G2 auth '+blocked+' deadline settles and a late reply cannot replace the next check',async()=>{
  let resolveLate;
  const f=fixture(()=>f.calls>1?Promise.resolve(response()):blocked==='fetch'
    ?new Promise(resolve=>{resolveLate=()=>resolve(response());})
    :Promise.resolve({...response(),json:()=>new Promise(resolve=>{resolveLate=()=>resolve({schemaVersion:'awx.g2.auth-url.v1',phase:'UNAVAILABLE'});})}));
  try{const pending=f.checker.check();await flush();f.expire();
    assert.equal((await pending).phase,'CHECK_FAILED');assert.equal(f.checker.state().busy,false);
    assert.equal(f.signals[0].aborted,true);assert.equal(f.calls,1);assert.equal(f.timers.size,0);
    assert.equal((await f.checker.check()).phase,'STATUS_READ');resolveLate();await flush();
    assert.equal(f.checker.state().phase,'STATUS_READ');assert.equal(f.calls,2);assert.equal(f.timers.size,0);
  }finally{f.checker.dispose();}
});
test('disposing an uncooperative fetch settles immediately without a timer or late state change',async()=>{
  let resolve;const f=fixture(()=>new Promise(done=>{resolve=done;}));
  const pending=f.checker.check();f.checker.dispose();
  assert.equal((await pending).phase,'DISPOSED');assert.equal(f.signals[0].aborted,true);
  assert.equal(f.timers.size,0);resolve(response());await flush();assert.equal(f.checker.state().phase,'DISPOSED');
});
for(const status of [200,401,403,429])test('completed G2 auth status '+status+' clears its deadline without retry',async()=>{
  const f=fixture(()=>Promise.resolve(response(status)));
  try{await f.checker.check();assert.equal(f.checker.state().busy,false);assert.equal(f.calls,1);assert.equal(f.timers.size,0);
    assert.equal(f.checker.state().phase,({200:'STATUS_READ',401:'LOGIN_REQUIRED',403:'PERMISSION_REQUIRED',429:'RATE_LIMITED'})[status]);
  }finally{f.checker.dispose();}
});
