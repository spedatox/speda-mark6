// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.designsystem.theme

import androidx.compose.ui.graphics.Color
import com.speda.heartbreaker.designsystem.color.ColorMath

/**
 * ════════════════════════════════════════════════════════════════════════════
 *  THE colour system, ported from profile/theme.ts. One accent in → the ENTIRE
 *  palette out, re-hued. [buildThemeVars] reproduces the TS function's output
 *  map exactly (the fixture-tested parity surface); [buildPalette] turns that
 *  map into a typed [HbPalette] of Compose colours for the UI.
 * ════════════════════════════════════════════════════════════════════════════
 */
object ThemeEngine {

    data class Accents(val accent: String, val bright: String, val dim: String)

    /** Derive the bright (active) and dim shades from a single accent hex. */
    fun deriveAccents(accent: String): Accents {
        val s = ColorMath.rgbToHsl(ColorMath.hexToRgb(accent)).s
        val voidColor = if (s == 0.0) ThemeTokens.VOID_GREY else ThemeTokens.BASE_HEX.getValue("--hb-void")
        return Accents(
            accent = accent,
            bright = ColorMath.mixWhite(accent, 0.32),
            dim = ColorMath.mix(accent, voidColor, 0.32),
        )
    }

    /** The accent as a theme shows it. */
    private fun themeAccents(accent: String, theme: ThemeSpec): Accents {
        theme.accentTint?.let { (main, bright, dim) ->
            return Accents(ColorMath.mixWhite(accent, main), ColorMath.mixWhite(accent, bright), ColorMath.mixWhite(accent, dim))
        }
        var lit = accent
        var step = 1
        while (step <= 20 && ColorMath.lightOf(ColorMath.hexToRgb(lit)) < theme.accentFloor) {
            lit = ColorMath.mixWhite(accent, step * 0.05)
            step++
        }
        return deriveAccents(lit)
    }

    /**
     * Build every CSS custom property the UI uses, re-hued to [accent].
     * Output keys + string values are identical to theme.ts `buildThemeVars`,
     * which the fixture tests assert against.
     */
    fun buildThemeVars(accent: String, themeId: String = Look.id): Map<String, String> {
        val theme = ThemeTokens.THEMES.getValue(themeId)
        val hsl = ColorMath.rgbToHsl(ColorMath.hexToRgb(accent))
        val h = hsl.h
        val sat = if (hsl.s == 0.0) 0.0 else 1.0
        val (shown, bright, dim) = themeAccents(accent, theme)
        val a = ColorMath.hexToRgb(shown)
        val br = ColorMath.hexToRgb(bright)
        val dm = ColorMath.hexToRgb(dim)
        val out = LinkedHashMap<String, String>()

        fun turn(hex: String) = if (theme.evenLight) ColorMath.rehueEven(hex, h, sat) else ColorMath.rehue(hex, h, sat)

        for ((k, hex) in ThemeTokens.BASE_HEX) {
            out[k] = ColorMath.rgbToHex(turn(theme.hex[k] ?: hex))
        }
        for ((k, spec) in ThemeTokens.BASE_RGBA) {
            val (hex, alpha) = theme.rgba[k] ?: spec
            val c = turn(hex)
            out[k] = "rgba(${ColorMath.clamp(c.r)}, ${ColorMath.clamp(c.g)}, ${ColorMath.clamp(c.b)}, $alpha)"
        }

        for ((k, hex) in theme.huedTones) {
            val c = ColorMath.rgbToHex(turn(hex))
            val rgb = ColorMath.hexToRgb(c)
            out[k] = c
            out["$k-rgb"] = "${rgb.r.toInt()}, ${rgb.g.toInt()}, ${rgb.b.toInt()}"
        }
        theme.field?.forEachIndexed { i, hex -> out["--field-${i + 1}"] = ColorMath.rgbToHex(ColorMath.rehueEven(hex, h, sat)) }

        // Accent family — the brand colour as the theme shows it (exact in Stark).
        out["--hb-cyan"] = shown
        out["--hb-cyan-bright"] = bright
        out["--hb-cyan-dim"] = dim
        out["--accent"] = shown
        out["--accent-hover"] = bright
        out["--accent-muted"] = "rgba(${a.r.toInt()}, ${a.g.toInt()}, ${a.b.toInt()}, 0.15)"
        out["--bg-active"] = "rgba(${a.r.toInt()}, ${a.g.toInt()}, ${a.b.toInt()}, 0.16)"
        out["--bg-primary"] = out["--hb-base"]!!
        out["--hb-accent-rgb"] = "${a.r.toInt()}, ${a.g.toInt()}, ${a.b.toInt()}"
        out["--hb-cyan-bright-rgb"] = "${br.r.toInt()}, ${br.g.toInt()}, ${br.b.toInt()}"
        out["--hb-cyan-dim-rgb"] = "${dm.r.toInt()}, ${dm.g.toInt()}, ${dm.b.toInt()}"
        out["--hb-bar-cyan"] = "linear-gradient(180deg, $bright 0%, $shown 70%, $dim 100%)"

        return out
    }

    /** Turn the string token map into a typed palette of Compose colours. */
    fun buildPalette(accent: String, themeId: String = Look.id): HbPalette {
        val theme = ThemeTokens.THEMES.getValue(themeId)
        val v = buildThemeVars(accent, themeId)
        fun hex(key: String) = parseHex(v.getValue(key))
        fun rgba(key: String) = parseRgba(v.getValue(key))
        return HbPalette(
            void = hex("--hb-void"),
            base = hex("--hb-base"),
            petrol = hex("--hb-petrol"),
            steel = hex("--hb-steel"),
            text = hex("--hb-text"),
            textDim = hex("--hb-text-dim"),
            textFaint = hex("--hb-text-faint"),
            bgCode = hex("--bg-code"),
            bgCodeHeader = hex("--bg-code-header"),
            icon = hex("--hb-icon"),
            iconDim = hex("--hb-icon-dim"),
            iconBright = hex("--hb-icon-bright"),
            line = rgba("--hb-line"),
            lineBright = rgba("--hb-line-bright"),
            // The resting rim is a fixed neutral white, never re-hued — it is
            // not in the token map at all (see ThemeTokens.EDGE).
            edge = theme.rimAccent?.let { hex("--hb-cyan").copy(alpha = it) }
                ?: theme.rimWhite?.let { Color.White.copy(alpha = it) }
                ?: parseRgba(ThemeTokens.EDGE),
            edgeBright = rgba("--hb-edge-bright"),
            bgSidebar = rgba("--bg-sidebar"),
            bgHover = rgba("--bg-hover"),
            bgInput = rgba("--bg-input"),
            bgUserBubble = rgba("--bg-user-bubble"),
            scrollbarThumb = rgba("--scrollbar-thumb"),
            scrollbarThumbHover = rgba("--scrollbar-thumb-hover"),
            glassTint = rgba("--glass-tint"),
            glassTint2 = rgba("--glass-tint-2"),
            glassTintHi = rgba("--glass-tint-hi"),
            glassFill = rgba("--glass-fill"),
            glassMenu = rgba("--glass-menu"),
            accent = hex("--hb-cyan"),
            accentBright = hex("--hb-cyan-bright"),
            accentDim = hex("--hb-cyan-dim"),
            accentMuted = rgba("--accent-muted"),
            bgActive = rgba("--bg-active"),
            // Semantic — fixed on every agent (theme.ts never re-hues these).
            amber = Tone.amber,
            amberBright = Tone.amberBright,
            amberDim = Color(red = 217, green = 156, blue = 68, alpha = 36), // rgba(217,156,68,0.14) → 0.14*255≈36
            red = Tone.red,
            green = Tone.green,
            field = theme.field.orEmpty().indices.map { hex("--field-${it + 1}") },
        )
    }

    // ── string → Color parsers (the token map is the single computation) ──────

    /** `#rrggbb` → Color. Public so callers can resolve a raw brand accent. */
    fun parseHex(hex: String): Color {
        val h = hex.removePrefix("#")
        return Color(
            red = h.substring(0, 2).toInt(16),
            green = h.substring(2, 4).toInt(16),
            blue = h.substring(4, 6).toInt(16),
        )
    }

    internal fun parseRgba(s: String): Color {
        val inner = s.substringAfter('(').substringBefore(')')
        val parts = inner.split(',').map { it.trim() }
        return Color(
            red = parts[0].toInt() / 255f,
            green = parts[1].toInt() / 255f,
            blue = parts[2].toInt() / 255f,
            alpha = parts[3].toFloat(),
        )
    }
}
