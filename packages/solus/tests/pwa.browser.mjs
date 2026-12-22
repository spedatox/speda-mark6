// Installed-app acceptance in a real browser, against a disposable server:
//   SOLUS_TEST_URL=http://127.0.0.1:8771 SOLUS_TEST_DIST=<built ui dir> node tests/pwa.browser.mjs
// SOLUS_TEST_DIST lets the update check publish a second version; the file is restored afterwards.
import { chromium } from '@playwright/test'
import assert from 'node:assert/strict'
import { readFile, writeFile } from 'node:fs/promises'
import os from 'node:os'
import path from 'node:path'
import { prepare } from './fixture.mjs'
const root = process.env.SOLUS_TEST_URL || 'http://127.0.0.1:8771', dist = process.env.SOLUS_TEST_DIST
const shot = name => path.join(os.tmpdir(), `solus-pwa-${name}.png`)
const browser = await chromium.launch()
// One sign-in for every check that leaves the session alone; Solus limits logins.
async function signIn() { const context = await browser.newContext(); await prepare(context.request, root); const state = await context.storageState(); await context.close(); return state }
const session = await signIn(), ownSession = await signIn()

async function open(options = {}, query = '') {
  const context = await browser.newContext({viewport: {width: 1280, height: 900}, locale: 'en-GB', storageState: session, ...options})
  const page = await context.newPage()
  page.setDefaultTimeout(15_000)
  page.errors = []
  page.on('pageerror', e => page.errors.push(e.message))
  await page.goto(root + '/solus/' + query)
  await page.evaluate(() => navigator.serviceWorker.ready)
  await page.waitForFunction(() => navigator.serviceWorker.controller)
  await ready(page)
  return {context, page}
}
const ready = page => page.waitForFunction(() => document.querySelector('main')?.getAttribute('aria-busy') === 'false')
const heading = (page, text) => page.locator('h1', {hasText: text}).waitFor()
const nav = (page, name) => page.locator('nav').getByRole('button', {name, exact: true}).click()
async function record(page, description) {
  await nav(page, 'Transactions')
  await page.getByLabel('Amount', {exact: true}).fill('75.25')
  await page.getByLabel('Description', {exact: true}).fill(description)
  // The first real option, whichever demo book is open.
  await page.getByLabel('Account', {exact: true}).selectOption({index: 1})
  await page.getByLabel('Category', {exact: true}).selectOption({index: 1})
  await page.getByRole('button', {name: 'Save', exact: true}).click()
}

const checks = {
  async 'installable, in both languages'() {
    const {context, page} = await open()
    const cdp = await context.newCDPSession(page)
    const {data, errors} = await cdp.send('Page.getAppManifest')
    assert.deepEqual(errors, [])
    const problems = (await cdp.send('Page.getInstallabilityErrors')).installabilityErrors.map(e => e.errorId).filter(id => id !== 'in-incognito')
    assert.deepEqual(problems, [])
    const manifest = JSON.parse(data)
    for (const picture of [...manifest.icons, ...manifest.screenshots]) {
      const size = await page.evaluate(async src => { const image = await createImageBitmap(await (await fetch(src)).blob()); return `${image.width}x${image.height}` }, picture.src)
      assert.equal(size, picture.sizes, picture.src)
    }
    await page.getByLabel('Language', {exact: true}).selectOption('tr')
    assert.equal(JSON.parse((await cdp.send('Page.getAppManifest')).data).lang, 'tr')
    return page
  },
  async 'offline: honest state, no lost entry, no figures stored'() {
    const {context, page} = await open()
    await context.setOffline(true)
    await page.locator('.offline-bar').waitFor()
    await record(page, 'Typed while offline')
    await page.getByText('You are offline. Nothing was saved').waitFor()
    assert.equal(await page.getByLabel('Description', {exact: true}).inputValue(), 'Typed while offline')
    await page.screenshot({path: shot('offline-bar')})
    const stored = await page.evaluate(async () => {
      const urls = []
      for (const name of await caches.keys()) for (const request of await (await caches.open(name)).keys()) urls.push(new URL(request.url).pathname)
      return {urls, local: Object.keys(localStorage), session: Object.keys(sessionStorage), databases: (await indexedDB.databases()).length}
    })
    assert.ok(stored.urls.includes('/solus/') && stored.urls.every(url => url === '/solus/' || url.startsWith('/solus/assets/')), stored.urls.join())
    assert.deepEqual([stored.local, stored.session, stored.databases], [['solus_language'], [], 0])
    await page.reload()
    await page.getByText("Solus can't connect").waitFor()
    assert.ok(!(await page.locator('body').innerText()).includes('TRY'))
    await page.screenshot({path: shot('offline-start')})
    await context.setOffline(false)
    await ready(page)
    return page
  },
  async 'a save whose answer is lost survives closing the app'() {
    const {context, page} = await open()
    const name = 'Lost answer ' + Date.now()
    let sent = 0
    await page.route('**/commands', async route => { sent++; await route.fetch(); await route.abort('connectionreset') })
    await record(page, name)
    await page.getByText('The connection dropped while saving').waitFor()
    await page.close()
    const reopened = await context.newPage()
    reopened.errors = []
    await reopened.goto(root + '/solus/')
    await reopened.getByRole('button', {name: 'Check earlier command receipt'}).click()
    await reopened.getByText('Earlier command saved').waitFor()
    await ready(reopened)
    await nav(reopened, 'Transactions')
    assert.equal(await reopened.locator('.tx-page').getByText(name).count(), 1)
    assert.equal(sent, 1)
    assert.equal(await reopened.evaluate(() => localStorage.getItem('solus_pending')), null)
    return reopened
  },
  async 'shared CSV reaches the import screen'() {
    const {page} = await open()
    await page.evaluate(() => {
      const form = Object.assign(document.createElement('form'), {method: 'POST', action: '/solus/share', enctype: 'multipart/form-data'})
      const input = Object.assign(document.createElement('input'), {type: 'file', name: 'file'}), files = new DataTransfer()
      files.items.add(new File(['date,description,amount,account,category\n'], 'bank.csv', {type: 'text/csv'}))
      input.files = files.files; form.append(input); document.body.append(form); form.submit()
    })
    await heading(page, 'Import & history')
    await page.getByText('bank.csv').waitFor()
    await page.getByText('File ready.').waitFor()
    assert.equal(new URL(page.url()).search, '')
    assert.ok(!(await page.evaluate(async () => JSON.stringify([localStorage, sessionStorage, await caches.keys()]))).includes('bank'))
    return page
  },
  async 'shortcuts, opened files and Back'() {
    const {page} = await open({}, '?action=income')
    await heading(page, 'Transactions')
    assert.equal(await page.locator('.segmented button.active').innerText(), 'Earning')
    assert.equal(new URL(page.url()).search, '')
    await nav(page, 'Accounts'); await nav(page, 'Plans')
    await page.goBack(); await heading(page, 'Accounts')
    await page.goBack(); await heading(page, 'Transactions')
    return page
  },
  async 'locking offline ends the session when back'() {
    const {context, page} = await open({storageState: ownSession})
    await context.setOffline(true)
    await page.locator('.aside-bottom').getByRole('button', {name: 'Lock workspace'}).click()
    await page.getByText("Solus can't connect").waitFor()
    await context.setOffline(false)
    await page.getByRole('button', {name: 'Open your books'}).waitFor()
    assert.equal((await context.request.get(root + '/solus/api/v1/books')).status(), 401)
    return page
  },
  async 'an idle app hides its figures'() {
    const context = await browser.newContext({locale: 'en-GB', storageState: session})
    const page = await context.newPage()
    page.errors = []
    await page.clock.install()
    await page.goto(root + '/solus/'); await ready(page)
    await page.route('**/api/v1/session', route => route.fulfill({status: 401, json: {detail: 'expired'}}))
    await page.clock.fastForward('31:00')
    await page.getByRole('button', {name: 'Open your books'}).waitFor()
    return page
  },
  async 'phone layout'() {
    const {page} = await open({viewport: {width: 390, height: 844}, isMobile: true, hasTouch: true, deviceScaleFactor: 2})
    await page.screenshot({path: shot('phone-home')})
    await nav(page, 'More')
    await page.waitForTimeout(250)
    await page.screenshot({path: shot('phone-more')})
    await nav(page, 'Settings'); await heading(page, 'Settings')
    await page.getByRole('heading', {name: 'Solus app'}).waitFor()
    await page.screenshot({path: shot('phone-settings')})
    assert.equal(await page.locator('.nav-rest.open').count(), 0)
    for (const width of [320, 390, 768]) {
      await page.setViewportSize({width, height: 780})
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), `overflows at ${width}`)
    }
    return page
  },
}
async function update() {
  const file = path.join(dist, 'sw.js'), original = await readFile(file, 'utf8')
  const {page} = await open()
  const caches = () => page.evaluate(async () => (await window.caches.keys()).join())
  const before = await caches()
  try {
    await nav(page, 'Settings')
    await page.getByRole('button', {name: 'Check for updates'}).click()
    await page.getByText('You have the latest version.').waitFor()
    await writeFile(file, original.replace(/VERSION = '\w+'/, "VERSION = 'nextversion'"))
    await page.getByRole('button', {name: 'Check for updates'}).click()
    await page.getByText('A new version of Solus is ready.').waitFor()
    assert.equal(await page.getByText('You have the latest version.').count(), 0)
    await page.screenshot({path: shot('update')})
    assert.ok((await caches()).includes(before), 'the running version keeps its files until the owner updates')
    await Promise.all([page.waitForEvent('load'), page.locator('.update-toast button').click()])
    await ready(page)
    assert.equal(await caches(), 'solus-shell-nextversion')
    assert.equal(await page.locator('.update-toast').count(), 0)
  } finally { await writeFile(file, original) }
  return page
}
let failed = 0
async function run(name, check) {
  try { const page = await check(); assert.deepEqual(page.errors, []); console.log('ok   ' + name) }
  catch (e) { failed++; console.log(`FAIL ${name}\n${e.stack.split('\n').slice(0, 14).join('\n')}`) }
}
const only = process.argv[2]
const list = Object.entries(checks).filter(([name]) => !only || name.includes(only))
for (let i = 0; i < list.length; i += 3) await Promise.all(list.slice(i, i + 3).map(([name, check]) => run(name, check)))
// Alone and last: it changes the files every other check is served.
if (dist && (!only || 'update'.includes(only))) await run('update', update)
else if (!dist) console.log('skip update (set SOLUS_TEST_DIST)')
await browser.close()
process.exitCode = failed ? 1 : 0
