// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.ui.prose

import androidx.compose.ui.platform.LocalDensity
import com.speda.heartbreaker.designsystem.theme.dosWindow
import com.speda.heartbreaker.designsystem.theme.Look
import com.speda.heartbreaker.designsystem.theme.tracked
import com.speda.heartbreaker.designsystem.theme.hbCorner
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.BasicText
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.compositionLocalOf
import com.speda.heartbreaker.designsystem.theme.Tone
import com.speda.heartbreaker.domain.boardKindOf
import com.speda.heartbreaker.domain.boardTitle
import com.speda.heartbreaker.domain.markdownImage
import com.speda.heartbreaker.domain.parseFenceInfo
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.layout.Layout
import androidx.compose.ui.layout.Placeable
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.LinkAnnotation
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.TextLinkStyles
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.withLink
import androidx.compose.ui.text.font.FontStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.Constraints
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.em
import androidx.compose.ui.unit.sp
import com.speda.heartbreaker.designsystem.theme.HbPalette
import com.speda.heartbreaker.designsystem.theme.LocalHbPalette
import com.speda.heartbreaker.designsystem.type.HbFonts
import com.speda.heartbreaker.designsystem.type.HbType
import com.speda.heartbreaker.ui.HbText
import com.speda.heartbreaker.domain.MarkdownPrep
import com.speda.heartbreaker.domain.MathExtract
import com.speda.heartbreaker.domain.TableColumns
import com.speda.heartbreaker.domain.MathSpan
import com.speda.heartbreaker.i18n.LocalStrings
import org.commonmark.ext.autolink.AutolinkExtension
import org.commonmark.ext.gfm.strikethrough.Strikethrough
import org.commonmark.ext.gfm.strikethrough.StrikethroughExtension
import org.commonmark.ext.gfm.tables.TableBlock
import org.commonmark.ext.gfm.tables.TableCell
import org.commonmark.ext.gfm.tables.TableRow
import org.commonmark.ext.gfm.tables.TablesExtension
import org.commonmark.node.BlockQuote
import org.commonmark.node.BulletList
import org.commonmark.node.Code
import org.commonmark.node.Emphasis
import org.commonmark.node.FencedCodeBlock
import org.commonmark.node.HardLineBreak
import org.commonmark.node.Heading
import org.commonmark.node.IndentedCodeBlock
import org.commonmark.node.Link
import org.commonmark.node.ListItem
import org.commonmark.node.Node
import org.commonmark.node.OrderedList
import org.commonmark.node.Paragraph
import org.commonmark.node.SoftLineBreak
import org.commonmark.node.StrongEmphasis
import org.commonmark.node.ThematicBreak
import org.commonmark.parser.Parser
import org.commonmark.renderer.html.HtmlRenderer
import kotlin.math.max
import org.commonmark.node.Text as MdText

/**
 * ════════════════════════════════════════════════════════════════════════════
 *  The Stark prose renderer — commonmark AST → Compose, styled from the `.prose`
 *  rules in heartbreaker.css. Owning the rendering is deliberate (plan §2): the
 *  heading plates, the MAIN_SUB split, the ▸ markers and the fence interception
 *  can't be expressed through an off-the-shelf markdown renderer.
 * ════════════════════════════════════════════════════════════════════════════
 */

private val EXTENSIONS = listOf(
    TablesExtension.create(),
    StrikethroughExtension.create(),
    AutolinkExtension.create(),
)

private val PARSER: Parser = Parser.builder().extensions(EXTENSIONS).build()

/**
 * Only ever asked to render a single math-bearing paragraph — KaTeX needs HTML,
 * and hand-writing a second inline renderer would be a second place to keep in
 * step with [appendInlines].
 */
private val HTML: HtmlRenderer = HtmlRenderer.builder().extensions(EXTENSIONS).build()

/**
 * The math lifted out of the current document, indexed by the placeholders left
 * behind in the AST. Handed down rather than threaded through every composable:
 * only two leaves ever read it, and both sit several levels deep.
 */
private val LocalMathSpans = compositionLocalOf { emptyList<MathSpan>() }

/** `.prose` — Inter 0.95rem, line-height 1.7, no tracking. */
private val ProseBase = TextStyle(
    fontFamily = HbFonts.Read,
    fontSize = 15.sp,
    lineHeight = 1.7.em,
    letterSpacing = 0.em,
)

@Composable
fun ProseText(markdown: String, modifier: Modifier = Modifier) {
    val palette = LocalHbPalette.current
    // Every surface goes through here, so the table leniency lives here rather
    // than in the chat-only prepare() pipeline: memory files get it too.
    val source = remember(markdown) { MarkdownPrep.stitchTables(markdown) }
    // Math leaves the source before the parser runs — see MathExtract for why.
    val math = remember(source) { MathExtract.extract(source) }
    val doc = remember(math) { PARSER.parse(math.markdown) }
    CompositionLocalProvider(LocalMathSpans provides math.spans) {
        Column(modifier.fillMaxWidth()) { Blocks(doc, palette) }
    }
}

@Composable
private fun Blocks(parent: Node, palette: HbPalette) {
    var child = parent.firstChild
    while (child != null) {
        Block(child, palette)
        child = child.next
    }
}

@Composable
private fun Block(node: Node, palette: HbPalette) {
    when (node) {
        is Heading -> HeadingPlate(node, palette)
        is Paragraph -> ParagraphBlock(node, palette)
        is BulletList -> ListBlock(node, palette, ordered = false)
        is OrderedList -> ListBlock(node, palette, ordered = true)
        is BlockQuote -> Quote(node, palette)
        is FencedCodeBlock -> FenceBlock(language = node.info.orEmpty().trim(), code = node.literal.trimEnd('\n'))
        is IndentedCodeBlock -> CodeBlockView(language = "", code = node.literal.trimEnd('\n'))
        is ThematicBreak -> Hr()
        is TableBlock -> TableView(node, palette)
        else -> Blocks(node, palette) // containers we don't style directly
    }
}

/* ── Paragraphs — native, unless there is math in them ───────────────────── */

/**
 * A paragraph carrying a formula goes to KaTeX whole. Inline math has to share a
 * baseline with the words around it, so the whole run needs one layout box; a
 * WebView holding only the formula could never line up. Everything else keeps
 * the native Compose path — the WebView is the exception, not the default.
 */
@Composable
private fun ParagraphBlock(node: Paragraph, palette: HbPalette, inList: Boolean = false) {
    val spans = LocalMathSpans.current
    val images = remember(node) {
        generateSequence(node.firstChild) { it.next }.mapNotNull { child ->
            markdownImage(child)?.let { child to it }
        }.toList()
    }
    if (images.isNotEmpty()) {
        var start = node.firstChild
        for ((child, image) in images) {
            ParagraphRun(start, child, palette, spans, inList)
            ResearchImage(image)
            start = child.next
        }
        ParagraphRun(start, null, palette, spans, inList)
        return
    }
    val html = remember(node, spans) { if (carriesMath(node)) HTML.render(node) else null }

    when {
        html != null -> MathProse(html, spans)
        // A list item's paragraph carries no extra vertical margin.
        inList -> BasicText(
            text = inlines(node, palette),
            style = ProseBase.merge(TextStyle(color = palette.text)),
        )
        else -> BasicText(
            text = inlines(node, palette),
            style = ProseBase.merge(TextStyle(color = palette.text)),
            modifier = Modifier.padding(vertical = 8.dp), // .prose p { margin: 0.5rem 0 }
        )
    }
}

@Composable
private fun ParagraphRun(first: Node?, end: Node?, palette: HbPalette, spans: List<MathSpan>, inList: Boolean) {
    val html = remember(first, end, spans) {
        val nodes = generateSequence(first) { it.next }.takeWhile { it != end }.toList()
        if (nodes.any(::carriesMath)) nodes.joinToString("", "<p>", "</p>") { HTML.render(it) } else null
    }
    if (html != null) {
        MathProse(html, spans)
        return
    }
    val text = buildAnnotatedString { appendInlineRun(first, end, palette, spans) }
    if (text.isNotBlank()) BasicText(
        text = text,
        style = ProseBase.merge(TextStyle(color = palette.text)),
        modifier = if (inList) Modifier else Modifier.padding(vertical = 8.dp),
    )
}

/** Does any literal under [node] still hold a [MathExtract] placeholder? */
private fun carriesMath(node: Node): Boolean = when (node) {
    is MdText -> MathExtract.hasPlaceholder(node.literal)
    is Code -> MathExtract.hasPlaceholder(node.literal)
    else -> generateSequence(node.firstChild) { it.next }.any(::carriesMath)
}

/* ── Fence dispatch ──────────────────────────────────────────────────────── */

/**
 * Which renderer a ``` fence gets, mirroring the `code()` branch in Message.tsx.
 * Anything unclaimed falls through to the glass code block.
 *
 * Public because voice mode's board renders staged windows through this same
 * dispatcher: a chart on the board is then literally the chart from chat rather
 * than a second implementation of one that can drift away from it.
 */
@Composable
fun FenceBlock(language: String, code: String) {
    // A staged window's info line carries its screen title after a bar
    // ("card | VANKO / FILE"), so the language is whatever precedes it. Parsed
    // for EVERY fence, not just the board kinds: an agent that titles its chart
    // must still get a chart rather than a code block.
    val info = parseFenceInfo(language)
    val lang = info.lang
    val board = boardKindOf(lang)
    when {
        // The presentation kinds — a figure as a tile, a source as a cutting, a
        // person as a file. On the desktop these float on a board beside the
        // orb; here they run down the message in the order they were staged,
        // which is what a board is on a phone.
        board != null -> BoardBlock(board, boardTitle(info.title, board), code)
        // A staged table is pipe rows, not a language. Re-fencing it as ```table
        // named a renderer nothing claims, so every one of them fell through to
        // the code block and arrived as raw pipes with a Copy button. Handed
        // back to the markdown pipeline it is the table it always was.
        lang == "table" -> ProseText(MarkdownPrep.repairTablePipes(code))
        lang == "chart" -> ChartBlock(code)
        lang == "calendar" -> CalendarBlock(code)
        lang == "map" -> MapBlock(code)
        lang == "aircraft" -> AircraftBlock(code)
        lang == "bus" -> BusBlock(code)
        // A math window is LaTeX, not a language. It used to fall through to the
        // code block and arrive as raw TeX with a Copy button; handed to the
        // prose pipeline as display math it reaches KaTeX like any `$$` block.
        lang == "math" -> ProseText(MarkdownPrep.prepareMath(displayMath(code)))
        lang == "svg" -> SvgBlock(code)
        // `htm` and `widget` are the same window as `html` on the desktop board.
        lang == "html" || lang == "htm" || lang == "widget" -> HtmlBlock(code)
        lang == "artifact" -> NativeArtifact(code, info.title)
        // The protocol is desktop-only, but the model can still write one of
        // these cards — it is answering, not checking which client asked. Say
        // plainly why nothing is going to happen here rather than rendering an
        // authorization card that cannot authorize anything, or swallowing the
        // block and leaving the owner watching for a window that never opens.
        isHppWarning(lang, code) -> DesktopOnlyNotice()
        else -> CodeBlockView(language = language.substringBefore('|').trim(), code = code)
    }
}

/**
 * A math body as display math. A ```math fence holds bare LaTeX and needs the
 * delimiters; a board window lifted from `$$…$$` or `\[…\]` already has them.
 */
internal fun displayMath(body: String): String {
    val t = body.trim()
    return if (t.startsWith("$$") || t.startsWith("""\[""")) t else "$$\n$t\n$$"
}

/**
 * What an authorization card becomes on the phone.
 *
 * The wording is the client's half of the same answer the backend gives when a
 * phone tries to engage — see `DESKTOP_ONLY_NOTICE` in app/core/surface.py.
 * Kept short here because Speda will already have said it in prose; this is the
 * card that would have been the passphrase window, telling the owner why there
 * is no window.
 */
@Composable
private fun DesktopOnlyNotice() {
    val palette = LocalHbPalette.current
    val t = LocalStrings.current
    Row(
        Modifier
            .fillMaxWidth()
            .clip(hbCorner(14.dp))
            .background(palette.amber.copy(alpha = 0.08f))
            .border(1.dp, palette.amber.copy(alpha = 0.28f), hbCorner(14.dp))
            .padding(horizontal = 14.dp, vertical = 12.dp),
    ) {
        HbText(
            t.proseKind.desktopOnlyNotice,
            style = HbType.read.copy(fontSize = 14.sp),
            color = palette.amberBright,
        )
    }
}

/**
 * Is this fence a House Party authorization card? Ported from Message.tsx.
 *
 * The tag is unreliable — the model has written `hpp`, `hpp-warning`, and bare
 * fences — so match explicit aliases OR detect by content, with content
 * detection gated to AMBIGUOUS tags. That gate is what stops a real C++ `.hpp`
 * header from being served up as an authorization banner.
 */
private val HPP_ALIASES = setOf("hpp-warning", "house_party", "house-party", "houseparty", "party-warning")
private val HPP_AMBIGUOUS = setOf("", "hpp", "text", "txt", "plaintext", "md", "markdown")

private fun isHppWarning(lang: String, code: String): Boolean {
    if (lang in HPP_ALIASES) return true
    if (lang !in HPP_AMBIGUOUS) return false
    val trimmed = code.trim()
    return Regex("""house\s*party\s*protocol""", RegexOption.IGNORE_CASE).containsMatchIn(code) ||
        Regex("""passphrase\s+to\s+engage""", RegexOption.IGNORE_CASE).containsMatchIn(code) ||
        (Regex("""authorization\s+required""", RegexOption.IGNORE_CASE).containsMatchIn(code) &&
            Regex("""prototype""", RegexOption.IGNORE_CASE).containsMatchIn(code)) ||
        // A compliant model leaves the body near-empty — no prose, just an
        // optional `objective:` line — so the phrase rules above can never fire
        // for a well-behaved response. On an already-ambiguous tag this shape is
        // a safe positive.
        trimmed.isEmpty() ||
        Regex("""^objective\s*:\s*.+$""", RegexOption.IGNORE_CASE).matches(trimmed)
}

/* ── Headings — frosted accent plates with a left rule ───────────────────── */

private data class HeadSpec(
    val minHeight: Dp,
    val radius: Dp,
    val bgAlpha: Float,
    val ruleWidth: Dp,
    val ruleAlpha: Float,
    val fontSize: androidx.compose.ui.unit.TextUnit,
    val weight: FontWeight,
    val tracking: androidx.compose.ui.unit.TextUnit,
    val color: Color,
    val top: Dp,
    val bottom: Dp,
    val subRatio: Float,
)

@Composable
private fun HeadingPlate(node: Heading, palette: HbPalette) {
    val s = when (node.level) {
        1 -> HeadSpec(32.dp, 10.dp, 0.12f, 2.dp, 1f, 24.sp, FontWeight.ExtraBold, 0.14.em, Tone.white, 26.dp, 10.dp, 0.90f)
        2 -> HeadSpec(30.dp, 9.dp, 0.10f, 3.dp, 1f, 21.sp, FontWeight.ExtraBold, 0.04.em, Tone.white, 24.dp, 8.dp, 0.88f)
        3 -> HeadSpec(26.dp, 8.dp, 0.07f, 2.dp, 0.6f, 18.sp, FontWeight.ExtraBold, 0.04.em, Tone.textFrost, 19.dp, 6.dp, 0.88f)
        else -> HeadSpec(24.dp, 7.dp, 0.05f, 2.dp, 0.4f, 16.sp, FontWeight.Bold, 0.04.em, Tone.textMinor, 16.dp, 5.dp, 0.88f)
    }

    // "MAIN_SUB" → main in white, _SUB in the accent. Only when the heading is a
    // single plain string; headings with nested bold/links pass through unchanged.
    val only = node.firstChild
    val plain = if (only is MdText && only.next == null) only.literal else null
    val text = if (plain != null && plain.indexOf('_') > -1) {
        val i = plain.indexOf('_')
        buildAnnotatedString {
            withStyle(SpanStyle(color = s.color)) { append(plain.substring(0, i)) }
            withStyle(SpanStyle(color = palette.accent, fontSize = s.fontSize * s.subRatio)) {
                append("_" + plain.substring(i + 1))
            }
        }
    } else {
        inlines(node, palette)
    }

    if (Look.stealth) {
        BasicText(
            text, Modifier.fillMaxWidth().padding(top = s.top, bottom = s.bottom),
            style = TextStyle(fontFamily = HbFonts.Ui, fontSize = s.fontSize * 1.2f, fontWeight = FontWeight.Medium, letterSpacing = 0.02.em, lineHeight = 1.2.em, color = Tone.white),
        )
        return
    }
    if (Look.dos) {
        BasicText(
            text, Modifier.padding(top = s.top, bottom = s.bottom).background(palette.petrol).padding(horizontal = 8.dp, vertical = 2.dp),
            style = TextStyle(fontFamily = HbFonts.Ui, fontSize = s.fontSize, lineHeight = 1.3.em, color = palette.amberBright),
        )
        return
    }

    Box(
        Modifier
            .fillMaxWidth()
            .padding(top = s.top, bottom = s.bottom)
            .clip(hbCorner(s.radius))
            .background(palette.accent.copy(alpha = s.bgAlpha))
            .drawBehind {
                // border-left: Npx solid accent
                drawRect(
                    color = palette.accent.copy(alpha = s.ruleAlpha),
                    topLeft = Offset.Zero,
                    size = Size(s.ruleWidth.toPx(), size.height),
                )
            }
            .heightIn(min = s.minHeight)
            .padding(start = 11.dp, end = 12.dp, top = 4.dp, bottom = 4.dp),
        contentAlignment = Alignment.CenterStart,
    ) {
        BasicText(
            text = text,
            style = TextStyle(
                fontFamily = HbFonts.Ui,
                fontSize = s.fontSize,
                fontWeight = s.weight,
                letterSpacing = s.tracking,
                color = s.color,
            ),
        )
    }
}

/* ── Lists — angular teal markers ────────────────────────────────────────── */

@Composable
private fun ListBlock(node: Node, palette: HbPalette, ordered: Boolean, depth: Int = 0) {
    Column(Modifier.padding(vertical = 8.dp)) {
        var item = node.firstChild
        var index = if (node is OrderedList) node.markerStartNumber ?: 1 else 1
        while (item != null) {
            if (item is ListItem) {
                Row(Modifier.padding(vertical = 3.dp)) {
                    Box(Modifier.width(21.dp), contentAlignment = Alignment.TopEnd) {
                        if (ordered) {
                            BasicText(
                                text = AnnotatedString("$index."),
                                style = ProseBase.merge(
                                    TextStyle(color = palette.accent, fontSize = 12.sp, fontFamily = HbFonts.Read),
                                ),
                                modifier = Modifier.padding(end = 6.dp),
                            )
                        } else {
                            // ▸ at depth 0; nested lists dim to ·
                            BasicText(
                                text = AnnotatedString(if (depth == 0) "▸" else "·"),
                                style = ProseBase.merge(
                                    TextStyle(
                                        color = if (depth == 0) palette.accent else palette.accentDim,
                                        fontSize = if (depth == 0) 11.sp else 15.sp,
                                    ),
                                ),
                                modifier = Modifier.padding(end = 6.dp),
                            )
                        }
                    }
                    Column(Modifier.weight(1f)) { ListItemBody(item, palette, depth) }
                }
            }
            item = item.next
        }
    }
}

@Composable
private fun ListItemBody(item: ListItem, palette: HbPalette, depth: Int) {
    var child = item.firstChild
    while (child != null) {
        when (child) {
            is Paragraph -> ParagraphBlock(child, palette, inList = true)
            is BulletList -> ListBlock(child, palette, ordered = false, depth = depth + 1)
            is OrderedList -> ListBlock(child, palette, ordered = true, depth = depth + 1)
            else -> Block(child, palette)
        }
        child = child.next
    }
}

/* ── Blockquote — panel inset with a gradient top hairline ───────────────── */

@Composable
private fun Quote(node: BlockQuote, palette: HbPalette) {
    Column(
        Modifier
            .fillMaxWidth()
            .padding(vertical = 12.dp)
            .background(if (Look.stealth || Look.dos) Color.Transparent else if (Look.plain) palette.glassTint else palette.accentDim.copy(alpha = 0.45f))
            .drawBehind {
                // border-left: 2px solid cyan-dim
                drawRect(palette.accentDim, Offset.Zero, Size(2.dp.toPx(), size.height))
                // ::before — a hairline that fades out by 70%
                if (!Look.stealth && !Look.dos) drawRect(
                    brush = Brush.horizontalGradient(
                        0f to palette.lineBright,
                        0.7f to Color.Transparent,
                    ),
                    topLeft = Offset.Zero,
                    size = Size(size.width, 1.dp.toPx()),
                )
            }
            .padding(start = 14.dp, end = 12.dp, top = 6.dp, bottom = 6.dp),
    ) {
        var child = node.firstChild
        while (child != null) {
            if (child is Paragraph) {
                BasicText(inlines(child, palette), style = ProseBase.merge(TextStyle(color = palette.textDim)))
            } else {
                Block(child, palette)
            }
            child = child.next
        }
    }
}

/* ── HR — the etched glass seam ──────────────────────────────────────────── */

@Composable
private fun Hr() {
    Box(
        Modifier
            .fillMaxWidth()
            .padding(vertical = 20.dp)
            .height(2.dp)
            .drawBehind {
                val fade = { c: Color ->
                    Brush.horizontalGradient(
                        0f to Color.Transparent,
                        0.12f to c,
                        0.88f to c,
                        1f to Color.Transparent,
                    )
                }
                drawRect(fade(Tone.white.copy(alpha = 0.16f)), Offset.Zero, Size(size.width, 1.dp.toPx()))
                drawRect(
                    fade(Tone.black.copy(alpha = 0.35f)),
                    Offset(0f, 1.dp.toPx()),
                    Size(size.width, 1.dp.toPx()),
                )
            },
    )
}

/* ── Table — data grid ───────────────────────────────────────────────────── */

/*
 * A table is laid out by hand because the two things the CSS gets for free from
 * the browser — `table-layout: auto` and `border-collapse: collapse` — have no
 * equivalent in a Row/Column of independently-sized cells. Without them every
 * cell was a fixed 150dp box drawing its own four borders at its own height, so
 * a row of unequal cells read as a scatter of floating rectangles rather than as
 * a grid. TableColumns.solve restores the first, CellPlate the second.
 */

/** One parsed row. Ragged rows are padded out to the widest row at layout time. */
private class TableRowData(val cells: List<TableCell>, val header: Boolean)

private fun tableRows(node: TableBlock): List<TableRowData> {
    val out = mutableListOf<TableRowData>()
    var section = node.firstChild
    while (section != null) {
        var row = section.firstChild
        while (row != null) {
            if (row is TableRow) {
                val cells = mutableListOf<TableCell>()
                var cell = row.firstChild
                while (cell != null) {
                    if (cell is TableCell) cells += cell
                    cell = cell.next
                }
                if (cells.isNotEmpty()) out += TableRowData(cells, cells[0].isHeader)
            }
            row = row.next
        }
        section = section.next
    }
    return out
}

@Composable
private fun TableView(node: TableBlock, palette: HbPalette) {
    val rows = remember(node) { tableRows(node) }
    if (rows.isEmpty()) return
    val cols = remember(rows) { rows.maxOf { it.cells.size } }
    // .prose tr:nth-child(even) — the header sits in its own <thead>, so the
    // zebra counts body rows from one again: the SECOND body row is the tinted one.
    val zebra = remember(rows) {
        var body = 0
        rows.map { row -> if (row.header) false else body++ % 2 == 1 }
    }
    val hairline = palette.accent.copy(alpha = 0.14f)
    val scroll = rememberScrollState()

    // The viewport width is captured OUTSIDE the scroll container: inside it the
    // width constraint is infinite, and a table that has to shrink to fit needs
    // to know what it is fitting into.
    BoxWithConstraints(
        Modifier
            .fillMaxWidth()
            .padding(vertical = 12.dp),
    ) {
        val viewport = constraints.maxWidth - if (Look.dos) with(LocalDensity.current) { 8.dp.roundToPx() } else 0
        Box(Modifier.horizontalScroll(scroll)) {
            Layout(
                modifier = if (Look.stealth) Modifier else if (Look.dos) Modifier.dosWindow(palette, palette.void) else Modifier.border(1.dp, palette.line),
                content = {
                    // Plates first, so they are placed — and therefore drawn —
                    // beneath the text.
                    rows.forEachIndexed { r, row ->
                        for (c in 0 until cols) {
                            CellPlate(
                                fill = when {
                                    Look.stealth -> Color.Transparent
                                    Look.dos -> if (row.header) palette.petrol else Color.Transparent
                                    row.header -> palette.accent.copy(alpha = 0.12f)
                                    zebra[r] -> palette.accent.copy(alpha = 0.04f)
                                    else -> Color.Transparent
                                },
                                rule = if (Look.stealth) Tone.white.copy(alpha = 0.14f) else if (Look.dos) palette.accentDim else if (row.header) palette.line else hairline,
                                headLight = row.header && !Look.stealth && !Look.dos,
                                lastColumn = Look.stealth || c == cols - 1,
                                lastRow = r == rows.lastIndex,
                            )
                        }
                    }
                    rows.forEach { row ->
                        for (c in 0 until cols) CellText(row.cells.getOrNull(c), palette, row.header)
                    }
                },
            ) { measurables, outer ->
                val slots = rows.size * cols
                val plates = measurables.subList(0, slots)
                val texts = measurables.subList(slots, slots * 2)

                val minW = IntArray(cols)
                val maxW = IntArray(cols)
                for (r in rows.indices) {
                    for (c in 0 until cols) {
                        val m = texts[r * cols + c]
                        minW[c] = max(minW[c], m.minIntrinsicWidth(Constraints.Infinity))
                        maxW[c] = max(maxW[c], m.maxIntrinsicWidth(Constraints.Infinity))
                    }
                }
                val target = when {
                    outer.hasBoundedWidth -> outer.maxWidth
                    viewport in 1 until Constraints.Infinity -> viewport
                    else -> maxW.sum()
                }
                val widths = TableColumns.solve(minW, maxW, target)

                // Cells measure at their column's width; the row takes the height
                // of the tallest — one row, one height, which is the whole point.
                val rowH = IntArray(rows.size)
                val cellP = ArrayList<Placeable>(slots)
                for (r in rows.indices) {
                    var h = 0
                    for (c in 0 until cols) {
                        val p = texts[r * cols + c].measure(Constraints.fixedWidth(widths[c]))
                        cellP += p
                        h = max(h, p.height)
                    }
                    rowH[r] = h
                }
                val plateP = ArrayList<Placeable>(slots)
                for (r in rows.indices) {
                    for (c in 0 until cols) {
                        plateP += plates[r * cols + c].measure(Constraints.fixed(widths[c], rowH[r]))
                    }
                }

                layout(widths.sum(), rowH.sum()) {
                    var y = 0
                    for (r in rows.indices) {
                        var x = 0
                        for (c in 0 until cols) {
                            plateP[r * cols + c].place(x, y)
                            x += widths[c]
                        }
                        y += rowH[r]
                    }
                    y = 0
                    for (r in rows.indices) {
                        var x = 0
                        for (c in 0 until cols) {
                            val p = cellP[r * cols + c]
                            // vertical-align: middle, as a browser gives a <td>.
                            p.place(x, y + (rowH[r] - p.height) / 2)
                            x += widths[c]
                        }
                        y += rowH[r]
                    }
                }
            }
        }
    }
}

/**
 * The fill and the rules for one grid slot, drawn behind the cell's text. Each
 * plate draws only its RIGHT and BOTTOM rule — the table's own border closes the
 * top and left — which is what collapses neighbouring rules into a single
 * hairline instead of stacking two.
 */
@Composable
private fun CellPlate(
    fill: Color,
    rule: Color,
    headLight: Boolean,
    lastColumn: Boolean,
    lastRow: Boolean,
) {
    Box(
        Modifier
            .background(fill)
            .drawBehind {
                val px = 1.dp.toPx()
                if (!lastColumn) drawRect(rule, Offset(size.width - px, 0f), Size(px, size.height))
                if (!lastRow) drawRect(rule, Offset(0f, size.height - px), Size(size.width, px))
                // th — box-shadow: inset 0 1px 0 0 rgba(255,255,255,0.12)
                if (headLight) {
                    drawRect(Tone.white.copy(alpha = 0.12f), Offset.Zero, Size(size.width, px))
                }
            },
    )
}

@Composable
private fun CellText(cell: TableCell?, palette: HbPalette, header: Boolean) {
    Box(Modifier.padding(horizontal = 10.dp, vertical = 6.dp)) {
        if (cell != null) {
            val base = if (header) {
                HbType.headerBar.copy(fontSize = 10.sp, letterSpacing = 0.14.tracked, color = Tone.textCode)
            } else {
                ProseBase.merge(TextStyle(color = palette.textDim, fontSize = 13.sp))
            }
            BasicText(
                text = inlines(cell, palette),
                // The delimiter row's `---:` / `:---:` finally does something.
                style = base.copy(textAlign = cellAlign(cell)),
                modifier = Modifier.fillMaxWidth(),
            )
        }
    }
}

private fun cellAlign(cell: TableCell): TextAlign = when (cell.alignment) {
    TableCell.Alignment.CENTER -> TextAlign.Center
    TableCell.Alignment.RIGHT -> TextAlign.End
    else -> TextAlign.Start
}

/* ── Inlines ─────────────────────────────────────────────────────────────── */

@Composable
private fun inlines(parent: Node, palette: HbPalette): AnnotatedString {
    val spans = LocalMathSpans.current
    return buildAnnotatedString { appendInlines(parent, palette, spans) }
}

private fun AnnotatedString.Builder.appendInlines(parent: Node, palette: HbPalette, math: List<MathSpan>) =
    appendInlineRun(parent.firstChild, null, palette, math)

private fun AnnotatedString.Builder.appendInlineRun(first: Node?, end: Node?, palette: HbPalette, math: List<MathSpan>) {
    var child = first
    while (child != null && child != end) {
        when (val n = child) {
            // Placeholders reaching a renderer with no math support — a heading, a
            // table cell — turn back into the TeX the user wrote. Never a stray
            // private-use glyph.
            is MdText -> append(MathExtract.restore(n.literal, math))
            // strong → white
            is StrongEmphasis -> withStyle(SpanStyle(color = Tone.white, fontWeight = FontWeight.Bold)) {
                appendInlines(n, palette, math)
            }
            // em → amber, and NOT italic (the CSS kills font-style)
            is Emphasis -> withStyle(SpanStyle(color = palette.amber, fontStyle = FontStyle.Normal)) {
                appendInlines(n, palette, math)
            }
            // inline code → cyan text on an accent-tinted chip
            is Code -> withStyle(
                SpanStyle(
                    background = palette.accent.copy(alpha = 0.10f),
                    color = palette.accentBright,
                    fontWeight = FontWeight.SemiBold,
                    fontSize = 13.sp,
                ),
            ) { append(n.literal) }
            is Link -> {
                // A real, tappable link: LinkAnnotation.Url is opened by the
                // platform UriHandler when the span is clicked (BasicText handles
                // the hit-testing). Autolinked bare URLs land here too.
                val href = n.destination.orEmpty()
                val linkStyle = SpanStyle(color = palette.accentBright, textDecoration = TextDecoration.Underline)
                if (href.isNotBlank()) {
                    withLink(LinkAnnotation.Url(href, TextLinkStyles(style = linkStyle))) {
                        appendInlines(n, palette, math)
                    }
                } else {
                    withStyle(linkStyle) { appendInlines(n, palette, math) }
                }
            }
            is Strikethrough -> withStyle(SpanStyle(textDecoration = TextDecoration.LineThrough)) {
                appendInlines(n, palette, math)
            }
            is SoftLineBreak -> append(' ')
            is HardLineBreak -> append('\n')
            else -> appendInlines(n, palette, math)
        }
        child = child.next
    }
}
