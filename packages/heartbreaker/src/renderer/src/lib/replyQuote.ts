// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

/**
 * What the owner quoted in front of their own words: chat excerpts or a news story.
 * It travels inside the message, and the server's memory knows the first line
 * (memory_query.py), so quoted text is never taken as the owner's own statement.
 * SPEDA Go's twin is domain/ReplyQuote.kt.
 */
export const REPLY_CONTEXT = 'Reply context (selected chat excerpts):'

export interface QuotePart { text: string; bold?: boolean; url?: string }
export interface QuotedMessage {
  quotes: QuotePart[][][]
  /** The owner's own words. */
  text: string
  /** Everything before them, so an edit can keep the quote. */
  prefix: string
}

export function withQuotes(quotes: string[], text: string): string {
  if (!quotes.length) return text
  return `${REPLY_CONTEXT}\n${quotes.map(q => q.split('\n').map(line => '> ' + line).join('\n')).join('\n\n')}\n\n${text}`
}

export function readQuotes(content: string): QuotedMessage {
  if (!content.startsWith(REPLY_CONTEXT + '\n')) return { quotes: [], text: content, prefix: '' }
  const lines = content.split('\n')
  const quotes: QuotePart[][][] = []
  let quote: QuotePart[][] | null = null
  let i = 1
  for (; i < lines.length; i++) {
    if (lines[i].startsWith('>')) {
      if (!quote) quotes.push(quote = [])
      const line = lines[i].slice(1).trim()
      if (line) quote.push(quoteParts(line))
    } else if (!lines[i].trim()) quote = null
    else break
  }
  const text = lines.slice(i).join('\n')
  return { quotes: quotes.filter(q => q.length), text, prefix: content.slice(0, content.length - text.length) }
}

/** Bold and web links are the only marks a quote carries. */
function quoteParts(line: string): QuotePart[] {
  const parts: QuotePart[] = []
  let at = 0
  for (const m of line.matchAll(/\*\*(.+?)\*\*|\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g)) {
    if (m.index! > at) parts.push({ text: line.slice(at, m.index) })
    parts.push(m[1] ? { text: m[1], bold: true } : { text: m[2], url: m[3] })
    at = m.index! + m[0].length
  }
  if (at < line.length) parts.push({ text: line.slice(at) })
  return parts
}
