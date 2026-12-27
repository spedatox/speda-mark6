// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.ui.voice

import com.speda.heartbreaker.designsystem.theme.tracked
import com.speda.heartbreaker.designsystem.theme.hbPill
import com.speda.heartbreaker.designsystem.theme.hbCorner
import androidx.compose.animation.core.Animatable
import androidx.compose.animation.core.tween
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.interaction.DragInteraction
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.staggeredgrid.LazyVerticalStaggeredGrid
import androidx.compose.foundation.lazy.staggeredgrid.StaggeredGridCells
import androidx.compose.foundation.lazy.staggeredgrid.StaggeredGridItemSpan
import androidx.compose.foundation.lazy.staggeredgrid.items
import androidx.compose.foundation.lazy.staggeredgrid.rememberLazyStaggeredGridState
import androidx.compose.foundation.pager.HorizontalPager
import androidx.compose.foundation.pager.rememberPagerState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.text.BasicText
import androidx.compose.foundation.verticalScroll
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.derivedStateOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.runtime.snapshotFlow
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import com.speda.heartbreaker.designsystem.theme.LocalHbPalette
import com.speda.heartbreaker.designsystem.type.HbType
import com.speda.heartbreaker.domain.PANNABLE_KINDS
import com.speda.heartbreaker.domain.PanelKind
import com.speda.heartbreaker.domain.WindowFrame
import com.speda.heartbreaker.domain.assignArrival
import com.speda.heartbreaker.domain.windowFillsRow
import com.speda.heartbreaker.domain.windowFrame
import com.speda.heartbreaker.i18n.LocalStrings
import com.speda.heartbreaker.ui.prose.ChartPanel
import com.speda.heartbreaker.ui.prose.LocalRenderSurface
import com.speda.heartbreaker.ui.prose.RenderSurface
import com.speda.heartbreaker.ui.prose.WindowExpandChip
import com.speda.heartbreaker.ui.prose.mainSubTitle
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch

/** The board's own two windows, keyed so the board can find them. */
const val ACTIVITY_WINDOW = "activity"
const val NARRATION_WINDOW = "narration"

/**
 * One window on the board: what it is, what it is called, and how to draw its
 * body. The body is the SAME renderer chat uses (`FenceBlock`), so a chart on
 * the board is the chart from the transcript, not a second implementation.
 */
class BoardWindow(
    val key: String,
    val kind: PanelKind,
    /** `MAIN_SUB` — authored by the agent, or the generated `KIND_NN` fallback. */
    val title: String,
    val content: @Composable () -> Unit,
)

/**
 * A window: the block, its authored title and its Expand control.
 *
 * Who draws the frame depends on the block ([windowFrame]): a block that is
 * already a panel takes the title into its own header; a bare body (LaTeX, a
 * table) is given a panel; a block with its own styled card gets a title strip
 * above it. Nowhere does a window draw a second border around a first one.
 */
@Composable
fun CanvasWindow(
    kind: PanelKind,
    title: String,
    expanded: Boolean,
    onExpand: () -> Unit,
    modifier: Modifier = Modifier,
    content: @Composable () -> Unit,
) {
    val surface = RenderSurface(canvas = true, expanded = expanded, title = title, onExpand = onExpand)
    when (windowFrame(kind)) {
        WindowFrame.PANEL -> Box(modifier.fillMaxWidth()) {
            CompositionLocalProvider(LocalRenderSurface provides surface) { content() }
        }
        WindowFrame.FRAMED -> CompositionLocalProvider(LocalRenderSurface provides surface) {
            ChartPanel(title = null, modifier = modifier) {
                Box(Modifier.padding(horizontal = 12.dp)) { content() }
            }
        }
        WindowFrame.STRIP -> Column(modifier.fillMaxWidth()) {
            WindowGrip(title, expanded, onExpand)
            CompositionLocalProvider(LocalRenderSurface provides surface.copy(title = null, onExpand = null)) {
                content()
            }
        }
    }
}

/** The title strip above a block that draws its own card. */
@Composable
private fun WindowGrip(title: String, expanded: Boolean, onExpand: () -> Unit) {
    val palette = LocalHbPalette.current
    Row(
        Modifier.fillMaxWidth().padding(start = 4.dp, end = 2.dp, top = 10.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        BasicText(
            mainSubTitle(title, palette),
            modifier = Modifier.weight(1f),
            style = HbType.headerBar.copy(fontSize = 12.sp, fontWeight = FontWeight.Bold, letterSpacing = 0.2.tracked),
            maxLines = 1,
            overflow = TextOverflow.Ellipsis,
        )
        WindowExpandChip(expanded, onExpand)
    }
}

/**
 * A window's entrance: a short fade and rise, delayed by its arrival slot so a
 * batch of windows assembles rather than appears. A window that has already
 * entered never replays it — scrolling it back into view is not an arrival.
 */
@Composable
private fun Entrance(key: String, delayMs: Long, entered: MutableSet<String>, content: @Composable () -> Unit) {
    val progress = remember(key) { Animatable(if (key in entered) 1f else 0f) }
    LaunchedEffect(key) {
        if (progress.value < 1f) {
            if (delayMs > 0) delay(delayMs)
            progress.animateTo(1f, tween(250))
        }
        entered.add(key)
    }
    Box(
        Modifier.graphicsLayer {
            val p = progress.value
            alpha = p
            translationY = (1f - p) * 12.dp.toPx()
            val s = 0.97f + 0.03f * p
            scaleX = s
            scaleY = s
        },
    ) { content() }
}

/**
 * The voice board on a phone.
 *
 * A flow of windows in staged order — one column in portrait with stat tiles
 * paired, two on a wide screen ([windowFillsRow]). Every window can be expanded
 * to the full screen, where a pager walks the board in the same order.
 *
 * It follows the newest window only while the owner is already at the end of
 * the board. The moment they scroll back to read something, new windows stop
 * pulling them away and a pill counts what arrived below instead. While the
 * activity window is scrolled out of sight a one-line strip keeps the "is it
 * still working?" answer on screen.
 *
 * Keyed by the caller per answer: stepping to another answer is a new board.
 */
@Composable
fun CanvasBoard(
    windows: List<BoardWindow>,
    revealStaggerMs: Int,
    /** How many steps the activity window holds, or null when there is none. */
    activitySteps: Int?,
    activityLive: Boolean,
    contentPadding: PaddingValues,
    modifier: Modifier = Modifier,
) {
    val palette = LocalHbPalette.current
    val strings = LocalStrings.current
    val grid = rememberLazyStaggeredGridState()
    val scope = rememberCoroutineScope()

    // ── Arrival ──────────────────────────────────────────────────────────────
    val arrival = remember { HashMap<String, Int>() }
    val entered = remember { HashSet<String>() }
    val keys = windows.map { it.key }
    val slots = remember(keys) { assignArrival(keys, arrival) }
    val stagger = revealStaggerMs.coerceIn(0, 100).toLong()

    // ── Following the newest window ──────────────────────────────────────────
    var follow by remember { mutableStateOf(true) }
    var unseen by remember { mutableIntStateOf(0) }
    LaunchedEffect(grid) {
        grid.interactionSource.interactions.collect { interaction ->
            if (interaction is DragInteraction.Start) {
                follow = false
            } else if (interaction is DragInteraction.Stop || interaction is DragInteraction.Cancel) {
                if (!grid.canScrollForward) { follow = true; unseen = 0 }
            }
        }
    }
    LaunchedEffect(grid) {
        snapshotFlow { grid.canScrollForward }.collect { more ->
            if (!more) { follow = true; unseen = 0 }
        }
    }
    val count = windows.size
    var seen by remember { mutableIntStateOf(count) }
    LaunchedEffect(count) {
        val added = count - seen
        seen = count
        if (added > 0) {
            if (follow) grid.animateScrollToItem(count - 1) else unseen += added
        }
    }

    // ── Expand ───────────────────────────────────────────────────────────────
    var expandedKey by remember { mutableStateOf<String?>(null) }
    // A window that left the board (the reply was re-cut) closes its Expand view,
    // so it cannot pop open again later if a window with that key returns.
    LaunchedEffect(keys) {
        val open = expandedKey
        if (open != null && open !in keys) expandedKey = null
    }

    val activityOnScreen by remember {
        derivedStateOf { grid.layoutInfo.visibleItemsInfo.any { it.key == ACTIVITY_WINDOW } }
    }

    BoxWithConstraints(modifier.fillMaxSize()) {
        val wide = maxWidth >= 600.dp
        LazyVerticalStaggeredGrid(
            columns = StaggeredGridCells.Fixed(2),
            state = grid,
            contentPadding = contentPadding,
            verticalItemSpacing = 2.dp,
            horizontalArrangement = Arrangement.spacedBy(10.dp),
            modifier = Modifier.fillMaxSize(),
        ) {
            items(
                items = windows,
                key = { it.key },
                span = { if (windowFillsRow(it.kind, wide)) StaggeredGridItemSpan.FullLine else StaggeredGridItemSpan.SingleLane },
            ) { w ->
                Entrance(w.key, (slots[w.key] ?: 0) * stagger, entered) {
                    CanvasWindow(w.kind, w.title, expanded = false, onExpand = { expandedKey = w.key }) { w.content() }
                }
            }
        }

        // The activity window has scrolled away — keep its answer on screen.
        if (activitySteps != null && !activityOnScreen && grid.firstVisibleItemIndex > 0) {
            val unit = if (activitySteps == 1) strings.voiceActivity.step else strings.voiceActivity.steps
            Row(
                Modifier
                    .align(Alignment.TopStart)
                    .padding(start = 12.dp, top = contentPadding.calculateTopPadding())
                    .clip(hbPill())
                    .background(palette.glassFill)
                    .border(1.dp, palette.accent.copy(alpha = 0.25f), hbPill())
                    .clickable(role = Role.Button) { scope.launch { grid.animateScrollToItem(0) } }
                    .padding(horizontal = 10.dp, vertical = 4.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(6.dp),
            ) {
                Box(
                    Modifier
                        .size(6.dp)
                        .clip(CircleShape)
                        .background(if (activityLive) palette.accentBright else palette.textFaint),
                )
                BasicText(
                    AnnotatedString("ACTIVITY · $activitySteps $unit"),
                    style = HbType.label.copy(fontSize = 9.5.sp, color = palette.text),
                )
            }
        }

        // Windows arrived below where the owner is reading.
        if (unseen > 0 && windows.isNotEmpty()) {
            BasicText(
                AnnotatedString("${strings.voiceMode.newWindows(unseen)}  ↓"),
                modifier = Modifier
                    .align(Alignment.BottomCenter)
                    .padding(bottom = contentPadding.calculateBottomPadding() + 4.dp)
                    .clip(hbPill())
                    .background(palette.glassFill)
                    .border(1.dp, palette.accent.copy(alpha = 0.35f), hbPill())
                    .clickable(role = Role.Button) {
                        follow = true
                        unseen = 0
                        scope.launch { grid.animateScrollToItem(windows.lastIndex) }
                    }
                    .padding(horizontal = 14.dp, vertical = 6.dp),
                style = HbType.label.copy(fontSize = 10.sp, color = palette.accentBright),
            )
        }
    }

    expandedKey?.let { key ->
        val start = windows.indexOfFirst { it.key == key }
        if (start >= 0) ExpandedWindows(windows, start, onClose = { expandedKey = null })
    }
}

/**
 * The Expand view: one window at a time, full screen, with a pager that walks
 * the board in staged order — the phone's counterpart to the desktop's EXTEND_
 * and to arranging windows by hand. Back restores; the board underneath keeps
 * its scroll position because it never went anywhere.
 */
@Composable
private fun ExpandedWindows(windows: List<BoardWindow>, start: Int, onClose: () -> Unit) {
    val palette = LocalHbPalette.current
    val strings = LocalStrings.current.voiceMode
    val scope = rememberCoroutineScope()
    val pager = rememberPagerState(initialPage = start) { windows.size }
    Dialog(onDismissRequest = onClose, properties = DialogProperties(usePlatformDefaultWidth = false)) {
        Column(Modifier.fillMaxSize().background(palette.void)) {
            Row(
                Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 8.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(6.dp),
            ) {
                PagerStep("‹", strings.previousWindow, pager.currentPage > 0) {
                    scope.launch { pager.animateScrollToPage(pager.currentPage - 1) }
                }
                BasicText(
                    AnnotatedString("${pager.currentPage + 1}/${windows.size}"),
                    style = HbType.label.copy(fontSize = 10.sp, color = palette.accent),
                )
                PagerStep("›", strings.nextWindow, pager.currentPage < windows.size - 1) {
                    scope.launch { pager.animateScrollToPage(pager.currentPage + 1) }
                }
                Spacer(Modifier.weight(1f))
            }
            val current = windows.getOrNull(pager.currentPage)?.kind
            HorizontalPager(
                state = pager,
                modifier = Modifier.weight(1f).fillMaxWidth(),
                userScrollEnabled = current == null || current !in PANNABLE_KINDS,
                key = { windows[it].key },
            ) { page ->
                val w = windows[page]
                Column(
                    Modifier
                        .fillMaxSize()
                        .verticalScroll(rememberScrollState())
                        .padding(horizontal = 12.dp),
                ) {
                    CanvasWindow(w.kind, w.title, expanded = true, onExpand = onClose) { w.content() }
                }
            }
        }
    }
}

/** One step of the Expand view's pager. Flat, like the answer stepper. */
@Composable
private fun PagerStep(glyph: String, label: String, enabled: Boolean, onClick: () -> Unit) {
    val palette = LocalHbPalette.current
    Box(
        Modifier
            .clip(hbCorner(6.dp))
            .background(palette.glassFill)
            .clickable(enabled = enabled, onClickLabel = label, role = Role.Button, onClick = onClick)
            .padding(horizontal = 10.dp, vertical = 3.dp),
    ) {
        BasicText(
            AnnotatedString(glyph),
            style = HbType.read.copy(fontSize = 16.sp, color = if (enabled) palette.text else palette.textFaint),
        )
    }
}
