// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later
const { test } = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const ts = require('typescript')

const mod = { exports: {} }
new Function('exports', ts.transpileModule(fs.readFileSync(path.join(__dirname, '../src/renderer/src/lib/replyQuote.ts'), 'utf8'), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
}).outputText)(mod.exports)
const { withQuotes, readQuotes } = mod.exports

// The same cases as SPEDA Go's ReplyQuoteTest.kt.
test('a quoted story becomes parts, apart from the question', () => {
  const sent = withQuotes(['**Head**\nTake.\n[NTV](https://n.test/a), [Star](https://s.test)', 'plain'], 'Is it?\n\n> mine')
  const read = readQuotes(sent)
  assert.deepEqual(read.quotes, [
    [[{ text: 'Head', bold: true }], [{ text: 'Take.' }],
      [{ text: 'NTV', url: 'https://n.test/a' }, { text: ', ' }, { text: 'Star', url: 'https://s.test' }]],
    [[{ text: 'plain' }]],
  ])
  assert.equal(read.text, 'Is it?\n\n> mine')
  assert.equal(read.prefix + read.text, sent)
})

test('ordinary messages and unsafe links stay as typed', () => {
  assert.deepEqual(readQuotes('> **not** a quote'), { quotes: [], text: '> **not** a quote', prefix: '' })
  assert.equal(withQuotes([], 'hi'), 'hi')
  assert.deepEqual(readQuotes(withQuotes(['[x](javascript:alert)'], 'q')).quotes, [[[{ text: '[x](javascript:alert)' }]]])
})
