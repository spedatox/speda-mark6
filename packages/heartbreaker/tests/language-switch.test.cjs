// SPDX-License-Identifier: AGPL-3.0-or-later
const { test } = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const ts = require('typescript')

/** A backend that, like the real one, refuses a save made against an old revision. */
function load(file, { refuse = 0 } = {}) {
  const server = { revision: 47, language: 'en', saves: 0, refuse }
  const wait = () => new Promise(resolve => setTimeout(resolve, 5))
  const api = {
    getConfigSnapshot: async () => { await wait(); const { revision } = server; await wait(); return { revision } },
    saveConfig: async (_config, values, revision) => {
      await wait()
      if (server.refuse-- > 0 || revision !== server.revision) throw new Error('Configuration changed')
      server.revision++; server.saves++; server.language = values.agent_language
    },
  }
  const code = ts.transpileModule(fs.readFileSync(file, 'utf8'), { compilerOptions: { module: 'commonjs', target: 'es2022' } }).outputText
  const mod = { exports: {} }
  new Function('require', 'module', 'exports', code)(id => id === './api' ? api : id === '../store/settings' ? {} : require(id), mod, mod.exports)
  return { server, save: mod.exports.saveReplyLanguage }
}

for (const app of ['heartbreaker', 'striker']) {
  const file = path.join(__dirname, `../../${app}/src/renderer/src/lib/language.ts`)
  test(`${app}: a quick switch to Turkish and back leaves the agents on English`, async () => {
    for (const gap of [0, 7, 12]) {
      const { server, save } = load(file)
      const first = save({}, 'tr')
      await new Promise(resolve => setTimeout(resolve, gap))
      await Promise.all([first, save({}, 'en')])
      assert.equal(server.language, 'en', `gap ${gap}`)
    }
  })
  test(`${app}: a save refused by another device's change is retried`, async () => {
    const { server, save } = load(file, { refuse: 1 })
    await save({}, 'tr')
    assert.equal(server.language, 'tr')
    assert.equal(server.saves, 1)
  })
}
