// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.designsystem.background

import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.drawWithCache
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.TileMode
import androidx.compose.ui.unit.dp
import com.speda.heartbreaker.designsystem.theme.LocalHbPalette
import com.speda.heartbreaker.designsystem.theme.Look
import com.speda.heartbreaker.designsystem.theme.ThemeEngine
import com.speda.heartbreaker.designsystem.theme.ThemeTokens
import com.speda.heartbreaker.designsystem.theme.Tone

/** Static backdrop: OLED black in Stark and Stealth, lit in the themes that light it. No frame clock, moving blobs, offscreen layers or blur. */
@Composable
fun AmbientBackground(modifier: Modifier = Modifier) {
    val palette = LocalHbPalette.current
    val look = Look.id
    Box(
        modifier.fillMaxSize().drawWithCache {
            val brush = when {
                palette.field.isNotEmpty() -> Brush.linearGradient(
                    0f to palette.field[0], 0.38f to palette.field[1], 0.72f to palette.field[2], 1f to palette.field[3],
                    start = Offset(size.width, 0f), end = Offset(0f, size.height),
                )
                look == "mark1" -> Brush.radialGradient(
                    0f to palette.steel, 0.58f to palette.base, 1f to palette.void,
                    center = Offset(size.width / 2f, size.height * 0.45f), radius = size.height * 0.7f,
                )
                else -> SolidColor(ThemeEngine.parseHex(ThemeTokens.BLACK))
            }
            onDrawBehind { drawRect(brush) }
        },
    )
}

/** Mark I's scan lines, drawn over everything it wraps. */
fun Modifier.hbVeil(): Modifier = if (Look.id != "mark1") this else drawWithCache {
    val line = 1.dp.toPx()
    val lines = Brush.verticalGradient(
        0f to Tone.black.copy(alpha = 0.24f), 0.33f to Tone.black.copy(alpha = 0.24f),
        0.34f to Color.Transparent, 1f to Color.Transparent,
        startY = 0f, endY = line * 3f, tileMode = TileMode.Repeated,
    )
    onDrawWithContent { drawContent(); drawRect(lines) }
}
