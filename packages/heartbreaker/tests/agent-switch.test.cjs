// SPDX-License-Identifier: AGPL-3.0-or-later
const { test } = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const ts = require('typescript')
const React = require('react')
const { act, create } = require('react-test-renderer')

globalThis.IS_REACT_ACT_ENVIRONMENT = true
const file = path.join(__dirname, '../src/renderer/src/lib/useProjectNavigation.ts')
const code = ts.transpileModule(fs.readFileSync(file, 'utf8'), { compilerOptions: { module: 'commonjs', target: 'es2022' } }).outputText
let chat
const mod = { exports: {} }
new Function('require', 'module', 'exports', code)((id) => id === '../store/chat' ? { useChatContext: () => chat }
  : id === './api' ? { fetchProjects: async () => [] } : require(id), mod, mod.exports)

const configFor = (agentId) => ({ apiBase: 'http://igor', apiKey: 'k', agentId })
const sessions = { speda: [{ id: 1 }], ultron: [{ id: 2 }] }

test('a restart reopens the last chat; choosing an agent opens the welcome screen', async () => {
  const saved = new Map([['speda', 1], ['ultron', 2]].map(([agent, sessionId]) => [`speda-project-navigation:http://igor:${agent}`, JSON.stringify({ sessionId, projectId: null })]))
  globalThis.localStorage = { getItem: (k) => saved.get(k) ?? null, setItem: (k, v) => saved.set(k, v) }
  const opened = []
  const Deck = ({ agent }) => { mod.exports.useProjectNavigation(configFor(agent), async (id) => { opened.push(id) }); return null }
  let deck
  const show = async (agent) => {
    const state = { config: configFor(agent), viewEpoch: 1, activeSessionId: null, activeProjectId: null }
    chat = { dispatch() {}, state: { ...state, sessions: [], sessionsLoaded: false } }
    await act(async () => { deck ? deck.update(React.createElement(Deck, { agent })) : deck = create(React.createElement(Deck, { agent })) })
    chat = { dispatch() {}, state: { ...state, sessions: sessions[agent], sessionsLoaded: true } }
    await act(async () => { deck.update(React.createElement(Deck, { agent })) })
  }
  await show('speda')
  assert.deepEqual(opened, [1], 'launch')
  await show('ultron')
  await show('speda')
  assert.deepEqual(opened, [1], 'switching agents')
  assert.equal(JSON.parse(saved.get('speda-project-navigation:http://igor:ultron')).sessionId, null)
})
