// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.designsystem

import com.speda.heartbreaker.designsystem.theme.Look
import com.speda.heartbreaker.designsystem.theme.ThemeEngine
import com.speda.heartbreaker.designsystem.theme.ThemeTokens
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.luminance
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * Logic-parity gate (plan §7 #1). Asserts the Kotlin [ThemeEngine] reproduces
 * theme.ts `buildThemeVars` / `deriveAccents` BYTE-FOR-BYTE for every brand
 * accent + the war-room amber, against fixtures dumped from the shipping TS by
 * packages/heartbreaker/scripts/gen-theme.mjs.
 *
 * If this fails after a theme.ts change, regenerate the fixture and reconcile —
 * do not loosen the assertion.
 */
class ThemeEngineTest {

    private data class Fixtures(
        val accents: Map<String, String>,
        val themeVars: Map<String, Map<String, Map<String, String>>>,
        val accentFamily: Map<String, Triple<String, String, String>>,
    )

    private fun loadFixtures(): Fixtures {
        val stream = javaClass.classLoader?.getResourceAsStream("fixtures/theme_vars.json")
            ?: error("theme_vars.json missing — run gen-theme.mjs")
        val root = Json.parseToJsonElement(stream.readBytes().decodeToString()).jsonObject

        val accents = root.getValue("accents").jsonObject
            .mapValues { it.value.jsonPrimitive.content }

        val themeVars = root.getValue("themeVars").jsonObject.mapValues { (_, agents) ->
            agents.jsonObject.mapValues { (_, vars) -> vars.jsonObject.mapValues { it.value.jsonPrimitive.content } }
        }

        val accentFamily = root.getValue("accentFamily").jsonObject.mapValues { (_, fam) ->
            val o = fam.jsonObject
            Triple(
                o.getValue("accent").jsonPrimitive.content,
                o.getValue("bright").jsonPrimitive.content,
                o.getValue("dim").jsonPrimitive.content,
            )
        }
        return Fixtures(accents, themeVars, accentFamily)
    }

    @Test
    fun buildThemeVars_matches_typescript_for_every_theme_and_agent() {
        val fx = loadFixtures()
        assertEquals(ThemeTokens.THEMES.keys, fx.themeVars.keys)

        for ((theme, agents) in fx.themeVars) for ((agent, expected) in agents) {
            assertEquals(9, agents.size)
            val actual = ThemeEngine.buildThemeVars(fx.accents.getValue(agent), theme)

            // Same key set.
            assertEquals("[$theme/$agent] token keys differ", expected.keys, actual.keys)
            // Same value for every token — the byte-for-byte parity check.
            for ((key, expectedValue) in expected) {
                assertEquals("[$theme/$agent] $key mismatch", expectedValue, actual.getValue(key))
            }
        }
    }

    @Test
    fun deriveAccents_matches_typescript() {
        val fx = loadFixtures()
        for ((agent, accent) in fx.accents) {
            val (eAccent, eBright, eDim) = fx.accentFamily.getValue(agent)
            val a = ThemeEngine.deriveAccents(accent)
            assertEquals("[$agent] accent", eAccent, a.accent)
            assertEquals("[$agent] bright", eBright, a.bright)
            assertEquals("[$agent] dim", eDim, a.dim)
        }
    }

    @Test
    fun buildPalette_resolves_without_throwing_for_every_agent() {
        val fx = loadFixtures()
        for (theme in Look.IDS) for ((_, accent) in fx.accents) {
            val palette = ThemeEngine.buildPalette(accent, theme)
            // Accent family carries the exact brand hue (alpha 1).
            assertEquals(1f, palette.accent.alpha)
        }
    }

    /** WCAG contrast of body text on the surfaces it sits on, for every theme and agent. */
    @Test
    fun text_stays_readable_in_every_theme() {
        fun light(c: Color) = c.luminance().toDouble()
        fun contrast(a: Color, b: Color) = (maxOf(light(a), light(b)) + 0.05) / (minOf(light(a), light(b)) + 0.05)
        for (theme in Look.IDS) for ((agent, accent) in ThemeTokens.AGENTS) {
            val p = ThemeEngine.buildPalette(accent, theme)
            for (back in p.field.ifEmpty { listOf(p.void, p.base) }) {
                assertTrue("[$theme/$agent] text", contrast(p.text, back) >= 7.0)
                assertTrue("[$theme/$agent] dim text", contrast(p.textDim, back) >= 4.5)
            }
            if (p.bgUserBubble.alpha == 1f) assertTrue("[$theme/$agent] bubble", contrast(p.text, p.bgUserBubble) >= 4.5)
        }
    }
}
