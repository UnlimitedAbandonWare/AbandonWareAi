'use strict';

const assert = require('node:assert/strict');
const { test } = require('node:test');
const { G2_LAYOUT, paginate } = require('../main/resources/static/assets/g2-display/g2-core.js');

for (const [label, newline] of [['LF', '\n'], ['CR', '\r'], ['CRLF', '\r\n']]) {
  test(`a full G2 line followed by ${label} stays on the same page`, () => {
    const input = 'x'.repeat(G2_LAYOUT.maxUnitsPerLine) + newline + 'y';
    assert.deepEqual(paginate(input), [input]);
  });
}

test('intentional blank CR lines still consume the available rows', () => {
  const input = 'x' + '\r'.repeat(G2_LAYOUT.maxLinesPerPage) + 'y';
  const pages = paginate(input);
  assert.equal(pages.length, 2);
  assert.equal(pages.join(''), input);
});
