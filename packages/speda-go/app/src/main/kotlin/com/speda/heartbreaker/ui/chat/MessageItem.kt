// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.ui.chat

import com.speda.heartbreaker.designsystem.theme.Tone
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.draw.drawBehind
import com.speda.heartbreaker.designsystem.theme.Look
import com.speda.heartbreaker.designsystem.theme.hbCorner
import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.layout.wrapContentWidth
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.text.BasicText
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.composed
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalClipboardManager
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.Role as SemanticsRole
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.LinkAnnotation
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.withLink
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import android.speech.tts.TextToSpeech
import com.speda.heartbreaker.designsystem.glass.HbGlassShape
import com.speda.heartbreaker.designsystem.glass.HbGlassState
import com.speda.heartbreaker.designsystem.glass.hbGlass
import com.speda.heartbreaker.designsystem.icons.HbGlyphs
import com.speda.heartbreaker.designsystem.theme.LocalHbPalette
import com.speda.heartbreaker.designsystem.type.HbType
import com.speda.heartbreaker.data.IgorApi
import com.speda.heartbreaker.data.Downloader
import com.speda.heartbreaker.domain.AppConfig
import com.speda.heartbreaker.domain.ChatMessage
import com.speda.heartbreaker.domain.MarkdownPrep
import com.speda.heartbreaker.domain.Role
import com.speda.heartbreaker.domain.Segment
import com.speda.heartbreaker.domain.ToolBadge
import com.speda.heartbreaker.domain.ToolStatus
import com.speda.heartbreaker.domain.buildSegments
import com.speda.heartbreaker.domain.liveStatus
import com.speda.heartbreaker.domain.QuotePart
import com.speda.heartbreaker.domain.readQuotes
import com.speda.heartbreaker.domain.showTurnProgress
import com.speda.heartbreaker.i18n.LocalStrings
import com.speda.heartbreaker.ui.HbText
import com.speda.heartbreaker.ui.HbGlassButton
import com.speda.heartbreaker.designsystem.brand.Brands
import com.speda.heartbreaker.designsystem.brand.AgentMark
import kotlinx.serialization.json.JsonObject
import com.speda.heartbreaker.domain.roomText
import com.speda.heartbreaker.ui.prose.LocalMessageStreaming
import com.speda.heartbreaker.ui.prose.ProseText
import kotlinx.coroutines.delay
import java.util.Locale

@Composable
internal fun TurnError(error: String, modifier: Modifier = Modifier, onRetry: (() -> Unit)? = null) {
    val palette = LocalHbPalette.current
    Row(
        modifier,
        horizontalArrangement = Arrangement.spacedBy(8.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Box(Modifier.size(6.dp).background(palette.red, CircleShape))
        HbText(
            error, style = HbType.read.copy(fontSize = 13.sp), color = palette.textDim,
            modifier = Modifier.weight(1f, fill = false).semantics { liveRegion = LiveRegionMode.Polite },
        )
        if (onRetry != null) {
            Box(
                Modifier.heightIn(min = 48.dp).clip(hbCorner(6.dp))
                    .clickable(role = SemanticsRole.Button, onClick = onRetry).padding(horizontal = 6.dp),
                contentAlignment = Alignment.Center,
            ) {
                HbText(LocalStrings.current.voiceMode.retry, color = palette.text,
                    style = HbType.read.copy(fontSize = 13.sp, textDecoration = TextDecoration.Underline))
            }
        }
    }
}

/**
 * One chat row. Assistant rows interleave text + tool activity at the char offset
 * each tool fired (buildSegments), show batched streamed text, and
 * keep streamed content on screen even when a mid-turn error appears —
 * a faithful port of Message.tsx (M1 renders text as plain prose; the full
 * markdown/prose renderer lands in M2).
 */
@Composable
fun MessageItem(
    message: ChatMessage,
    config: AppConfig? = null,
    downloader: Downloader? = null,
    api: IgorApi? = null,
    showThinking: Boolean = true,
    onDelete: (() -> Unit)? = null,
    onRegenerate: (() -> Unit)? = null,
    onEditAndResend: ((String) -> Unit)? = null,
    onReply: (() -> Unit)? = null,
    turkish: Boolean = false,
) {
    val palette = LocalHbPalette.current
    val notice = message.roomNotice as? JsonObject
    if (notice != null) {
        val id = notice.roomText("agent_id").orEmpty()
        val action = notice.roomText("action").orEmpty()
        val text = when (action) {
            "invite" -> if (turkish) "${roomName(id)} sohbete katıldı" else "${roomName(id)} joined the chat"
            "dismiss" -> if (turkish) "${roomName(id)} sohbetten ayrıldı" else "${roomName(id)} left the chat"
            "handoff" -> if (turkish) "${roomName(id)} artık lider" else "${roomName(id)} is now leading"
            else -> if (turkish) "Katılımcılar güncellendi" else "Participants updated"
        }
        HbText(text, style = HbType.label, color = palette.textDim, modifier = Modifier.padding(vertical = 8.dp))
        return
    }
    Column {
    message.speaker?.let { id ->
        Row(Modifier.padding(vertical = 6.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            AgentMark(id, roomColor(id), 22.dp)
            HbText(roomName(id), style = HbType.label, color = palette.textDim)
        }
    }
    if (message.role == Role.User) {
        UserRow(message, config?.agentId, onDelete = onDelete, onEditAndResend = onEditAndResend, onReply = onReply, replyLabel = if (turkish) "Yanıtla" else "Reply")
    } else {
        AssistantRow(message, config, downloader, showThinking, api, onDelete = onDelete, onRegenerate = onRegenerate, onReply = onReply, replyLabel = if (turkish) "Yanıtla" else "Reply")
    }
    }
}

@Composable
private fun UserRow(
    message: ChatMessage,
    agentId: String?,
    onDelete: (() -> Unit)?,
    onEditAndResend: ((String) -> Unit)?,
    onReply: (() -> Unit)?,
    replyLabel: String,
) {
    val palette = LocalHbPalette.current
    val t = LocalStrings.current
    var showActions by remember { mutableStateOf(false) }
    var editing by remember { mutableStateOf(false) }
    // Edit and Copy touch the owner's own words; what they quoted stays as it was.
    val said = remember(message.content) { readQuotes(message.content) }
    var editValue by remember(message.id) { mutableStateOf(said.text) }

    // Inline edit-and-resend: the bubble becomes a glass textarea with
    // Cancel / Save & Send (Message.tsx user-edit branch).
    if (editing) {
        Column(Modifier.fillMaxWidth().padding(bottom = 12.dp), horizontalAlignment = Alignment.End) {
            EditBox(value = editValue, onValueChange = { editValue = it })
            Row(Modifier.padding(top = 8.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                PillButton(t.common.cancel, tint = null) { editing = false; editValue = said.text; showActions = false }
                PillButton(t.message.saveAndSend, tint = palette.accentBright) {
                    val v = editValue.trim()
                    editing = false; showActions = false
                    if (v.isNotEmpty() && v != said.text) onEditAndResend?.invoke(said.prefix + v)
                }
            }
        }
        return
    }

    Column(
        Modifier.fillMaxWidth().padding(top = if (Look.stealth || Look.dos) 14.dp else 0.dp, bottom = 12.dp),
        horizontalAlignment = if (Look.stealth || Look.dos) Alignment.Start else Alignment.End,
    ) {
        // Attached images — thumbnails, tap to open full screen.
        val images = message.images
        if (!images.isNullOrEmpty()) {
            var opened by remember(message.id) { mutableStateOf<androidx.compose.ui.graphics.ImageBitmap?>(null) }
            opened?.let { bmp ->
                com.speda.heartbreaker.ui.preview.ImagePreviewSheet(
                    bitmap = bmp,
                    title = LocalStrings.current.fileCard.preview,
                    onDismiss = { opened = null },
                )
            }
            Row(
                Modifier.padding(bottom = 6.dp),
                horizontalArrangement = Arrangement.spacedBy(6.dp),
            ) {
                images.forEach { src ->
                    val bmp = rememberDataUrlImage(src)
                    if (bmp != null) {
                        Image(
                            bitmap = bmp,
                            contentDescription = null,
                            contentScale = ContentScale.Crop,
                            modifier = Modifier
                                .size(150.dp)
                                .clip(hbCorner(10.dp))
                                .clickable(onClickLabel = LocalStrings.current.fileCard.preview) { opened = bmp },
                        )
                    }
                }
            }
        }

        // Non-image uploads — display chips, not downloadable (just a marker).
        val uploads = message.uploads
        if (!uploads.isNullOrEmpty()) {
            Row(
                Modifier.padding(bottom = 6.dp),
                horizontalArrangement = Arrangement.spacedBy(6.dp),
            ) {
                uploads.forEach { u -> UploadChip(u.name, u.size) }
            }
        }

        if (message.content.isNotEmpty()) {
            Box(
                Modifier
                    .wrapContentWidth()
                    .then(if (Look.stealth || Look.dos) Modifier else Modifier.widthIn(max = 320.dp))
                    // The plain material — the milky frost, NOT HbGlassState.Tint.
                    // Tint is the active/selected state layer (a 16% accent wash);
                    // using it here made every bubble a flat cyan panel. The web
                    // bubble is `.hb-holo`, i.e. the unified neutral glass, and the
                    // accent shows only where it should: the 1px lit rim.
                    // Stealth has no bubble: the words stand on the left edge beside a lit bar.
                    .then(
                        if (Look.stealth) Modifier.drawBehind { drawRoundRect(palette.accent, size = Size(4.dp.toPx(), size.height), cornerRadius = CornerRadius(2.dp.toPx())) }
                        else if (Look.dos) Modifier
                        else Modifier.hbGlass(shape = HbGlassShape.Ctl, state = HbGlassState.Default),
                    )
                    // The lit surface in themes that fill it.
                    .then(if (Look.plain) Modifier.background(palette.bgUserBubble) else Modifier)
                    .noRippleClick { showActions = !showActions }
                    .then(if (Look.stealth) Modifier.padding(start = 16.dp) else if (Look.dos) Modifier else Modifier.padding(horizontal = 14.dp, vertical = 10.dp)),
            ) {
                Column {
                    said.quotes.forEach { ReplyQuote(it) }
                    MentionText(if (Look.dos) dosPrompt(roomName(agentId ?: Brands.DEFAULT_AGENT)) + said.text else said.text, style = if (Look.stealth) HbType.read.copy(fontSize = 18.sp, fontWeight = FontWeight.Medium, lineHeight = 26.sp) else HbType.read, color = if (Look.dos) Tone.white else palette.text)
                }
            }
        }

        // No hover on touch — tap the bubble to reveal the action bar
        // (the plan's (pointer: coarse) behaviour).
        if (showActions && message.content.isNotEmpty()) {
            ActionBar {
                if (onReply != null) HbGlassButton(replyLabel, onClick = onReply)
                if (onEditAndResend != null) {
                    ActionBtn({ HbGlyphs.Edit(it) }) { editValue = said.text; editing = true }
                }
                CopyBtn(said.text)
                if (onDelete != null) ActionBtn({ HbGlyphs.Trash(it) }) { onDelete() }
            }
        }
    }
}

/** What the owner's message is about, as a card above their words (ReplyQuotes.tsx). */
@Composable
private fun ReplyQuote(lines: List<List<QuotePart>>) {
    val palette = LocalHbPalette.current
    Column(
        Modifier
            .padding(bottom = 8.dp)
            .clip(hbCorner(10.dp))
            .background(Color.Black.copy(alpha = 0.2f))
            .padding(horizontal = 12.dp, vertical = 9.dp),
        verticalArrangement = Arrangement.spacedBy(3.dp),
    ) {
        lines.forEach { line ->
            val sources = line.any { it.url != null }
            BasicText(
                buildAnnotatedString {
                    line.forEach { part ->
                        val url = part.url
                        when {
                            url != null -> withLink(LinkAnnotation.Url(url)) { append(part.text) }
                            part.bold -> withStyle(SpanStyle(fontSize = 15.sp, fontWeight = FontWeight.SemiBold, color = palette.text)) { append(part.text) }
                            else -> append(part.text)
                        }
                    }
                },
                style = HbType.read.copy(
                    fontSize = if (sources) 13.sp else 14.sp, lineHeight = 20.sp,
                    color = palette.text.copy(alpha = if (sources) 0.75f else 0.85f),
                ),
            )
        }
    }
}

/** A file the owner attached — a marker chip, not a download (Message.tsx). */
@Composable
private fun UploadChip(name: String, size: Long) {
    val palette = LocalHbPalette.current
    Column(
        Modifier
            .widthIn(max = 240.dp)
            .clip(hbCorner(9.dp))
            .background(palette.accent.copy(alpha = 0.08f))
            .border(1.dp, palette.accent.copy(alpha = 0.28f), hbCorner(9.dp))
            .padding(horizontal = 10.dp, vertical = 7.dp),
    ) {
        HbText(name, style = HbType.read.copy(fontSize = 12.sp), color = palette.text, maxLines = 1)
        if (size > 0) {
            HbText(
                fmtBytes(size),
                style = HbType.readout.copy(fontSize = 9.5.sp),
                color = palette.iconDim,
            )
        }
    }
}

@Composable
private fun AssistantRow(
    message: ChatMessage,
    config: AppConfig?,
    downloader: Downloader?,
    showThinking: Boolean,
    api: IgorApi?,
    onDelete: (() -> Unit)?,
    onRegenerate: (() -> Unit)?,
    onReply: (() -> Unit)?,
    replyLabel: String,
) {
    val palette = LocalHbPalette.current
    val t = LocalStrings.current
    var showActions by remember { mutableStateOf(false) }

    // The stream consumer already batches display updates. A second frame-driven
    // reveal would repeatedly lay out text and keep the screen behind the answer.
    val revealedLen = message.content.length

    val segments = remember(message.content, message.tools, revealedLen) {
        buildSegments(message.content, message.tools, revealedLen)
    }

    Row(Modifier.fillMaxWidth().padding(bottom = 18.dp)) {
      CompositionLocalProvider(LocalMessageStreaming provides message.isStreaming) {
        Column(Modifier.fillMaxWidth().noRippleClick { if (!message.isStreaming) showActions = !showActions }) {
            // The model's reasoning, if this turn (or provider) produced any —
            // live while streaming, recovered from persisted history on reload.
            // Always above the answer: reasoning precedes what it led to.
            if (showThinking && (!message.thinking.isNullOrEmpty() || message.thinkingRedacted)) {
                ThinkingPanel(
                    text = message.thinking.orEmpty(),
                    redacted = message.thinkingRedacted,
                    done = message.thinkingDone,
                    streaming = message.isStreaming,
                    ms = message.thinkingMs,
                )
            }
            if (message.content.isNotEmpty() || message.tools.isNotEmpty()) {
                segments.forEachIndexed { i, seg ->
                    val isLast = i == segments.lastIndex
                    when (seg) {
                        is Segment.Tools -> ToolFeed(seg.tools, streaming = message.isStreaming)
                        is Segment.Text -> {
                            // Each settled segment's prepared text is remembered by
                            // value, so only the live tail re-parses as the
                            // typewriter advances (the web's per-segment memo).
                            val prepared = remember(seg.text) { MarkdownPrep.prepare(seg.text) }
                            ProseText(prepared)
                            if (isLast && message.isStreaming) {
                                StreamingCursor()
                            }
                        }
                    }
                }
            } else if (message.isStreaming) {
                // Suppressed while thinking panel above is already open and showing
                // the live thinking text.
                if (!showThinking || message.thinking.isNullOrEmpty()) {
                    WorkingStatus(lastTool = message.tools.lastOrNull(), status = liveStatus(message, t.chatMain.phoneStates))
                }
            }

            if (showTurnProgress(message)) {
                BasicText(liveStatus(message, t.chatMain.phoneStates).orEmpty(), style = TextStyle(fontSize = 14.sp, color = palette.textDim),
                    modifier = Modifier.padding(top = 8.dp).semantics { liveRegion = LiveRegionMode.Polite })
            }

            // What a coding peer delegated this turn — see SubagentPanel's doc.
            val subagents = message.subagents
            if (!subagents.isNullOrEmpty()) {
                SubagentPanel(subagents, modifier = Modifier.padding(top = 8.dp), config = config, api = api)
            }

            // Downloadable files the agent produced this turn.
            val files = message.files
            if (!files.isNullOrEmpty() && config != null && downloader != null) {
                files.forEach { f -> FileCard(file = f, config = config, downloader = downloader) }
            }

            if (message.isError) {
                val top = if (message.content.isNotEmpty() || message.tools.isNotEmpty()) 8.dp else 0.dp
                TurnError(message.errorNote ?: message.content.ifEmpty { t.message.somethingWentWrong },
                    modifier = Modifier.padding(top = top), onRetry = onRegenerate)
            }

            // Action bar — tap the answer to reveal it once streaming ends
            // (Message.tsx assistant action bar: copy, thumbs, read-aloud,
            // regenerate, delete).
            if (showActions && !message.isStreaming && message.content.isNotEmpty()) {
                ActionBar(Modifier.padding(top = 6.dp)) {
                    if (onReply != null) HbGlassButton(replyLabel, onClick = onReply)
                    CopyBtn(message.content)
                    ThumbsBtns()
                    ReadAloudBtn(message.content)
                    if (onRegenerate != null && !message.isError) {
                        ActionBtn({ HbGlyphs.Refresh(it) }) { showActions = false; onRegenerate() }
                    }
                    if (onDelete != null) ActionBtn({ HbGlyphs.Trash(it) }) { onDelete() }
                }
            }
        }
      }
    }
}

// ── Action bar plumbing ─────────────────────────────────────────────────────

/** A tap without the Material ripple (foundation-only, no theme pulled in). */
private fun Modifier.noRippleClick(onClick: () -> Unit): Modifier = this.composed {
    clickable(interactionSource = remember { MutableInteractionSource() }, indication = null, onClick = onClick)
}

/** The hover-less action row (opacity fade → simple presence on tap). */
@Composable
private fun ActionBar(modifier: Modifier = Modifier, content: @Composable () -> Unit) {
    Row(
        modifier,
        horizontalArrangement = Arrangement.spacedBy(2.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) { content() }
}

/** 34dp square glyph button (44dp web target → touch-comfortable on phone). */
@Composable
private fun ActionBtn(icon: @Composable (Color) -> Unit, tint: Color? = null, onClick: () -> Unit) {
    val palette = LocalHbPalette.current
    Box(
        Modifier
            .size(34.dp)
            .clip(hbCorner(7.dp))
            .noRippleClick(onClick),
        contentAlignment = Alignment.Center,
    ) {
        icon(tint ?: palette.iconDim)
    }
}

/** Copy with the check-confirm swap (2s), writing to the system clipboard. */
@Composable
private fun CopyBtn(text: String) {
    val palette = LocalHbPalette.current
    val clipboard = LocalClipboardManager.current
    var copied by remember { mutableStateOf(false) }
    LaunchedEffect(copied) { if (copied) { delay(2000); copied = false } }
    ActionBtn(
        icon = { c -> if (copied) HbGlyphs.Check(c) else HbGlyphs.Copy(c) },
        tint = if (copied) palette.accent else null,
    ) {
        clipboard.setText(AnnotatedString(text))
        copied = true
    }
}

/** Good / bad response — local latch, mutually exclusive (Message.tsx). */
@Composable
private fun ThumbsBtns() {
    val palette = LocalHbPalette.current
    var up by remember { mutableStateOf(false) }
    var down by remember { mutableStateOf(false) }
    ActionBtn({ HbGlyphs.ThumbUp(it) }, tint = if (up) palette.accent else null) { up = !up; down = false }
    ActionBtn({ HbGlyphs.ThumbDown(it) }, tint = if (down) palette.red else null) { down = !down; up = false }
}

/** Read aloud via Android TTS — strips markdown syntax like the web does. */
@Composable
private fun ReadAloudBtn(text: String) {
    val palette = LocalHbPalette.current
    val context = LocalContext.current
    var speaking by remember { mutableStateOf(false) }
    val tts = remember {
        var engine: TextToSpeech? = null
        engine = TextToSpeech(context) { status ->
            if (status == TextToSpeech.SUCCESS) engine?.language = Locale.US
        }
        engine
    }
    DisposableEffect(Unit) {
        onDispose { tts?.stop(); tts?.shutdown() }
    }
    ActionBtn({ HbGlyphs.Speaker(it) }, tint = if (speaking) palette.accent else null) {
        if (speaking) {
            tts?.stop(); speaking = false
        } else {
            val clean = text.replace(Regex("[#*`>]"), "").trim()
            tts?.speak(clean, TextToSpeech.QUEUE_FLUSH, null, "hb-read")
            speaking = true
        }
    }
}

/** Glass text button used by the inline user-edit Cancel / Save & Send. */
@Composable
private fun PillButton(label: String, tint: Color?, onClick: () -> Unit) {
    val palette = LocalHbPalette.current
    val c = tint ?: palette.iconBright
    Box(
        Modifier
            .hbGlass(shape = HbGlassShape.Tile, state = if (tint != null) HbGlassState.Tint(tint) else HbGlassState.Default)
            .noRippleClick(onClick)
            .padding(horizontal = 14.dp, vertical = 8.dp),
        contentAlignment = Alignment.Center,
    ) {
        HbText(label, style = HbType.headerBar.copy(fontSize = 12.sp), color = c, caps = true)
    }
}

/** Glass multiline editor for the inline edit-and-resend flow. */
@Composable
private fun EditBox(value: String, onValueChange: (String) -> Unit) {
    val palette = LocalHbPalette.current
    BasicTextField(
        value = value,
        onValueChange = onValueChange,
        textStyle = HbType.read.merge(TextStyle(color = palette.text)),
        cursorBrush = SolidColor(palette.accentBright),
        modifier = Modifier.fillMaxWidth(),
        decorationBox = { inner ->
            Box(
                Modifier
                    .fillMaxWidth()
                    .heightIn(min = 72.dp)
                    .hbGlass(shape = HbGlassShape.Ctl, state = HbGlassState.Active)
                    .padding(horizontal = 12.dp, vertical = 10.dp),
            ) { inner() }
        },
    )
}

/** How long one escalation band of [Strings.Message.thinkingPhases] lasts, and
 *  how often the line inside the current band is re-rolled. Bands run in order
 *  and the last one repeats forever, so a wait that never ends parks on the
 *  loop phase instead of running off the end of the list. Mirrors
 *  THINKING_BAND_MS / THINKING_LINE_MS in Heartbreaker's Message.tsx. */
private const val THINKING_BAND_MS = 10_000L
private const val THINKING_LINE_MS = 4_000L

/** One sweep of the shimmer band across the label. */
private const val THINKING_SHIMMER_MS = 1_500

/** Pick a line from [pool] that isn't the one already on screen — a re-roll
 *  that lands on the same string reads as a frozen UI, which is the exact
 *  opposite of what these lines are for. */
private fun rollLine(pool: List<String>, previous: String): String {
    if (pool.size <= 1) return pool.firstOrNull() ?: previous
    return pool.filter { it != previous }.random()
}

/** Composable hook for the escalating waiting line, re-rolling every 2 seconds. */
@Composable
private fun rememberWaitingLine(phases: List<List<String>>): String {
    val startedAt = remember { System.currentTimeMillis() }
    var waiting by remember { mutableStateOf(rollLine(phases.first(), "")) }
    LaunchedEffect(phases) {
        while (true) {
            delay(THINKING_LINE_MS)
            val band = ((System.currentTimeMillis() - startedAt) / THINKING_BAND_MS)
                .toInt().coerceIn(0, phases.size - 1)
            waiting = rollLine(phases[band], waiting)
        }
    }
    return waiting
}

/** The waiting label — a light band sweeping across escalating filler text.
 *  No orb: this is a text indicator, and an icon next to it just competed with
 *  the sweep for attention. The shimmer is the whole animation. */
@Composable
private fun WorkingStatus(lastTool: ToolBadge?, status: String?) {
    val palette = LocalHbPalette.current
    val t = LocalStrings.current
    val phases = t.message.thinkingPhases
    val waiting = rememberWaitingLine(phases)

    // Real status only for active tool execution or reconnect.
    // Generic thinking ('Thinking' / 'Düşünüyor') and watchdog stall notices ("no tokens yet")
    // stay on the escalating waiting line so the humorous lines continue uninterrupted.
    val isGenericOrStall = status == null ||
        status == t.chatMain.statusThinking ||
        status == "Thinking" ||
        status == "Düşünüyor" ||
        status.contains("token")
    val real = if (!isGenericOrStall) status else if (lastTool != null) ToolStatus.statusLabel(lastTool, t) else null
    val label = if (real != null) "$real…" else waiting

    // The sweep: a bright band riding a muted base, clipped to the glyphs.
    // Offsets run well past the text width so the band enters and leaves
    // rather than pulsing in place.
    val sweep = rememberInfiniteTransition(label = "thinkingShimmer")
    val phase by sweep.animateFloat(
        initialValue = 0f,
        targetValue = 1f,
        animationSpec = infiniteRepeatable(
            animation = tween(THINKING_SHIMMER_MS, easing = LinearEasing),
            repeatMode = RepeatMode.Restart,
        ),
        label = "thinkingShimmerPhase",
    )
    var width by remember { mutableFloatStateOf(0f) }
    val span = if (width > 0f) width else 1f
    val head = (phase * 2f - 0.5f) * span
    val brush = Brush.linearGradient(
        0f to palette.iconDim,
        0.45f to palette.iconDim,
        0.5f to palette.accentBright,
        0.55f to palette.iconDim,
        1f to palette.iconDim,
        start = Offset(head - span * 0.5f, 0f),
        end = Offset(head + span * 0.5f, 0f),
    )

    Row(
        verticalAlignment = Alignment.CenterVertically,
        modifier = Modifier.padding(vertical = 2.dp),
    ) {
        BasicText(
            text = label,
            style = HbType.read.copy(textAlign = TextAlign.Start, brush = brush),
            onTextLayout = { width = it.size.width.toFloat() },
        )
    }
}

/**
 * Collapsible reasoning display — the DeepSeek/Claude-style thinking panel.
 * Auto-expands the instant reasoning starts streaming, auto-collapses to a
 * "Thought for Ns" pill the instant it's done (a real visible answer, a tool
 * call, or the turn finishing); a tap always overrides whichever the live
 * state would otherwise pick. Works identically for a live stream and for a
 * reloaded message — reload just arrives with `streaming = false` and no `ms`.
 */
@Composable
private fun ThinkingPanel(text: String, redacted: Boolean, done: Boolean, streaming: Boolean, ms: Long?) {
    val palette = LocalHbPalette.current
    val t = LocalStrings.current
    val phases = t.message.thinkingPhases
    val live = streaming && !done
    var expanded by remember { mutableStateOf(live) }
    // Snap open the instant live streaming starts, and closed the instant it
    // finishes — an explicit tap after that always wins over either, until the
    // next transition (a new turn) fires this again.
    LaunchedEffect(live) { expanded = live }

    val waiting = if (live) rememberWaitingLine(phases) else ""
    val label = when {
        ms != null -> t.message.thinkingPanel.thoughtFor((ms / 1000).toInt())
        live -> waiting
        else -> t.message.thinkingPanel.showReasoning
    }

    if (text.isEmpty() && !redacted) return

    Column(Modifier.padding(bottom = 10.dp)) {
        Row(
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(8.dp),
            modifier = Modifier.noRippleClick { expanded = !expanded }.padding(vertical = 2.dp),
        ) {
            HbText(
                label,
                style = HbType.read.copy(textAlign = TextAlign.Start),
                color = if (live) palette.accentBright else palette.iconDim,
            )
        }
        if (expanded) {
            Column(Modifier.padding(top = 4.dp, start = 30.dp)) {
                HbText(text, style = HbType.read.copy(textAlign = TextAlign.Start), color = palette.iconDim)
                if (redacted) {
                    HbText(
                        t.message.thinkingPanel.redactedNote,
                        style = HbType.read.copy(textAlign = TextAlign.Start),
                        color = palette.iconDim,
                        modifier = Modifier.padding(top = if (text.isNotEmpty()) 6.dp else 0.dp),
                    )
                }
            }
        }
    }
}

/** Breathing streaming caret (CSS caretBreathe). */
@Composable
private fun StreamingCursor() {
    val palette = LocalHbPalette.current
    val transition = rememberInfiniteTransition(label = "caret")
    val alpha by transition.animateFloat(
        initialValue = 1f,
        targetValue = 0.4f,
        animationSpec = infiniteRepeatable(tween(1150), RepeatMode.Reverse),
        label = "caretBreathe",
    )
    Box(
        Modifier
            .padding(start = 3.dp)
            .size(width = 3.dp, height = 18.dp)
            .background(palette.accentBright.copy(alpha = alpha)),
    )
}
