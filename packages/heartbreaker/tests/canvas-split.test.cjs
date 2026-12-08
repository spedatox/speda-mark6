// SPDX-License-Identifier: AGPL-3.0-or-later
// The desktop half of the canvas parity contract. SPEDA Go's CanvasSplitTest
// reads the same fixture, so the two boards cut every reply identically.
// Regenerate with packages/heartbreaker/scripts/gen-canvas-fixture.cjs.
const { test } = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const vm = require('node:vm')
const ts = require('typescript')
const exportsObject = {}
const source = fs.readFileSync(path.join(__dirname, '../src/renderer/src/lib/voicePanels.ts'), 'utf8')
vm.runInNewContext(ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText, { exports: exportsObject })
const { splitPanels, captionOf, renderable } = exportsObject
const fixture = JSON.parse(fs.readFileSync(path.join(__dirname, '../../speda-go/app/src/test/resources/fixtures/canvas_v1.json'), 'utf8'))

for (const c of fixture.cases) {
  test(`canvas_v1: ${c.name}`, () => {
    const visible = renderable(c.text, c.streaming)
    const panels = splitPanels(visible).map(({ id, kind, title, source }) => ({ id, kind, title, source }))
    // Round-trip out of the vm realm: its arrays have a different prototype, so
    // deepStrictEqual would fail even an empty board against an empty board.
    assert.deepEqual(JSON.parse(JSON.stringify(panels)), c.panels)
    assert.equal(captionOf(visible), c.caption)
  })
}

test('canvas_v1 covers the content the old phone splitter dropped', () => {
  const kinds = fixture.cases.flatMap(c => c.panels.map(p => p.kind))
  for (const kind of ['math', 'table', 'widget', 'stat', 'card', 'timeline', 'quote', 'artifact', 'code', 'chart']) {
    assert.ok(kinds.includes(kind), `fixture has a ${kind} window`)
  }
})
