// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.designsystem.theme

import androidx.compose.foundation.shape.CornerSize
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.TextUnit
import androidx.compose.ui.unit.em
import java.util.Locale

/** What a theme changes from Stark. Written in profile/theme.ts, generated into [ThemeTokens.THEMES]. */
class ThemeSpec(
    val hex: Map<String, String> = emptyMap(),
    val rgba: Map<String, Pair<String, String>> = emptyMap(),
    val evenLight: Boolean = false,
    val accentFloor: Double = 0.0,
    val accentTint: List<Double>? = null,
    val field: List<String>? = null,
    val tones: Map<String, String> = emptyMap(),
    val huedTones: Map<String, String> = emptyMap(),
    val fonts: String = "stark",
    val corners: Float = 1f,
    val plainType: Boolean = false,
    /** Real glass: backdrop blur and a lit rim. */
    val glass: Boolean = true,
    /** Resting rim as white or accent alpha; null keeps [ThemeTokens.EDGE]. */
    val rimWhite: Float? = null,
    val rimAccent: Float? = null,
)

/**
 * The theme being worn. Compose state, so whatever reads a tone, a corner or a
 * font redraws when the owner picks another theme. [HbTheme] is the only writer.
 */
object Look {
    const val DEFAULT = "stark"
    val IDS: List<String> get() = ThemeTokens.THEMES.keys.toList()

    var id: String by mutableStateOf(DEFAULT)
        private set
    private var tones: List<Color> by mutableStateOf(resolve(DEFAULT, ThemeTokens.AGENTS.getValue("speda")))

    val spec: ThemeSpec get() = ThemeTokens.THEMES.getValue(id)

    /** Sentence case and natural spacing instead of the HUD's wide capitals. */
    val plain: Boolean get() = spec.plainType

    /** The lit glass material belongs to Stark alone. */
    val stark: Boolean get() = id == "stark"

    /** Stealth lays its screens out as lists on black, with no panels. */
    val stealth: Boolean get() = id == "stealth"

    /** Mark I is an MS-DOS machine: a prompt on black, windows in double lines. */
    val dos: Boolean get() = id == "mark1"

    internal fun tone(index: Int): Color = tones[index]

    internal fun wear(next: String, accent: String) {
        val known = if (next in ThemeTokens.THEMES) next else DEFAULT
        if (known == id && spec.huedTones.isEmpty()) return
        id = known
        tones = resolve(known, accent)
    }

    private fun resolve(theme: String, accent: String): List<Color> {
        val spec = ThemeTokens.THEMES.getValue(theme)
        val hued = if (spec.huedTones.isEmpty()) emptyMap() else ThemeEngine.buildThemeVars(accent, theme)
        return ThemeTokens.TONES.map { (name, hex) -> ThemeEngine.parseHex(hued[name] ?: spec.tones[name] ?: hex) }
    }
}

/** Rounded corners on the current theme's scale. Use instead of RoundedCornerShape. */
fun hbCorner(size: Dp): RoundedCornerShape = RoundedCornerShape(size * Look.spec.corners)

fun hbCorner(topStart: Dp, topEnd: Dp, bottomEnd: Dp, bottomStart: Dp): RoundedCornerShape = Look.spec.corners.let {
    RoundedCornerShape(topStart * it, topEnd * it, bottomEnd * it, bottomStart * it)
}

/** A pill. Themes that are square stay square. */
fun hbPill(): RoundedCornerShape =
    if (Look.spec.corners < 1f) hbCorner(HB_SQUARE_PILL) else RoundedCornerShape(CornerSize(percent = 50))

private val HB_SQUARE_PILL = Dp(12f)

/** HUD letter spacing in em; plain and monospaced themes set their words normally. */
val Double.tracked: TextUnit get() = if (Look.plain || Look.spec.fonts == "mono") 0.em else this.em

/** HUD capitals, unless the theme writes in sentence case. */
fun String.hud(locale: Locale = Locale.getDefault()): String = if (Look.plain) this else uppercase(locale)
