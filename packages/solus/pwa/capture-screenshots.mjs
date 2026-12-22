// Takes the install-dialog screenshots from invented books on a disposable server:
//   SOLUS_TEST_URL=http://127.0.0.1:8771 node pwa/capture-screenshots.mjs
import { chromium } from '@playwright/test'
import { fileURLToPath } from 'node:url'
import { prepare } from '../tests/fixture.mjs'
const root = process.env.SOLUS_TEST_URL
if (!root) throw new Error('Set SOLUS_TEST_URL to a disposable Solus server; this writes demo books into it.')
const browser = await chromium.launch()
for (const language of ['tr', 'en']) for (const form of ['narrow', 'wide']) {
  const context = await browser.newContext({locale: language === 'tr' ? 'tr-TR' : 'en-GB', serviceWorkers: 'block',
    ...(form === 'narrow' ? {viewport: {width: 390, height: 844}, deviceScaleFactor: 2} : {viewport: {width: 1280, height: 800}})})
  const {book} = await prepare(context.request, root, language)
  const page = await context.newPage()
  // Show only this language's book, whatever else the server holds.
  await page.route('**/solus/api/v1/books', async route => { const response = await route.fetch(); await route.fulfill({response, json: (await response.json()).filter(b => b.id === book)}) })
  await page.goto(root + '/solus/')
  const idle = () => page.waitForFunction(() => document.querySelector('main')?.getAttribute('aria-busy') === 'false')
  for (const [name, button] of [['home', 0], ['transactions', 1]]) {
    await page.locator('nav > button').nth(button).click(); await idle()
    await page.screenshot({path: fileURLToPath(new URL(`./screenshots/${name}-${form}-${language}.jpg`, import.meta.url)), type: 'jpeg', quality: 82})
  }
  await context.close()
}
await browser.close()
