// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.ui.voice

import androidx.compose.animation.core.Animatable
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.VectorConverter
import androidx.compose.animation.core.animateDpAsState
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.detectDragGestures
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicText
import androidx.compose.foundation.verticalScroll
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.em
import androidx.compose.ui.unit.sp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.speda.heartbreaker.data.VoiceSpeaker
import com.speda.heartbreaker.designsystem.theme.LocalHbPalette
import com.speda.heartbreaker.designsystem.type.HbType
import com.speda.heartbreaker.domain.MicState
import com.speda.heartbreaker.domain.ORB_BLEED
import com.speda.heartbreaker.domain.OrbCorner
import com.speda.heartbreaker.domain.PanelKind
import com.speda.heartbreaker.domain.ToolBadge
import com.speda.heartbreaker.domain.VoiceStatus
import com.speda.heartbreaker.domain.captionOf
import com.speda.heartbreaker.domain.nearestCorner
import com.speda.heartbreaker.domain.orbSizes
import com.speda.heartbreaker.domain.renderableReply
import com.speda.heartbreaker.domain.splitCanvasPanels
import com.speda.heartbreaker.domain.voiceStatus
import com.speda.heartbreaker.i18n.AppLocale
import com.speda.heartbreaker.i18n.LocalStrings
import com.speda.heartbreaker.i18n.localeFromWire
import com.speda.heartbreaker.ui.prose.ChartPanel
import com.speda.heartbreaker.ui.prose.FenceBlock
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.launch
import kotlin.math.roundToInt

/**
 * Voice mode — the phone's presentation surface.
 *
 * The agent narrates; this carries the evidence. Windows appear in the order it
 * staged them, the words run underneath as a live caption, and the orb steps
 * aside once there is something to show.
 *
 * ── Why this is not the desktop's board ─────────────────────────────────────
 * There, windows float over a void and the owner drags and resizes them. Those
 * are mouse gestures. Here the board is a flow of windows (CanvasBoard), in
 * staged order: the same content, the same order, laid out the way a phone is
 * read. The orb still shrinks into the corner when the board fills — that
 * gesture means something ("it is presenting rather than talking") and survives
 * the change of layout intact.
 *
 * ── The chrome is the desktop's ─────────────────────────────────────────────
 * Top: the language chips (the master switch), the answer stepper, Exit, and
 * the owner's own question on one line. Bottom: the status line, the mic,
 * replay and stop. The status line is what tells an open mic from one that is
 * hearing, and an unconfigured backend from a quiet one.
 *
 * ── The caption is a subtitle, not a transcript ─────────────────────────────
 * It shows what is being said NOW, a few lines deep, and scrolls. It is not
 * scrollback: anything worth reading twice was supposed to become a window, and
 * a full transcript here would make this the chat screen with a bigger font.
 */
/**
 * Whether a turn has been silent long enough to deserve the activity card.
 *
 * A threshold rather than "always", because a one-word answer is supposed to
 * leave the orb alone — opening a board for "what time is it" would undo the
 * one behaviour the mode is careful about. A turn sitting silent past this,
 * though, is indistinguishable from a hang.
 */
@Composable
private fun slowSince(streaming: Boolean, silent: Boolean, afterMs: Int): Boolean {
    var slow by remember { mutableStateOf(false) }
    LaunchedEffect(streaming, silent, afterMs) {
        if (!streaming || !silent) { slow = false; return@LaunchedEffect }
        delay(afterMs.toLong())
        slow = true
    }
    return slow
}

@Composable
fun VoiceModeScreen(
    /** The live reply, exactly as it is arriving. */
    reply: String,
    /** The turn's tool calls, as they fire. This is the surface where they matter
     *  MOST: there is no answer on screen to reassure the owner while a research
     *  turn spends two minutes browsing. */
    tools: List<ToolBadge>,
    /** True while the reply is still arriving. */
    streaming: Boolean,
    state: VoiceSpeaker.State,
    level: StateFlow<Float>,
    /** How many caption lines stay on screen — from Settings → Canvas, so the
     *  phone and the desktop are tuned in one place. */
    captionLines: Int,
    maxPanels: Int,
    /** How long a silent turn may run before the activity card appears. */
    activityAfterMs: Int,
    /* ── Answer navigation ──────────────────────────────────────────────────
     * The surface shows ONE answer, which is right — it is a presentation, not
     * a scrollback. But that left every earlier answer in the conversation
     * unreachable without leaving the mode, so a board worth a second look was
     * gone the moment the next question was asked. */
    answerIndex: Int,
    answerCount: Int,
    onAnswer: (Int) -> Unit,
    canReplay: Boolean,
    onReplay: () -> Unit,
    onStopSpeaking: () -> Unit,
    /** Leave voice mode. */
    onExit: () -> Unit,
    /** What the owner said to get the answer on screen, on one line. */
    prompt: String,
    agentName: String,
    /** The master language ("tr"/"en"), and the switch for it — the same one the
     *  composer throws: what is written, spoken and heard all move together. */
    language: String,
    onLanguage: (String) -> Unit,
    /** False when the backend has no speech provider — say so rather than
     *  silently never speaking. */
    configured: Boolean,
    /** The hands-free mic: its state, the owner's input level, and the toggle. */
    micState: MicState,
    micLevel: StateFlow<Float>,
    micAvailable: Boolean,
    onMic: () -> Unit,
    /** Where the docked orb sits, and where the owner drags it to. */
    orbCorner: OrbCorner,
    onOrbCorner: (OrbCorner) -> Unit,
    modifier: Modifier = Modifier,
    canvasEnabled: Boolean = true,
    /** Delay between windows arriving in the same batch — Settings → Canvas. */
    revealStaggerMs: Int = 160,
) {
    val palette = LocalHbPalette.current
    val strings = LocalStrings.current.voiceMode
    val scope = rememberCoroutineScope()

    // The staged windows and the narration, cut from the same text. Recomputed as
    // it streams, which is what makes a window appear at the point in the
    // narration the agent placed it — writing order is the cue track.
    //
    // Cut from what is safe to RENDER, not the raw reply: an open chart or HTML
    // fence is held back at its opening line until it closes, exactly as the
    // desktop does, so the silence timer and the narration see the same text.
    val visible = remember(reply, streaming) { renderableReply(reply, streaming) }
    val panels = remember(visible, maxPanels, canvasEnabled) {
        if (canvasEnabled) splitCanvasPanels(visible).take(maxPanels) else emptyList()
    }
    val caption = remember(visible) { captionOf(visible) }
    val hasText = visible.isNotBlank()

    /* The activity card leads the board, because while a turn is working it is
     * the only thing on it worth looking at. It appears on evidence of WORK: a
     * tool has fired, or the turn has been silent past the owner's patience
     * setting. Always-on would dock the orb for "what time is it". */
    // Called unconditionally: a composable behind && is a conditional call, and
    // its remembered state would be thrown away every time the condition flips.
    // Silent means NOTHING visible yet — a turn that has staged a window but not
    // narrated it is not silent. And with the canvas off there is no board to
    // open: the orb keeps the screen no matter how busy the turn is.
    val slow = slowSince(streaming, !hasText, activityAfterMs)
    val showActivity = canvasEnabled && (tools.isNotEmpty() || (streaming && slow))
    val docked = panels.isNotEmpty() || showActivity

    val captionScroll = rememberScrollState()
    // The caption rides its tail: the words being spoken right now are the part
    // worth having on screen. The board follows its own tail (CanvasBoard), but
    // only while the owner has not scrolled back to read.
    LaunchedEffect(caption) { captionScroll.animateScrollTo(captionScroll.maxValue) }

    // The corner is held here as well as in settings, so a released orb lands at
    // once rather than waiting for the store to echo the write back.
    var corner by remember(orbCorner) { mutableStateOf(orbCorner) }
    fun moveOrb(to: OrbCorner) {
        corner = to
        onOrbCorner(to)
    }

    BoxWithConstraints(modifier.fillMaxSize().background(palette.void)) {
        val density = LocalDensity.current
        val wide = maxWidth >= 600.dp

        // ── Geometry ────────────────────────────────────────────────────────
        // Off the SHORTER side, so landscape, a foldable or a tablet gets an orb
        // that fits the pane and a docked one that leaves the board alone.
        val sizes = orbSizes(maxWidth.value, maxHeight.value)
        val dockedSize = sizes.dockedDp.dp
        val orbTarget = if (docked) dockedSize else sizes.centredDp.dp
        val orbSize by animateDpAsState(orbTarget, tween(700), label = "orbSize")
        // What of the docked orb is actually on screen once the bleed is spent.
        val orbShown = dockedSize * (1f - ORB_BLEED)
        val topBar: Dp = if (prompt.isNotBlank()) 60.dp else 40.dp
        val statusBand = 64.dp

        // The board keeps clear of the orb rather than running under it. On a
        // wide screen the orb gets a strip of its own down one side (the
        // desktop's reserveX rule); on a phone it gets a band, top or bottom.
        val boardPadding = when {
            wide -> PaddingValues(
                start = if (corner.end) 12.dp else orbShown + 8.dp,
                end = if (corner.end) orbShown + 8.dp else 12.dp,
                top = topBar,
                bottom = statusBand,
            )
            corner.top -> PaddingValues(start = 12.dp, end = 12.dp, top = topBar + orbShown + 4.dp, bottom = statusBand)
            else -> PaddingValues(start = 12.dp, end = 12.dp, top = topBar, bottom = maxOf(orbShown, statusBand) + 8.dp)
        }

        // ── The board ───────────────────────────────────────────────────────
        // Every window is rendered through the SAME dispatcher chat uses, so
        // every kind works here — a chart, a map, a stat tile, a dossier card —
        // and none of them is a second implementation that can drift from its
        // counterpart in the transcript. Keyed per answer: stepping to another
        // answer is a new board, with its own scroll, arrivals and Expand.
        key(answerIndex) {
            CanvasBoard(
                windows = buildList {
                    if (showActivity) {
                        add(BoardWindow(ACTIVITY_WINDOW, PanelKind.ACTIVITY, "ACTIVITY_LIVE") {
                            VoiceActivityCard(
                                tools = tools,
                                streaming = streaming,
                                hasText = caption.isNotBlank(),
                                modifier = Modifier.fillMaxWidth(),
                            )
                        })
                    }
                    // What the agent is SAYING, as a window rather than a strip
                    // along the bottom. The text arrives at generation speed and
                    // the speech trails behind, so a few cramped caption lines
                    // were unreadable and out of step at once. Given a window it
                    // can simply be read.
                    if (docked && caption.isNotBlank()) {
                        add(BoardWindow(NARRATION_WINDOW, PanelKind.NARRATION, "NARRATION_") {
                            ChartPanel(title = "NARRATION_", modifier = Modifier.fillMaxWidth()) {
                                BasicText(
                                    AnnotatedString(caption),
                                    modifier = Modifier.padding(horizontal = 12.dp),
                                    style = HbType.read.copy(fontSize = 14.sp, color = palette.text),
                                )
                            }
                        })
                    }
                    // Keyed by the window's id so a window keeps its own state (a
                    // map's camera, a widget's WebView) as the board re-parses on
                    // every delta.
                    panels.forEach { p ->
                        add(BoardWindow(p.id, p.kind, p.title) { FenceBlock(language = p.info, code = p.body) })
                    }
                },
                revealStaggerMs = revealStaggerMs,
                activitySteps = if (showActivity) tools.size else null,
                activityLive = streaming,
                contentPadding = boardPadding,
            )
        }

        // ── The orb ─────────────────────────────────────────────────────────
        // Centred while it is the only thing here; in its corner once the board
        // has something on it. One animated box rather than two orbs, so it
        // MOVES aside instead of being replaced by a smaller one. Docked, part of
        // it hangs off the edges so the glow bleeds out of frame.
        val widthPx = constraints.maxWidth.toFloat()
        val heightPx = constraints.maxHeight.toFloat()
        val target = with(density) {
            val s = orbTarget.toPx()
            if (!docked) {
                Offset((widthPx - s) / 2f, (heightPx - s) / 2f)
            } else {
                val bleed = s * ORB_BLEED
                Offset(
                    x = if (corner.end) widthPx - s + bleed else -bleed,
                    y = if (corner.top) topBar.toPx() else heightPx - s + bleed,
                )
            }
        }
        val position = remember { Animatable(target, Offset.VectorConverter) }
        var dragging by remember { mutableStateOf(false) }
        LaunchedEffect(target) { if (!dragging) position.animateTo(target, tween(700)) }

        Box(
            Modifier
                .offset { IntOffset(position.value.x.roundToInt(), position.value.y.roundToInt()) }
                .size(orbSize)
                // Docked, the orb can be dragged to any corner and snaps to the
                // nearest on release — the phone's version of placing it by hand.
                .then(
                    if (!docked) Modifier else Modifier.pointerInput(corner, widthPx, heightPx) {
                        detectDragGestures(
                            onDragStart = { dragging = true },
                            onDragEnd = {
                                dragging = false
                                val half = size.width / 2f
                                val to = nearestCorner(position.value.x + half, position.value.y + half, widthPx, heightPx)
                                if (to != corner) moveOrb(to) else scope.launch { position.animateTo(target, tween(350)) }
                            },
                            onDragCancel = {
                                dragging = false
                                scope.launch { position.animateTo(target, tween(350)) }
                            },
                        ) { change, amount ->
                            change.consume()
                            scope.launch { position.snapTo(position.value + amount) }
                        }
                    },
                ),
        ) {
            MeteredOrb(state, level, micLevel, Modifier.fillMaxSize())
        }

        // ── Top bar ─────────────────────────────────────────────────────────
        Column(
            Modifier
                .align(Alignment.TopCenter)
                .fillMaxWidth()
                // A wash under the chrome, so windows scrolling up under it do
                // not collide with the controls.
                .background(Brush.verticalGradient(listOf(palette.void, palette.void.copy(alpha = 0.85f), Color.Transparent)))
                .padding(top = 6.dp, bottom = 4.dp),
        ) {
            Row(
                Modifier.fillMaxWidth().padding(horizontal = 10.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(4.dp),
            ) {
                val current = localeFromWire(language)
                AppLocale.entries.forEach { l ->
                    VoiceChip(l.wire.uppercase(), strings.languageLabel(l.label), selected = l == current) {
                        if (l != current) onLanguage(l.wire)
                    }
                }
                Spacer(Modifier.weight(1f))
                // Which answer of the conversation is on the board. Hidden for
                // the first one: a counter reading 1/1 is furniture. Stepping off
                // the newest unpins the board; stepping back onto it re-pins.
                if (answerCount > 1) {
                    StepButton("‹", answerIndex > 0) { onAnswer(answerIndex - 1) }
                    BasicText(
                        AnnotatedString("${answerIndex + 1}/$answerCount"),
                        style = HbType.label.copy(
                            fontSize = 10.sp,
                            color = if (answerIndex == answerCount - 1) palette.accent else palette.amber,
                        ),
                    )
                    StepButton("›", answerIndex < answerCount - 1) { onAnswer(answerIndex + 1) }
                }
                // Only worth offering once the owner has moved the orb.
                if (docked && corner != OrbCorner.BOTTOM_END) {
                    VoiceChip(strings.reflow, strings.reflowLabel) { moveOrb(OrbCorner.BOTTOM_END) }
                }
                VoiceChip("✕ ${strings.exit}", strings.exitLabel, onClick = onExit)
            }
            // What the owner asked — small, above everything, following the
            // stepper so an older board shows the question it answered.
            if (prompt.isNotBlank()) {
                BasicText(
                    AnnotatedString(prompt),
                    modifier = Modifier.fillMaxWidth().padding(start = 40.dp, end = 40.dp, top = 6.dp),
                    style = HbType.code.copy(fontSize = 11.sp, color = palette.textFaint, textAlign = TextAlign.Center),
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
            }
        }

        // ── Bottom stack ────────────────────────────────────────────────────
        // The spoken words (no board), the status line, the controls, the hint.
        // Anchored to the bottom and growing upward. With the orb in a bottom
        // corner the stack moves to the free side rather than under the glow.
        val orbBelow = docked && !corner.top
        val stackStart = if (orbBelow && !corner.end) orbShown + 4.dp else 16.dp
        val stackEnd = if (orbBelow && corner.end) orbShown + 4.dp else 16.dp
        Column(
            Modifier
                .align(Alignment.BottomCenter)
                .fillMaxWidth()
                .padding(start = stackStart, end = stackEnd, bottom = 10.dp),
            horizontalAlignment = when {
                !docked -> Alignment.CenterHorizontally
                orbBelow && !corner.end -> Alignment.End
                else -> Alignment.Start
            },
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            // The one-sentence case: nothing staged, the orb keeps the screen, the
            // words run underneath it. The moment there IS a board this stands
            // down, because the narration becomes a window of its own up there.
            if (caption.isNotBlank() && !docked) {
                val fontSize = 17.sp
                val lineHeight = fontSize * 1.5f
                // Converted through the density rather than assumed: sp and dp
                // diverge the moment the owner scales their font, and a cap in
                // dp against text in sp clips the last line for exactly the
                // people who most need it not to.
                val capHeight = with(density) { (lineHeight.toPx() * captionLines).toDp() }
                BasicText(
                    AnnotatedString(caption),
                    modifier = Modifier
                        .fillMaxWidth()
                        .heightIn(max = capHeight)
                        .verticalScroll(captionScroll),
                    style = HbType.read.copy(
                        fontSize = fontSize,
                        lineHeight = lineHeight,
                        color = palette.text,
                        textAlign = TextAlign.Center,
                    ),
                )
            }

            StatusLine(voiceStatus(configured, micState, state == VoiceSpeaker.State.SPEAKING, state == VoiceSpeaker.State.THINKING))

            Row(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalAlignment = Alignment.CenterVertically) {
                if (micAvailable && configured) {
                    val on = micState != MicState.OFF
                    VoiceChip(
                        text = strings.mic,
                        label = if (on) strings.micOnLabel else strings.micOffLabel,
                        selected = on,
                        dot = when (micState) {
                            MicState.OFF -> null
                            MicState.HEARING -> palette.red
                            else -> palette.accentBright
                        },
                        onClick = onMic,
                    )
                }
                if (canReplay) VoiceChip(strings.replay, strings.replay, onClick = onReplay)
                if (state != VoiceSpeaker.State.IDLE) VoiceChip(strings.stop, strings.stop, onClick = onStopSpeaking)
            }

            if (!hasText) {
                BasicText(
                    AnnotatedString(if (configured) strings.typeOrTalk(agentName) else strings.voiceNotEnabled),
                    style = HbType.code.copy(
                        fontSize = 10.sp,
                        color = palette.iconDim,
                        textAlign = if (docked) TextAlign.Start else TextAlign.Center,
                    ),
                )
            }
        }
    }
}

/** The status line: one word for what the conversation is doing right now. */
@Composable
private fun StatusLine(status: VoiceStatus) {
    val palette = LocalHbPalette.current
    val strings = LocalStrings.current.voiceMode
    val text = when (status) {
        VoiceStatus.NOT_CONFIGURED -> strings.notConfigured
        VoiceStatus.LISTENING -> strings.listening
        VoiceStatus.TRANSCRIBING -> strings.transcribing
        VoiceStatus.SPEAKING -> strings.speaking
        VoiceStatus.THINKING -> strings.thinking
        VoiceStatus.MIC_OPEN -> strings.micOpen
        VoiceStatus.STANDING_BY -> strings.standingBy
    }
    // Thinking breathes, as the desktop's shimmer does: a still THINKING reads
    // the same as a hung one.
    val pulse = rememberInfiniteTransition(label = "status")
    val fade by pulse.animateFloat(
        initialValue = 1f,
        targetValue = 0.45f,
        animationSpec = infiniteRepeatable(tween(900), RepeatMode.Reverse),
        label = "statusAlpha",
    )
    BasicText(
        AnnotatedString(text),
        modifier = Modifier.graphicsLayer { alpha = if (status == VoiceStatus.THINKING) fade else 1f },
        style = HbType.label.copy(
            fontSize = 10.5.sp,
            letterSpacing = 0.22.em,
            color = if (status == VoiceStatus.NOT_CONFIGURED) palette.red else palette.accentDim,
        ),
    )
}

/** Keep the audio meters' frequent emissions inside the orb's own scope. The
 *  orb answers to both voices: the agent's playback and the owner's mic. */
@Composable
private fun MeteredOrb(
    state: VoiceSpeaker.State,
    output: StateFlow<Float>,
    input: StateFlow<Float>,
    modifier: Modifier,
) {
    val out by output.collectAsStateWithLifecycle()
    val heard by input.collectAsStateWithLifecycle()
    VoiceOrb(state = state, level = maxOf(out, heard), modifier = modifier)
}

/** A chip in voice mode's chrome — flat and small: navigation on a
 *  presentation surface, and anything louder competes with the board. */
@Composable
private fun VoiceChip(
    text: String,
    label: String,
    selected: Boolean = false,
    dot: Color? = null,
    onClick: () -> Unit,
) {
    val palette = LocalHbPalette.current
    Row(
        Modifier
            .clip(RoundedCornerShape(6.dp))
            .background(if (selected) palette.bgActive else palette.glassFill)
            .border(1.dp, if (selected) palette.accent.copy(alpha = 0.5f) else Color.Transparent, RoundedCornerShape(6.dp))
            .clickable(onClickLabel = label, role = Role.Button, onClick = onClick)
            .padding(horizontal = 9.dp, vertical = 5.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(5.dp),
    ) {
        if (dot != null) Box(Modifier.size(6.dp).clip(CircleShape).background(dot))
        BasicText(
            AnnotatedString(text),
            style = HbType.label.copy(
                fontSize = 10.sp,
                letterSpacing = 0.16.em,
                color = if (selected) palette.accentBright else palette.text,
            ),
        )
    }
}

/** One step of the answer stepper. */
@Composable
private fun StepButton(glyph: String, enabled: Boolean, onClick: () -> Unit) {
    val palette = LocalHbPalette.current
    Box(
        Modifier
            .clip(RoundedCornerShape(6.dp))
            .background(palette.glassFill)
            .clickable(enabled = enabled, onClick = onClick)
            .padding(horizontal = 9.dp, vertical = 3.dp),
    ) {
        BasicText(
            AnnotatedString(glyph),
            style = HbType.read.copy(
                fontSize = 15.sp,
                color = if (enabled) palette.text else palette.textFaint,
            ),
        )
    }
}
