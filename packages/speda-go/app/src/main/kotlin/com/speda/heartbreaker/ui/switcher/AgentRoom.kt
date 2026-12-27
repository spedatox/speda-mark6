// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.ui.switcher

import com.speda.heartbreaker.designsystem.theme.dosCells
import com.speda.heartbreaker.designsystem.theme.dosWindow
import com.speda.heartbreaker.designsystem.theme.DosPanel
import androidx.compose.animation.AnimatedContent
import androidx.compose.animation.core.snap
import androidx.compose.animation.core.tween
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.togetherWith
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawing
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.layout.wrapContentSize
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.text.BasicText
import androidx.compose.foundation.verticalScroll
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.clipToBounds
import androidx.compose.ui.draw.drawWithContent
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.BlendMode
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.CompositingStrategy
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.em
import androidx.compose.ui.unit.sp
import com.speda.heartbreaker.designsystem.background.AmbientBackground
import com.speda.heartbreaker.designsystem.brand.AgentMark
import com.speda.heartbreaker.designsystem.brand.Brand
import com.speda.heartbreaker.designsystem.brand.Brands
import com.speda.heartbreaker.designsystem.brand.Finish
import com.speda.heartbreaker.designsystem.theme.LocalHbPalette
import com.speda.heartbreaker.designsystem.theme.Look
import com.speda.heartbreaker.designsystem.theme.ThemeEngine
import com.speda.heartbreaker.designsystem.theme.Tone
import com.speda.heartbreaker.designsystem.theme.hbCorner
import com.speda.heartbreaker.designsystem.theme.hbPill
import com.speda.heartbreaker.designsystem.type.HbFonts
import com.speda.heartbreaker.designsystem.type.HbType
import com.speda.heartbreaker.i18n.LocalStrings
import com.speda.heartbreaker.ui.HbText
import java.util.Locale

/**
 * Choosing an agent in every theme but Stark: the desktop's AgentRoom on a
 * phone. The room wears the focused agent's own palette, so it already looks the
 * way the app will once they are chosen. Tap an agent to look at them; the
 * button, or a second tap, switches.
 */
@Composable
fun AgentRoom(currentAgentId: String, onSelect: (String) -> Unit, onClose: () -> Unit) {
    val roster = Brands.ROSTER
    val current = if (currentAgentId == "friday") "nightcrawler" else currentAgentId
    var focused by remember { mutableIntStateOf(roster.indexOf(current).coerceAtLeast(0)) }
    val choose = { if (roster[focused] == current) onClose() else onSelect(roster[focused]) }
    val tap = { i: Int -> if (i == focused) choose() else focused = i }

    Box(
        Modifier.fillMaxSize().clipToBounds().background(Tone.black)
            .clickable(interactionSource = remember { MutableInteractionSource() }, indication = null, onClick = onClose),
    ) {
        // The next room fades in over the last one, which stays solid until it is
        // covered. A crossfade thins both at once and lets the chat show through.
        AnimatedContent(
            focused,
            transitionSpec = { fadeIn(tween(ROOM_FADE_MS)) togetherWith fadeOut(snap(ROOM_FADE_MS)) using null },
            label = "room",
        ) { i ->
            InPaletteOf(roster[i]) { AmbientBackground() }
        }
        InPaletteOf(roster[focused]) {
            when (Look.id) {
                "stealth" -> StealthRoom(roster, focused, tap, choose)
                "mark1" -> DosPanel { TerminalRoom(roster, focused, tap, choose) }
                else -> SetupRoom(roster, focused, tap, choose)
            }
        }
    }
}

private const val ROOM_FADE_MS = 300

@Composable
private fun InPaletteOf(agentId: String, content: @Composable () -> Unit) {
    val palette = remember(agentId, Look.id) { ThemeEngine.buildPalette(Brands.agentColor(agentId)) }
    CompositionLocalProvider(LocalHbPalette provides palette, content = content)
}

private fun brandOf(id: String): Brand = Brands.BRANDS[id] ?: Brands.BRANDS.getValue(Brands.DEFAULT_AGENT)

/** Modern: the setup window's page, the marks in two rows, one white button. */
@Composable
private fun SetupRoom(roster: List<String>, focused: Int, tap: (Int) -> Unit, choose: () -> Unit) {
    val palette = LocalHbPalette.current
    val t = LocalStrings.current.agentSwitcher
    BoxWithConstraints(Modifier.fillMaxSize()) {
        val id = roster[focused]
        AgentMark(
            id, Tone.white.copy(alpha = 0.03f), maxWidth * 1.7f, Finish.Flat,
            Modifier.wrapContentSize(unbounded = true).align(Alignment.TopEnd).offset(x = maxWidth * 0.55f, y = -maxWidth * 0.25f),
        )
        Column(Modifier.fillMaxSize().windowInsetsPadding(WindowInsets.safeDrawing).padding(horizontal = 20.dp, vertical = 18.dp)) {
            HbText(t.title, Modifier.padding(horizontal = 8.dp), style = HbType.read.copy(fontSize = 15.sp), color = palette.textDim)
            // One name leaves before the next arrives, so they never print over each other.
            AnimatedContent(
                id, Modifier.weight(1f),
                transitionSpec = { fadeIn(tween(190, delayMillis = 90)) togetherWith fadeOut(tween(90)) using null },
                label = "agent",
            ) { SetupAgent(brandOf(it), this@BoxWithConstraints.maxHeight > 640.dp) }
            for (row in roster.indices.chunked(4)) {
                Row(Modifier.fillMaxWidth().padding(bottom = 6.dp), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    for (i in row) {
                        val on = i == focused
                        Column(
                            Modifier.weight(1f).clip(hbCorner(18.dp))
                                .background(if (on) Tone.white.copy(alpha = 0.14f) else Color.Transparent)
                                .selectable(on) { tap(i) }.padding(top = 12.dp, bottom = 9.dp),
                            horizontalAlignment = Alignment.CenterHorizontally,
                        ) {
                            AgentMark(roster[i], Tone.white.copy(alpha = if (on) 1f else 0.6f), 34.dp, Finish.Flat)
                            Spacer(Modifier.height(8.dp))
                            HbText(brandOf(roster[i]).name, style = HbType.read.copy(fontSize = 13.sp, lineHeight = 1.3.em), color = if (on) Tone.white else palette.textDim, maxLines = 1)
                        }
                    }
                }
            }
            Spacer(Modifier.height(10.dp))
            Box(
                Modifier.fillMaxWidth().height(54.dp).clip(hbCorner(16.dp)).background(Tone.white).clickable(onClick = choose),
                contentAlignment = Alignment.Center,
            ) { HbText(t.select, style = HbType.read.copy(fontSize = 16.sp, fontWeight = FontWeight.SemiBold), color = palette.petrol) }
        }
    }
}

@Composable
private fun SetupAgent(brand: Brand, tall: Boolean) {
    var size by remember(brand.agentId) { mutableStateOf(72.sp) }
    Column(Modifier.fillMaxSize().padding(horizontal = 8.dp), verticalArrangement = Arrangement.Center) {
        if (tall) {
            AgentMark(brand.agentId, Tone.white, 124.dp)
            Spacer(Modifier.height(26.dp))
        }
        BasicText(
            brand.name.uppercase(Locale.ENGLISH),
            style = TextStyle(fontFamily = HbFonts.Ui, fontWeight = FontWeight.Bold, fontSize = size, letterSpacing = (-0.035).em, lineHeight = 1.em, color = Tone.white),
            maxLines = 1, softWrap = false,
            onTextLayout = { if (it.didOverflowWidth && size > 30.sp) size *= 0.94f },
        )
        BasicText(brand.modelNumber, style = TextStyle(fontFamily = HbFonts.Ui, fontWeight = FontWeight.Light, fontSize = 38.sp, lineHeight = 1.1.em, color = Tone.white))
        Spacer(Modifier.height(8.dp))
        HbText(brand.tagline, style = HbType.read.copy(fontSize = 15.sp, lineHeight = 1.4.em), color = LocalHbPalette.current.textDim)
    }
}

/** Stealth: a column of names under the mark's one lit edge. */
@Composable
private fun StealthRoom(roster: List<String>, focused: Int, tap: (Int) -> Unit, choose: () -> Unit) {
    val palette = LocalHbPalette.current
    val t = LocalStrings.current.agentSwitcher
    BoxWithConstraints(Modifier.fillMaxSize()) {
        AgentMark(
            roster[focused], palette.accent, maxWidth * 1.25f, Finish.Etched,
            Modifier.wrapContentSize(unbounded = true).align(Alignment.TopEnd).offset(x = maxWidth * 0.62f, y = maxWidth * 0.12f), edge = 0.2f,
        )
        Column(Modifier.fillMaxSize().windowInsetsPadding(WindowInsets.safeDrawing).padding(horizontal = 24.dp, vertical = 18.dp)) {
            HbText(t.title, style = HbType.read.copy(fontSize = 14.sp), color = palette.textDim)
            HbText(brandOf(roster[focused]).tagline, style = HbType.read.copy(fontSize = 16.sp, lineHeight = 1.5.em))
            Spacer(Modifier.weight(1f))
            roster.forEachIndexed { i, id ->
                val on = i == focused
                val brand = brandOf(id)
                Row(
                    Modifier.fillMaxWidth().height(48.dp).selectable(on) { tap(i) },
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    if (on) {
                        Box(Modifier.width(4.dp).height(28.dp).clip(hbPill()).background(palette.accent))
                        Spacer(Modifier.width(12.dp))
                    }
                    BasicText(
                        brand.name.uppercase(Locale.ENGLISH), Modifier.alignByBaseline(),
                        style = TextStyle(fontFamily = HbFonts.Ui, fontWeight = FontWeight.Medium, fontSize = 34.sp, letterSpacing = 0.06.em, color = if (on) palette.text else palette.textFaint),
                        maxLines = 1,
                    )
                    if (on) BasicText(
                        brand.modelNumber.uppercase(Locale.ENGLISH), Modifier.padding(start = 10.dp).alignByBaseline(),
                        style = TextStyle(fontFamily = HbFonts.Ui, fontWeight = FontWeight.Medium, fontSize = 16.sp, letterSpacing = 0.08.em, color = palette.accent),
                        maxLines = 1,
                    )
                }
            }
            Spacer(Modifier.height(18.dp))
            Box(
                Modifier.fillMaxWidth().height(52.dp).clip(hbCorner(18.dp)).background(palette.accent).clickable(onClick = choose),
                contentAlignment = Alignment.Center,
            ) { HbText(t.select, style = HbType.read.copy(fontSize = 16.sp, fontWeight = FontWeight.SemiBold), color = palette.void) }
        }
    }
}

/** Mark I: a menu in a DOS window. */
@Composable
private fun TerminalRoom(roster: List<String>, focused: Int, tap: (Int) -> Unit, choose: () -> Unit) {
    val palette = LocalHbPalette.current
    val t = LocalStrings.current.agentSwitcher
    val line = HbType.read.copy(fontSize = 15.sp, lineHeight = 1.4.em)
    Box(Modifier.fillMaxSize().windowInsetsPadding(WindowInsets.safeDrawing).padding(18.dp), contentAlignment = Alignment.Center) {
        Column(Modifier.fillMaxWidth().dosWindow(palette).verticalScroll(rememberScrollState())) {
            HbText(
                t.title, Modifier.fillMaxWidth().background(palette.textFaint).padding(horizontal = 18.dp, vertical = 7.dp),
                style = line.copy(fontWeight = FontWeight.Bold), color = palette.void,
            )
            Column(Modifier.fillMaxWidth().padding(vertical = 22.dp), horizontalAlignment = Alignment.CenterHorizontally) {
                AgentMark(roster[focused], palette.accent, 128.dp, Finish.Flat, Modifier.dosCells())
                Spacer(Modifier.height(16.dp))
                HbText(brandOf(roster[focused]).tagline, style = line.copy(fontSize = 13.sp), color = palette.textDim, maxLines = 1)
            }
            roster.forEachIndexed { i, id ->
                val on = i == focused
                val ink = if (on) palette.void else palette.textDim
                Row(
                    Modifier.fillMaxWidth().height(46.dp).background(if (on) palette.textFaint else Color.Transparent)
                        .selectable(on) { tap(i) }.padding(horizontal = 18.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    HbText("${i + 1}", Modifier.width(28.dp), style = line, color = ink)
                    HbText(brandOf(id).name.uppercase(Locale.ENGLISH), Modifier.weight(1f), style = line.copy(fontWeight = FontWeight.Bold), color = if (on) palette.void else palette.text, maxLines = 1)
                    HbText(brandOf(id).modelNumber, style = line, color = ink, maxLines = 1)
                }
            }
            Box(Modifier.padding(top = 14.dp).fillMaxWidth().height(1.dp).background(palette.accentBright))
            Box(Modifier.fillMaxWidth().height(54.dp).clickable(onClick = choose), contentAlignment = Alignment.Center) {
                HbText("[ ${t.select} ]", style = line.copy(fontSize = 17.sp, fontWeight = FontWeight.Bold), color = palette.accentBright)
            }
        }
    }
}
