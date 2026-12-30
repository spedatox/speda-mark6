// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.domain

private fun savedIds(messages: List<ChatMessage>): Set<Int> = messages
    .filter { it.roomNotice == null && !it.isWorkerAnchor }
    .mapNotNull { it.serverMessageId ?: it.id.toIntOrNull() }.toSet()

/** Did the saved chat gain or lose messages this phone has not shown? True after a turn, an edit or a
 *  regenerate made on another device. Compared by server id, so a reply streamed here is not a change.
 *  An unsent prompt exists only on this screen, so it is never replaced.
 *  Heartbreaker keeps the same rule in lib/transcriptSync.ts. */
fun transcriptChanged(shown: List<ChatMessage>, saved: List<ChatMessage>): Boolean =
    shown.none { it.unsent } && savedIds(shown) != savedIds(saved)
