import { useState } from 'react'
import { TextSegment } from '../src/renderer/src/components/Message'
import { ChatContext, type ChatContextValue } from '../src/renderer/src/store/chat'

/** Research pictures in the shapes the web really returns, drawn here so no network is needed. */
const SHAPES: Record<string, [number, number]> = {
  wide: [1600, 900], tall: [700, 1500], small: [220, 160], banner: [1800, 420], logo: [600, 240],
}

async function draw(name: string): Promise<Response> {
  const shape = SHAPES[name]
  if (!shape) return new Response(null, { status: 404 })
  const canvas = document.createElement('canvas')
  ;[canvas.width, canvas.height] = shape
  const [w, h] = shape
  const pen = canvas.getContext('2d')!
  if (name !== 'logo') {
    const sky = pen.createLinearGradient(0, 0, w, h)
    sky.addColorStop(0, '#d9a45b'); sky.addColorStop(1, '#4b6f86')
    pen.fillStyle = sky; pen.fillRect(0, 0, w, h)
  }
  pen.fillStyle = '#16232b'
  pen.beginPath(); pen.arc(w / 2, h / 2, Math.min(w, h) / 4, 0, 7); pen.fill()
  return new Response(await new Promise<Blob>(done => canvas.toBlob(blob => done(blob!), 'image/png')))
}

const live = window.fetch.bind(window)
window.fetch = (input, init) => {
  const url = new URL(String(input instanceof Request ? input.url : input), location.href)
  if (url.pathname !== '/media/proxy') return live(input, init)
  const name = new URL(url.searchParams.get('url')!).pathname.slice(1)
  return name === 'loading' ? new Promise(() => {}) : draw(name)
}

const fence = (title: string, name: string, caption: string, source = true) =>
  `\`\`\`image | ${title}\nhttps://pictures.example/${name}\n${caption}${source ? '\nSource: https://www.emge.com.tr/tr/uretim/talasli-imalat' : ''}\n\`\`\``
const REPLY = [
  'EMGE runs its own machining hall in Kahramankazan. The company moved there from OSTİM.',
  fence('EMGE production hall', 'wide', 'CNC machines in the Ankara plant, from the company’s own site.'),
  'The certificate on the wall is the AS9100 one.',
  fence('Certificate', 'tall', 'A tall scan.', false),
  fence('Small thumbnail', 'small', 'A 220 px picture must not be blown up.'),
  fence('Banner', 'banner', 'A very wide banner with a caption long enough to wrap onto a second line on a phone-sized column.'),
  fence('Logo', 'logo', 'A transparent logo drawn in dark ink.'),
  fence('Gone', 'missing', 'The publisher removed this one.'),
  fence('Loading', 'loading', 'Still on its way.'),
  'And the inline form: ![A hall of machines](https://pictures.example/small)',
].join('\n\n')
const chat = { state: { config: { apiBase: location.origin, apiKey: '' } } } as unknown as ChatContextValue

export default function ResearchImagePreview() {
  const [width, setWidth] = useState(760)
  return <ChatContext.Provider value={chat}><main style={{ maxWidth: width, width: 'calc(100% - 32px)', margin: '24px 16px', color: 'var(--hb-text)' }}>
    <nav style={{ display: 'flex', gap: 8 }}>{[320, 760].map(w => <button key={w} onClick={() => setWidth(w)}>{w}px</button>)}</nav>
    <div className="prose"><TextSegment text={REPLY} /></div>
  </main></ChatContext.Provider>
}
