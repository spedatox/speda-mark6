// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later
const { test } = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const ts = require('typescript')

const mod = { exports: {} }
new Function('exports', 'require', ts.transpileModule(fs.readFileSync(path.join(__dirname, '../src/renderer/src/lib/iacon.ts'), 'utf8'), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
}).outputText)(mod.exports, () => ({ authHeaders: (c, extra) => ({ 'X-API-Key': c.apiKey, ...extra }) }))
const { findRecords, bankRecords, isOverdue, recordDate, layoutMap, mapLabels, iaconApi, RecordChanged, MAP_RADIUS } = mod.exports

const record = (record_id, bank, title, more = {}) => ({ record_id, bank, title, text: '', content: '', aliases: [], related: [], date: null, until: null, review_on: null, updated_at: '2026-12-01T00:00:00Z', version: 3, ...more })
// The same memory as SPEDA Go's IaconTest.kt, so both apps find, order and draw it alike.
const mert = record('a1', 'person', 'Işıl Çınar', { aliases: ['Hocam'], related: [{ record_id: 'b1' }, { record_id: 'b2' }] })
const camp = record('b1', 'event', 'Yaz kampı', { text: 'Işıl Çınar ile gidildi.', date: '2026-08-01', related: [{ record_id: 'a1' }] })
const exam = record('b2', 'event', 'Final', { date: '2026-12-20', related: [{ record_id: 'a1' }] })
const late = record('c1', 'open', 'Kargo', { review_on: '2026-12-30' })
const soon = record('c2', 'open', 'Rapor', { review_on: '2027-01-04' })
const board = { banks: [{ id: 'person', count: 1 }, { id: 'place', count: 0 }, { id: 'event', count: 2 }, { id: 'open', count: 2 }], records: [camp, exam, soon, mert, late], chapters: [] }
const ids = rows => rows.map(r => r.record_id)

test('search ignores case and accents, and names come before mentions', () => {
  assert.deepEqual(ids(findRecords(board.records, 'isil CINAR')), ['a1', 'b1'])
  assert.deepEqual(ids(findRecords(board.records, 'hocam')), ['a1'])
  assert.deepEqual(ids(findRecords(board.records, '  ')), [])
})

test('open items come by when they need a look, events newest first', () => {
  assert.deepEqual(ids(bankRecords(board, 'open')), ['c1', 'c2'])
  assert.deepEqual(ids(bankRecords(board, 'event')), ['b2', 'b1'])
  assert.deepEqual([late, soon, exam].map(r => isOverdue(r, '2027-01-01')), [true, false, false])
})

test('dates read as dates', () => {
  assert.equal(recordDate({ date: '2026-08-01', until: '2026-08-05' }, 'en'), '1 Aug 2026 – 5 Aug 2026')
  assert.equal(recordDate({ date: '2026-08-01', until: null }, 'tr'), '1 Ağu 2026')
  assert.equal(recordDate({ date: null, until: null }, 'tr'), '')
})

test('the map holds every record once, in its own sector, and never moves', () => {
  const { points, sectors } = layoutMap(board)
  assert.deepEqual(sectors.map(s => s.id), ['person', 'event', 'open'])
  assert.equal(new Set(points.map(p => p.record.record_id)).size, 5)
  for (const p of points) {
    assert.ok(Math.hypot(p.x, p.y) < MAP_RADIUS)
    const s = sectors.find(x => x.id === p.record.bank)
    let angle = Math.atan2(p.y, p.x); while (angle < s.from) angle += Math.PI * 2
    assert.ok(angle >= s.from && angle <= s.to)
  }
  assert.deepEqual(layoutMap(board), { points, sectors })
  const isil = points.find(p => p.record === mert)
  assert.deepEqual([isil.x, isil.y].map(n => +n.toFixed(2)), [246.77, -149.35])
  assert.deepEqual(ids(mapLabels(points).map(p => p.record)), ['a1'])
})

test('an edit names the version it was made on, and a newer one is not overwritten', async () => {
  const calls = []
  let status = 200
  global.fetch = async (url, init) => { calls.push([init.method, url, init.body && JSON.parse(init.body)]); return { ok: status === 200, status, json: async () => ({}) } }
  const config = { apiBase: 'http://x', apiKey: 'k' }
  await iaconApi.save(config, mert, { title: 'Işıl', text: 'Hoca.', aliases: [] })
  assert.deepEqual(calls, [['PUT', 'http://x/memory/records/a1', { expected_version: 3, title: 'Işıl', text: 'Hoca.', aliases: [] }]])
  status = 409
  await assert.rejects(iaconApi.save(config, mert, { title: 'x', text: 'y' }), RecordChanged)
})
