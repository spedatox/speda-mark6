// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.ui.shell

import com.speda.heartbreaker.designsystem.theme.Look
import com.speda.heartbreaker.designsystem.theme.tracked
import androidx.compose.foundation.clickable
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.speda.heartbreaker.designsystem.glass.HbGlassShape
import com.speda.heartbreaker.designsystem.glass.HbGlassState
import com.speda.heartbreaker.designsystem.glass.hbGlass
import com.speda.heartbreaker.designsystem.glass.hbSeamBottom
import com.speda.heartbreaker.designsystem.icons.HbGlyphs
import com.speda.heartbreaker.designsystem.theme.LocalHbPalette
import com.speda.heartbreaker.designsystem.theme.Tone
import com.speda.heartbreaker.designsystem.type.HbType
import com.speda.heartbreaker.i18n.LocalStrings
import com.speda.heartbreaker.ui.HbText

/**
 * The 40dp frosted header plate with a bottom seam — a port of Header.tsx at the
 * mobile breakpoint. Everything tagged `hb-hide-sm` in the web (MONITOR No.1, the
 * magnifier, MSGS, PROCESSING/STANDBY, FORGE LINK) is correctly absent.
 *
 * Mobile-specific: WAR ROOM / COMMS / SYS moved to the sidebar's profile menu, so
 * the session title gets the whole plate to breathe in — titles are long and a
 * phone header can't carry three labelled buttons and a title at once.
 */
@Composable
fun AppHeader(
    sessionTitle: String?,
    onToggleSidebar: () -> Unit,
    modifier: Modifier = Modifier,
    onRoomActions: (() -> Unit)? = null,
    roomActionsLabel: String = "Conversation participants",
) {
    val palette = LocalHbPalette.current
    val t = LocalStrings.current
    Row(
        modifier = modifier
            .fillMaxWidth()
            .height(if (Look.stealth) 48.dp else 40.dp)
            .then(if (Look.stealth || Look.dos) Modifier else Modifier.background(if (Look.plain) Color.Transparent else palette.void).hbSeamBottom())
            .padding(horizontal = 10.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        // Panel toggle
        Box(
            Modifier
                .then(if (Look.stealth || Look.dos) Modifier.size(36.dp) else Modifier.size(width = 30.dp, height = 26.dp).hbGlass(shape = HbGlassShape.Ctl))
                .clickable(onClick = onToggleSidebar),
            contentAlignment = Alignment.Center,
        ) { HbGlyphs.Menu(palette.iconBright) }

        // Active session title — the ":ANTON VANKO" query box, now free to run
        // the width of the plate.
        if (Look.stealth || Look.dos) {
            HbText(
                sessionTitle.orEmpty(), Modifier.weight(1f),
                style = HbType.headerBar.copy(fontSize = if (Look.dos) 16.sp else 22.sp, fontWeight = FontWeight.Medium, letterSpacing = 0.02.tracked), maxLines = 1,
            )
        } else QueryBox(
            title = sessionTitle?.ifBlank { null } ?: t.sidebar.newLink,
            modifier = Modifier.weight(1f, fill = false),
        )
        if (onRoomActions != null) {
            Box(Modifier.size(36.dp).semantics { contentDescription = roomActionsLabel }.clickable(onClick = onRoomActions), contentAlignment = Alignment.Center) {
                HbText("···", style = HbType.headerBar, color = palette.iconBright)
            }
        }
    }
}

/** `.hb-query-box` — glass pill, a cyan ':' prefix, caps Rajdhani title. */
@Composable
private fun QueryBox(title: String, modifier: Modifier = Modifier) {
    val palette = LocalHbPalette.current
    Row(
        modifier = modifier
            .heightIn(min = 22.dp)
            .hbGlass(shape = HbGlassShape.Pill)
            .padding(start = 8.dp, end = 10.dp, top = 2.dp, bottom = 2.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(4.dp),
    ) {
        HbText(":", style = HbType.headerBar.copy(fontSize = 12.sp, fontWeight = FontWeight.Bold), color = palette.accentBright)
        HbText(
            title,
            style = HbType.headerBar.copy(fontSize = 12.sp, fontWeight = FontWeight.SemiBold, letterSpacing = 0.14.tracked),
            color = Tone.textBrand,
            caps = true,
            maxLines = 1,
        )
    }
}

