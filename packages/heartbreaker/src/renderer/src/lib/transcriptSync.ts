// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later
import type { ChatMessage } from './types'

const savedIds = (messages: ChatMessage[]) => new Set(messages
  .filter(message => !message.roomNotice && !message.isWorkerAnchor)
  .map(message => message.serverMessageId ?? (/^\d+$/.test(message.id) ? Number(message.id) : null))
  .filter((id): id is number => id != null))

/** Did the saved chat gain or lose messages this window has not shown? True after a turn, an edit or a
 *  regenerate made on another device. Compared by server id, so a reply streamed here is not a change.
 *  An unsent prompt exists only on this screen, so it is never replaced.
 *  SPEDA Go keeps the same rule in domain/TranscriptSync.kt. */
export function transcriptChanged(shown: ChatMessage[], saved: ChatMessage[]): boolean {
  if (shown.some(message => message.unsent)) return false
  const here = savedIds(shown), there = savedIds(saved)
  return here.size !== there.size || [...there].some(id => !here.has(id))
}
