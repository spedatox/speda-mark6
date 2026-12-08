// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.domain

/**
 * The rules behind voice mode's chrome — what the status line says, how big the
 * orb is, and which corner it sits in. Kept free of Compose so they can be
 * checked in a unit test; the screen only draws what these decide.
 */

/** The hands-free microphone, as the desktop's `lib/mic.ts` `MicState`. */
enum class MicState {
    /** Closed. */
    OFF,

    /** Open and waiting for speech. */
    LISTENING,

    /** Speech is arriving right now. */
    HEARING,

    /** The utterance ended and is being turned into text. */
    RECOGNIZING,
}

/** What the status line under the board says. */
enum class VoiceStatus { NOT_CONFIGURED, LISTENING, TRANSCRIBING, SPEAKING, THINKING, MIC_OPEN, STANDING_BY }

/**
 * Port of the desktop's `label` precedence (`VoiceMode.tsx`). The mic outranks
 * the agent while it is hearing speech: during barge-in both are true at once,
 * and what the owner needs confirmed at that instant is that they are being
 * heard, not that the agent is still talking. An unconfigured backend outranks
 * everything — a mode that silently never speaks is the failure this prevents.
 */
fun voiceStatus(configured: Boolean, mic: MicState, speaking: Boolean, thinking: Boolean): VoiceStatus = when {
    !configured -> VoiceStatus.NOT_CONFIGURED
    mic == MicState.HEARING -> VoiceStatus.LISTENING
    mic == MicState.RECOGNIZING -> VoiceStatus.TRANSCRIBING
    speaking -> VoiceStatus.SPEAKING
    thinking -> VoiceStatus.THINKING
    mic == MicState.LISTENING -> VoiceStatus.MIC_OPEN
    else -> VoiceStatus.STANDING_BY
}

/**
 * The orb's two sizes, in dp, for a surface of [widthDp] × [heightDp].
 *
 * Sized off the SHORTER side. It used to be a fraction of the width alone, so
 * in landscape, on a foldable or a tablet the centred orb was taller than the
 * pane and the docked one swallowed a quarter of the board.
 */
data class OrbSizes(val centredDp: Float, val dockedDp: Float)

fun orbSizes(widthDp: Float, heightDp: Float): OrbSizes {
    val room = minOf(widthDp, heightDp)
    return OrbSizes(
        centredDp = (room * 0.92f).coerceIn(220f, 520f).coerceAtMost(room),
        dockedDp = (room * 0.34f).coerceIn(96f, 200f),
    )
}

/** How much of the docked orb hangs off the screen edge. The glow bleeding out
 *  of frame is what makes a round object read as pushed aside rather than as a
 *  widget parked in a margin; the desktop spends ~20% the same way. */
const val ORB_BLEED = 0.22f

/** Where the docked orb sits. Bottom-right unless the owner moved it. */
enum class OrbCorner(val wire: String, val top: Boolean, val end: Boolean) {
    BOTTOM_END("bottom_end", top = false, end = true),
    BOTTOM_START("bottom_start", top = false, end = false),
    TOP_END("top_end", top = true, end = true),
    TOP_START("top_start", top = true, end = false),
}

fun orbCornerFromWire(wire: String?): OrbCorner = OrbCorner.entries.firstOrNull { it.wire == wire } ?: OrbCorner.BOTTOM_END

/** The corner a released orb snaps to: whichever quadrant its centre is in. */
fun nearestCorner(centerX: Float, centerY: Float, width: Float, height: Float): OrbCorner {
    val end = centerX >= width / 2f
    val top = centerY < height / 2f
    return OrbCorner.entries.first { it.top == top && it.end == end }
}

/**
 * The owner's prompt line: what they said to get the answer at [answerIndex] of
 * [messages], on one line. It follows the answer stepper, so stepping back to an
 * older board shows the question that board answered.
 */
fun promptBefore(messages: List<Pair<Boolean, String>>, answerIndex: Int): String {
    if (answerIndex < 0) return ""
    val before = messages.take(answerIndex.coerceAtMost(messages.size))
    var said = before.lastOrNull { it.first }?.second.orEmpty()
    // A reply sent with quoted excerpts carries them as a preamble; the line
    // shows what the owner actually said, not what they quoted.
    if (said.startsWith(REPLY_CONTEXT)) said = said.substringAfterLast("\n\n")
    return said.replace(WHITESPACE, " ").trim()
}

/** The preamble ChatScreen puts in front of a message sent with reply quotes. */
const val REPLY_CONTEXT = "Reply context (selected chat excerpts):"

private val WHITESPACE = Regex("\\s+")
