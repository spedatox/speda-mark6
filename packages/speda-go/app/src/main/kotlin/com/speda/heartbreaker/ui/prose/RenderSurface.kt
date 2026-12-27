// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.ui.prose

import com.speda.heartbreaker.designsystem.theme.hud
import com.speda.heartbreaker.designsystem.theme.hbCorner
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.text.BasicText
import androidx.compose.runtime.Composable
import androidx.compose.runtime.compositionLocalOf
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.speda.heartbreaker.designsystem.theme.HbPalette
import com.speda.heartbreaker.designsystem.theme.LocalHbPalette
import com.speda.heartbreaker.designsystem.theme.Tone
import com.speda.heartbreaker.designsystem.type.HbType
import com.speda.heartbreaker.i18n.LocalStrings

/**
 * Where a rich block is being drawn. Port of the desktop's `lib/renderSurface`.
 *
 * In chat the default applies and every block looks exactly as it always has.
 * On the voice board each block sits in a WINDOW: the window gives it the title
 * the agent authored and an Expand control, and an expanded window lets the
 * block take the room a phone screen actually has (a taller map, a taller plot).
 *
 * [title] and [onExpand] belong to the window's header, so the first
 * [ChartPanel] inside a window claims them and hands its own content a surface
 * without them — a block that nests a second panel never repeats the title.
 */
data class RenderSurface(
    /** Drawn on the voice board rather than in the transcript. */
    val canvas: Boolean = false,
    /** Drawn in the full-screen Expand view. */
    val expanded: Boolean = false,
    /** The window's authored title, `MAIN_SUB`. Null outside a window header. */
    val title: String? = null,
    /** Expand (or, when [expanded], restore). Null where there is nothing to toggle. */
    val onExpand: (() -> Unit)? = null,
)

val LocalRenderSurface = compositionLocalOf { RenderSurface() }

/** `MAIN_SUB` → main in white, `_SUB` in the accent — every panel header's split. */
fun mainSubTitle(title: String, palette: HbPalette): AnnotatedString {
    val i = title.indexOf('_')
    return buildAnnotatedString {
        withStyle(SpanStyle(color = Tone.white)) { append(if (i > -1) title.substring(0, i) else title) }
        if (i > -1) withStyle(SpanStyle(color = palette.accent)) { append(title.substring(i)) }
    }
}

/** The Expand / Restore control on a window header. Small, flat, and on the
 *  right — chrome on a presentation surface should not compete with the board. */
@Composable
fun WindowExpandChip(expanded: Boolean, onClick: () -> Unit, modifier: Modifier = Modifier) {
    val palette = LocalHbPalette.current
    val strings = LocalStrings.current.voiceMode
    val shape = hbCorner(5.dp)
    BasicText(
        AnnotatedString((if (expanded) strings.restore else strings.expand).hud()),
        modifier = modifier
            .clip(shape)
            .background(palette.accent.copy(alpha = 0.08f))
            .border(1.dp, palette.accent.copy(alpha = 0.28f), shape)
            .clickable(role = Role.Button, onClick = onClick)
            .padding(horizontal = 8.dp, vertical = 3.dp),
        style = HbType.label.copy(fontSize = 9.5.sp, color = palette.accentBright),
    )
}
