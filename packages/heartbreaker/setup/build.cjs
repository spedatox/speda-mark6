// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

/**
 * Wraps the finished NSIS package in the SPEDA setup window.
 *
 * electron-builder calls this as `afterAllArtifactBuild`; the wrapped installer
 * replaces the plain one under the same file name, so CI and releases need no
 * change. It compiles with the C# compiler that ships in Windows.
 *
 *   node setup/build.cjs --preview    → dist/setup-preview.exe, installs nothing
 *   dist/setup-preview.exe --snapshots <dir>  → every screen as PNG
 */
const { execFileSync } = require('node:child_process')
const fs = require('node:fs')
const os = require('node:os')
const path = require('node:path')

const ROOT = path.join(__dirname, '..')
const MARKS = path.join(ROOT, 'src/renderer/src/lib/agentMarks.ts')
const FONTS = path.join(ROOT, '../speda-go/designsystem/src/main/res/font')
const NET = path.join(process.env.WINDIR || 'C:\\Windows', 'Microsoft.NET/Framework64/v4.0.30319')
// Same namespace electron-builder derives its registry GUID from.
const GUID_NAMESPACE = '50e065bc-3134-11e6-9bab-38c9862bdaf3'

/** The app's own mark geometry, so the setup can never drift from the product. */
function readMarks() {
  const marks = {}
  for (const [, id, d] of fs.readFileSync(MARKS, 'utf8').matchAll(/^\s*(\w+): '(M[^']+)'/gm)) marks[id] = d
  const ids = ['speda', 'optimus', 'ultron', 'sentinel', 'nightcrawler', 'atomix', 'scourge', 'orion']
  return ids.map((id) => {
    if (!marks[id]) throw new Error(`setup: no mark for "${id}" in ${MARKS}`)
    return `${id}|${id === 'optimus' ? 'F0' : 'F1'} ${marks[id]}`
  }).join('\n')
}

function sizeOf(dir) {
  return fs.readdirSync(dir, { recursive: true, withFileTypes: true })
    .filter((e) => e.isFile())
    .reduce((sum, e) => sum + fs.statSync(path.join(e.parentPath ?? e.path, e.name)).size, 0)
}

function compile({ version, productName, folder, guid, unpackedBytes, payload, output, preview }) {
  const work = fs.mkdtempSync(path.join(os.tmpdir(), 'speda-setup-build-'))
  try {
    const cs = JSON.stringify
    const numeric = version.split(/[-+]/)[0]
    fs.writeFileSync(path.join(work, 'marks.txt'), readMarks())
    fs.writeFileSync(path.join(work, 'Meta.cs'), `
[assembly: System.Reflection.AssemblyTitle(${cs(`${productName} setup`)})]
[assembly: System.Reflection.AssemblyProduct(${cs(productName)})]
[assembly: System.Reflection.AssemblyCompany("Ahmet Erol Bayrak")]
[assembly: System.Reflection.AssemblyCopyright("Copyright © 2026 Ahmet Erol Bayrak")]
[assembly: System.Reflection.AssemblyVersion(${cs(numeric)})]
[assembly: System.Reflection.AssemblyInformationalVersion(${cs(version)})]
[assembly: System.Runtime.Versioning.TargetFramework(".NETFramework,Version=v4.8")]
static class Meta {
  public const string Version = ${cs(version)};
  public const string Folder = ${cs(folder)};
  public const string Exe = ${cs(`${folder}.exe`)};
  public const string Guid = ${cs(guid)};
  public const long UnpackedBytes = ${unpackedBytes}L;
}
`)
    const ref = (name) => `/r:"${path.join(NET, name)}"`
    const res = (file, name) => `/resource:"${file}",${name}`
    const icon = path.join(ROOT, 'build/icon.ico')
    fs.writeFileSync(path.join(work, 'args.rsp'), '\ufeff' + [
      '/nologo /target:winexe /platform:x64 /optimize+ /codepage:65001 /warnaserror+',
      ...(preview ? ['/define:PREVIEW'] : []),
      `/out:"${output}"`,
      `/win32icon:"${icon}"`,
      `/win32manifest:"${path.join(__dirname, 'app.manifest')}"`,
      ref('WPF/PresentationFramework.dll'), ref('WPF/PresentationCore.dll'), ref('WPF/WindowsBase.dll'), ref('WPF/UIAutomationTypes.dll'),
      ref('System.dll'), ref('System.Core.dll'), ref('System.Xml.dll'), ref('System.Xaml.dll'), ref('System.Windows.Forms.dll'),
      res(path.join(__dirname, 'Setup.xaml'), 'ui'), res(icon, 'icon'), res(path.join(work, 'marks.txt'), 'marks'),
      ...['light', 'semibold', 'bold'].map((w) => res(path.join(FONTS, `rajdhani_${w}.ttf`), `font-${w}`)),
      ...(payload ? [res(payload, 'package')] : []),
      `"${path.join(__dirname, 'Setup.cs')}"`, `"${path.join(work, 'Meta.cs')}"`,
    ].join('\r\n'))
    execFileSync(path.join(NET, 'csc.exe'), ['/noconfig', `@${path.join(work, 'args.rsp')}`], { stdio: 'inherit' })
  } finally {
    fs.rmSync(work, { recursive: true, force: true })
  }
}

exports.default = async function afterAllArtifactBuild(result) {
  const nsis = [...result.platformToTargets.values()].flatMap((t) => [...t.values()]).find((t) => t.name === 'nsis')
  if (!nsis) return []
  const installer = result.artifactPaths.find((p) => p.endsWith('-setup.exe'))
  if (!installer) throw new Error('setup: the NSIS installer is missing from the build output')

  const { UUID } = require('builder-util-runtime')
  const { appInfo } = nsis.packager
  const payload = `${installer}.package`
  fs.renameSync(installer, payload)
  try {
    compile({
      version: appInfo.version,
      productName: appInfo.productName,
      folder: appInfo.productFilename,
      guid: result.configuration.nsis?.guid || UUID.v5(appInfo.id, UUID.parse(GUID_NAMESPACE)),
      unpackedBytes: sizeOf(path.join(result.outDir, 'win-unpacked')),
      payload,
      output: installer,
    })
  } finally {
    // Never leave the plain package where the finished installer is expected.
    fs.rmSync(payload, { force: true })
  }
  // The blockmap describes the plain package's bytes, not this file's.
  fs.rmSync(`${installer}.blockmap`, { force: true })
  console.log(`  • SPEDA setup window  file=${path.relative(ROOT, installer)}`)
  return []
}

if (require.main === module) {
  if (!process.argv.includes('--preview')) throw new Error('Run through `npm run dist`, or pass --preview')
  const output = path.join(ROOT, 'dist/setup-preview.exe')
  fs.mkdirSync(path.dirname(output), { recursive: true })
  compile({
    version: '3.0.140', productName: 'SPEDA Mark VI', folder: 'SPEDA Mark VI',
    guid: process.argv.includes('--fresh') ? 'preview' : 'b2f13783-cd0b-56a1-95c0-5e3ac4c9a145',
    unpackedBytes: 1, output, preview: true,
  })
  console.log(output)
}
