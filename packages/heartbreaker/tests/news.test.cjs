// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later
process.env.TZ = 'Europe/Istanbul'
const { test } = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const ts = require('typescript')

const file = path.join(__dirname, '../src/renderer/src/lib/news.ts')
const mod = { exports: {} }
new Function('exports', 'require', ts.transpileModule(fs.readFileSync(file, 'utf8'), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
}).outputText)(mod.exports, (name) => (name === './api' ? { authHeaders: (c, extra) => ({ 'X-API-Key': c.apiKey, ...extra }) } : {}))
const { newsApi, newsTime, newsScript, newsQuestion } = mod.exports
const now = new Date('2026-12-27T15:00:00+03:00')

// The same cases as SPEDA Go's NewsDeskTest.kt, so both apps say a time the same way.
test('times read the way a person says them', () => {
  assert.equal(newsTime('2026-12-27T04:00:00+00:00', 'tr', now), 'bugün 07.00')
  assert.equal(newsTime('2026-12-26T14:30:00+00:00', 'tr', now), 'dün 17.30')
  assert.equal(newsTime('2026-12-25T08:11:00+00:00', 'tr', now), 'cuma 11.11')
  assert.equal(newsTime('2026-12-25T08:11:00+00:00', 'en', now), 'Friday 11:11')
  assert.equal(newsTime('2026-12-01T09:00:00+00:00', 'en', now), '1 December 12:00')
  assert.equal(newsTime('2026-12-26T23:30:00+00:00', 'en', now), 'today 02:30')
})

const story = { take: 'Take.', sub: 'Why.', headline: 'Head', say: 'Say.', muted: false,
  sources: [{ outlet: 'NTV', url: 'https://n.test' }, { outlet: 'Star', url: null }] }

test('Friday reads the page without the muted stories', () => {
  assert.equal(newsScript({ stories: [story, { ...story, take: 'Next.', sub: '' }, { ...story, muted: true }] }), 'Take. Why.\n\nNext. Say.')
})

test('a question carries the story it is about', () => {
  assert.equal(newsQuestion(' Is it true? ', story), 'Is it true?\n\nHead\nTake.\nNTV: https://n.test')
})

test('muting, unfollowing and paging ask for exactly that', async () => {
  const calls = []
  global.fetch = async (url, init) => { calls.push([init.method, url, init.body]); return { ok: calls.length < 4, status: 500, json: async () => ({}) } }
  const config = { apiBase: 'http://x', apiKey: 'k' }
  await newsApi.mark(config, 4, 1, true)
  await newsApi.drop(config, 9)
  await newsApi.headlines(config, 120)
  await assert.rejects(newsApi.desk(config), /500/)
  assert.deepEqual(calls.slice(0, 3), [
    ['POST', 'http://x/news/topics', '{"edition_id":4,"story_id":1,"muted":true}'],
    ['DELETE', 'http://x/news/topics/9', undefined],
    ['GET', 'http://x/news/items?since_hours=48&limit=60&before_id=120', undefined],
  ])
})
