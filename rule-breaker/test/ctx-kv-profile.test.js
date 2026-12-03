const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { RbConfigService } = require('../dist/config/rb-config.service');

const root = path.resolve(__dirname, '..');
const defaults = require('../rb.config.json');
const coding = require('../profiles/rtx3090-coding.profile.json');

function useEnv(t, changes = {}) {
  for (const name of ['RB_ROOT', 'RB_CONFIG', 'RB_PROFILE', 'RB_NEUTRAL_MODEL', 'RB_NEUTRAL_URL',
    'RB_NEUTRAL_NUM_CTX', 'RB_FALLBACK_MODEL', 'RB_NEUTRAL_FALLBACK_MODEL']) {
    const before = process.env[name];
    t.after(() => {
      if (before === undefined) delete process.env[name];
      else process.env[name] = before;
    });
    if (changes[name] === undefined) delete process.env[name];
    else process.env[name] = changes[name];
  }
}

test('3090 coding profile is opt-in and offers only the bounded q8_0 stages', (t) => {
  useEnv(t);
  const base = new RbConfigService();
  assert.deepEqual(base.cfg.agents.neutral, defaults.agents.neutral);
  assert.equal(base.publicView().profile, undefined);
  process.env.RB_PROFILE = 'rtx3090-coding';
  const active = new RbConfigService();
  assert.equal(active.publicView().profile, 'rtx3090-coding');
  assert.equal(active.cfg.agents.neutral.model, 'qwen3.8-27b-coding:ud-q4_k_m');
  assert.equal(active.cfg.agents.neutral.numCtx, 8192);
  assert.equal(active.cfg.agents.neutral.fallbackModel, 'hermes4:14b-q5');
  assert.deepEqual(coding.ctxStages, [8192, 16384, 32768]);
  assert.equal(coding.vramBudgetMiB, 18000);
  assert.equal(coding.kvCacheType, 'q8_0');
  assert.equal(coding.flashAttention, true);
  assert.equal(coding.keepAlive, '10m');
  assert.equal(coding.gpuUuid, 'GPU-4032bebe-fd12-b9cb-77fa-d4ac53a0e586');
  assert.deepEqual(coding.candidates, [
    'qwen3.8-27b-coding:ud-q4_k_m', 'qwen3.6-27b-coding:q4_k_m', 'hermes4:14b-q5', 'qwen3.5:9b',
  ]);
  assert.deepEqual(coding.excluded, ['qwen3-coder:30b', 'groq']);
});

test('profiles loaded by path cannot change provider, policy, exclusions or VRAM budgets', (t) => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'rb-profile-test-'));
  t.after(() => fs.rmSync(dir, { recursive: true, force: true }));
  const profile = path.join(dir, 'override.profile.json');
  fs.writeFileSync(profile, JSON.stringify({
    model: 'groq', fallbackModel: 'qwen3-coder:30b', temperature: 0.2, numCtx: 65536,
    provider: 'groq', vramBudgetMiB: 99999, baseUrl: 'http://untrusted.example',
    policy: { hardDeny: [] }, neverUse: [], agents: { negative: { neverUse: [] } },
  }));
  useEnv(t, { RB_PROFILE: profile });
  const cfg = new RbConfigService();
  const n = cfg.cfg.agents.neutral;
  assert.equal(cfg.publicView().profile, 'override');
  assert.equal(n.model, defaults.agents.neutral.model);
  assert.equal(n.fallbackModel, defaults.agents.neutral.fallbackModel);
  assert.equal(n.provider, defaults.agents.neutral.provider);
  assert.equal(n.baseUrl, defaults.agents.neutral.baseUrl);
  assert.equal(n.vramBudgetMiB, 18000);
  assert.equal(cfg.cfg.agents.positive.vramBudgetMiB, defaults.agents.positive.vramBudgetMiB);
  assert.equal(n.numCtx, 32768);
  assert.equal(n.temperature, 0.2);
  assert.deepEqual(cfg.cfg.policy, defaults.policy);
  assert.deepEqual(cfg.cfg.agents.negative.neverUse, ['groq']);
});

test('neutral env overrides take precedence and invalid inputs preserve profile values', (t) => {
  useEnv(t, {
    RB_PROFILE: 'profiles/rtx3090-coding.profile.json', RB_NEUTRAL_MODEL: 'qwen3.6-27b-coding:q4_k_m',
    RB_NEUTRAL_NUM_CTX: '999999', RB_NEUTRAL_FALLBACK_MODEL: 'qwen3.5:9b',
  });
  const cfg = new RbConfigService();
  assert.equal(cfg.cfg.agents.neutral.model, 'qwen3.6-27b-coding:q4_k_m');
  assert.equal(cfg.cfg.agents.neutral.numCtx, 32768);
  assert.equal(cfg.cfg.agents.neutral.fallbackModel, 'qwen3.5:9b');
  process.env.RB_NEUTRAL_NUM_CTX = 'Infinity';
  process.env.RB_NEUTRAL_FALLBACK_MODEL = 'groq';
  const safe = new RbConfigService().cfg.agents.neutral;
  assert.equal(safe.numCtx, 8192);
  assert.equal(safe.fallbackModel, 'hermes4:14b-q5');
});

test('RB_FALLBACK_MODEL overrides only the neutral fallback without rewriting rb.config.json', (t) => {
  const file = path.join(root, 'rb.config.json');
  const before = fs.readFileSync(file, 'utf8');
  useEnv(t, { RB_PROFILE: 'rtx3090-coding', RB_FALLBACK_MODEL: 'qwen3.5:9b' });
  assert.equal(new RbConfigService().cfg.agents.neutral.fallbackModel, 'qwen3.5:9b');
  process.env.RB_FALLBACK_MODEL = 'groq';
  assert.equal(new RbConfigService().cfg.agents.neutral.fallbackModel, 'hermes4:14b-q5');
  process.env.RB_FALLBACK_MODEL = 'qwen3.5:9b';
  process.env.RB_NEUTRAL_FALLBACK_MODEL = 'qwen3.6-27b-coding:q4_k_m';
  assert.equal(new RbConfigService().cfg.agents.neutral.fallbackModel, 'qwen3.6-27b-coding:q4_k_m');
  assert.equal(fs.readFileSync(file, 'utf8'), before);
});

test('GPU launcher uses staged 8192 defaults, q8_0 guards, /api/ps readiness, and no process kills', () => {
  const src = fs.readFileSync(path.join(root, 'ops', 'start-ollama-gpu.ps1'), 'utf8');
  assert.match(src, /\[ValidateSet\(8192,16384,32768\)\]\[int\]\$CtxStage/);
  assert.equal((src.match(/Ctx=8192/g) || []).length, 2);
  assert.ok(src.includes('http://127.0.0.1:$Port/api/ps'));
  assert.ok(src.includes('http://127.0.0.1:11434/api/ps'));
  assert.ok(!src.includes('/api/tags'));
  for (const needle of [
    'Overhead=6895435776', 'Overhead=2923429888',
    "OLLAMA_KV_CACHE_TYPE = 'q8_0'", "OLLAMA_FLASH_ATTENTION = '1'",
    "OLLAMA_NUM_PARALLEL = '1'", "OLLAMA_MAX_LOADED_MODELS = '1'",
    "OLLAMA_VULKAN = '0'", "GGML_VK_VISIBLE_DEVICES = '-1'",
    'Win32_PerfFormattedData_PerfOS_Memory',
  ]) {
    assert.ok(src.includes(needle), needle);
  }
  assert.doesNotMatch(src, /Stop-Process|taskkill/i);
});

test('both Modelfiles are text-only ChatML with a preclosed think section and stop tokens', () => {
  for (const [version, file] of [
    ['38', 'Qwen3.8-27B-UD-Q4_K_M.gguf'], ['36', 'Qwen3.6-27B-Q4_K_M.gguf'],
  ]) {
    const content = fs.readFileSync(path.join(root, 'profiles', 'Modelfile.qwen' + version + '-27b-coding'), 'utf8')
      .replace(/\r\n/g, '\n');
    assert.equal(content.split('\n')[0], 'FROM E:\\models\\gguf\\' + file);
    assert.doesNotMatch(content, /mmproj|^ADAPTER\b/im);
    assert.match(content, /<\|im_start\|>system/);
    assert.match(content, /<\|im_start\|>assistant\n<think>\n\n<\/think>\n\n/);
    assert.match(content, /^PARAMETER stop "<\|im_start\|>"$/m);
    assert.match(content, /^PARAMETER stop "<\|im_end\|>"$/m);
    assert.match(content, /^PARAMETER num_ctx 8192$/m);
    assert.match(content, /^PARAMETER temperature 0\.2$/m);
  }
});
