// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.domain

import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * The phone half of the canvas parity contract. `fixtures/canvas_v1.json` is
 * generated from the desktop splitter (heartbreaker `lib/voicePanels.ts`), and
 * Heartbreaker's `canvas-split.test.cjs` checks the same file — so a reply is
 * cut into the same windows, titles and narration on both clients.
 */
class CanvasSplitTest {

    @Serializable
    private data class Window(val id: String, val kind: String, val title: String, val source: String)

    @Serializable
    private data class Case(
        val name: String,
        val streaming: Boolean,
        val text: String,
        val panels: List<Window>,
        val caption: String,
    )

    @Serializable
    private data class Fixture(val cases: List<Case>)

    private val json = Json { ignoreUnknownKeys = true }

    private fun fixture(): Fixture =
        json.decodeFromString(javaClass.classLoader!!.getResource("fixtures/canvas_v1.json")!!.readText())

    @Test
    fun everyFixtureCaseSplitsExactlyAsTheDesktopDoes() {
        val cases = fixture().cases
        assertTrue(cases.size >= 10)
        for (c in cases) {
            val visible = renderableReply(c.text, c.streaming)
            val panels = splitCanvasPanels(visible).map { Window(it.id, it.kind.wire, it.title, it.source) }
            assertEquals(c.name, c.panels, panels)
            assertEquals(c.name, c.caption, captionOf(visible))
        }
    }

    @Test
    fun windowsLiftedFromOutsideAFenceRenderThroughTheirOwnRenderer() {
        val panels = splitCanvasPanels("Energy:\n$$\nE = mc^2\n$$\n| A | B |\n|---|---|\n| 1 | 2 |")
        assertEquals(listOf("math", "table"), panels.map { it.info })
        assertEquals("$$\nE = mc^2\n$$", panels[0].body)
        assertEquals("| A | B |\n|---|---|\n| 1 | 2 |", panels[1].body)
    }

    @Test
    fun fencedWindowsKeepTheirInfoLineAndRawBodyForTheFenceDispatcher() {
        val panel = splitCanvasPanels("```chart | Revenue / Monthly\n{\"type\":\"line\"}\n```").single()
        assertEquals("chart | Revenue / Monthly", panel.info)
        assertEquals("{\"type\":\"line\"}", panel.body)
        assertEquals("REVENUE_MONTHLY", panel.title)
    }

    @Test
    fun widgetAliasesAreOneKind() {
        for (lang in listOf("html", "htm", "widget", "svg")) assertEquals(lang, PanelKind.WIDGET, fenceKindOf("$lang | X"))
        assertEquals(PanelKind.CODE, fenceKindOf("kotlin"))
        assertEquals(PanelKind.MATH, fenceKindOf("math"))
    }
}
