// Installed-app behaviour: install, updates, and what the owner launched Solus with.
import { reactive } from 'vue'

const standalone = () => matchMedia('(display-mode: standalone)').matches || navigator.standalone === true
const apple = /iphone|ipad|ipod/i.test(navigator.userAgent) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1)

export const pwa = reactive({installed: standalone(), canInstall: false, apple, updateReady: false, supported: false})
let installPrompt = null, registration = null, reloading = false

window.addEventListener('beforeinstallprompt', event => { event.preventDefault(); installPrompt = event; pwa.canInstall = true })
window.addEventListener('appinstalled', () => { installPrompt = null; pwa.canInstall = false; pwa.installed = true })
matchMedia('(display-mode: standalone)').addEventListener?.('change', () => { pwa.installed = standalone() })

export async function install() {
  const prompt = installPrompt
  if (!prompt) return
  // The browser accepts one prompt() per event.
  installPrompt = null; pwa.canInstall = false
  await prompt.prompt()
}

export async function registerWorker() {
  if (!import.meta.env.PROD || !('serviceWorker' in navigator)) return
  const worker = navigator.serviceWorker
  // The first install claims this page; only a later change means new code is running the shell.
  let controlled = !!worker.controller
  worker.addEventListener('controllerchange', () => {
    if (reloading) location.reload()
    else if (controlled) pwa.updateReady = true
    controlled = true
  })
  try { registration = await worker.register('/solus/sw.js', {scope: '/solus/', updateViaCache: 'none'}) } catch { return }
  pwa.supported = true
  const announce = () => { if (registration.waiting && worker.controller) pwa.updateReady = true }
  const follow = next => next?.addEventListener('statechange', announce)
  announce(); follow(registration.installing)
  registration.addEventListener('updatefound', () => follow(registration.installing))
  document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible') checkForUpdate() })
  setInterval(checkForUpdate, 60 * 60 * 1000)
}

export async function checkForUpdate() {
  try { await registration.update() } catch { return 'failed' }
  return registration.installing || registration.waiting ? 'found' : 'latest'
}

export function applyUpdate() {
  reloading = true
  // Another Solus window may already have activated the new version.
  if (registration?.waiting) registration.waiting.postMessage('activate-update')
  else location.reload()
}

export function takeSharedFile() {
  const worker = navigator.serviceWorker?.controller
  if (!worker) return Promise.resolve(null)
  return new Promise(resolve => {
    const channel = new MessageChannel()
    const timer = setTimeout(() => resolve(null), 3000)
    channel.port1.onmessage = event => { clearTimeout(timer); resolve(event.data) }
    worker.postMessage('take-shared-file', [channel.port2])
  })
}

export function onLaunch(handler) {
  window.launchQueue?.setConsumer(async launch => {
    let file = null
    try { file = await launch.files?.[0]?.getFile() ?? null } catch {}
    handler(launch.targetURL || '', file)
  })
}
