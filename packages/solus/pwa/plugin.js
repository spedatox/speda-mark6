// Emits the web app manifests, icons and service worker with the production build.
import { createHash } from 'node:crypto'
import { existsSync, readFileSync } from 'node:fs'
import { manifests } from './manifest.js'

const read = path => readFileSync(new URL(path, import.meta.url))
const digest = (...parts) => parts.reduce((hash, part) => hash.update(part), createHash('sha256')).digest('hex')

export function solusPwa() {
  const files = new Map()
  // Content-hashed names, because the server marks everything in assets/ immutable.
  const asset = path => {
    const source = read(path), [, name, extension] = /([^/]+)\.(\w+)$/.exec(path)
    const fileName = `assets/${name}-${digest(source).slice(0, 10)}.${extension}`
    files.set(fileName, source)
    return '/solus/' + fileName
  }
  let touchIcon
  return {
    name: 'solus-pwa', apply: 'build', enforce: 'post',
    buildStart() {
      files.clear()
      touchIcon = asset('./icons/apple-touch-icon.png')
      for (const [name, manifest] of Object.entries(manifests(asset, path => existsSync(new URL(path, import.meta.url)))))
        files.set(name, JSON.stringify(manifest, null, 2))
    },
    transformIndexHtml: () => [
      {tag: 'link', attrs: {rel: 'manifest', href: '/solus/manifest.webmanifest'}, injectTo: 'head'},
      {tag: 'link', attrs: {rel: 'apple-touch-icon', href: touchIcon}, injectTo: 'head'},
    ],
    generateBundle: {
      order: 'post',
      handler(_, bundle) {
        const shell = Object.values(bundle).filter(file => /^index\.html$|\.(js|css|svg|woff2)$/.test(file.fileName))
          .sort((a, b) => a.fileName.localeCompare(b.fileName))
        if (!shell.some(file => file.fileName === 'index.html')) this.error('The app shell page is missing from the build.')
        const urls = shell.map(file => file.fileName === 'index.html' ? '/solus/' : '/solus/' + file.fileName)
        const template = read('./sw.js').toString()
        const version = digest(template, ...shell.flatMap(file => [file.fileName, file.code ?? file.source])).slice(0, 12)
        for (const [fileName, source] of files) this.emitFile({type: 'asset', fileName, source})
        this.emitFile({type: 'asset', fileName: 'sw.js', source: template.replace('__SOLUS_VERSION__', version).replace('__SOLUS_FILES__', JSON.stringify(urls))})
      },
    },
  }
}
