// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later
import type { QuotePart } from '../lib/replyQuote'

/** What the owner's message is about, as a card above their words. */
export default function ReplyQuotes({ quotes }: { quotes: QuotePart[][][] }) {
  return <>{quotes.map((quote, q) => (
    <div key={q} className="hb-reply-quote">
      {quote.map((line, l) => (
        <div key={l} className={line.some(p => p.url) ? 'hb-reply-quote-sources' : undefined}>
          {line.map((part, p) => part.url
            ? <a key={p} href={part.url} target="_blank" rel="noopener noreferrer"
                onClick={e => { if (window.api?.openExternal) { e.preventDefault(); window.api.openExternal(part.url!) } }}>{part.text}</a>
            : part.bold ? <strong key={p}>{part.text}</strong> : <span key={p}>{part.text}</span>)}
        </div>
      ))}
    </div>
  ))}</>
}
