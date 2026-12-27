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
import androidx.compose.ui.graphics.SolidColor
import com.speda.heartbreaker.designsystem.theme.LocalHbPalette
import com.speda.heartbreaker.designsystem.theme.ThemeEngine
import com.speda.heartbreaker.designsystem.theme.ThemeTokens

/** Static backdrop: OLED black in Stark and Stealth, lit in Modern. No frame clock, moving blobs, offscreen layers or blur. */
@Composable
fun AmbientBackground(modifier: Modifier = Modifier) {
    val palette = LocalHbPalette.current
    Box(
        modifier.fillMaxSize().drawWithCache {
            val brush = when {
                palette.field.isNotEmpty() -> Brush.linearGradient(
                    0f to palette.field[0], 0.38f to palette.field[1], 0.72f to palette.field[2], 1f to palette.field[3],
                    start = Offset(size.width, 0f), end = Offset(0f, size.height),
                )
                else -> SolidColor(ThemeEngine.parseHex(ThemeTokens.BLACK))
            }
            onDrawBehind { drawRect(brush) }
        },
    )
}
