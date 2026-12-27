// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.domain

import org.junit.Assert.assertEquals
import org.junit.Test

/** Mirrors the desktop cases in packages/heartbreaker/tests/voice-replay.test.cjs. */
class SpeakableTest {
    private fun spoken(text: String) = splitSentences(SpeakableFilter().speakable(text)).sentences

    @Test
    fun everyLineOfAListIsItsOwnUtterance() = assertEquals(
        listOf("Heading", "First point.", "Second point.", "\"Quoted\" point 3.", "Last."),
        spoken("Heading\n\n- First point.\n- Second point.\n- \"Quoted\" point 3.\nLast."),
    )

    @Test
    fun aOneLineFormulaOrFenceNeverSilencesTheTextAfterIt() = assertEquals(
        listOf("is the area.", "Next line.", "Still speaking.", "The end."),
        spoken("\$\$x^2\$\$ is the area.\nNext line.\n```code```\nStill speaking.\n\$\$\ny\n\$\$\nThe end."),
    )
}
