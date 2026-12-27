// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.ui.shell

import com.speda.heartbreaker.designsystem.theme.dosCells
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.animation.core.animateFloatAsState
import com.speda.heartbreaker.designsystem.theme.tracked
import com.speda.heartbreaker.designsystem.theme.hud
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.layout.wrapContentSize
import androidx.compose.foundation.text.BasicText
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clipToBounds
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.em
import androidx.compose.ui.unit.sp
import com.speda.heartbreaker.data.IgorApi
import com.speda.heartbreaker.designsystem.brand.AgentMark
import com.speda.heartbreaker.designsystem.brand.AgentMarks
import com.speda.heartbreaker.designsystem.brand.Brand
import com.speda.heartbreaker.designsystem.brand.Finish
import com.speda.heartbreaker.designsystem.theme.LocalHbPalette
import com.speda.heartbreaker.designsystem.theme.Look
import com.speda.heartbreaker.designsystem.theme.Tone
import com.speda.heartbreaker.designsystem.type.HbFonts
import com.speda.heartbreaker.designsystem.type.HbType
import com.speda.heartbreaker.domain.AppConfig
import com.speda.heartbreaker.i18n.LocalStrings
import com.speda.heartbreaker.ui.HbText
import kotlinx.coroutines.delay
import java.time.LocalDateTime
import java.time.format.DateTimeFormatter
import java.util.Locale

/**
 * The home screen — a port of WelcomeView in ChatMain.tsx. Live clock, caps date
 * line, the agent hero (name + mark), the domain tagline, the typewritten
 * greeting (42ms/char, blinking block caret), and the async JARVIS remark from
 * /welcome/{agent} typed at 26ms/char.
 *
 * The war-room profile speaks protocol, not pleasantries: the greeting becomes
 * "ALL HANDS ON DECK" and the remark is suppressed.
 */
@Composable
fun WelcomeView(
    brand: Brand,
    config: AppConfig,
    api: IgorApi,
    userName: String,
    modifier: Modifier = Modifier,
) {
    val palette = LocalHbPalette.current
    val t = LocalStrings.current
    val isWarroom = brand.agentId == "warroom"
    val displayName = userName.trim().ifEmpty { brand.userName }

    // ── Live clock (1s) ──────────────────────────────────────────────────────
    var now by remember { mutableStateOf(LocalDateTime.now()) }
    LaunchedEffect(Unit) {
        while (true) {
            delay(1000)
            now = LocalDateTime.now()
        }
    }
    val clock = remember(now.hour, now.minute, now.second) { now.format(CLOCK_FMT) }
    val dateLine = remember(now.dayOfYear, Look.id) { now.format(DATE_FMT).hud(Locale.ENGLISH) }

    // ── Greeting typewriter (42ms/char) ──────────────────────────────────────
    val fullGreeting = remember(displayName, isWarroom, now.hour, t, Look.id) {
        val salutation = when {
            now.hour < 12 -> t.welcome.goodMorning
            now.hour < 18 -> t.welcome.goodAfternoon
            else -> t.welcome.goodEvening
        }
        val text = if (isWarroom) {
            if (displayName.isNotEmpty()) t.welcome.allHandsOnDeck(displayName) else t.welcome.allHandsOnDeckBare
        } else {
            if (displayName.isNotEmpty()) "$salutation, $displayName" else salutation
        }
        // Locale.ENGLISH uppercasing turns Turkish "i" into "I" (losing "İ") —
        // wrong only for this greeting, the one string here that's actually
        // Turkish text rather than a fixed HUD/brand term.
        val upperLocale = if (t === com.speda.heartbreaker.i18n.Tr) Locale("tr", "TR") else Locale.ENGLISH
        if (Look.stealth || Look.dos) text else text.hud(upperLocale)
    }
    var typed by remember { mutableStateOf("") }
    var greetingDone by remember { mutableStateOf(false) }
    LaunchedEffect(fullGreeting) {
        typed = ""; greetingDone = false
        for (i in 1..fullGreeting.length) {
            delay(42)
            typed = fullGreeting.substring(0, i)
        }
        greetingDone = true
    }

    // ── JARVIS remark — async, typed at 26ms/char ────────────────────────────
    var remark by remember { mutableStateOf("") }
    LaunchedEffect(config, brand.agentId, isWarroom) {
        remark = ""
        if (!isWarroom) remark = api.fetchWelcome(config, brand.agentId)
    }
    var remarkTyped by remember { mutableStateOf("") }
    LaunchedEffect(remark) {
        remarkTyped = ""
        for (i in 1..remark.length) {
            delay(26)
            remarkTyped = remark.substring(0, i)
        }
    }

    if (Look.id != Look.DEFAULT) {
        val locale = if (t === com.speda.heartbreaker.i18n.Tr) Locale("tr", "TR") else Locale.ENGLISH
        val day = remember(now.dayOfYear, t) { now.format(DateTimeFormatter.ofPattern("d MMMM yyyy, EEEE", locale)) }
        if (Look.stealth) StealthWelcome(brand, clock, day, typed, remarkTyped, modifier)
        else if (Look.dos) DosWelcome(brand, clock, day, typed, remarkTyped, modifier)
        else SetupWelcome(brand, "$day\n$clock", typed, remarkTyped, modifier)
        return
    }

    Column(
        modifier = modifier.fillMaxSize().padding(horizontal = 24.dp, vertical = 16.dp),
        verticalArrangement = Arrangement.Center,
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        // Clock + date
        HbText(clock, style = HbType.numThin.copy(fontSize = 46.sp), color = palette.text)
        Spacer(Modifier.height(4.dp))
        HbText(
            dateLine,
            style = HbType.label.copy(fontSize = 9.5.sp, letterSpacing = 0.18.tracked),
            color = palette.textFaint,
        )
        Spacer(Modifier.height(18.dp))

        // The agent's mark crowns the hero. Agents without art fall straight
        // through to the wordmark rather than reserving an empty gap.
        if (AgentMarks.has(brand.agentId)) {
            AgentMark(agentId = brand.agentId, color = palette.accent, size = 76.dp)
            Spacer(Modifier.height(14.dp))
        }

        // Agent hero — the brand, as large as the screen allows.
        AgentHero(brand)
        Spacer(Modifier.height(8.dp))

        // Domain tagline — centred, since a long one (Scourge's) wraps.
        HbText(
            brand.tagline.hud(Locale.ENGLISH),
            style = HbType.readout.copy(
                fontSize = 11.sp, letterSpacing = 0.22.tracked, lineHeight = 1.5.em, textAlign = TextAlign.Center,
            ),
            color = palette.textFaint,
        )
        Spacer(Modifier.height(20.dp))

        // Greeting typewriter. The caret is an inline glyph rather than a Box in a
        // Row: a Row can only centre the block, so a wrapped greeting ("GOOD
        // AFTERNOON, AHMET EROL") left-aligned its second line. Inline, it flows
        // with the text and every line centres.
        val caretOn by produceState(true, greetingDone) {
            while (!greetingDone) { delay(400); value = !value }
            value = false
        }
        BasicText(
            text = buildAnnotatedString {
                append(typed)
                if (!greetingDone) {
                    withStyle(SpanStyle(color = palette.accentBright.copy(alpha = if (caretOn) 0.55f else 0f))) {
                        append("▌")
                    }
                }
            },
            style = HbType.headerBar.copy(
                fontSize = 18.sp,
                fontWeight = FontWeight.Medium,
                letterSpacing = 0.22.tracked,
                lineHeight = 1.45.em,
                textAlign = TextAlign.Center,
                color = Tone.textIce,
            ),
            modifier = Modifier.fillMaxWidth(),
        )

        // JARVIS remark — reserves no space until it exists, so nothing jumps
        if (remarkTyped.isNotEmpty()) {
            Spacer(Modifier.height(10.dp))
            HbText(
                remarkTyped,
                style = HbType.headerBar.copy(
                    fontSize = 13.sp, fontWeight = FontWeight.Normal, letterSpacing = 0.08.tracked, lineHeight = 1.5.em,
                    textAlign = TextAlign.Center,
                ),
                color = palette.textDim,
                modifier = Modifier.widthIn(max = 420.dp),
            )
        }
    }
}

/** Stealth's home: the lock screen's one left edge, under the outline that [StealthEdge] draws. */
@Composable
private fun StealthWelcome(brand: Brand, clock: String, day: String, greeting: String, remark: String, modifier: Modifier) {
    val palette = LocalHbPalette.current
    var nameSize by remember(brand.agentId) { mutableStateOf(92.sp) }
    BoxWithConstraints(modifier.fillMaxSize()) {
        Column(Modifier.fillMaxSize().padding(start = 20.dp, end = 20.dp, top = 14.dp, bottom = 22.dp)) {
            // With the keyboard up the clock steps aside for the words.
            if (this@BoxWithConstraints.maxHeight > 420.dp) {
                BasicText(clock, style = TextStyle(fontFamily = HbFonts.Ui, fontWeight = FontWeight.Medium, fontSize = 40.sp, lineHeight = 1.05.em, letterSpacing = 0.02.em, color = palette.text))
                HbText(day, style = HbType.read.copy(fontSize = 14.sp), color = palette.textDim)
            }
            Spacer(Modifier.weight(1f))
            BasicText(
                brand.modelNumber.uppercase(Locale.ENGLISH),
                style = TextStyle(fontFamily = HbFonts.Ui, fontWeight = FontWeight.Medium, fontSize = 20.sp, letterSpacing = 0.1.em, color = palette.accent),
            )
            BasicText(
                brand.name.uppercase(Locale.ENGLISH),
                style = TextStyle(fontFamily = HbFonts.Ui, fontWeight = FontWeight.Medium, fontSize = nameSize, letterSpacing = 0.05.em, lineHeight = 1.05.em, color = palette.text),
                maxLines = 1, softWrap = false,
                onTextLayout = { if (it.didOverflowWidth && nameSize > HERO_MIN) nameSize *= 0.94f },
            )
            HbText(brand.tagline, style = HbType.read.copy(fontSize = 15.sp), color = palette.textDim)
            Spacer(Modifier.height(20.dp))
            BasicText(greeting, style = TextStyle(fontFamily = HbFonts.Ui, fontWeight = FontWeight.Medium, fontSize = 26.sp, lineHeight = 1.2.em, letterSpacing = 0.02.em, color = palette.text))
            if (remark.isNotEmpty()) {
                Spacer(Modifier.height(4.dp))
                HbText(remark, style = HbType.read.copy(fontSize = 15.sp, lineHeight = 1.45.em), color = palette.textDim)
            }
        }
    }
}

/** Mark I's home: the machine has just started, and its mark is printed in character cells. */
@Composable
private fun DosWelcome(brand: Brand, clock: String, day: String, greeting: String, remark: String, modifier: Modifier) {
    val palette = LocalHbPalette.current
    var nameSize by remember(brand.agentId) { mutableStateOf(120.sp) }
    val line = HbType.read.copy(fontSize = 15.sp, lineHeight = 1.4.em)
    BoxWithConstraints(modifier.fillMaxSize()) {
        // With the keyboard up only the words stay.
        if (maxHeight > 480.dp && AgentMarks.has(brand.agentId)) {
            AgentMark(brand.agentId, palette.accent, 176.dp, Finish.Flat, Modifier.align(Alignment.BottomEnd).padding(end = 20.dp, bottom = 22.dp).dosCells())
        }
        Column(Modifier.fillMaxSize().padding(start = 14.dp, end = 14.dp, top = 8.dp)) {
            BasicText(
                brand.name.uppercase(Locale.ENGLISH),
                style = TextStyle(fontFamily = HbFonts.Ui, fontSize = nameSize, lineHeight = 0.9.em, color = Tone.white),
                maxLines = 1, softWrap = false,
                onTextLayout = { if (it.didOverflowWidth && nameSize > HERO_MIN) nameSize *= 0.94f },
            )
            BasicText(brand.modelNumber.uppercase(Locale.ENGLISH), style = TextStyle(fontFamily = HbFonts.Ui, fontSize = 34.sp, color = palette.accentBright))
            Spacer(Modifier.height(18.dp))
            HbText("${brand.tagline}\n$day\n$clock", style = line, color = palette.text)
            Spacer(Modifier.height(18.dp))
            HbText(greeting, style = line, color = Tone.white)
            if (remark.isNotEmpty()) HbText(remark, style = line, color = palette.text)
        }
    }
}

/** Stealth's backdrop: the agent's mark as one thin outline off the right edge, dim behind a conversation. */
@Composable
fun StealthEdge(agentId: String, lit: Boolean) {
    val strength by animateFloatAsState(if (lit) 1f else 0.22f, tween(700), label = "edge")
    BoxWithConstraints(Modifier.fillMaxSize().clipToBounds()) {
        AgentMark(
            agentId, LocalHbPalette.current.accent, maxWidth * 1.25f, Finish.Etched,
            Modifier.wrapContentSize(unbounded = true).align(Alignment.TopEnd).offset(x = maxWidth * 0.62f, y = -maxWidth * 0.1f)
                .graphicsLayer { alpha = strength },
            edge = 0.2f,
        )
    }
}

/**
 * Modern's home: the setup window's first page on a phone. The agent's mark
 * large at the top, the name set huge at the left edge under it.
 */
@Composable
private fun SetupWelcome(brand: Brand, clock: String, greeting: String, remark: String, modifier: Modifier) {
    val palette = LocalHbPalette.current
    var nameSize by remember(brand.agentId) { mutableStateOf(76.sp) }
    BoxWithConstraints(modifier.fillMaxSize().clipToBounds()) {
        // The same mark again, enormous and barely there.
        AgentMark(
            brand.agentId, Tone.white.copy(alpha = 0.03f), maxWidth * 1.7f, Finish.Flat,
            Modifier.wrapContentSize(unbounded = true).align(Alignment.TopEnd).offset(x = maxWidth * 0.55f, y = -maxWidth * 0.25f),
        )
        Column(Modifier.fillMaxSize().padding(horizontal = 28.dp, vertical = 16.dp), verticalArrangement = Arrangement.Center) {
            // With the keyboard up the words keep their room and the mark steps aside.
            if (this@BoxWithConstraints.maxHeight > 480.dp && AgentMarks.has(brand.agentId)) {
                AgentMark(agentId = brand.agentId, color = Tone.white, size = 132.dp)
                Spacer(Modifier.height(30.dp))
            }
            HbText(clock, style = HbType.read.copy(fontSize = 14.sp, lineHeight = 1.4.em), color = palette.textDim)
            Spacer(Modifier.height(10.dp))
            BasicText(
                brand.name.uppercase(Locale.ENGLISH),
                style = TextStyle(fontFamily = HbFonts.Ui, fontWeight = FontWeight.Bold, fontSize = nameSize, letterSpacing = (-0.035).em, lineHeight = 1.em, color = Tone.white),
                maxLines = 1, softWrap = false,
                onTextLayout = { if (it.didOverflowWidth && nameSize > HERO_MIN) nameSize *= 0.94f },
            )
            BasicText(
                brand.modelNumber,
                style = TextStyle(fontFamily = HbFonts.Ui, fontWeight = FontWeight.Light, fontSize = 40.sp, lineHeight = 1.1.em, color = Tone.white),
            )
            Spacer(Modifier.height(10.dp))
            HbText(brand.tagline, style = HbType.read.copy(fontSize = 14.sp), color = palette.textDim)
            Spacer(Modifier.height(18.dp))
            HbText(greeting, style = HbType.read.copy(fontSize = 19.sp, fontWeight = FontWeight.SemiBold, lineHeight = 1.35.em))
            if (remark.isNotEmpty()) {
                Spacer(Modifier.height(6.dp))
                HbText(remark, style = HbType.read.copy(fontSize = 15.sp, lineHeight = 1.45.em), color = palette.textDim)
            }
        }
    }
}

/**
 * The agent hero — "Speda MARK VI".
 *
 * Mobile-specific: the brand is the loudest thing on the home screen, so it is
 * sized to fill the width (shrink-to-fit, since a long name like NIGHTCRAWLER
 * MARK III needs far less than Speda MARK VI).
 *
 * Name and mark are ONE line of styled text rather than two composables in a Row:
 * that gives them a shared baseline for free — Row's Alignment.Bottom lines up the
 * boxes, not the baselines, which is what made the mark sit low.
 */
@Composable
private fun AgentHero(brand: Brand) {
    val palette = LocalHbPalette.current
    // Reset per agent — name lengths differ, so the fitted size does too.
    var heroSize by remember(brand.agentId) { mutableStateOf(HERO_START) }

    val text = buildAnnotatedString {
        withStyle(
            SpanStyle(
                color = palette.accent,
                fontSize = heroSize,
                fontWeight = FontWeight.ExtraBold,
                letterSpacing = 0.3.tracked,
            ),
        ) { append(brand.name.uppercase(Locale.ENGLISH)) }
        append("  ")
        withStyle(
            SpanStyle(
                color = palette.accentDim,
                fontSize = heroSize * MARK_RATIO,
                fontWeight = FontWeight.Bold,
                letterSpacing = 0.24.tracked,
            ),
        ) { append(brand.modelNumber.hud(Locale.ENGLISH)) }
    }

    BasicText(
        text = text,
        style = TextStyle(fontFamily = HbFonts.Ui, lineHeight = 1.0.em),
        maxLines = 1,
        softWrap = false,
        onTextLayout = { result ->
            if (result.didOverflowWidth && heroSize > HERO_MIN) heroSize *= 0.94f
        },
    )
}

/** Start big and shrink to fit; the web's clamp() tops out around here anyway. */
private val HERO_START = 58.sp
private val HERO_MIN = 18.sp
/** The web's mark is half the name (clamp 1.2rem vs 2.4rem at the mobile floor). */
private const val MARK_RATIO = 0.5f

private val CLOCK_FMT: DateTimeFormatter = DateTimeFormatter.ofPattern("HH:mm:ss", Locale.ENGLISH)
private val DATE_FMT: DateTimeFormatter = DateTimeFormatter.ofPattern("EEEE, dd MMMM yyyy", Locale.ENGLISH)
