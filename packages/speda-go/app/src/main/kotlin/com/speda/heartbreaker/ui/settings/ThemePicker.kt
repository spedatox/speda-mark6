// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.ui.settings

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.speda.heartbreaker.designsystem.theme.LocalAccentHex
import com.speda.heartbreaker.designsystem.theme.LocalHbPalette
import com.speda.heartbreaker.designsystem.theme.Look
import com.speda.heartbreaker.designsystem.theme.ThemeEngine
import com.speda.heartbreaker.designsystem.theme.ThemeTokens
import com.speda.heartbreaker.designsystem.type.HbType
import com.speda.heartbreaker.ui.HbText

/** Two cards a row, each drawn from its theme's own palette in the agent's colour. */
@Composable
internal fun ThemePicker(current: String, names: Map<String, Pair<String, String>>, onPick: (String) -> Unit) {
    Column(Modifier.selectableGroup(), verticalArrangement = Arrangement.spacedBy(16.dp)) {
        Look.IDS.chunked(2).forEach { pair ->
            Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                pair.forEach { id ->
                    val (name, note) = names.getValue(id)
                    Column(Modifier.weight(1f).selectable(selected = id == current, role = Role.RadioButton) { onPick(id) }) {
                        Miniature(id, id == current)
                        Spacer(Modifier.height(8.dp))
                        HbText(name, style = HbType.read.copy(fontSize = 14.sp))
                        HbText(note, style = HbType.read.copy(fontSize = 12.sp, lineHeight = 16.sp), color = LocalHbPalette.current.textDim)
                    }
                }
            }
        }
    }
}

@Composable
private fun Miniature(id: String, chosen: Boolean) {
    val accent = LocalAccentHex.current
    val p = remember(id, accent) { ThemeEngine.buildPalette(accent, id) }
    val corners = ThemeTokens.THEMES.getValue(id).corners
    val frame = RoundedCornerShape(12.dp)
    val ring = LocalHbPalette.current.let { if (chosen) it.accentBright else it.line }
    Canvas(Modifier.fillMaxWidth().height(104.dp).clip(frame).border(if (chosen) 2.dp else 1.dp, ring, frame)) {
        val gap = 12.dp.toPx()
        fun corner(dp: Float) = CornerRadius(dp.dp.toPx() * corners)
        if (p.field.isEmpty()) drawRect(p.void)
        else drawRect(Brush.linearGradient(p.field, Offset(size.width, 0f), Offset(0f, size.height)))
        if (id == "mark1") drawRect(Brush.radialGradient(listOf(p.steel, p.void), center, size.width * 0.7f))
        // The name, his message, a reply, the composer.
        drawRoundRect(if (p.field.isEmpty()) p.accent else Color.White, Offset(gap, gap), Size(size.width * 0.38f, 9.dp.toPx()), corner(2f))
        drawRoundRect(p.bgUserBubble, Offset(size.width * 0.58f, 31.dp.toPx()), Size(size.width * 0.42f - gap, 16.dp.toPx()), corner(7f))
        drawRect(p.textDim, Offset(gap, 54.dp.toPx()), Size(size.width * 0.55f, 3.dp.toPx()))
        drawRect(p.textFaint, Offset(gap, 61.dp.toPx()), Size(size.width * 0.35f, 3.dp.toPx()))
        val top = size.height - gap - 20.dp.toPx()
        drawRoundRect(p.glassTintHi, Offset(gap, top), Size(size.width - gap * 2, 20.dp.toPx()), corner(9f))
        drawRoundRect(p.accent, Offset(size.width - gap - 17.dp.toPx(), top + 3.dp.toPx()), Size(14.dp.toPx(), 14.dp.toPx()), corner(6f))
        if (id == "mark1") {
            var y = 0f
            while (y < size.height) { drawRect(Color.Black.copy(alpha = 0.24f), Offset(0f, y), Size(size.width, 1.dp.toPx())); y += 3.dp.toPx() }
        }
    }
}
