// Solus service worker. The build fills in the version and the file list.
// It stores the public app shell only. API traffic is never intercepted, so no
// balance, transaction or session detail can reach Cache Storage.
const VERSION = '__SOLUS_VERSION__'
const SHELL = '/solus/'
const PREFIX = 'solus-shell-'
const CACHE = PREFIX + VERSION
const FILES = __SOLUS_FILES__
const PRECACHED = new Set(FILES)

self.addEventListener('install', event => {
  event.waitUntil(caches.open(CACHE).then(cache => cache.addAll(FILES.map(url => new Request(url, {cache: 'reload'})))))
})

self.addEventListener('activate', event => {
  event.waitUntil((async () => {
    for (const name of await caches.keys()) if (name.startsWith(PREFIX) && name !== CACHE) await caches.delete(name)
    await self.clients.claim()
  })())
})

// A CSV shared from another app waits in memory, never on disk, until the page takes it.
let sharedFile = null
async function receiveShare(request) {
  try {
    const file = (await request.formData()).get('file')
    sharedFile = file instanceof File ? file : null
  } catch { sharedFile = null }
  return Response.redirect('/solus/?action=import&shared=1', 303)
}

self.addEventListener('message', event => {
  if (event.data === 'activate-update') self.skipWaiting()
  if (event.data === 'take-shared-file') { event.ports[0]?.postMessage(sharedFile); sharedFile = null }
})

async function shell(url, request) {
  return await (await caches.open(CACHE)).match(url, {ignoreVary: true}) || fetch(request)
}

self.addEventListener('fetch', event => {
  const {request} = event, url = new URL(request.url)
  if (url.origin !== self.location.origin) return
  if (request.method === 'POST' && url.pathname === '/solus/share') return event.respondWith(receiveShare(request))
  if (request.method !== 'GET') return
  if (request.mode === 'navigate' && url.pathname === SHELL) return event.respondWith(shell(SHELL, request))
  if (url.pathname !== SHELL && PRECACHED.has(url.pathname)) event.respondWith(shell(url.pathname, request))
})
