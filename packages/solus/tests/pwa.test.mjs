import test from 'node:test'
import assert from 'node:assert/strict'
import { existsSync } from 'node:fs'
import { manifests } from '../pwa/manifest.js'
import { launchAction } from '../src/launch.js'
import { createAPI } from '../src/api.js'

const store = () => { const map = new Map(); return {map, getItem: k => map.get(k) ?? null, setItem: (k, v) => map.set(k, v), removeItem: k => map.delete(k)} }
const reply = (body, status = 200) => ({ok: status < 400, status, json: async () => body})

test('both manifests describe one app and every picture they name exists', () => {
  const paths = []
  const all = manifests(path => { paths.push(path); return '/solus/assets/' + path.split('/').at(-1) })
  const [en, tr] = [all['manifest.webmanifest'], all['manifest.tr.webmanifest']]
  for (const key of ['id', 'name', 'start_url', 'scope', 'display', 'icons']) assert.deepEqual(en[key], tr[key])
  assert.notEqual(en.description, tr.description)
  for (const path of paths) assert.ok(existsSync(new URL('../pwa/' + path, import.meta.url)), path)
  for (const shortcut of [...en.shortcuts, ...tr.shortcuts]) assert.ok(launchAction(shortcut.url), shortcut.url)
})

test('launch links open known screens only', () => {
  assert.deepEqual(launchAction('/solus/?action=spend'), {page: 'Transactions', mode: 'out', shared: false})
  assert.equal(launchAction('/solus/?action=import&shared=1').shared, true)
  for (const url of ['/solus/', '/solus/?action=constructor', '/solus/?action=delete', 'http://[']) assert.equal(launchAction(url), null)
})

test('an unfinished save survives the app being closed by the phone', async () => {
  globalThis.sessionStorage = store()
  const device = store()
  Object.defineProperty(globalThis, 'localStorage', {value: device, configurable: true})
  let sent
  globalThis.fetch = async (_, options) => { sent = JSON.parse(options.body); throw new TypeError('Failed to fetch') }
  await assert.rejects(createAPI().write({operation: 'post', description: 'Secret', amount: '12.34'}), e => e.unreachable)
  assert.ok(!/Secret|12\.34/.test([...device.map.values()].join()))
  globalThis.sessionStorage = store()
  const reopened = createAPI()
  assert.ok(reopened.hasPending())
  globalThis.fetch = async url => { assert.ok(url.endsWith('/receipts/' + sent.command_key)); return reply({status: 'success'}) }
  await reopened.recover()
  assert.equal(device.map.size, 0)
})

test('a restarting server counts as unreachable, a refusal does not', async () => {
  const seen = [], api = createAPI({onConnection: ok => seen.push(ok)})
  globalThis.fetch = async () => ({ok: false, status: 502, json: async () => { throw new SyntaxError('html') }})
  await assert.rejects(api.read('/books'), e => e.unreachable && e.status === 502)
  globalThis.fetch = async () => reply({detail: 'Invalid password.'}, 401)
  await assert.rejects(api.read('/books'), e => !e.unreachable && e.message === 'Invalid password.')
  assert.deepEqual(seen, [false, true])
})

test('locking without a connection ends the session at the next contact', async () => {
  const device = store()
  Object.defineProperty(globalThis, 'localStorage', {value: device, configurable: true}); globalThis.sessionStorage = store()
  createAPI().lockLater()
  const calls = []
  globalThis.fetch = async (url, options) => { calls.push([options.method || 'GET', options.headers['X-Solus-CSRF']]); return reply({csrf: 'fresh'}) }
  await createAPI().finishLock()
  assert.deepEqual(calls, [['GET', ''], ['DELETE', 'fresh']])
  assert.equal(device.map.size, 0)
})
