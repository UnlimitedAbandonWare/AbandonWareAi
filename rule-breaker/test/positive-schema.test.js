const test = require('node:test');
const assert = require('node:assert/strict');
const { BranchesService } = require('../dist/branches/branches.service');

test('positive and GPU failover both require lowercase id and idea, without an extra model call', async () => {
  const agent = { provider: 'ollama', temperature: 1.05, numCtx: 8192, baseUrl: 'http://127.0.0.1:11437', model: 'qwen3.5:9b' };
  const neutral = { ...agent, baseUrl: 'http://127.0.0.1:11438', model: 'qwen3.6-27b-coding:q4_k_m' };
  const cfg = { cfg: { agents: {positive:agent,neutral}, loop:{positiveCandidates:3} }, persona:()=>'' };
  for (const failover of [false,true]) {
    const calls = [];
    const br = new BranchesService(cfg,{chat:async (_, opts)=>{
      calls.push(opts);
      if (failover && calls.length === 1) return {ok:false,content:'',error:'gpu_resource_block:vram_headroom'};
      return {ok:true,content:'{"candidates":[{"id":"P1","idea":"scan once"}]}'};
    }});
    const result = await br.positive({mode:'dry'},'find duplicates',[],false);
    assert.equal(calls.length,failover ? 2 : 1);
    assert.equal(result.out.parsed.candidates[0].idea,'scan once');
    for (const {json} of calls) {
      assert.deepEqual(json.required,['candidates']);
      const candidates=json.properties.candidates;
      assert.equal(candidates.minItems,1);
      assert.deepEqual(candidates.items.required,['id','idea']);
      assert.equal(candidates.items.properties.idea.type,'string');
      assert.equal(candidates.items.properties.sources.items.type,'string');
    }
  }
});