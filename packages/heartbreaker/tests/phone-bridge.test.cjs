// The phone states the server names (app/services/device_bridge.py phone_state)
// must reach the owner in their own language, and must not outlive the wait.
const test = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const ts = require('typescript')
const root = path.join(__dirname, '../src/renderer/src')
const load = (file, globals = {}) => {
  const exports = {}
  const source = ts.transpileModule(fs.readFileSync(path.join(root, file), 'utf8'), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
  }).outputText
  new Function('exports', 'require', ...Object.keys(globals), source)(exports, name => name.startsWith('.') ? {} : require(name), ...Object.values(globals))
  return exports
}
const { foldRoomMessages, liveStatus } = load('lib/roomFold.ts')
const en = load('lib/i18n/en.ts').default, tr = load('lib/i18n/tr.ts').default
const event = (sequence, kind, payload = {}) => ({ schema_version: 1, room_id: 'room', sequence, run_id: 'run',
  step_id: 'step', speaker: 'orion', kind, payload, created_at: '2026-12-24T09:00:00Z' })
const play = events => events.reduce((rows, item) => foldRoomMessages(rows, item, '', 1), [])
const STATES = ['waiting', 'push_failed', 'done', 'declined', 'unanswered', 'missed', 'not_reached', 'withdrawn', 'timed_out', 'failed', 'unknown']

test('every phone state is written in both languages', () => {
  for (const dict of [en, tr]) assert.deepEqual(Object.keys(dict.phoneBridge.states).sort(), [...STATES].sort())
})

// Statuses and verdicts of app/services/calls.py. SPEDA Go's CallLogTest holds the same lists.
const CALLS = ['waiting', 'checking', 'seen', 'dropped', 'ringing', 'answered', 'declined', 'missed', 'busy', 'not_reached', 'unknown', 'failed', 'feedback']
test('every call outcome and verdict is written in both languages, and verdicts reach the server', async () => {
  for (const dict of [en, tr]) {
    assert.deepEqual(Object.keys(dict.agentCalls.statuses).sort(), [...CALLS].sort())
    assert.deepEqual(Object.keys(dict.agentCalls.reactions).sort(), ['unwanted', 'wanted'])
  }
  const sent = []
  const api = load('lib/api.ts', { fetch: async (url, init) => { sent.push([init.method ?? 'GET', url, init.body]); return { ok: true, json: async () => ({ rules: [], calls: [] }) } } })
  const config = { apiBase: 'http://backend.invalid', apiKey: 'test', agentId: 'speda' }
  await api.getCalls(config); await api.endCallRule(config, 'r1'); await api.reactToCall(config, 'c1', 'unwanted')
  assert.deepEqual(sent, [['GET', 'http://backend.invalid/calls', undefined], ['DELETE', 'http://backend.invalid/calls/rules/r1', undefined],
    ['POST', 'http://backend.invalid/calls/c1/reaction', '{"reaction":"unwanted"}']])
})

test('a turn waiting on the phone says so, then clears when it resumes', () => {
  const waiting = [event(1, 'speaker_started'), event(2, 'step_waiting', { status: 'Waiting for the phone.', phone: 'waiting' })]
  assert.equal(liveStatus(play(waiting)[0], tr.phoneBridge.states), 'Telefonunuz bekleniyor')
  const declined = [...waiting, event(3, 'operation_finished', { status: 'failed', phone: 'declined' })]
  assert.equal(liveStatus(play(declined)[0], en.phoneBridge.states), 'Declined on your phone')
  assert.equal(liveStatus(play([...declined, event(4, 'step_resumed')])[0], en.phoneBridge.states), undefined)
  // Joining mid-wait has no speaker_started to build on.
  assert.equal(play([waiting[1]])[0].phone, 'waiting')
})

test('server commands and phone states this build does not know keep the server text', () => {
  const server = play([event(1, 'speaker_started'), event(2, 'step_waiting', { status: 'The next server check is running.' })])
  assert.equal(liveStatus(server[0], en.phoneBridge.states), 'The next server check is running.')
  for (const phone of ['something_new', 'constructor'])
    assert.equal(liveStatus({ status: 'Server text', phone }, en.phoneBridge.states), 'Server text')
  const progressed = play([event(1, 'speaker_started'), event(2, 'step_waiting', { phone: 'waiting' }), event(3, 'progress', { text: 'Checking.' })])
  assert.equal(liveStatus(progressed[0], en.phoneBridge.states), 'Checking.')
})

test('a refusal carries the server reason and removed phones are not listed', async () => {
  const calls = []
  let reply = { ok: false, status: 409, json: async () => ({ code: 'push_required', detail: 'This phone has no push registration.' }) }
  const api = load('lib/api.ts', { fetch: async (url, init) => { calls.push([init?.method ?? 'GET', url]); return reply } })
  const config = { apiBase: 'http://backend.invalid', apiKey: 'test', agentId: 'speda' }
  await assert.rejects(api.setPhoneEnabled(config, 'e1', true), /no push registration/)
  reply = { ok: true, json: async () => ({ enrollments: [{ id: 'old', revoked: true }, { id: 'e1', revoked: false }] }) }
  assert.deepEqual((await api.getPhones(config)).map(phone => phone.id), ['e1'])
  await api.resolvePhoneCommand(config, 'e1', 'op')
  assert.deepEqual(calls.at(-1), ['POST', 'http://backend.invalid/device-bridge/enrollments/e1/commands/op/resolve'])
})
