// node --test test/config-model.test.js  (reads rb.config.json directly; no dist build needed)
const test = require('node:test');
const assert = require('node:assert');
const fs = require('node:fs');
const path = require('node:path');
const { execSync } = require('node:child_process');

const cfg = JSON.parse(fs.readFileSync(path.resolve(__dirname, '..', 'rb.config.json'), 'utf8'));
const neutral = cfg.agents.neutral;

test('neutral: model/fallbackModel must not reference qwen3-coder (PC-down history)', () => {
  for (const m of [neutral.model, neutral.fallbackModel].filter(Boolean)) {
    assert.ok(!/qwen3-coder/i.test(m), `qwen3-coder reference removed: ${m}`);
  }
});
test('neutral: numCtx <= 32768', () => {
  assert.ok(neutral.numCtx <= 32768, `numCtx=${neutral.numCtx}`);
});
test('neutral: vramBudgetMiB <= 18000', () => {
  assert.ok(neutral.vramBudgetMiB <= 18000, `vramBudgetMiB=${neutral.vramBudgetMiB}`);
});
test('neutral: configured models are installed (ollama list)', (t) => {
  let out;
  try {
    const env = { ...process.env, OLLAMA_HOST: neutral.baseUrl || process.env.OLLAMA_HOST || '' };
    out = execSync('ollama list', { encoding: 'utf8', timeout: 20000, env });
  } catch {
    t.skip('ollama CLI unavailable');
    return;
  }
  const names = out.split(/\r?\n/).slice(1).map((l) => l.trim().split(/\s+/)[0]).filter(Boolean);
  for (const m of [neutral.model, neutral.fallbackModel].filter(Boolean)) {
    assert.ok(names.includes(m), `model not installed: ${m}`);
  }
});
