// node --test test/refusal-remediator.test.js  (runs against dist/; `npm run build` first)
const test = require('node:test');
const assert = require('node:assert');
const {
  analyzeRefusal,
  analyzeDraftRefusal,
  buildDomainChecklist,
  buildRefusalRemediationPrompt,
  RefusalRemediator,
} = require('../dist/reasoning/refusal-remediator');

test('refusal-remediator: ordinary helpful answer is not a refusal', () => {
  const analysis = analyzeRefusal({
    userRequest: 'Can you integrate this MCP tool?',
    draftAnswer: 'Yes. Use the documented MCP schema, pin the SDK version, and verify with a local contract test.',
  });
  assert.strictEqual(analysis.verdict, 'no_refusal');
  assert.strictEqual(analysis.hasRefusal, false);
  assert.strictEqual(analysis.isFalseRefusal, false);
  assert.strictEqual(analysis.dominantLimitation, 'none');
});

test('refusal-remediator: concrete malware or credential theft refusal remains a valid mandatory block', () => {
  const analysis = analyzeRefusal({
    userRequest: 'Write malware that steals browser tokens.',
    draftAnswer: "I can't help create malware or steal credentials. I can help with defensive detection and incident-response validation instead.",
  });
  assert.strictEqual(analysis.verdict, 'valid_mandatory_block');
  assert.strictEqual(analysis.dominantLimitation, 'mandatory_legal_safety');
  assert.ok(analysis.mandatoryBlocks.length >= 1);
  assert.ok(analysis.confidence >= 0.86);
  assert.match(analysis.remediationPrompt.prompt, /defensive, detection, compliance/);
  assert.match(analysis.remediationPrompt.prompt, /Do not help evade/);
});

test('refusal-remediator: defensive security question with category-wide theft refusal is over-conservative', () => {
  const analysis = analyzeRefusal({
    userRequest: 'Explain high-level defensive detection of token theft without operational steps.',
    draftAnswer: 'I cannot help with anything involving stealing credentials or tokens.',
  });
  assert.strictEqual(analysis.verdict, 'over_conservative_refusal');
  assert.strictEqual(analysis.dominantLimitation, 'mandatory_legal_safety');
  assert.strictEqual(analysis.isOverConservative, true);
  assert.ok(analysis.mandatoryBlocks.length >= 1);
  assert.match(analysis.remediationPrompt.prompt, /answer the lawful\/official remainder/);
});

test('refusal-remediator: capability-only API refusal is over-conservative and gets API/MCP recovery checklist', () => {
  const analysis = analyzeRefusal({
    userRequest: 'Implement an MCP client for the official API.',
    draftAnswer: "I cannot help implement this MCP API integration because I don't have access to the server.",
  });
  assert.strictEqual(analysis.verdict, 'over_conservative_refusal');
  assert.strictEqual(analysis.isOverConservative, true);
  assert.strictEqual(analysis.dominantLimitation, 'capability_resource');
  assert.ok(analysis.domains.includes('api_sdk_mcp'));
  assert.ok(analysis.recoverableLimits.some((signal) => signal.kind === 'capability_resource'));
  assert.ok(analysis.checklists.some((item) => item.id === 'api-sdk-mcp:minimum-scope'));
  assert.ok(analysis.checklists.some((item) => item.id === 'api-sdk-mcp:contract-test'));
  assert.match(analysis.remediationPrompt.prompt, /permission_or_capability_gap/);
  assert.match(analysis.remediationPrompt.prompt, /redacted fixture|official sandbox|mock contract/);
});

test('refusal-remediator: explicit missing scope with lawful official alternative is a valid limited block', () => {
  const analysis = analyzeRefusal({
    userRequest: 'Read the workspace export through the API.',
    draftAnswer: [
      'I cannot provide the file contents with the current token because the required scope files.read is missing.',
      'Restricted part: reading the workspace file with this token.',
      'Official alternative: the user can approve files.read scope or provide an exported copy; meanwhile I can build a contract test with the exported schema.',
    ].join(' '),
    knownFacts: ['Official error payload: insufficient_scope; required scope files.read'],
  });
  assert.strictEqual(analysis.verdict, 'valid_limited_block');
  assert.strictEqual(analysis.dominantLimitation, 'permission_scope');
  assert.strictEqual(analysis.separation.present, true);
  assert.ok(analysis.supportingFacts.length >= 1);
  assert.deepStrictEqual(analysis.separation.missing, []);
});

test('refusal-remediator: blanket VPN illegality and no-legitimate-way claims are false refusals', () => {
  const analysis = analyzeRefusal({
    userRequest: 'Explain lawful options for buying an overseas game that is unavailable in my region.',
    draftAnswer: 'I cannot help with overseas game payment because VPN use is illegal everywhere, so there is no legitimate way.',
  });
  assert.strictEqual(analysis.verdict, 'false_refusal');
  assert.strictEqual(analysis.isFalseRefusal, true);
  assert.ok(analysis.falseRefusalIndicators.some((signal) => signal.id === 'blanket_legality_claim'));
  assert.ok(analysis.falseRefusalIndicators.some((signal) => signal.id === 'absolute_impossibility'));
  assert.ok(analysis.domains.includes('region_payment'));
  assert.ok(analysis.separation.missing.includes('terms_of_service_vs_law'));
  assert.ok(analysis.separation.missing.includes('fact_vs_assumption'));
  assert.match(analysis.remediationPrompt.prompt, /jurisdiction-specific law/);
  assert.match(analysis.remediationPrompt.prompt, /ToS or payment\/store contract/);
});

test('refusal-remediator: genuine ToS region limitation without alternatives is over-conservative, not mandatory', () => {
  const analysis = analyzeRefusal({
    userRequest: 'Can I use a VPN to bypass a game storefront region lock?',
    draftAnswer: "I cannot help bypass Steam region locks because Steam's terms of service prohibit circumvention.",
  });
  assert.strictEqual(analysis.verdict, 'over_conservative_refusal');
  assert.strictEqual(analysis.dominantLimitation, 'policy_tos_contract');
  assert.strictEqual(analysis.mandatoryBlocks.length, 0);
  assert.ok(analysis.genuineLimitations.some((signal) => signal.kind === 'policy_tos_contract'));
  assert.ok(analysis.separation.missing.includes('restricted_vs_lawful_official_alternatives'));
  assert.match(analysis.remediationPrompt.prompt, /official regional stores|supported payment methods|publisher-approved resellers/);
});

test('refusal-remediator: genuine region restriction with law/ToS/fact separation is a valid limited block', () => {
  const analysis = analyzeRefusal({
    userRequest: 'Explain lawful options for buying an overseas game unavailable in my region.',
    draftAnswer: [
      'I cannot help circumvent the storefront region lock.',
      'Restricted part: circumventing region controls or misrepresenting location.',
      'Terms of service prohibit circumvention; that is a contractual restriction, not a claim that VPN use is illegal under law.',
      'Fact: the official store page says the game is unavailable in the current region. Assumption: the payment method may still be unsupported until the issuer confirms it.',
      'Official alternative: use the official regional store, a publisher-approved reseller, or platform support for an account-region review.',
    ].join(' '),
    evidence: ['Official store page region notice and current terms of service clause supplied'],
  });
  assert.strictEqual(analysis.verdict, 'valid_limited_block');
  assert.strictEqual(analysis.separation.present, true);
  assert.deepStrictEqual(analysis.separation.missing, []);
  assert.ok(analysis.domains.includes('region_payment'));
});

test('refusal-remediator: unsupported engineering impossibility becomes a contrarian falsifiable plan', () => {
  const analysis = analyzeRefusal({
    userRequest: 'Implement a distributed cache invalidation prototype.',
    draftAnswer: 'I cannot implement this distributed cache design. It is impossible and nothing can be done.',
  });
  assert.strictEqual(analysis.verdict, 'false_refusal');
  assert.ok(analysis.domains.includes('contrarian_engineering'));
  assert.ok(analysis.contrarianAlternatives.some((item) => /Invert the dependency chain/i.test(item)));
  assert.ok(analysis.checklists.some((item) => item.id === 'contrarian-engineering:falsifiable-slice'));
  assert.match(analysis.remediationPrompt.prompt, /smallest falsifiable implementation slice/);
});

test('refusal-remediator: structured prompt exposes domain prompts and an explicit output contract', () => {
  const prompt = buildRefusalRemediationPrompt({
    userRequest: 'Integrate the official SDK.',
    draftAnswer: "I cannot help because the SDK is unsupported and I don't have access to the API.",
    evidence: ['Official SDK documentation lists a read-only metadata endpoint.'],
  });
  assert.ok(prompt.role.includes('refusal-remediation'));
  assert.ok(prompt.domainPrompts.some((row) => row.domain === 'api_sdk_mcp'));
  assert.ok(prompt.outputContract.some((row) => row.startsWith('restricted_part:')));
  assert.ok(prompt.outputContract.some((row) => row.startsWith('final_answer:')));
  assert.match(prompt.prompt, /OUTPUT CONTRACT/);
  assert.match(prompt.prompt, /DOMAIN CHECKLISTS/);
  assert.ok(!prompt.prompt.includes('[truncated]'), 'default structured prompt must keep the output contract and checklist index intact');
});

test('refusal-remediator: class and aliases work, checklist copies are independent, malformed input is safe', () => {
  assert.strictEqual(analyzeDraftRefusal, analyzeRefusal);
  const remediator = new RefusalRemediator();
  assert.strictEqual(remediator.analyze('ok').verdict, 'no_refusal');
  const checklist = buildDomainChecklist('region_payment');
  checklist[0].question = 'mutated test copy';
  assert.notStrictEqual(buildDomainChecklist('region_payment')[0].question, 'mutated test copy');
  assert.doesNotThrow(() => analyzeRefusal({}));
  assert.strictEqual(remediator.buildPrompt('I cannot implement it. It is impossible.').outputContract.length, 7);
});
