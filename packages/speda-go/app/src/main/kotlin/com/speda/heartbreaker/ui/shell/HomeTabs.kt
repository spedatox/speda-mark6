// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.ui.shell

import com.speda.heartbreaker.designsystem.theme.Look
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.selection.selectable
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import com.speda.heartbreaker.designsystem.icons.HbGlyphs
import com.speda.heartbreaker.designsystem.theme.LocalHbPalette
import com.speda.heartbreaker.designsystem.theme.hbPill
import com.speda.heartbreaker.i18n.LocalStrings

enum class HomeTab { Chat, News, Projects, Systems }

/** The main screens, under the input box. Chats stay in the drawer. */
@Composable
fun HomeTabs(current: HomeTab, onSelect: (HomeTab) -> Unit, modifier: Modifier = Modifier) {
    val palette = LocalHbPalette.current
    val t = LocalStrings.current
    Row(
        modifier.fillMaxWidth().then(if (Look.dos) Modifier.background(palette.text) else Modifier).navigationBarsPadding()
            .then(if (Look.dos) Modifier else Modifier.padding(start = 14.dp, end = 14.dp, top = 4.dp, bottom = 6.dp)),
        horizontalArrangement = Arrangement.SpaceAround,
    ) {
        HomeTab.entries.forEach { tab ->
            val on = tab == current
            val ink = if (Look.dos && !on) palette.void else if (on) palette.text else palette.icon
            val label = when (tab) {
                HomeTab.Chat -> t.news.chat
                HomeTab.News -> t.news.title
                HomeTab.Projects -> t.projects.nav
                HomeTab.Systems -> t.news.systems
            }
            Box(
                Modifier.clip(hbPill()).background(if (on && Look.dos) palette.void else if (on && !Look.stealth) palette.glassTintHi else Color.Transparent)
                    .selectable(selected = on, role = Role.Tab) { onSelect(tab) }
                    .semantics { contentDescription = label }.size(width = 76.dp, height = 48.dp),
                contentAlignment = Alignment.Center,
            ) {
                when (tab) {
                    HomeTab.Chat -> HbGlyphs.ChatRound(ink, 22.dp)
                    HomeTab.News -> HbGlyphs.News(ink, 22.dp)
                    HomeTab.Projects -> HbGlyphs.Folder(ink, 22.dp)
                    HomeTab.Systems -> HbGlyphs.Grid(ink, 22.dp)
                }
                if (on && Look.stealth) Box(Modifier.align(Alignment.BottomCenter).size(width = 24.dp, height = 3.dp).clip(hbPill()).background(palette.accent))
            }
        }
    }
}
