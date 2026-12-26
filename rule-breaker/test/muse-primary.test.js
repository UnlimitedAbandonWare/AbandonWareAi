'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const { OllamaProvider } = require('../dist/llm/ollama.provider');
const { MUSE } = require('../dist/metrics/gpu-sampler.service');
const { BranchesService } = require('../dist/branches/branches.service');
const old = { baseUrl:'http://127.0.0.1:11438', model:'qwen3.6-27b-coding:q4_k_m', numCtx:16384, temperature:0.25 };
function rig({ failure, start, stop, context, invalid } = {}) {
  const cfg = {root:'fixture', cfg:{agents:{neutral:{...old,provider:'ollama',fallbackModel:'hermes4:14b-q5'},positive:{}}},persona:()=>''};
  const provider = new OllamaProvider({},cfg);
  let warm = false, concurrent = 0;
  const events = [];
  provider.session = {
    async acquire(ctx) { events.push(warm ? 'reuse' : 'start'); if(start) throw Error(start); warm = true; assert.equal(ctx,context ?? 16384); },
    verified() { return true; },
    retain() { events.push('retain'); },
    async close() { events.push('release'); warm=false; if(stop) throw Error('release'); },
  };
  provider.direct = async (msgs, o) => {
    assert.equal(concurrent++,0);
    events.push(o.model);
    await new Promise(r=>setImmediate(r)); concurrent--;
    if (o.model===MUSE.model) {
      assert.equal(o.baseUrl,MUSE.baseUrl);assert.equal(o.numCtx,16384);
      if (failure) return {model:o.model,error:failure, ok:false, content:''};
    } else assert.equal(o.baseUrl,old.baseUrl);
    return {model:o.model,ok:true,provider:'ollama',content:invalid && o.model===MUSE.model?'bad':'{"plan":"verify","chosen":["A"]}'};
  };
  return { provider, branch:new BranchesService(cfg,provider), events };
}
test('consecutive neutral and failure calls reuse one verified 3090 session',async()=>{
  const {branch,events}=rig();
  const result = await Promise.all([branch.neutral({mode:'dry'},'fix',[],null,null,''),branch.failureAnalysis('fix',{verdict:{evidence:[]}})]);
  assert.equal(result[0].llm.model,MUSE.model); assert.equal(result[1].llm.model,MUSE.model);
  assert.deepEqual(events,['start',MUSE.model,'retain','reuse',MUSE.model,'retain']);
});
test('explicit overrides and 3060 are never re-routed',async()=>{
  const {provider,events}=rig();
  for (const model of ['qwen3.5:9b','hermes4:14b-q5','qwen3.8-27b-coding:ud-q4_k_m']) await provider.chat([],{...old,model});
  assert.equal(events.includes('start'),false);
});
for (const status of [401,403,429]) test('no replay including Hermes '+status,async()=>{
  const {branch,events}=rig({failure:'ollama_no_retry:HTTP '+status});
  const out=await branch.neutral({mode:'dry'},'fix',[],null,null,'');
  assert.equal(out.llm.ok,false);assert.deepEqual(events,['start',MUSE.model,'release']);
});
test('invalid structured output releases before fallback and avoids reload churn',async()=>{
  const {provider,events}=rig({invalid:true});
  for(let i=0;i<2;i++) assert.equal((await provider.chat([],{...old,json:true})).model,old.model);
  assert.deepEqual(events,['start',MUSE.model,'release',old.model,old.model]);
});
test('unknown release or unsafe device suppresses all other GPU1 calls',async()=>{
  for(const opts of [{stop:true,failure:'model_timeout'},{start:'muse_busy'},{failure:'gpu_resource_block:muse_runtime'}]) {
    const {branch,events}=rig(opts);
    const out=await branch.neutral({mode:'dry'},'fix',[],null,null,'');
    assert.equal(out.llm.ok,false);assert.ok(!events.includes(old.model)&&!events.includes('hermes4:14b-q5'));
  }
});
test('model unavailable uses original guarded path',async()=>{
  const {provider,events}=rig({start:'unavailable'});
  assert.equal((await provider.chat([],old)).model,old.model);
  assert.deepEqual(events,['start','release',old.model]);
});
test('cancelled and expired requests never start or switch',async()=>{
  const {provider,events}=rig();
  for (const params of [{deadline:1},{control:{signal:AbortSignal.abort()}}]) assert.equal((await provider.chat([],{...old,...params})).ok,false);
  assert.deepEqual(events,[]);
});
test('warming the fallback cannot indefinitely postpone the next Muse attempt',async t=>{
  let now=10_000;
  t.mock.method(Date,'now',()=>now);
  const {provider,events}=rig();
  const acquire=provider.session.acquire;
  let calls=0;
  provider.session.acquire=async ctx=>{ if(++calls===1) throw Error('unavailable'); await acquire(ctx); };
  const direct=provider.direct;
  let expiry=0;
  provider.direct=async(msgs,o)=>{
    if(o.model===old.model) {
      assert.ok(/^\d+s$/.test(o.keepAlive));
      expiry=now+parseInt(o.keepAlive)*1000;
      assert.ok(expiry<130000);
    }
    return direct(msgs,o);
  };
  for(now of [10000,30000,100000,129000]) assert.equal((await provider.chat([],old)).model,old.model);
  now=130001;
  assert.ok(expiry<now);
  assert.equal((await provider.chat([],old)).model,MUSE.model);
  assert.equal(calls,2);
});
test('unknown GPU occupancy cannot cause an eviction or fallback',async()=>{
  const {provider,events}=rig({start:'occupied'});
  provider.ps=async()=>({models:[{name:'another model'}]});
  const out=await provider.chat([],old);
  assert.equal(out.ok,false); assert.ok(!events.includes(old.model));
});
test('unavailable Qwen preserves the configured Hermes rescue only after release',async()=>{
  const {provider,events,branch}=rig({start:'unavailable'});
  const invoke=provider.direct;
  provider.direct=async(msgs,o)=>{
    const r=await invoke(msgs,o);
    if (o.model===old.model) return {...r,ok:false,error:'model_missing'};
    assert.ok(parseInt(o.keepAlive)<=45); return r;
  };
  const out=await branch.neutral({mode:'dry'},'fix',[],null,null,'');
  assert.equal(out.llm.model,'hermes4:14b-q5');
  assert.deepEqual(events,['start','release',old.model,'hermes4:14b-q5']);
});
test('a lost warm device cancels idle retention and the next generation stays isolated', async t=>{
  const { MuseSession } = require('../dist/llm/muse-session');
  t.mock.timers.enable({apis:['setTimeout','Date'],now:100});
  let retired=0;
  const s=new MuseSession('unused',{museIdleSafe:async()=>false});
  s.child={exitCode:null,killed:false};
  s.close=async()=>{retired++};
  const jobs=[];
  s.retain(16384,async work=>jobs.push(work));
  t.mock.timers.tick(3001);
  s.retain(16384,async work=>jobs.push(work));
  t.mock.timers.tick(3001);
  assert.equal(jobs.length,2);
  await jobs[0]();assert.equal(retired,0);
  await jobs[1]();assert.equal(retired,1);
});
test('unrelated explicit Hermes retains caller policy after a primary recovery', async t=>{
  const {provider}=rig({start:'unavailable'});
  const invoke=provider.direct;
  let observed;
  provider.direct=async(msgs,o)=>{observed=o;return invoke(msgs,o)};
  await provider.chat([],old);
  provider.cooldown=Date.now()-1;
  const explicit={...old,model:'hermes4:14b-q5'};
  await provider.chat([],explicit);
  assert.deepEqual(observed,explicit);
});
