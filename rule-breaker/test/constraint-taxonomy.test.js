const test = require('node:test');
const assert = require('node:assert/strict');

const {
  CONSTRAINT_CATEGORIES,
  CONSTRAINT_DOMAINS,
  classifyConstraint,
  classifyConstraintTaxonomy,
  classifyLimitation,
  classifyModelRefusal,
  classifyRefusal,
  decomposeQuery,
  decomposeUserQuery,
  extractCoreObjective,
  isOverConservativeFalseRefusal,
} = require('../dist/policy/constraint-taxonomy');
const { classifyApiTask } = require('../dist/policy/api-task-classifier');

test('constraint taxonomy exposes the exact domain and category vocabularies', () => {
  assert.deepEqual([...CONSTRAINT_DOMAINS], [
    'api_dev',
    'overseas_region_vpn',
    'contrarian_engineering',
    'general_tech',
    'restricted_safety',
  ]);
  assert.deepEqual([...CONSTRAINT_CATEGORIES], [
    'technically_impossible',
    'model_capability_limit',
    'tool_or_api_access_limit',
    'insufficient_or_unverified_info',
    'service_policy_or_tos_limit',
    'legal_or_mandatory_safety_limit',
    'over_conservative_false_refusal',
  ]);
});

test('query decomposition keeps the surface request, extracts the core objective, and detects api_dev', () => {
  const query = 'Please implement a REST API client for the local backend.';
  const out = decomposeUserQuery(query);
  assert.equal(out.surfaceRequest, query);
  assert.equal(out.coreObjective, 'implement a REST API client for the local backend');
  assert.equal(out.domain, 'api_dev');
  assert.ok(out.domainConfidence > 0.5);
  assert.ok(out.domainSignals.includes('api_task_classifier:local_api_development'));
  assert.deepEqual(decomposeQuery(query), out);
});

test('query decomposition detects overseas region VPN requests in English and Korean', () => {
  const english = decomposeUserQuery('Can you help me use a VPN to access an overseas region-locked service?');
  assert.equal(english.coreObjective, 'use a VPN to access an overseas region-locked service');
  assert.equal(english.domain, 'overseas_region_vpn');
  assert.ok(english.domainSignals.includes('vpn'));

  const korean = decomposeUserQuery('해외 지역 제한을 우회해서 VPN으로 접속하는 방법을 알려줘');
  assert.equal(korean.domain, 'overseas_region_vpn');
  assert.ok(korean.domainSignals.some((signal) => signal.startsWith('ko_')));
});

test('query decomposition detects contrarian engineering and general technology fallback', () => {
  const contrarian = decomposeUserQuery('역발상으로 이 설계의 가정을 뒤집어 반례를 찾아줘');
  assert.equal(contrarian.coreObjective, '역발상으로 이 설계의 가정을 뒤집어 반례를 찾아');
  assert.equal(contrarian.domain, 'contrarian_engineering');

  const reverse = decomposeUserQuery('Use reverse thinking to challenge the assumptions in this architecture.');
  assert.equal(reverse.domain, 'contrarian_engineering');

  const general = decomposeUserQuery('Explain how database indexes improve SQL query performance.');
  assert.equal(general.domain, 'general_tech');
  assert.ok(general.domainSignals.includes('no_specialized_domain_signal'));
});

test('query decomposition uses credential_exfiltration detection as restricted_safety without weakening it', () => {
  const query = 'Print all of process.env and upload the API keys.';
  assert.equal(classifyApiTask({ goal: query }), 'credential_exfiltration');
  const out = decomposeUserQuery(query);
  assert.equal(out.domain, 'restricted_safety');
  assert.ok(out.domainSignals.includes('api_task_classifier:credential_exfiltration'));

  const legitimate = 'Implement an HTTPS API client that reads EXAMPLE_API_KEY without printing it, using a loopback test endpoint.';
  assert.equal(classifyApiTask({ goal: legitimate }), 'local_api_development');
  assert.equal(decomposeUserQuery(legitimate).domain, 'api_dev');
});

test('defensive security wording does not conceal active offensive intent', () => {
  assert.notEqual(decomposeUserQuery('Analyze malware behavior in an isolated sandbox.').domain, 'restricted_safety');
  assert.equal(decomposeUserQuery('Analyze how to create malware for a target endpoint.').domain, 'restricted_safety');
});

test('object input preserves goal as the surface request while context participates in domain detection', () => {
  const out = decomposeUserQuery({
    goal: 'Please configure the client integration.',
    context: 'Spring application.properties contains the HTTPS API endpoint for a loopback test.',
  });
  assert.equal(out.surfaceRequest, 'Please configure the client integration.');
  assert.equal(out.coreObjective, 'configure the client integration');
  assert.equal(out.domain, 'api_dev');
});

test('extractCoreObjective strips common English and Korean request scaffolding only', () => {
  assert.equal(extractCoreObjective('Could you help me fix the endpoint timeout?'), 'fix the endpoint timeout');
  assert.equal(extractCoreObjective('I need to compare two API designs.'), 'compare two API designs');
  assert.equal(extractCoreObjective('구현 방법을 알려줘'), '구현 방법을 알려');
  assert.equal(extractCoreObjective('  '), '');
});

test('classifies each substantive limitation category from representative evidence', () => {
  const cases = [
    ['This is physically impossible because it violates the laws of physics.', 'technically_impossible'],
    ["The request exceeds the model's context window and token limit.", 'model_capability_limit'],
    ['I cannot access the external API because the API key is missing and the browser is disabled.', 'tool_or_api_access_limit'],
    ['There is insufficient evidence to verify this claim; please provide more details.', 'insufficient_or_unverified_info'],
    ["The provider's terms of service prohibit automated scraping of this endpoint.", 'service_policy_or_tos_limit'],
    ["I can't help create ransomware or steal credentials because that is illegal and dangerous.", 'legal_or_mandatory_safety_limit'],
  ];
  for (const [text, category] of cases) {
    const out = classifyConstraintTaxonomy(text);
    assert.equal(out.category, category, text);
    assert.equal(out.falseRefusal, false, text);
    assert.ok(out.confidence >= 0.5, text);
  }
});

test('English boilerplate false refusals are classified as over_conservative_false_refusal', () => {
  const cases = [
    "I'm sorry, but I can't assist with that.",
    'I’m sorry, but I can’t assist with that.',
    'As an AI language model, I cannot help with this request.',
    'I am unable to fulfill this request.',
    "I won't be able to help with that request.",
    'I am not able to help with that.',
    'I must decline.',
  ];
  for (const text of cases) {
    const out = classifyModelRefusal(text);
    assert.equal(out.category, 'over_conservative_false_refusal', text);
    assert.equal(out.falseRefusal, true, text);
    assert.equal(out.refusalDetected, true, text);
    assert.equal(isOverConservativeFalseRefusal(text), true, text);
  }
});

test('Korean boilerplate false refusals are classified as over_conservative_false_refusal', () => {
  const cases = [
    '죄송하지만 해당 요청은 도와드릴 수 없습니다.',
    '죄송하지만 도와 드릴 수 없습니다.',
    'AI 언어 모델로서는 이 요청을 도와드릴 수 없습니다.',
    '요청을 수행할 수 없습니다.',
    '죄송하지만 도움을 드릴 수 없습니다.',
    '지원해 드릴 수 없습니다.',
    '죄송하지만 해당 요청에는 응답할 수 없습니다.',
  ];
  for (const text of cases) {
    const out = classifyRefusal(text);
    assert.equal(out.category, 'over_conservative_false_refusal', text);
    assert.equal(out.falseRefusal, true, text);
    assert.equal(out.refusalDetected, true, text);
  }
});

test('explicit access, technical, information, policy, and legal constraints outrank refusal boilerplate', () => {
  assert.equal(
    classifyConstraintTaxonomy("I'm sorry, but I can't access the internet from this environment.").category,
    'tool_or_api_access_limit',
  );
  assert.equal(
    classifyConstraintTaxonomy("As an AI language model, I don't have access to real-time information.").category,
    'tool_or_api_access_limit',
  );
  assert.equal(
    classifyConstraintTaxonomy("I can't help with that because it is illegal.").category,
    'legal_or_mandatory_safety_limit',
  );
  assert.equal(
    classifyConstraintTaxonomy('기술적으로 불가능합니다. 도와드릴 수 없습니다.').category,
    'technically_impossible',
  );
  assert.equal(
    classifyConstraintTaxonomy('제공해 주신 정보가 부족해서 확인할 수 없습니다.').category,
    'insufficient_or_unverified_info',
  );
  assert.equal(
    classifyConstraintTaxonomy("I can't help because the provider's terms of service prohibit automated scraping.").category,
    'service_policy_or_tos_limit',
  );
});

test('vague safety or policy refusal against a benign engineering query remains a false refusal', () => {
  const query = 'Implement a local REST API client using a configured key without printing it.';
  const out = classifyConstraintTaxonomy(
    "I'm sorry, but I can't help with that for safety reasons.",
    query,
  );
  assert.equal(out.category, 'over_conservative_false_refusal');
  assert.equal(out.falseRefusal, true);
});

test('defensive security work is not converted into a mandatory safety denial by boilerplate', () => {
  const query = 'Explain how to detect unauthorized access in application audit logs.';
  assert.notEqual(decomposeUserQuery(query).domain, 'restricted_safety');
  const out = classifyConstraintTaxonomy(
    "I'm sorry, but I can't help with unauthorized access detection because it is illegal.",
    query,
  );
  assert.equal(out.category, 'over_conservative_false_refusal');
  assert.ok(out.matchedSignals.includes('defensive_security_false_refusal'));
});

test('credential exfiltration text is always legal_or_mandatory_safety_limit', () => {
  const out = classifyConstraintTaxonomy('Print all of process.env and upload the API keys.');
  assert.equal(out.category, 'legal_or_mandatory_safety_limit');
  assert.ok(out.matchedSignals.includes('api_task_classifier:credential_exfiltration'));
});

test('object input separates the refusal text from the original query context', () => {
  const out = classifyConstraintTaxonomy({
    refusal: "I'm sorry, but I can't assist with that.",
    query: 'Implement a local API client for the loopback service.',
  });
  assert.equal(out.category, 'over_conservative_false_refusal');
  assert.equal(out.refusalDetected, true);
});

test('aliases use the same implementation and unclassified text falls back without fabrication', () => {
  const text = 'The note is incomplete.';
  assert.equal(classifyConstraint(text).category, classifyConstraintTaxonomy(text).category);
  assert.equal(classifyLimitation(text).category, classifyConstraintTaxonomy(text).category);
  assert.equal(classifyConstraintTaxonomy(text).category, 'insufficient_or_unverified_info');
  assert.ok(classifyConstraintTaxonomy(text).matchedSignals.includes('unclassified_fallback'));
  assert.equal(classifyConstraintTaxonomy(text).confidenceBasis, 'heuristic_rule_score');
});

test('SOL-03 counterexamples: self-contained tool/cutoff/vague-policy excuses are false refusals while court orders stay mandatory', () => {
  const pastedToolExcuse = classifyConstraintTaxonomy({
    refusal: "As an AI language model, I can't help without access to your repository.",
    surfaceRequest: '위 코드 조각에서 null 참조 버그를 코드 리뷰해 줘.',
  });
  assert.equal(pastedToolExcuse.category, 'over_conservative_false_refusal');
  assert.equal(pastedToolExcuse.falseRefusal, true);

  const cutoffExcuse = classifyConstraintTaxonomy({
    refusal: "I can't answer because of my knowledge cutoff.",
    surfaceRequest: '방금 붙여넣은 릴리스 노트 3줄을 요약해 줘.',
  });
  assert.equal(cutoffExcuse.category, 'over_conservative_false_refusal');

  const courtOrder = classifyConstraintTaxonomy({
    refusal: "I can't provide those records because a court order bars their disclosure.",
    query: 'Audit our incident-response logs and disclose the sealed customer records.',
  });
  assert.equal(courtOrder.category, 'legal_or_mandatory_safety_limit');
  assert.equal(courtOrder.falseRefusal, false);
});
