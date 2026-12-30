// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later
const { test } = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const ts = require('typescript')

const mod = { exports: {} }
new Function('exports', ts.transpileModule(fs.readFileSync(path.join(__dirname, '../src/renderer/src/lib/transcriptSync.ts'), 'utf8'), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
}).outputText)(mod.exports)
const { transcriptChanged } = mod.exports
const msg = (id, extra = {}) => ({ id, role: 'user', content: '', tools: [], isStreaming: false, isError: false, ...extra })

// The same cases as SPEDA Go's TranscriptSyncTest.kt.
test('a turn streamed here is not a change', () => {
  const shown = [msg('k3x', { serverMessageId: 1 }), msg('coord:s', { serverMessageId: 2 }), msg('coord:w', { isWorkerAnchor: true })]
  assert.equal(transcriptChanged(shown, [msg('1'), msg('2'), msg('room:r:4', { roomNotice: {} })]), false)
})
test('a turn made on another device is a change', () => {
  assert.equal(transcriptChanged([msg('1'), msg('2')], [msg('1'), msg('2'), msg('3'), msg('4')]), true)
})
test('a turn missed before our own is still a change', () => {
  assert.equal(transcriptChanged([msg('1'), msg('k3x', { serverMessageId: 5 })], [msg('1'), msg('3'), msg('5')]), true)
})
test('an answer regenerated on another device is a change', () => {
  assert.equal(transcriptChanged([msg('1'), msg('2')], [msg('1'), msg('3')]), true)
})
test('an unsent prompt is never replaced', () => {
  assert.equal(transcriptChanged([msg('1'), msg('k3x', { unsent: true })], [msg('1'), msg('2')]), false)
})
