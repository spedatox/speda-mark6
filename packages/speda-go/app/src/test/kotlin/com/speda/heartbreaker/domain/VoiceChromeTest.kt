// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.domain

import org.junit.Assert.assertEquals
import org.junit.Test

/** Voice mode's chrome rules — the desktop's status precedence, the orb's sizes
 *  and corners, and the owner's prompt line. */
class VoiceChromeTest {

    private fun status(configured: Boolean = true, mic: MicState = MicState.OFF, speaking: Boolean = false, thinking: Boolean = false) =
        voiceStatus(configured, mic, speaking, thinking)

    @Test
    fun `an unconfigured backend outranks everything`() {
        assertEquals(VoiceStatus.NOT_CONFIGURED, status(configured = false, mic = MicState.HEARING, speaking = true))
    }

    @Test
    fun `hearing outranks the agent speaking - barge-in confirms the owner is heard`() {
        assertEquals(VoiceStatus.LISTENING, status(mic = MicState.HEARING, speaking = true))
        assertEquals(VoiceStatus.TRANSCRIBING, status(mic = MicState.RECOGNIZING, thinking = true))
    }

    @Test
    fun `the agent outranks an open but quiet mic`() {
        assertEquals(VoiceStatus.SPEAKING, status(mic = MicState.LISTENING, speaking = true))
        assertEquals(VoiceStatus.THINKING, status(mic = MicState.LISTENING, thinking = true))
        assertEquals(VoiceStatus.MIC_OPEN, status(mic = MicState.LISTENING))
        assertEquals(VoiceStatus.STANDING_BY, status())
    }

    @Test
    fun `orb sizes follow the shorter side`() {
        val portrait = orbSizes(360f, 700f)
        assertEquals(331.2f, portrait.centredDp, 0.01f)
        assertEquals(122.4f, portrait.dockedDp, 0.01f)
        // Landscape: the same orb as a phone held upright, not one sized off
        // the long side and taller than the pane.
        val landscape = orbSizes(915f, 400f)
        assertEquals(368f, landscape.centredDp, 0.01f)
        assertEquals(136f, landscape.dockedDp, 0.01f)
    }

    @Test
    fun `orb sizes are clamped and never exceed the pane`() {
        val tablet = orbSizes(1200f, 900f)
        assertEquals(520f, tablet.centredDp, 0.01f)
        assertEquals(200f, tablet.dockedDp, 0.01f)
        val tiny = orbSizes(200f, 300f)
        assertEquals(200f, tiny.centredDp, 0.01f)
        assertEquals(96f, tiny.dockedDp, 0.01f)
    }

    @Test
    fun `a released orb snaps to the quadrant its centre is in`() {
        assertEquals(OrbCorner.BOTTOM_END, nearestCorner(300f, 600f, 360f, 700f))
        assertEquals(OrbCorner.BOTTOM_START, nearestCorner(40f, 600f, 360f, 700f))
        assertEquals(OrbCorner.TOP_END, nearestCorner(300f, 100f, 360f, 700f))
        assertEquals(OrbCorner.TOP_START, nearestCorner(40f, 100f, 360f, 700f))
    }

    @Test
    fun `the corner round-trips through settings and defaults to bottom right`() {
        OrbCorner.entries.forEach { assertEquals(it, orbCornerFromWire(it.wire)) }
        assertEquals(OrbCorner.BOTTOM_END, orbCornerFromWire(null))
        assertEquals(OrbCorner.BOTTOM_END, orbCornerFromWire("middle"))
    }

    @Test
    fun `the prompt line is the owner's last message before the answer`() {
        val messages = listOf(
            true to "first question",
            false to "first answer",
            true to "second\n  question",
            false to "second answer",
        )
        assertEquals("first question", promptBefore(messages, 1))
        assertEquals("second question", promptBefore(messages, 3))
        assertEquals("", promptBefore(messages, -1))
        assertEquals("", promptBefore(messages, 0))
    }

    @Test
    fun `quoted reply context is not shown as the prompt`() {
        val sent = "$REPLY_CONTEXT\n> some quote\n> more\n\nwhat about this?"
        assertEquals("what about this?", promptBefore(listOf(true to sent, false to "answer"), 1))
    }
}
