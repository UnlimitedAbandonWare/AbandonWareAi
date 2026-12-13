// node --test test/korean-voice-normalizer.test.js
// Loads the TypeScript source through in-memory transpilation so this focused test does not rewrite dist/.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const ts = require('typescript');

function withTypeScriptRequire(callback) {
  const previous = require.extensions['.ts'];
  require.extensions['.ts'] = function compileTypeScript(module, filename) {
    const source = fs.readFileSync(filename, 'utf8');
    const output = ts.transpileModule(source, {
      compilerOptions: {
        module: ts.ModuleKind.CommonJS,
        target: ts.ScriptTarget.ES2022,
        esModuleInterop: true,
      },
      fileName: path.basename(filename),
    }).outputText;
    module._compile(output, filename);
  };
  try {
    return callback();
  } finally {
    if (previous) require.extensions['.ts'] = previous;
    else delete require.extensions['.ts'];
  }
}

const { KoreanVoiceNormalizer, inferModelPreferenceWithNegation } = withTypeScriptRequire(() => (
  require('../src/reasoning/korean-voice-normalizer.ts')
));

test('strips Korean speech fillers and duplicate adjacent stutter tokens', () => {
  const result = KoreanVoiceNormalizer.normalize('음... 어... 포트 포트 18180 열어줘');
  assert.equal(result.repairedText, '포트 18180 열어줘');
  assert.deepEqual(result.repairs, []);
});

test('collapses comma-separated repeated stutter tokens without duplicating the command', () => {
  const result = KoreanVoiceNormalizer.normalize('그, 그 래그 래그 설명해줘');
  assert.equal(result.repairedText, '그 RAG 설명해줘');
});

test('maps phonetic Korean ASR tech terms to canonical product names with particles intact', () => {
  const cases = [
    ['래그 사용해줘', 'RAG 사용해줘'],
    ['그래프래그로 검색해줘', 'GraphRAG로 검색해줘'],
    ['엠씨피 서버 연결해줘', 'MCP 서버 연결해줘'],
    ['오어스 로그인 확인해줘', 'OAuth 로그인 확인해줘'],
    ['랭체인포제이를 써줘', 'LangChain4j를 써줘'],
    ['웹소켓으로 보내줘', 'WebSocket으로 보내줘'],
  ];
  for (const [input, expected] of cases) {
    assert.equal(KoreanVoiceNormalizer.normalize(input).repairedText, expected, input);
  }
});

test('does not alter URLs or fenced and inline code while normalizing surrounding speech', () => {
  const fenced = '```ts\nconst x = "음... 래그 래그";\n```';
  const inline = '`래그 래그 음...`';
  const url = 'https://example.com/래그/그-그?q=음...';
  const input = `음... 래그 말고 그래프래그로\n${fenced}\n${inline}\n${url}`;
  const result = KoreanVoiceNormalizer.normalize(input);
  assert.ok(result.repairedText.includes(fenced));
  assert.ok(result.repairedText.includes(inline));
  assert.ok(result.repairedText.includes(url));
  assert.ok(result.repairedText.startsWith('GraphRAG로'));
});

test('detects numeric A 아니 B self-repair and keeps only the corrected port', () => {
  const result = KoreanVoiceNormalizer.normalize('포트 18180 아니 18290으로');
  assert.equal(result.repairedText, '포트 18290으로');
  assert.deepEqual(result.repairs, [{ superseded: '18180', active: '18290' }]);
});

test('detects 래그 말고 그래프래그로 self-repair before canonical term mapping', () => {
  const result = KoreanVoiceNormalizer.normalize('래그 말고 그래프래그로');
  assert.equal(result.repairedText, 'GraphRAG로');
  assert.deepEqual(result.repairs, [{ superseded: 'RAG', active: 'GraphRAG' }]);
});

test('detects A가 아니라 B self-repair without retaining the superseded term', () => {
  const result = KoreanVoiceNormalizer.normalize('RAG가 아니라 GraphRAG를 써줘');
  assert.equal(result.repairedText, 'GraphRAG를 써줘');
  assert.deepEqual(result.repairs, [{ superseded: 'RAG', active: 'GraphRAG' }]);
});

test('detects 잠깐 A 취소하고 B self-repair', () => {
  const result = KoreanVoiceNormalizer.normalize('잠깐 18180 취소하고 18290으로');
  assert.equal(result.repairedText, '18290으로');
  assert.deepEqual(result.repairs, [{ superseded: '18180', active: '18290' }]);
});

test('negative use-plus-말고 removes the rejected local model phrase rather than the verb', () => {
  const result = KoreanVoiceNormalizer.normalize('로컬 모델만 쓰지 말고 고성능 모델 써줘');
  assert.equal(result.repairedText, '고성능 모델 써줘');
  assert.deepEqual(result.repairs, [{ superseded: '로컬 모델', active: '고성능 모델' }]);
});

test('can detect multiple independent mid-utterance repairs in one utterance', () => {
  const result = KoreanVoiceNormalizer.normalize('포트 18180 아니 18290으로 그리고 래그 말고 그래프래그로');
  assert.equal(result.repairedText, '포트 18290으로 그리고 GraphRAG로');
  assert.deepEqual(result.repairs, [
    { superseded: '18180', active: '18290' },
    { superseded: 'RAG', active: 'GraphRAG' },
  ]);
});

test('inferModelPreferenceWithNegation returns high for the required negated local-model utterance', () => {
  assert.equal(inferModelPreferenceWithNegation('로컬 모델만 쓰지 말고 고성능 모델 써줘'), 'high');
});

test('inferModelPreferenceWithNegation honors the reverse negation and never confuses it with high', () => {
  assert.equal(inferModelPreferenceWithNegation('고성능 모델은 쓰지 말고 로컬 모델 써줘'), 'local');
});

test('inferModelPreferenceWithNegation keeps affirmative local, hybrid, high, and default auto distinct', () => {
  assert.equal(inferModelPreferenceWithNegation('로컬 모델만 써줘'), 'local');
  assert.equal(inferModelPreferenceWithNegation('로컬과 고성능 모델을 같이 써줘'), 'hybrid');
  assert.equal(inferModelPreferenceWithNegation('고성능 모델 써줘'), 'high');
  assert.equal(inferModelPreferenceWithNegation('포트 18290으로 열어줘'), 'auto');
});

test('topic mentions of local models or local dev environment stay auto and never force localOnly lock', () => {
  assert.equal(
    inferModelPreferenceWithNegation(
      '로컬 소형 모델이 복잡한 질문에 계속 보수적으로 불가능하다고 답하는 문제가 반복됩니다. 전제를 뒤집는 역발상 해결책을 제시해 주세요.',
    ),
    'auto',
  );
  assert.equal(
    inferModelPreferenceWithNegation('Windows 로컬 개발 중 포트 18290 좀비 프로세스를 안전하게 재기동하는 방법 알려줘.'),
    'auto',
  );
});
