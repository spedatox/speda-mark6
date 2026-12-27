// SPDX-License-Identifier: AGPL-3.0-or-later
// Styling is written in profile/theme.ts and nowhere else. This is the fence.
const { test, before } = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const { pathToFileURL } = require('node:url')
const ts = require('typescript')

const ROOT = path.join(__dirname, '..')
const SRC = path.join(ROOT, 'src/renderer/src')
const GO = path.join(ROOT, '../speda-go')
const THEME = path.join(SRC, 'profile/theme.ts')
const TOKENS = path.join(SRC, 'theme/tokens.css')

function walk(dir, ext) {
  if (!fs.existsSync(dir)) return []
  return fs.readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const file = path.join(dir, entry.name)
    if (entry.isDirectory()) return /^(build|node_modules|test)$/.test(entry.name) ? [] : walk(file, ext)
    return ext.test(entry.name) ? [file] : []
  })
}
const read = (file) => fs.readFileSync(file, 'utf8')
const rel = (file) => path.relative(path.join(ROOT, '..'), file).replace(/\\/g, '/')
const lineAt = (text, index) => text.slice(0, index).split('\n').length

const scripts = [...walk(SRC, /\.tsx?$/), ...walk(path.join(ROOT, 'src/teaser'), /\.tsx?$/)].filter((file) => file !== THEME)
const styles = walk(path.join(ROOT, 'src'), /\.css$/).filter((file) => file !== TOKENS)

const COLOUR = /(?<![\w&(/])#(?:[0-9a-f]{8}|[0-9a-f]{6}|[0-9a-f]{3,4})(?![\w-])|\b(?:rgb|hsl)a?\(\s*\d|var\(--[\w-]+,\s*(?:#|\d+,)/gi
const FONT = /Rajdhani|SamsungOne|SamsungSharpSans|JetBrains Mono|'Inter'/g

/** Only text the program uses: comments may mention any colour they like. */
function strings(file) {
  const sf = ts.createSourceFile(file, read(file), ts.ScriptTarget.Latest, true, file.endsWith('x') ? ts.ScriptKind.TSX : ts.ScriptKind.TS)
  const found = []
  const visit = (node) => {
    if (ts.isStringLiteral(node) || ts.isNoSubstitutionTemplateLiteral(node) || ts.isTemplateHead(node)
      || ts.isTemplateMiddle(node) || ts.isTemplateTail(node)) found.push([node.text, sf.getLineAndCharacterOfPosition(node.getStart(sf)).line + 1])
    ts.forEachChild(node, visit)
  }
  visit(sf)
  return found
}

let gen
before(async () => { gen = await import(pathToFileURL(path.join(ROOT, 'scripts/gen-theme.mjs')).href) })

test('components take colours and fonts from theme.ts', () => {
  const stray = scripts.flatMap((file) => strings(file).flatMap(([text, line]) =>
    [...text.matchAll(COLOUR), ...text.matchAll(FONT)].map((m) => `${rel(file)}:${line}  ${m[0]}`)))
  assert.deepEqual(stray, [], 'use tones.x, white(a), black(a), fade(tones.x, a) or var(--…) from profile/theme.ts')
})

test('stylesheets take colours and fonts from theme.ts', () => {
  const stray = styles.flatMap((file) => {
    const css = read(file).replace(/\/\*[\s\S]*?\*\//g, (c) => c.replace(/[^\n]/g, ' ')).replace(/@import url\([^)]*\);|@font-face\s*\{[^}]*\}/g, (c) => c.replace(/[^\n]/g, ' '))
    return [...css.matchAll(COLOUR), ...css.matchAll(FONT)].map((m) => `${rel(file)}:${lineAt(css, m.index)}  ${m[0]}`)
  })
  assert.deepEqual(stray, [], 'use var(--…); tones are var(--tone-name) or rgba(var(--tone-name-rgb), a)')
})

test('inline corners come from the radius scale', () => {
  const stray = scripts.flatMap((file) => [...read(file).matchAll(/borderRadius: *(?:[1-9]|['"][1-9])/g)].map((m) => `${rel(file)}:${lineAt(read(file), m.index)}`))
  assert.deepEqual(stray, [])
})

test('every custom property that is used exists', () => {
  const all = [...scripts, ...styles].map((file) => [file, read(file)])
  const known = new Set(Object.keys(gen.cssVars()))
  // Set by a stylesheet or a component for its own subtree.
  for (const [, text] of all) for (const m of text.matchAll(/['"`]?(--[\w-]+)['"`]?(?: as string)?\]?\s*:|setProperty\(\s*['"](--[\w-]+)/g)) known.add(m[1] || m[2])
  const missing = all.flatMap(([file, text]) => [...text.matchAll(/var\((--[\w-]+)\s*([,)])/g)]
    .filter((m) => !known.has(m[1])).map((m) => `${rel(file)}:${lineAt(text, m.index)}  ${m[1]}`))
  assert.deepEqual(missing, [])
})

test('SPEDA Go takes colours from the generated tokens', () => {
  const files = [...walk(path.join(GO, 'app/src/main'), /\.kt$/), ...walk(path.join(GO, 'designsystem/src/main'), /\.kt$/)].filter((f) => !f.endsWith('ThemeTokens.kt'))
  const stray = files.flatMap((file) => {
    const text = read(file)
    return [...text.matchAll(/\bColor\(0x[0-9a-f]{8}\)|"#[0-9a-f]{6,8}"/gi)].map((m) => `${rel(file)}:${lineAt(text, m.index)}  ${m[0]}`)
  })
  assert.deepEqual(stray, [], 'use Tone.x, AgentTone.x or the palette')
})

test('generated theme files are current', () => {
  assert.deepEqual(gen.stale().map(rel), [], 'run "npm run theme" in packages/heartbreaker')
})

test('every theme is complete on both apps', async () => {
  const theme = await import(pathToFileURL(THEME).href)
  assert.deepEqual(theme.THEMES.stark, {}, 'Stark is the base the others change')
  const fixed = Object.keys(theme.buildFixedVars('stark'))
  const names = (file) => [...read(file).matchAll(/["']?(\w+)["']?(?::| to) (?:\{ name:|\("[^"]+" to)/g)].map((m) => m[1])
  for (const file of [path.join(SRC, 'lib/i18n/en.ts'), path.join(SRC, 'lib/i18n/tr.ts'),
    ...['En', 'Tr'].map((l) => path.join(GO, `app/src/main/kotlin/com/speda/heartbreaker/i18n/${l}.kt`)).filter(fs.existsSync)]) {
    assert.deepEqual(theme.THEME_IDS.filter((id) => !names(file).includes(id)), [], rel(file))
  }
  for (const [id, look] of Object.entries(theme.THEMES)) {
    const strayed = [
      ...Object.keys(look.hex ?? {}).filter((k) => !(k in theme.BASE_HEX)),
      ...Object.keys(look.rgba ?? {}).filter((k) => !(k in theme.BASE_RGBA)),
      ...Object.keys(look.vars ?? {}).filter((k) => !fixed.includes(k)),
      ...Object.keys({ ...look.tones, ...look.huedTones }).filter((k) => !(k in theme.TONE_HEX)),
    ]
    assert.deepEqual(strayed, [], `${id} sets names nothing reads`)
  }
})
