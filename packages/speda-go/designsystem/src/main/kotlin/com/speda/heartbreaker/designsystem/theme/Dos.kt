// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.designsystem.theme

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.padding
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.drawWithContent
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.BlendMode
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.CompositingStrategy
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.unit.dp

/* Mark I's screen furniture; the desktop's is theme/dos.css. */

/** The palette inside a window: the fill is lit, so the words on it are brighter. */
fun HbPalette.onPanel(): HbPalette = copy(
    text = Tone.white, textDim = Tone.textFrost, textFaint = text, icon = Tone.textFrost, iconDim = text, iconBright = Tone.white,
    accent = accentBright, accentDim = Tone.textFrost,
)

/** Everything in [content] is drawn on a filled window, in Mark I. */
@Composable
fun DosPanel(content: @Composable () -> Unit) {
    val palette = LocalHbPalette.current
    CompositionLocalProvider(LocalHbPalette provides if (Look.dos) palette.onPanel() else palette, content = content)
}

/** A window: filled with the agent's colour inside a double line. */
fun Modifier.dosWindow(palette: HbPalette, fill: Color = palette.petrol): Modifier = background(fill).drawWithContent {
    drawContent()
    val line = 1.dp.toPx()
    for (inset in listOf(line * 0.5f, line * 3.5f)) {
        drawRect(palette.accentBright, Offset(inset, inset), Size(size.width - inset * 2, size.height - inset * 2), style = Stroke(line))
    }
}.padding(4.dp)

/** Prints a picture in character cells. */
fun Modifier.dosCells(): Modifier = graphicsLayer(compositingStrategy = CompositingStrategy.Offscreen).drawWithContent {
    drawContent()
    val step = 6.dp.toPx()
    val gap = 1.5.dp.toPx()
    var at = step - gap
    while (at < maxOf(size.width, size.height)) {
        drawRect(Color.Black, Offset(0f, at), Size(size.width, gap), blendMode = BlendMode.Clear)
        drawRect(Color.Black, Offset(at, 0f), Size(gap, size.height), blendMode = BlendMode.Clear)
        at += step
    }
}
