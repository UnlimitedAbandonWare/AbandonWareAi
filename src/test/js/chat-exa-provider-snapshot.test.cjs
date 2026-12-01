const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

const source = readFileSync(join(__dirname, '../../../main/resources/static/js/chat.js'), 'utf8');

test('trace diagnostics render Exa and Brave provider snapshots and ignore unknown providers', () => {
  const labelSource = source.match(/^function appendTraceSignalLabel\([^\n]*\{[\s\S]*?^}/m)?.[0];
  const renderSource = source.match(/^const renderTraceSignalDetail = [^\n]*\{[\s\S]*?^};/m)?.[0];
  assert.ok(labelSource && renderSource, 'chat.js must define the trace diagnostic renderer and label helper');

  const assistant = {};
  const context = {
    document: {
      createElement() {
        return {
          dataset: {},
          children: [],
          appendChild(child) { this.children.push(child); },
          replaceChildren(...children) { this.children = children; },
        };
      },
    },
    shouldSuppressMessageDiagnostics: () => false,
    markChatDiagnosticNode: () => {},
    safeDebugCockpitDetail: String,
    window: { AwxChatTraceUi: {
      upsertDiagnostic(target, category, detail) {
        assert.equal(target, assistant);
        assert.equal(category, 'trace');
        return detail;
      },
    } },
    assistant,
    pipeline: { agentWebSearch: { providers: [
      { provider: 'exa', outcome: 'SUCCESS', returnedCount: 2 },
      { provider: 'brave', outcome: 'EMPTY', returnedCount: 0 },
      { provider: 'unknown', outcome: 'SUCCESS', returnedCount: 99 },
    ] } },
  };

  const detail = vm.runInNewContext(
    `${labelSource}\n${renderSource}\nrenderTraceSignalDetail({}, pipeline, assistant)`, context,
  );
  assert.deepEqual(detail.children.map(row => row.children.map(cell => cell.textContent)), [
    ['exa status:', ' SUCCESS'],
    ['exa results:', ' 2'],
    ['brave status:', ' EMPTY'],
    ['brave results:', ' 0'],
  ]);
});
