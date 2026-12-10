// The desktop half of the @mention parity contract: SPEDA Go's AgentMentionsTest
// reads the same fixture, so both clients recognise, offer and place mentions
// identically.
const test = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const ts = require('typescript')

const root = path.join(__dirname, '../src/renderer/src')
const cache = new Map()
function load(file) {
  const resolved = path.resolve(root, file)
  if (cache.has(resolved)) return cache.get(resolved)
  const exports = {}; cache.set(resolved, exports)
  const source = ts.transpileModule(fs.readFileSync(resolved, 'utf8'), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.ReactJSX },
  }).outputText
  const localRequire = name => {
    if (!name.startsWith('.')) return require(name)
    const base = path.resolve(path.dirname(resolved), name)
    return load(path.relative(root, fs.existsSync(base + '.tsx') ? base + '.tsx' : base + '.ts'))
  }
  new Function('exports', 'require', source)(exports, localRequire)
  return exports
}
const { mentionQueryAt, mentionChoices, findAgentMentions } = load('lib/agentMentions.ts')
const fixture = JSON.parse(fs.readFileSync(path.join(__dirname, '../../speda-go/app/src/test/resources/fixtures/agent_mentions_v1.json'), 'utf8'))
// Values made in the transpiled module's realm are re-made here, so deepEqual
// compares contents rather than prototypes.
const plain = value => JSON.parse(JSON.stringify(value))

for (const c of fixture.queries) {
  test(`agent_mentions_v1 query: ${JSON.stringify(c.text)} @${c.start}-${c.end}`, () => {
    assert.deepEqual(plain(mentionQueryAt(c.text, c.start, c.end)), c.expect)
  })
}
for (const c of fixture.choices) {
  test(`agent_mentions_v1 choices: ${JSON.stringify(c.query)} in ${JSON.stringify(c.members)}`, () => {
    assert.deepEqual(plain(mentionChoices(c.query, c.members ?? undefined)), c.expect)
  })
}
for (const c of fixture.mentions) {
  test(`agent_mentions_v1 mentions: ${JSON.stringify(c.text)}`, () => {
    assert.deepEqual(plain(findAgentMentions(c.text)), c.expect)
  })
}
