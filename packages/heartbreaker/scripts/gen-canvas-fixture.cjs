// SPDX-License-Identifier: AGPL-3.0-or-later
// Regenerates speda-go/app/src/test/resources/fixtures/canvas_v1.json from the
// desktop splitter, the source of truth. Run from the repo root:
//   node packages/heartbreaker/scripts/gen-canvas-fixture.cjs
// Then check the diff: every change is a behaviour change SPEDA Go must follow.
const fs = require('fs'), path = require('path'), vm = require('vm')
const root = path.join(__dirname, '../../..')
const ts = require(path.join(root, 'node_modules/typescript'))
const src = fs.readFileSync(path.join(root, 'packages/heartbreaker/src/renderer/src/lib/voicePanels.ts'), 'utf8')
const ex = {}
vm.runInNewContext(ts.transpileModule(src, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText, { exports: ex })
const F = '```'
const cases = [
  { name: 'staged windows keep order, authored titles and numbered fallbacks', streaming: false, text:
    `Here is the picture.\n\n${F}stat | Revenue\n$4.2M\n+12% QoQ\nTrailing quarter\n${F}\n\nIt keeps climbing.\n\n${F}chart | Revenue / Monthly / 2026\n{"type":"line","data":[1,2,3]}\n${F}\n${F}chart\n{"type":"bar","data":[3,2]}\n${F}\n${F}card | Vanko\nIvan Vanko\nBorn: 1968\nRole: Engineer\n${F}\nThat is the file.` },
  { name: 'display math outside a fence becomes a window and leaves the narration', streaming: false, text:
    `The energy is:\n$$\nE = mc^2\n$$\nand the square:\n$$x^2 + y^2 = r^2$$\nand bracketed:\n\\[\n\\int_0^1 x\\,dx\n\\]\nDone.` },
  { name: 'a bare pipe table becomes a table window', streaming: false, text:
    `Schedule below.\n| Day | Plan |\n|---|---|\n| Mon | Study |\n| Tue | Rest |\nThat is all.` },
  { name: 'math, table and artifact fences hand over their bodies the way their renderers expect', streaming: false, text:
    `${F}math | Solution\n\\frac{a}{b} = c\n${F}\n${F}table | Plan\nDAY | PLAN\nMON | Study\n${F}\n${F}artifact | Practice\n{"kind":"practice"}\n${F}` },
  { name: 'widget aliases and unknown languages', streaming: false, text:
    `${F}html\n<b>a</b>\n${F}\n${F}htm | Old page\n<i>b</i>\n${F}\n${F}widget | Calculator\n<input>\n${F}\n${F}svg\n<svg></svg>\n${F}\n${F}python\nprint(1)\n${F}\n${F}\nbare\n${F}` },
  { name: 'Turkish titles upper-case the same way on both clients', streaming: false, text:
    `${F}stat | İstanbul / nüfus\n15.7M\n-0.3% yıllık düşüş\n${F}\n${F}timeline | Çağ - olaylar\n1453 — Fetih\n1923 — Cumhuriyet\n${F}\n${F}quote\nYurtta sulh, cihanda sulh.\n— Atatürk\n${F}` },
  { name: 'while streaming, an open chart is held back at its fence', streaming: true, text:
    `Looking at the trend.\n${F}stat | Peak\n91\n${F}\nNow the chart:\n${F}chart | Trend\n{"type":"line","da` },
  { name: 'while streaming, an open card shows and grows', streaming: true, text:
    `Here is who he is.\n${F}card | Subject\nIvan Vanko\nBorn: 1968\nRo` },
  { name: 'while streaming, an open image waits for its whole URL', streaming: true, text:
    `The photo:\n${F}image | Telescope\nhttps://archive.example/telesc` },
  { name: 'a finished reply with an unclosed fence still shows the window', streaming: false, text:
    `Last one.\n${F}chart | Cut off\n{"type":"bar"}` },
  { name: 'narration strips markdown furniture', streaming: false, text:
    `# Summary\n- **Bold** point\n- *soft* point\n1. First \`code\` step\n> quoted line\n\n\n\nTail.` },
  { name: 'a yes-or-no answer stages nothing', streaming: false, text: `Yes — it is 14:05 in Istanbul.` },
]
const out = { schema_version: 1, generated_from: 'packages/heartbreaker/src/renderer/src/lib/voicePanels.ts', cases: cases.map(c => {
  const visible = ex.renderable(c.text, c.streaming)
  return { name: c.name, streaming: c.streaming, text: c.text,
    panels: ex.splitPanels(visible).map(({ id, kind, title, source }) => ({ id, kind, title, source })),
    caption: ex.captionOf(visible) }
}) }
fs.writeFileSync(path.join(root, 'packages/speda-go/app/src/test/resources/fixtures/canvas_v1.json'), JSON.stringify(out, null, 2) + '\n')
