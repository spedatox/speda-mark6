// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.domain

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/** The phone board's layout rules — the mobile counterpart of the desktop packer. */
class CanvasLayoutTest {

    @Test
    fun `bare bodies get a frame, styled cards get a strip, panels frame themselves`() {
        assertEquals(WindowFrame.FRAMED, windowFrame(PanelKind.MATH))
        assertEquals(WindowFrame.FRAMED, windowFrame(PanelKind.TABLE))
        for (k in listOf(PanelKind.MAP, PanelKind.CALENDAR, PanelKind.CODE, PanelKind.WIDGET)) {
            assertEquals(k.name, WindowFrame.STRIP, windowFrame(k))
        }
        for (k in listOf(PanelKind.CHART, PanelKind.STAT, PanelKind.CARD, PanelKind.ACTIVITY, PanelKind.NARRATION)) {
            assertEquals(k.name, WindowFrame.PANEL, windowFrame(k))
        }
    }

    @Test
    fun `every kind has exactly one frame`() {
        PanelKind.entries.forEach { windowFrame(it) }
    }

    @Test
    fun `stat tiles pair even on a narrow phone`() {
        assertFalse(windowFillsRow(PanelKind.STAT, wide = false))
        assertFalse(windowFillsRow(PanelKind.STAT, wide = true))
    }

    @Test
    fun `on a narrow phone everything but a stat tile takes the row`() {
        PanelKind.entries.filter { it != PanelKind.STAT }.forEach {
            assertTrue(it.name, windowFillsRow(it, wide = false))
        }
    }

    @Test
    fun `on a wide screen mid-sized kinds share a row and wide kinds keep it`() {
        for (k in listOf(PanelKind.IMAGE, PanelKind.CARD, PanelKind.QUOTE, PanelKind.ACTIVITY, PanelKind.NARRATION)) {
            assertFalse(k.name, windowFillsRow(k, wide = true))
        }
        for (k in listOf(PanelKind.CHART, PanelKind.MAP, PanelKind.TABLE, PanelKind.WIDGET, PanelKind.CODE)) {
            assertTrue(k.name, windowFillsRow(k, wide = true))
        }
    }

    @Test
    fun `only panning kinds disable the pager swipe`() {
        assertEquals(setOf(PanelKind.MAP, PanelKind.WIDGET), PANNABLE_KINDS)
    }

    @Test
    fun `windows arriving together stagger and the slot is capped`() {
        val arrival = HashMap<String, Int>()
        val slots = assignArrival(listOf("a", "b", "c", "d", "e", "f"), arrival)
        assertEquals(listOf(0, 1, 2, 3, 4, 4), listOf("a", "b", "c", "d", "e", "f").map { slots[it] })
    }

    @Test
    fun `a window keeps its slot and a late arrival enters at once`() {
        val arrival = HashMap<String, Int>()
        assignArrival(listOf("a", "b"), arrival)
        val next = assignArrival(listOf("a", "b", "c"), arrival)
        assertEquals(0, next["a"])
        assertEquals(1, next["b"])
        assertEquals(0, next["c"])
    }
}
