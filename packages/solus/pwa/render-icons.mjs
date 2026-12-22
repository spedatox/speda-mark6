// Renders every app icon from the logo: node pwa/render-icons.mjs
import { chromium } from '@playwright/test'
import { readFile } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'
const logo = await readFile(new URL('../src/assets/solus-logo.svg', import.meta.url), 'utf8')
const path = /\sd="([^"]+)"/.exec(logo)[1]
// `mark` is the logo height as a share of the icon. Maskable icons keep it inside the 80% safe circle.
const icons = [
  {name: 'icon-192', size: 192, mark: .58, corner: .22}, {name: 'icon-512', size: 512, mark: .58, corner: .22},
  {name: 'maskable-192', size: 192, mark: .46}, {name: 'maskable-512', size: 512, mark: .46},
  {name: 'apple-touch-icon', size: 180, mark: .56}, {name: 'monochrome-512', size: 512, mark: .52, plain: true},
]
const browser = await chromium.launch()
for (const {name, size, mark, corner = 0, plain} of icons) {
  const page = await browser.newPage({viewport: {width: size, height: size}})
  const place = 50 - 50 * mark
  const background = plain ? '' : `<rect width="100" height="100" rx="${corner * 100}" fill="url(#base)"/><rect width="100" height="100" rx="${corner * 100}" fill="url(#glow)"/>`
  await page.setContent(`<style>body{margin:0}svg{display:block}</style><svg xmlns="http://www.w3.org/2000/svg" width="${size}" height="${size}" viewBox="0 0 100 100"><defs>
    <linearGradient id="base" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#0b1f3a"/><stop offset=".6" stop-color="#12305a"/><stop offset="1" stop-color="#1b4f9c"/></linearGradient>
    <radialGradient id="glow" cx="1" cy="0" r=".75"><stop offset="0" stop-color="#1fb5a6" stop-opacity=".85"/><stop offset="1" stop-color="#1fb5a6" stop-opacity="0"/></radialGradient></defs>
    ${background}<path fill="#fff" transform="translate(${place} ${place}) scale(${mark})" d="${path}"/></svg>`)
  await page.screenshot({path: fileURLToPath(new URL(`./icons/${name}.png`, import.meta.url)), omitBackground: true})
  await page.close()
}
await browser.close()
