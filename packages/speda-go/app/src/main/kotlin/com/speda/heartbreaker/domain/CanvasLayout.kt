// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.domain

/**
 * How the phone lays out the voice board — the mobile counterpart of the
 * desktop packer (`lib/voicePanels.ts` `pack`).
 *
 * The desktop floats windows at reading sizes and lets the owner drag them.
 * A phone has one hand and one column, so the same rules are expressed as a
 * flow: windows stay in staged order, a stat tile stays small (the desktop keeps
 * it at 280px so a board of figures reads as a row of figures), and on a wide
 * screen the mid-sized kinds share a row the way they do on the desktop.
 */

/** Who draws a window's frame and header. */
enum class WindowFrame {
    /** The block's own [ChartPanel][com.speda.heartbreaker.ui.prose.ChartPanel]
     *  is the frame; the window title and Expand land in its header. */
    PANEL,

    /** The block brings no frame (LaTeX, a table) — the window supplies one,
     *  the desktop's `FRAMED` set. */
    FRAMED,

    /** The block draws its own styled card (map, calendar, widget, code); the
     *  window adds a title strip above it rather than a second border around it. */
    STRIP,
}

fun windowFrame(kind: PanelKind): WindowFrame = when (kind) {
    PanelKind.MATH, PanelKind.TABLE -> WindowFrame.FRAMED
    PanelKind.MAP, PanelKind.CALENDAR, PanelKind.CODE, PanelKind.WIDGET -> WindowFrame.STRIP
    else -> WindowFrame.PANEL
}

/** Kinds that share a row on a wide screen (≥ 600dp). The desktop's base widths
 *  for these are 340–480px; everything at 500px or more keeps the full width. */
private val HALF_WIDTH_WHEN_WIDE = setOf(
    PanelKind.IMAGE, PanelKind.ARTICLE, PanelKind.CARD, PanelKind.TIMELINE,
    PanelKind.QUOTE, PanelKind.MATH, PanelKind.ACTIVITY, PanelKind.NARRATION,
)

/** Whether a window takes the whole row. A stat tile never does — two figures
 *  side by side, even on a phone in portrait. */
fun windowFillsRow(kind: PanelKind, wide: Boolean): Boolean = when {
    kind == PanelKind.STAT -> false
    wide && kind in HALF_WIDTH_WHEN_WIDE -> false
    else -> true
}

/**
 * Kinds that take horizontal drags themselves — a map pans, a widget has
 * sliders, a diagram zooms. In the Expand view the swipe between windows is
 * switched off for these, or every pan would turn the page; the arrows still work.
 */
val PANNABLE_KINDS = setOf(PanelKind.MAP, PanelKind.WIDGET)

/**
 * The entrance delay slot for each window, assigned the first time it is seen:
 * windows that arrive together stagger (0, 1, 2… capped at 4), a window that
 * arrives alone enters at once. [arrival] carries what has already been seen,
 * so a window keeps its slot as the board re-parses on every delta. Port of the
 * `arrival` map in `VoiceCanvas.tsx`.
 */
fun assignArrival(keys: List<String>, arrival: MutableMap<String, Int>): Map<String, Int> {
    var batch = 0
    return keys.associateWith { key -> arrival.getOrPut(key) { minOf(batch++, 4) } }
}
