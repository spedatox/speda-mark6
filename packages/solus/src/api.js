// A phone may close the installed app at any moment, so the retry key also outlives
// the tab. It is opaque: no amount or account can be derived from it.
const stores=()=>['sessionStorage','localStorage'].flatMap(name=>{try{return globalThis[name]?[globalThis[name]]:[]}catch{return []}})
const readKey=name=>{for(const store of stores()){try{const value=store.getItem(name);if(value) return value}catch{}} return null}
const writeKey=(name,value)=>{for(const store of stores()){try{store.setItem(name,value)}catch{}}}
const dropKey=name=>{for(const store of stores()){try{store.removeItem(name)}catch{}}}

export function createAPI({onConnection=()=>{}}={}) {
  let csrf = ''
  let pending = null
  try { pending=JSON.parse(readKey('solus_pending') || 'null') } catch { dropKey('solus_pending') }
  const clearPending=()=>{pending=null;dropKey('solus_pending')}
  async function request(path, options = {}, file = false) {
    let response, data
    try {
      response = await fetch('/solus/api/v1' + path, {
        credentials: 'same-origin', ...options,
        headers: { 'Content-Type': 'application/json', 'X-Solus-CSRF': csrf, ...options.headers },
      })
      // The proxy answers with these while the server restarts.
      if ([502,503,504].includes(response.status)) throw Object.assign(new Error(`Request failed (${response.status})`),{status:response.status})
      if (file && response.ok) data = await response.blob()
      else try { data = await response.json() } catch (e) { if (response.ok) throw e; data = {} }
    } catch (e) { e.unreachable = true; onConnection(false); throw e }
    onConnection(true)
    if (!response.ok) {
      const detail = Array.isArray(data.detail) ? data.detail.map(e => `${e.loc.join('.')}: ${e.msg}`).join('; ') : data.detail
      const error = new Error(detail || `Request failed (${response.status})`)
      error.status = response.status
      throw error
    }
    return data
  }
  return {
    read: request,
    download: path => request(path, {}, true),
    async resume() { const data = await request('/session'); csrf = data.csrf; return data },
    async login(password) { const data = await request('/login', { method: 'POST', body: JSON.stringify({password}) }); csrf = data.csrf },
    async setup(key, new_password, token) { return await request('/setup', {method:'POST', headers:key ? {'X-API-Key':key}:{},body:JSON.stringify({new_password,token:token || null})}) },
    async changePassword(password,new_password) { return await request('/password',{method:'POST',body:JSON.stringify({password,new_password})}) },
    async logout() { await request('/session', { method: 'DELETE' }); csrf = '' },
    // Locking without a connection hides the books now and ends the session at the next contact.
    lockLater() { csrf = ''; writeKey('solus_lock','1') },
    async finishLock() {
      if (!readKey('solus_lock')) return
      try { csrf = (await request('/session')).csrf; await request('/session', { method: 'DELETE' }) }
      catch (e) { if (e.status !== 401) throw e }
      csrf = ''; dropKey('solus_lock')
    },
    hasPending:()=>!!pending,
    async recover() { if(!pending) return null;const receipt=await request('/receipts/'+pending.key);clearPending();return receipt },
    async resolve() { if(!pending) return null;const receipt=await request('/receipts/'+pending.key+'/resolve',{method:'POST'});clearPending();return receipt },
    async write(payload) {
      if(globalThis.navigator?.onLine===false) throw new Error('You are offline. Nothing was saved; try again when you are connected.')
      const encoded=new TextEncoder().encode(JSON.stringify(payload))
      const fingerprint=Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',encoded))).map(b=>b.toString(16).padStart(2,'0')).join('')
      if(pending && pending.fingerprint!==fingerprint) throw new Error('An earlier command has an unresolved receipt. Check it before submitting another action, or retry the unchanged form.')
      if (!pending) {
        const key = crypto.randomUUID()
        pending = { fingerprint, key }
        // Only an opaque key and hash are retained. No amounts, accounts,
        // passwords or session credentials enter browser storage.
        writeKey('solus_pending',JSON.stringify(pending))
      }
      const body={...payload,command_key:pending.key}
      if(['post','investment_buy','investment_sell'].includes(payload.operation)) body.occurrence_key ||= pending.key
      try {
        const data = await request('/commands', { method: 'POST', body: JSON.stringify(body) })
        clearPending();return data
      } catch(e) { if(e.status && e.status<500) clearPending();throw e }
    },
  }
}
