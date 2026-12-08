// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.domain

/**
 * How a presentation is cut into windows — a line-for-line port of heartbreaker
 * `lib/voicePanels.ts` (`splitPanels`, `captionOf`, `renderable`, `fenceKindOf`).
 *
 * It is a PORT, not a reinterpretation, and `fixtures/canvas_v1.json` holds both
 * clients to it: Kotlin's `CanvasSplitTest` and Heartbreaker's
 * `canvas-split.test.cjs` read the same replies and must produce the same ids,
 * kinds, titles, sources and narration. The previous phone splitter only lifted
 * fenced blocks while the caption stripped display math and pipe tables, so a
 * formula or a table written outside a fence vanished from both — the board and
 * the narration. Agreeing with the desktop byte for byte is what closes that.
 *
 * Every pattern is compiled once. These functions run on every streamed delta,
 * on the main thread, while the orb is animating.
 */

enum class PanelKind(val wire: String) {
    MATH("math"), CHART("chart"), MAP("map"), CALENDAR("calendar"), CODE("code"),
    WIDGET("widget"), ARTIFACT("artifact"), TABLE("table"),
    STAT("stat"), IMAGE("image"), ARTICLE("article"), CARD("card"),
    TIMELINE("timeline"), QUOTE("quote"),
    /** The board's own window: what the machine is DOING. Never staged by the agent. */
    ACTIVITY("activity"),
    /** What the agent is SAYING, assembled from the narration around the windows. */
    NARRATION("narration"),
}

/**
 * One window on the board.
 *
 * [id], [kind], [title] and [source] are the desktop's `VoicePanel`, field for
 * field — the parity fixture compares exactly these. [info] and [body] are how
 * the phone RENDERS it: the fence dispatcher (`FenceBlock`) takes an info line
 * and a raw body, so a chart on the board is literally the chart from chat.
 * A window that arrived without a fence (display math, a bare pipe table) gets
 * a synthesised info line naming its kind.
 */
data class CanvasPanel(
    val id: String,
    val kind: PanelKind,
    val title: String,
    val source: String,
    val info: String,
    val body: String,
)

private val FENCE_KIND = mapOf(
    "chart" to PanelKind.CHART, "calendar" to PanelKind.CALENDAR, "map" to PanelKind.MAP,
    "html" to PanelKind.WIDGET, "htm" to PanelKind.WIDGET, "widget" to PanelKind.WIDGET, "svg" to PanelKind.WIDGET,
    "artifact" to PanelKind.ARTIFACT,
    "table" to PanelKind.TABLE, "math" to PanelKind.MATH,
    "stat" to PanelKind.STAT, "image" to PanelKind.IMAGE, "article" to PanelKind.ARTICLE, "card" to PanelKind.CARD,
    "timeline" to PanelKind.TIMELINE, "quote" to PanelKind.QUOTE,
)

/** Fallback label, for a window the agent left untitled. */
private val CANVAS_LABEL = mapOf(
    PanelKind.MATH to "SOLUTION", PanelKind.CHART to "CHART", PanelKind.MAP to "MAP",
    PanelKind.CALENDAR to "SCHEDULE", PanelKind.CODE to "SOURCE", PanelKind.WIDGET to "RENDER",
    PanelKind.ARTIFACT to "LAB", PanelKind.TABLE to "TABLE", PanelKind.STAT to "FIGURE",
    PanelKind.IMAGE to "IMAGE", PanelKind.ARTICLE to "SOURCE", PanelKind.CARD to "FILE",
    PanelKind.TIMELINE to "TIMELINE", PanelKind.QUOTE to "QUOTE",
    PanelKind.ACTIVITY to "ACTIVITY", PanelKind.NARRATION to "NARRATION",
)

/** Kinds whose renderer parses the body itself and must not see fences. */
private val RAW_BODY = setOf(
    PanelKind.STAT, PanelKind.IMAGE, PanelKind.ARTICLE, PanelKind.CARD, PanelKind.TIMELINE, PanelKind.QUOTE,
)

/**
 * Kinds whose renderer copes with a HALF-WRITTEN body, and may therefore be put
 * on the board while the agent is still typing it. Everything else waits for its
 * closing fence: a chart spec or an HTML widget cut in half is a syntax error,
 * not a partial render.
 */
val STREAMS_LIVE = setOf(
    PanelKind.STAT, PanelKind.IMAGE, PanelKind.ARTICLE, PanelKind.CARD,
    PanelKind.TIMELINE, PanelKind.QUOTE, PanelKind.TABLE,
)

private val FENCE_OPEN = Regex("""^[ \t]*```[ \t]*(.*)$""")
private val FENCE_CLOSE = Regex("""^[ \t]*```""")
private val MATH_OPEN = Regex("""^[ \t]*(\$\$|\\\[)""")
private val TABLE_ROW = Regex("""^[ \t]*\|.*\|[ \t]*$""")
private val TABLE_RULE = Regex("""^[ \t]*\|[-: |]+\|[ \t]*$""")
private val TABLE_LINE = Regex("""^[ \t]*\|""")
private val TITLE_SEPARATOR = Regex("""\s*[/|·—–-]\s*""")
private val WHITESPACE_RUN = Regex("""\s+""")

/** `chart | REVENUE / MONTHLY` → kind + title. The separator is optional. */
private fun infoParts(info: String): Pair<String, String> {
    val bar = info.indexOf('|')
    if (bar < 0) return info.trim().lowercase() to ""
    return info.substring(0, bar).trim().lowercase() to info.substring(bar + 1).trim()
}

/** The window kind a fence's info line opens — anything unrecognised is source code. */
fun fenceKindOf(info: String): PanelKind = FENCE_KIND[infoParts(info).first] ?: PanelKind.CODE

/**
 * Titles render as `MAIN_SUB`. Only the FIRST separator becomes the underscore
 * (`A / B / C` → `A_B / C`), exactly as the desktop's non-global replace does.
 * A one-word title still gets a trailing `_` so the header keeps its two tones.
 */
fun canvasTitle(raw: String, kind: PanelKind, n: Int): String {
    val t = raw.trim().uppercase().replaceFirst(TITLE_SEPARATOR, "_").replace(WHITESPACE_RUN, " ")
    if (t.isEmpty()) return "${CANVAS_LABEL.getValue(kind)}_${n.toString().padStart(2, '0')}"
    return if (t.contains('_')) t else "${t}_"
}

/**
 * The windows an agent staged, in the order it staged them — writing order is
 * the cue track. Display math and pipe tables are recognised outside a fence
 * too: a model reaching for `$$…$$` out of habit still gets a window rather than
 * having its formula silently dropped.
 */
fun splitCanvasPanels(text: String): List<CanvasPanel> {
    val lines = text.split('\n')
    val out = ArrayList<CanvasPanel>()
    val seen = HashMap<PanelKind, Int>()

    fun push(kind: PanelKind, source: String, title: String, info: String, body: String) {
        val n = (seen[kind] ?: 0) + 1
        seen[kind] = n
        out.add(CanvasPanel("${kind.wire}-$n", kind, canvasTitle(title, kind, n), source, info, body))
    }

    var i = 0
    while (i < lines.size) {
        val line = lines[i]

        // ── Staged window ──────────────────────────────────────────────────
        val fence = FENCE_OPEN.find(line)
        if (fence != null) {
            val info = fence.groupValues[1]
            val (lang, title) = infoParts(info)
            val body = ArrayList<String>()
            i++
            while (i < lines.size && !FENCE_CLOSE.containsMatchIn(lines[i])) body.add(lines[i++])
            // An image cannot be shown until its URL, caption and provenance are
            // all there; a half-written one would request a truncated address.
            if (i == lines.size && lang == "image") break
            if (i < lines.size) i++                      // the closing fence
            val kind = FENCE_KIND[lang] ?: PanelKind.CODE
            val raw = body.joinToString("\n")
            val source = when {
                kind in RAW_BODY || kind == PanelKind.TABLE -> raw
                kind == PanelKind.MATH -> (listOf("$$") + body + "$$").joinToString("\n")
                else -> (listOf("```$lang") + body + "```").joinToString("\n")
            }
            push(kind, source, title, info.trim(), raw)
            continue
        }

        // ── Display math written the old way ───────────────────────────────
        val open = MATH_OPEN.find(line)
        if (open != null) {
            val close = if (open.groupValues[1] == "$$") "$$" else """\]"""
            val body = arrayListOf(line)
            val closesHere = line.trim().length > 2 && line.trimEnd().endsWith(close)
            i++
            if (!closesHere) {
                while (i < lines.size && !lines[i].contains(close)) body.add(lines[i++])
                if (i < lines.size) body.add(lines[i++])
            }
            val source = body.joinToString("\n")
            push(PanelKind.MATH, source, "", "math", source)
            continue
        }

        // ── Table written the old way ──────────────────────────────────────
        if (TABLE_ROW.containsMatchIn(line) && TABLE_RULE.containsMatchIn(lines.getOrElse(i + 1) { "" })) {
            val body = ArrayList<String>()
            while (i < lines.size && TABLE_LINE.containsMatchIn(lines[i])) body.add(lines[i++])
            val source = body.joinToString("\n")
            push(PanelKind.TABLE, source, "", "table", source)
            continue
        }

        // Narration — the caption's, not the board's.
        i++
    }
    return out
}

/**
 * How much of [text] is safe to render right now. While streaming, an odd
 * number of ``` means the last fence is still open: a live kind may show and
 * grow, anything else is held back at its opening fence so no renderer is ever
 * handed half a spec. Port of `renderable` (desktop `lib/voicePanels.ts`).
 */
fun renderableReply(text: String, streaming: Boolean): String {
    if (!streaming) return text
    var idx = -1
    var count = 0
    var at = text.indexOf("```")
    while (at != -1) {
        count++
        idx = at
        at = text.indexOf("```", at + 3)
    }
    if (count % 2 == 0) return text
    val nl = text.indexOf('\n', idx)
    val info = if (nl == -1) text.substring(idx + 3) else text.substring(idx + 3, nl)
    return if (fenceKindOf(info) in STREAMS_LIVE) text else text.substring(0, idx)
}

private val CAPTION_HEADING = Regex("""^\s{0,3}#{1,6}\s+""")
private val CAPTION_BULLET = Regex("""^\s*[-*+]\s+""")
private val CAPTION_NUMBERED = Regex("""^\s*\d+\.\s+""")
private val CAPTION_QUOTE = Regex("""^\s*>\s?""")
private val CAPTION_BOLD = Regex("""\*\*([^*]+)\*\*""")
private val CAPTION_ITALIC = Regex("""(^|\W)\*([^*\n]+)\*""")
private val CAPTION_CODE = Regex("""`([^`\n]+)`""")
private val CAPTION_GAPS = Regex("""\n{3,}""")

/**
 * The narration alone — everything outside a staged window — as one running
 * string. The same cut the speech path makes ([SpeakableFilter]), so the
 * narration window says what is being SAID.
 */
fun captionOf(text: String): String {
    val out = ArrayList<String>()
    var inFence = false
    var inMath = false
    for (line in text.split('\n')) {
        val t = line.trim()
        if (inFence) { if (t.startsWith("```")) inFence = false; continue }
        if (t.startsWith("```")) { inFence = true; continue }
        if (inMath) { if (t.contains("$$") || t.contains("""\]""")) inMath = false; continue }
        if (t.startsWith("$$") || t.startsWith("""\[""")) {
            inMath = !(t.length > 2 && (t.endsWith("$$") || t.endsWith("""\]""")))
            continue
        }
        if (t.startsWith("|") && t.endsWith("|") && t.length > 1) continue
        out.add(
            line
                .replace(CAPTION_HEADING, "")
                .replace(CAPTION_BULLET, "")
                .replace(CAPTION_NUMBERED, "")
                .replace(CAPTION_QUOTE, "")
                .replace(CAPTION_BOLD, "$1")
                .replace(CAPTION_ITALIC, "$1$2")
                .replace(CAPTION_CODE, "$1"),
        )
    }
    return out.joinToString("\n").replace(CAPTION_GAPS, "\n\n").trim()
}
