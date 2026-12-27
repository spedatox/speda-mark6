// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.ui.chat

import androidx.compose.ui.geometry.Size
import androidx.compose.ui.draw.drawBehind
import com.speda.heartbreaker.designsystem.theme.hbPill
import com.speda.heartbreaker.designsystem.theme.Look
import com.speda.heartbreaker.designsystem.theme.tracked
import com.speda.heartbreaker.designsystem.theme.hud
import com.speda.heartbreaker.designsystem.theme.hbCorner
import com.speda.heartbreaker.designsystem.theme.Tone
import com.speda.heartbreaker.ui.HbGlassButton

import android.content.Intent
import android.speech.RecognizerIntent
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.PickVisualMediaRequest
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.Switch
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.speda.heartbreaker.data.Attachments
import com.speda.heartbreaker.data.DocBlock
import com.speda.heartbreaker.data.ImageBlock
import com.speda.heartbreaker.data.speechTag
import androidx.compose.runtime.MutableState
import androidx.compose.ui.text.TextRange
import androidx.compose.ui.text.input.TextFieldValue
import com.speda.heartbreaker.domain.applyMention
import com.speda.heartbreaker.domain.mentionChoices
import com.speda.heartbreaker.domain.mentionQueryAt
import kotlin.reflect.KProperty
import com.speda.heartbreaker.data.ModelInfo
import kotlinx.coroutines.launch
import com.speda.heartbreaker.designsystem.glass.HbGlassShape
import com.speda.heartbreaker.designsystem.glass.HbGlassState
import com.speda.heartbreaker.designsystem.glass.hbGlass
import com.speda.heartbreaker.designsystem.icons.HbGlyphs
import com.speda.heartbreaker.designsystem.theme.LocalHbPalette
import com.speda.heartbreaker.designsystem.type.HbType
import com.speda.heartbreaker.i18n.AppLocale
import com.speda.heartbreaker.i18n.LocalStrings
import com.speda.heartbreaker.i18n.localeFromWire
import com.speda.heartbreaker.ui.HbText
import com.speda.heartbreaker.ui.HbGlassButton
import java.util.Locale
import kotlin.math.roundToInt

/** Photo-picker cap — the contract requires more than one. */
private const val MAX_ATTACHMENTS = 10

/**
 * The composer — port of InputBar.tsx at the mobile breakpoint: an auto-grow
 * field, the "+" overflow (attach sources, budget mode, dictation), the model
 * picker keeping its own slot, the send/stop control, and the status strip.
 */
@Composable
fun Composer(
    isStreaming: Boolean,
    agentName: String,
    models: List<ModelInfo>,
    model: String,
    onModelChange: (String) -> Unit,
    /** Set how hard one model is asked to think — a persisted server-side
     *  setting, not a per-turn flag, so every agent on that model follows it. */
    onModelThinking: (String, String) -> Unit,
    onModelDaybreak: suspend (String, Boolean) -> Boolean,
    /** The last argument is called if the backend refuses the turn before
     *  accepting it; the composer then gets its text and files back. */
    onSend: (String, List<ImageBlock>, List<DocBlock>, (() -> Unit)?) -> Boolean,
    onStop: () -> Unit,
    /** Null until the backend has answered — the row shows as unknown, not as
     *  "full power", so the owner is never told the wrong spend state. */
    budgetMode: Boolean?,
    onBudgetToggle: () -> Unit,
    /** Whether replies are spoken. Not just playback: a turn sent with this on
     *  asks the agent to PRESENT rather than answer — see ClientContext.voice. */
    voiceOn: Boolean,
    onVoiceToggle: () -> Unit,
    /** The master language, as a wire code ("tr"/"en"). Dictation is launched in
     *  it, and the "+" menu offers the switch — see [onLanguageChange]. */
    language: String,
    /** Throws the master switch: the interface strings, the language every agent
     *  WRITES in, and the locales speech is synthesized and recognized in, all
     *  from one tap. Mirrors lib/language.ts on the desktop clients. */
    onLanguageChange: (String) -> Unit,
    modifier: Modifier = Modifier,
    replyQuotes: List<String> = emptyList(),
    onRemoveQuote: (Int) -> Unit = {},
    onSteer: (suspend (String) -> Boolean)? = null,
    draftScope: Any? = null,
    /** Voice mode's hands-free mic. When set, the "+" menu's voice input opens
     *  or closes it instead of launching the system dictation dialog: in voice
     *  mode an utterance is the turn, not text for the draft. */
    onHandsFree: (() -> Unit)? = null,
    handsFreeOn: Boolean = false,
    /** Who an @mention may name: the room's live members, or null for anyone
     *  (no room). Same rule as the desktop's mention popup. */
    mentionMembers: List<String>? = null,
) {
    val palette = LocalHbPalette.current
    val t = LocalStrings.current
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    // The draft is a TextFieldValue so the caret is known — an @mention is
    // offered only where the caret sits. Everything else keeps reading and
    // writing it as plain text through [DraftText].
    val draft = remember(draftScope) { mutableStateOf(TextFieldValue("")) }
    var text by DraftText(draft)
    var draftRevision by remember(draftScope) { mutableStateOf(0L) }
    var steering by remember(draftScope) { mutableStateOf(false) }
    val currentDraftScope by androidx.compose.runtime.rememberUpdatedState(draftScope)
    var pickerOpen by remember { mutableStateOf(false) }
    var daybreakBusy by remember { mutableStateOf(false) }
    var daybreakError by remember(model) { mutableStateOf(false) }

    // The catalogue row for the selected model. Null until /models answers, and
    // also when the pinned model is not in the catalogue at all: a model pinned
    // from another client, or one whose provider key has since been removed,
    // still drives every turn but never appears in /models.
    val activeModel = remember(models, model) { models.firstOrNull { it.id == model } }
    // Levels set during this session, by model id. The catalogue is the source
    // of truth on load, but it cannot be the only one: with the active model
    // absent from it there is no row to patch, and the control would sit on the
    // default forever no matter how many times it was set — the write reaching
    // the server each time, invisibly.
    val activeThinking = activeModel?.thinking ?: "default"
    val activePinned = activeModel?.thinkingPinned == true
    var plusOpen by remember { mutableStateOf(false) }
    var thinkingOpen by remember { mutableStateOf(false) }

    // Dictation. Routed through the platform's own recognizer activity rather
    // than a raw SpeechRecognizer: the system dialog carries the mic permission,
    // the listening UI and the partial-results display, so there is no half-built
    // recording surface to maintain here and this path needs no permission of its
    // own. (The app's RECORD_AUDIO is unrelated — it exists so the orb can read
    // the amplitude of our own PLAYBACK; see data/VoiceLevels.kt.)
    val dictate = rememberLauncherForActivityResult(
        ActivityResultContracts.StartActivityForResult(),
    ) { result ->
        val said = result.data
            ?.getStringArrayListExtra(RecognizerIntent.EXTRA_RESULTS)
            ?.firstOrNull()
            ?.trim()
            .orEmpty()
        if (said.isNotEmpty()) {
            draftRevision++
            text = if (text.isBlank()) said else "${text.trimEnd()} $said"
        }
    }

    // Staged attachments, cleared on send.
    val images = remember { mutableStateListOf<ImageBlock>() }
    val docs = remember { mutableStateListOf<DocBlock>() }
    var busy by remember { mutableStateOf(false) }

    // Android's photo picker: no permission, no gallery scopes — this is the bit
    // that's genuinely nicer than the desktop's file dialog.
    val pickPhotos = rememberLauncherForActivityResult(
        ActivityResultContracts.PickMultipleVisualMedia(MAX_ATTACHMENTS),
    ) { uris ->
        if (uris.isNotEmpty()) {
            busy = true
            scope.launch {
                uris.forEach { uri -> Attachments.imageBlock(context, uri)?.let(images::add) }
                busy = false
            }
        }
    }

    // Anything else goes through SAF as a document block; the backend extracts
    // the text server-side, so no client parsing and it works for every provider.
    val pickFiles = rememberLauncherForActivityResult(
        ActivityResultContracts.OpenMultipleDocuments(),
    ) { uris ->
        if (uris.isNotEmpty()) {
            busy = true
            scope.launch {
                uris.forEach { uri ->
                    if (Attachments.isImage(context, uri)) {
                        Attachments.imageBlock(context, uri)?.let(images::add)
                    } else {
                        Attachments.docBlock(context, uri)?.let(docs::add)
                    }
                }
                busy = false
            }
        }
    }

    val canSend = (text.isNotBlank() || images.isNotEmpty() || docs.isNotEmpty()) && !busy

    fun submit() {
        if (!canSend || isStreaming) return
        val sentText = text.trim()
        val sentImages = images.toList()
        val sentDocs = docs.toList()
        val origin = draftScope
        val restore = {
            // Only in the conversation it was written for, ahead of anything
            // typed since.
            if (currentDraftScope == origin) {
                draftRevision++
                text = if (text.isBlank()) sentText else "$sentText\n$text"
                images.addAll(0, sentImages)
                docs.addAll(0, sentDocs)
            }
        }
        if (!onSend(sentText, sentImages, sentDocs, restore)) return
        text = ""
        draftRevision++
        images.clear()
        docs.clear()
    }

    Column(modifier.fillMaxWidth().padding(horizontal = if (Look.stealth) 20.dp else if (Look.dos) 0.dp else 10.dp, vertical = if (Look.dos) 0.dp else 8.dp)) {
        if (isStreaming && text.isNotBlank() && onSteer != null) {
            HbGlassButton(if (language == "tr") "Çalışan yanıta ilet" else "Send to active reply", onClick = {
                if (!steering && images.isEmpty() && docs.isEmpty()) {
                    val submitted = text
                    val revision = draftRevision
                    val origin = draftScope
                    steering = true
                    scope.launch {
                        try {
                            val accepted = onSteer(submitted.trim())
                            if (accepted && currentDraftScope == origin && draftRevision == revision) { text = ""; draftRevision++ }
                        } finally { if (currentDraftScope == origin) steering = false }
                    }
                }
            })
        }
        replyQuotes.forEachIndexed { index, quote ->
            Row(Modifier.fillMaxWidth()) {
                HbText(quote, style = HbType.read, color = palette.text, modifier = Modifier.weight(1f).heightIn(max = 100.dp))
                HbGlassButton(if (language == "tr") "Bağlamı kaldır" else "Remove context", onClick = { onRemoveQuote(index) })
            }
        }
        Box {
            Column(
                Modifier
                    .fillMaxWidth()
                    .then(
                        if (Look.stealth) Modifier.clip(hbCorner(24.dp)).background(palette.void).border(1.dp, Tone.white.copy(alpha = 0.22f), hbCorner(24.dp))
                        else if (Look.dos) Modifier.drawBehind { drawRect(palette.textFaint, size = Size(size.width, 1.dp.toPx())) }
                        else Modifier.hbGlass(shape = HbGlassShape.Card),
                    )
                    .padding(horizontal = 12.dp, vertical = 10.dp),
            ) {
                // Staged attachments — tap one to drop it before sending.
                if (images.isNotEmpty() || docs.isNotEmpty() || busy) {
                    Row(
                        Modifier
                            .fillMaxWidth()
                            .horizontalScroll(rememberScrollState())
                            .padding(bottom = 8.dp),
                        horizontalArrangement = Arrangement.spacedBy(6.dp),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        images.forEachIndexed { i, img ->
                            val bmp = rememberDataUrlImage(img.asDataUrl())
                            Box(
                                Modifier
                                    .size(46.dp)
                                    .clip(hbCorner(8.dp))
                                    .background(palette.accent.copy(alpha = 0.10f))
                                    .clickable { images.removeAt(i) },
                            ) {
                                if (bmp != null) {
                                    Image(
                                        bitmap = bmp,
                                        contentDescription = null,
                                        contentScale = ContentScale.Crop,
                                        modifier = Modifier.matchParentSize(),
                                    )
                                }
                            }
                        }
                        docs.forEachIndexed { i, d ->
                            Row(
                                Modifier
                                    .clip(hbCorner(8.dp))
                                    .background(palette.accent.copy(alpha = 0.08f))
                                    .border(1.dp, palette.accent.copy(alpha = 0.28f), hbCorner(8.dp))
                                    .clickable { docs.removeAt(i) }
                                    .padding(horizontal = 8.dp, vertical = 6.dp),
                                verticalAlignment = Alignment.CenterVertically,
                                horizontalArrangement = Arrangement.spacedBy(5.dp),
                            ) {
                                HbText(
                                    d.name,
                                    style = HbType.read.copy(fontSize = 11.sp),
                                    color = palette.text,
                                    maxLines = 1,
                                    modifier = Modifier.widthIn(max = 130.dp),
                                )
                                HbGlyphs.Close(palette.iconDim, size = 10.dp)
                            }
                        }
                        if (busy) {
                            HbText("…", style = HbType.read, color = palette.textFaint)
                        }
                    }
                }

                // Offered while the caret sits in an @word; moving the caret
                // out of it, or finishing the name, closes it.
                val mentionQuery = mentionQueryAt(draft.value.text, draft.value.selection.start, draft.value.selection.end)
                val mentionOptions = mentionQuery?.let { mentionChoices(it.query, mentionMembers) }.orEmpty()
                if (mentionQuery != null && mentionOptions.isNotEmpty()) {
                    MentionPicker(mentionOptions, onPick = { id ->
                        val (next, caret) = applyMention(draft.value.text, mentionQuery, id)
                        draft.value = TextFieldValue(next, TextRange(caret))
                        draftRevision++
                    })
                }
                Row {
                if (Look.dos) Box(Modifier.heightIn(min = 44.dp), contentAlignment = Alignment.Center) { HbText(dosPrompt(agentName), style = HbType.read, color = Tone.white) }
                BasicTextField(
                    value = draft.value,
                    onValueChange = { v ->
                        if (v.text != draft.value.text) draftRevision++
                        draft.value = v
                    },
                    visualTransformation = remember(palette.glassFill) { MentionHighlight(palette.glassFill) },
                    textStyle = HbType.read.merge(TextStyle(color = palette.text)),
                    cursorBrush = SolidColor(palette.accentBright),
                    maxLines = 6,
                    modifier = Modifier.fillMaxWidth(),
                    decorationBox = { inner ->
                        // The text sits VERTICALLY CENTRED in the field, as it does
                        // in the web. Pinning it to the top of the min-height box
                        // left it riding high with dead space underneath.
                        Box(
                            Modifier.fillMaxWidth().heightIn(min = 44.dp),
                            contentAlignment = Alignment.CenterStart,
                        ) {
                            if (text.isEmpty()) {
                                HbText(
                                    t.composer.placeholder,
                                    style = if (Look.dos) HbType.read else HbType.read.copy(fontSize = 16.sp),
                                    color = palette.textFaint, maxLines = 1,
                                )
                            }
                            inner()
                        }
                    },
                )
                }

                Spacer(Modifier.size(8.dp))

                Row(verticalAlignment = Alignment.CenterVertically) {
                    // "+" overflow — attach sources. Budget/voice join it later.
                    Box(
                        Modifier
                            .size(30.dp)
                            .clip(hbPill())
                            .then(if (Look.stealth || Look.dos) Modifier else Modifier.hbGlass(shape = HbGlassShape.Pill, state = if (plusOpen) HbGlassState.Active else HbGlassState.Default))
                            .clickable { plusOpen = !plusOpen },
                        contentAlignment = Alignment.Center,
                    ) {
                        HbGlyphs.Plus(if (plusOpen) palette.accentBright else palette.iconBright, size = 14.dp)
                        DropdownMenu(
                            expanded = plusOpen,
                            onDismissRequest = { plusOpen = false; thinkingOpen = false },
                            modifier = Modifier.widthIn(min = 210.dp).hbGlass(shape = HbGlassShape.Ctl, state = HbGlassState.Menu),
                        ) {
                            AttachItem(t.composer.photos) {
                                plusOpen = false
                                pickPhotos.launch(PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageOnly))
                            }
                            AttachItem(t.composer.files) { plusOpen = false; pickFiles.launch(arrayOf("*/*")) }
                            AttachItem(
                                label = t.composer.voiceInput,
                                tint = if (onHandsFree != null && handsFreeOn) palette.accentBright else null,
                            ) {
                                plusOpen = false
                                if (onHandsFree != null) onHandsFree()
                                else runCatching { dictate.launch(speechIntent(language)) }
                            }
                            AttachItem(
                                label = if (voiceOn) t.composer.voiceRepliesOn else t.composer.voiceRepliesOff,
                                tint = if (voiceOn) palette.accentBright else null,
                            ) { plusOpen = false; onVoiceToggle() }
                            AttachItem(
                                label = t.composer.language(otherLocale(language).label),
                                tint = palette.accentBright,
                            ) { plusOpen = false; onLanguageChange(otherLocale(language).wire) }
                            AttachItem(
                                label = "${t.thinkingLevel.names[activeThinking] ?: activeThinking} · ${if (language == "tr") "Düşünme" else "Thinking"}",
                                tint = if (activeModel?.thinkingSupported != false) palette.accentBright else palette.iconDim,
                            ) {
                                if (activeModel?.thinkingSupported != false) thinkingOpen = !thinkingOpen
                            }
                            if (thinkingOpen && activeModel?.thinkingSupported != false) {
                                Box(Modifier.padding(horizontal = 14.dp, vertical = 10.dp)) {
                                    ThinkingLevelSlider(
                                        value = activeThinking,
                                        pinned = activePinned,
                                        supported = true,
                                        options = activeModel?.thinkingOptions,
                                        onChange = { level ->
                                            onModelThinking(model, level)
                                        },
                                    )
                                }
                            }
                            AttachItem(
                                label = when (budgetMode) {
                                    true -> t.composer.budgetFrugal
                                    false -> t.composer.budgetFull
                                    null -> t.composer.budgetUnknown
                                },
                                tint = when (budgetMode) {
                                    true -> palette.green
                                    false -> palette.amberBright
                                    null -> null
                                },
                            ) { plusOpen = false; onBudgetToggle() }
                        }
                    }

                    Spacer(Modifier.weight(1f))

                    // Thinking depth for the model that is actually selected —
                    // one control beside the selector, not one per row inside
                    // it. It reads as a property of "the model I am talking to
                    // right now", which is the thing being adjusted; a stop on
                    // every row of a hundred-odd catalogue is a settings
                    // screen, not a composer control. Setting it still persists
                    // against that model server-side, so it survives switching
                    // away and back.
                    //
                    // Rendered even when the provider has no reasoning knob
                    // (Ollama, NVIDIA), disabled, so switching to such a model
                    // explains why it went dead rather than silently vanishing.
                    // Model picker keeps its slot on mobile.
                    Row(
                        Modifier
                            .then(if (Look.stealth || Look.dos) Modifier else Modifier.hbGlass(shape = HbGlassShape.Pill, state = if (pickerOpen) HbGlassState.Active else HbGlassState.Default))
                            .clickable { pickerOpen = !pickerOpen }
                            .padding(horizontal = 10.dp, vertical = 6.dp),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(5.dp),
                    ) {
                        HbText(
                            (model.ifEmpty { "MODEL" }).hud(Locale.ENGLISH),
                            style = HbType.label.copy(fontSize = 9.5.sp),
                            color = palette.textDim,
                            maxLines = 1,
                            modifier = Modifier.widthIn(max = 150.dp),
                        )
                        HbGlyphs.ChevronDown(palette.iconDim, size = 8.dp)
                    }

                    Spacer(Modifier.width(8.dp))

                    // Send / stop
                    val solid = Look.id != Look.DEFAULT
                    Box(
                        Modifier
                            .size(32.dp)
                            .clip(if (Look.plain) hbCorner(12.dp) else hbPill())
                            .then(
                                if (Look.stealth || Look.dos) Modifier
                                else Modifier.hbGlass(
                                    shape = if (Look.plain) HbGlassShape.Tile else HbGlassShape.Pill,
                                    state = when {
                                        isStreaming -> HbGlassState.Amber
                                        canSend -> HbGlassState.Active
                                        else -> HbGlassState.Default
                                    },
                                ),
                            )
                            // The one solid control: white in Modern, the accent elsewhere.
                            .then(if (solid && canSend && !isStreaming) Modifier.background(if (Look.plain) Tone.white else palette.accent) else Modifier)
                            .clickable { if (isStreaming) onStop() else submit() },
                        contentAlignment = Alignment.Center,
                    ) {
                        if (isStreaming) {
                            Box(Modifier.size(10.dp).background(palette.amberBright))
                        } else {
                            HbGlyphs.ArrowUp(if (canSend && Look.plain) palette.petrol else if (canSend && solid) palette.void else if (canSend) palette.accentBright else palette.textFaint, size = 15.dp)
                        }
                    }
                }
            }

            if (pickerOpen) {
                ModelPicker(
                    models = models,
                    current = model,
                    onPick = { pickerOpen = false; onModelChange(it) },
                    daybreakBusy = daybreakBusy,
                    daybreakError = daybreakError,
                    onDaybreakChange = { modelId, enabled ->
                        if (!daybreakBusy) {
                            daybreakBusy = true
                            daybreakError = false
                            scope.launch {
                                daybreakError = !onModelDaybreak(modelId, enabled)
                                daybreakBusy = false
                            }
                        }
                    },
                )
            }

        }
    }
}

/** What Mark I writes before the message box and before everything the owner said. */
internal fun dosPrompt(agentName: String): String = "C:\\${agentName.uppercase(Locale.ENGLISH)}>"

/** The language the switch would move TO — there are two, so "the other one"
 *  is the whole of the toggle's logic. */
private fun otherLocale(current: String): AppLocale =
    AppLocale.entries.firstOrNull { it.wire != localeFromWire(current).wire } ?: AppLocale.EN

/**
 * The dictation intent. `FREE_FORM` because the owner is talking to an
 * assistant, not filling a field.
 *
 * The locale used to follow the DEVICE, which was wrong the moment the language
 * became a deliberate choice rather than an ambient fact: a phone set to Turkish
 * would decode an English sentence as Turkish nonsense and send that, and the
 * owner would be answered — correctly, in the chosen language — about something
 * he never said. It follows the switch now, as synthesis and the backend's own
 * recognizer do.
 */
private fun speechIntent(language: String): Intent =
    Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH).apply {
        putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
        putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, true)
        putExtra(RecognizerIntent.EXTRA_LANGUAGE, speechTag(language))
        putExtra(RecognizerIntent.EXTRA_LANGUAGE_PREFERENCE, speechTag(language))
    }

/** One row of the "+" attach menu. */
@Composable
private fun AttachItem(label: String, tint: Color? = null, onClick: () -> Unit) {
    val palette = LocalHbPalette.current
    Row(
        Modifier
            .fillMaxWidth()
            .clickable(onClick = onClick)
            .padding(horizontal = 12.dp, vertical = 11.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(9.dp),
    ) {
        HbGlyphs.Plus(tint ?: palette.iconDim, size = 12.dp)
        HbText(
            label,
            style = HbType.headerBar.copy(fontSize = 12.sp, fontWeight = FontWeight.SemiBold, letterSpacing = 0.12.tracked),
            color = tint ?: palette.iconBright,
            caps = true,
        )
    }
}

/** Provider display names — mirrors PROVIDER_LABELS in InputBar.tsx. */
private val PROVIDER_LABELS = mapOf(
    "anthropic" to "ANTHROPIC",
    "openai" to "OPENAI",
    "gemini" to "GOOGLE GEMINI",
    "zai" to "Z.AI · GLM",
    "deepseek" to "DEEPSEEK",
    "nvidia" to "NVIDIA NIM",
    "ollama" to "DEAD ZONE PROTOCOL",
)

private val MODEL_ID_PREFIX = Regex("^(anthropic|openai|gemini|zai|deepseek|nvidia|ollama):")
private val CLAUDE_PREFIX = Regex("^Claude\\s+", RegexOption.IGNORE_CASE)

/** The web's shortModelName — drop the provider prefix and the "Claude " noise. */
private fun shortModelName(name: String): String =
    name.replace(MODEL_ID_PREFIX, "").replace(CLAUDE_PREFIX, "")

/** Old backends report no provider; everything routed then was Anthropic. */
private fun ModelInfo.providerKey(): String =
    provider?.takeIf { it.isNotBlank() } ?: "anthropic"

/**
 * Provider-grouped glass dropdown of routable models — a single-expand accordion.
 * The catalogue runs to a hundred-odd models across seven providers, which on a
 * phone is minutes of scrolling, so only provider headers are listed and exactly
 * one group is ever open: the one holding the pinned model, or whichever the owner
 * taps. Opening a group shuts the previous one, so the sheet never grows past a
 * screen.
 */
@Composable
private fun ModelPicker(
    models: List<ModelInfo>, current: String, onPick: (String) -> Unit,
    daybreakBusy: Boolean, daybreakError: Boolean,
    onDaybreakChange: (String, Boolean) -> Unit,
) {
    val palette = LocalHbPalette.current
    val t = LocalStrings.current

    // Provider order follows the backend's catalogue order, as the web does.
    val groups = remember(models) {
        models.groupBy { it.providerKey() }.toList()
    }
    val currentProvider = remember(models, current) {
        models.firstOrNull { it.id == current }?.providerKey()
    }
    // Land on the pinned model's provider; null (unknown pin) means all shut.
    var expanded by remember(currentProvider) { mutableStateOf(currentProvider) }

    Column(
        Modifier
            .padding(bottom = 52.dp)
            .fillMaxWidth()
            .hbGlass(shape = HbGlassShape.Ctl, state = HbGlassState.Menu),
    ) {
        if (models.isEmpty()) {
            HbText(
                t.composer.noModelsReported,
                style = HbType.readout.copy(fontSize = 10.sp),
                color = palette.textFaint,
                modifier = Modifier.padding(12.dp),
            )
            return@Column
        }
        LazyColumn(Modifier.heightIn(max = 340.dp)) {
            groups.forEach { (provider, list) ->
                val open = provider == expanded
                item(key = "provider:$provider") {
                    ProviderHeader(
                        label = PROVIDER_LABELS[provider] ?: provider,
                        count = list.size,
                        open = open,
                        holdsCurrent = provider == currentProvider,
                        onClick = { expanded = if (open) null else provider },
                    )
                }
                if (open) {
                    if (provider == "openai") item(key = "daybreak") {
                        val selected = models.firstOrNull { it.id == current && it.providerKey() == "openai" && it.daybreakProgram != null }
                        val selection = selected?.daybreakSelection
                        val required = selected?.daybreakRequired == true
                        val checked = selection in listOf("daybreak_blue", "daybreak_red") || required
                        Row(
                            Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 8.dp),
                            verticalAlignment = Alignment.CenterVertically,
                            horizontalArrangement = Arrangement.spacedBy(10.dp),
                        ) {
                            Column(Modifier.weight(1f)) {
                                HbText(t.composer.daybreak, style = HbType.read, color = palette.textDim)
                                HbText(
                                    when {
                                        daybreakError -> t.composer.daybreakSaveFailed
                                        selected == null -> t.composer.daybreakChoose
                                        required -> t.composer.daybreakRequired
                                        selection == null -> t.composer.daybreakAuto
                                        else -> selected.name
                                    },
                                    style = HbType.readout.copy(fontSize = 10.sp),
                                    color = if (daybreakError) palette.amberBright else palette.textFaint,
                                )
                            }
                            Switch(
                                checked = checked,
                                enabled = selected != null && !daybreakBusy && !(required && selection != null),
                                onCheckedChange = { enabled ->
                                    if (selected != null) onDaybreakChange(selected.id, if (selection == null) true else enabled)
                                },
                            )
                        }
                    }
                    items(list, key = { it.id }) { m ->
                        ModelRow(model = m, active = m.id == current, onClick = { onPick(m.id) })
                    }
                }
            }
        }
    }
}

/** One collapsed provider group — label, model count, open/shut chevron. */
@Composable
private fun ProviderHeader(
    label: String,
    count: Int,
    open: Boolean,
    holdsCurrent: Boolean,
    onClick: () -> Unit,
) {
    val palette = LocalHbPalette.current
    Row(
        Modifier
            .fillMaxWidth()
            .background(if (open) palette.accent.copy(alpha = 0.10f) else Color.Transparent)
            .clickable(onClick = onClick)
            .padding(horizontal = 12.dp, vertical = 11.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        // Shut groups still say where the pin lives.
        Box(
            Modifier
                .size(5.dp)
                .clip(CircleShape)
                .background(if (holdsCurrent) palette.accentBright else Color.Transparent),
        )
        HbText(
            label,
            style = HbType.headCyan.copy(fontSize = 11.sp, letterSpacing = 0.16.tracked),
            color = if (open || holdsCurrent) palette.accentBright else palette.iconBright,
            caps = true,
            maxLines = 1,
            modifier = Modifier.weight(1f),
        )
        HbText(
            count.toString(),
            style = HbType.readout.copy(fontSize = 10.sp),
            color = palette.textFaint,
        )
        if (open) {
            HbGlyphs.ChevronUp(palette.accentBright, size = 9.dp)
        } else {
            HbGlyphs.ChevronDown(palette.iconDim, size = 9.dp)
        }
    }
}

/** The one vocabulary for "how hard should this model think", weakest first.
 *  Mirrors llm_client.THINKING_LEVELS and the clients' THINKING_LEVELS — the
 *  server owns the vocabulary, this is the four stops it renders as. */
private val THINKING_LEVELS = listOf("none", "low", "medium", "high")

/** How hard one model is asked to think — a four-stop track, not a free
 *  slider: the levels are discrete and a continuous control would imply a
 *  precision no provider offers. The fill runs from the left so "how far
 *  along" reads as "how much thinking", and `none` is a real stop at the
 *  origin — the answer to a model burning a minute on a one-line question.
 *
 *  `supported = false` (Ollama, NVIDIA) dims the track rather than hiding it:
 *  a missing control invites the question, a greyed one answers it. */
@Composable
private fun ThinkingLevelSlider(
    value: String,
    pinned: Boolean,
    supported: Boolean,
    onChange: (String) -> Unit,
    options: List<String>? = null,
) {
    val palette = LocalHbPalette.current
    val t = LocalStrings.current
    val levels = options?.takeIf { it.isNotEmpty() } ?: THINKING_LEVELS
    val idx = levels.indexOf(value).coerceAtLeast(0)
    val tint = when {
        !supported -> palette.iconDim
        pinned -> palette.accentBright
        else -> palette.textDim
    }

    Row(
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(6.dp),
    ) {
        androidx.compose.material3.Slider(
            value = idx.toFloat(),
            onValueChange = { raw -> onChange(levels[raw.roundToInt().coerceIn(0, levels.lastIndex)]) },
            valueRange = 0f..levels.lastIndex.coerceAtLeast(1).toFloat(),
            steps = (levels.size - 2).coerceAtLeast(0),
            enabled = supported && levels.size > 1,
            modifier = Modifier.width(150.dp),
            colors = androidx.compose.material3.SliderDefaults.colors(
                thumbColor = Tone.goPaper,
                activeTrackColor = tint,
                inactiveTrackColor = palette.iconDim.copy(alpha = 0.28f),
                activeTickColor = Tone.white.copy(alpha = 0.32f),
                inactiveTickColor = Tone.white.copy(alpha = 0.32f),
                disabledThumbColor = palette.iconDim,
                disabledActiveTrackColor = palette.iconDim.copy(alpha = 0.35f),
                disabledInactiveTrackColor = palette.iconDim.copy(alpha = 0.18f),
            ),
        )
        HbText(
            if (supported) t.thinkingLevel.names[value] ?: value else t.thinkingLevel.na,
            style = HbType.headerBar.copy(fontSize = 8.5.sp, letterSpacing = 0.1.tracked),
            color = tint,
            caps = true,
            maxLines = 1,
        )
    }
}

/** One model inside an open provider group. */
@Composable
private fun ModelRow(model: ModelInfo, active: Boolean, onClick: () -> Unit) {
    val palette = LocalHbPalette.current
    Row(
        Modifier
            .fillMaxWidth()
            .background(if (active) palette.accent.copy(alpha = 0.12f) else Color.Transparent)
            .clickable(onClick = onClick)
            .padding(start = 25.dp, end = 12.dp, top = 8.dp, bottom = 8.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        Column(Modifier.weight(1f)) {
            HbText(
                shortModelName(model.name.ifEmpty { model.id }),
                style = HbType.headerBar.copy(
                    fontSize = 11.sp,
                    fontWeight = if (active) FontWeight.Bold else FontWeight.SemiBold,
                    letterSpacing = 0.1.tracked,
                ),
                color = if (active) Tone.white else palette.textDim,
                caps = true,
                maxLines = 1,
            )
            if (model.description.isNotBlank()) {
                HbText(
                    model.description,
                    style = HbType.readout.copy(fontSize = 9.5.sp),
                    color = palette.iconDim,
                    maxLines = 2,
                )
            }
        }
        if (active) HbGlyphs.Check(palette.accentBright, size = 11.dp)
    }
}

/**
 * The draft as plain text over its [TextFieldValue]: reading gives the text, and
 * writing one (a send clearing it, dictation appending to it) puts the caret at
 * the end. Typing goes through the field itself and keeps its own selection.
 */
private class DraftText(private val state: MutableState<TextFieldValue>) {
    operator fun getValue(thisRef: Any?, property: KProperty<*>): String = state.value.text
    operator fun setValue(thisRef: Any?, property: KProperty<*>, value: String) {
        if (value != state.value.text) state.value = TextFieldValue(value, TextRange(value.length))
    }
}
