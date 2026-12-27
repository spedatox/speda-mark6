// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.ui.shell

import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.draw.drawBehind
import com.speda.heartbreaker.designsystem.theme.dosWindow
import com.speda.heartbreaker.designsystem.theme.tracked
import androidx.compose.animation.core.animateDpAsState
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.tween
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.focus.onFocusChanged
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.em
import androidx.compose.ui.unit.sp
import com.speda.heartbreaker.designsystem.theme.hbPill
import com.speda.heartbreaker.designsystem.theme.hbCorner
import com.speda.heartbreaker.designsystem.theme.Look
import com.speda.heartbreaker.data.IgorApi
import com.speda.heartbreaker.designsystem.brand.Brand
import com.speda.heartbreaker.designsystem.brand.AgentMark
import com.speda.heartbreaker.designsystem.brand.AgentMarks
import com.speda.heartbreaker.designsystem.brand.Brands
import com.speda.heartbreaker.designsystem.brand.Finish
import com.speda.heartbreaker.designsystem.glass.HbGlassShape
import com.speda.heartbreaker.designsystem.glass.HbGlassState
import com.speda.heartbreaker.designsystem.glass.LocalHazeState
import com.speda.heartbreaker.designsystem.glass.hbGlass
import com.speda.heartbreaker.designsystem.glass.hbSeamBottom
import com.speda.heartbreaker.designsystem.glass.hbSeamTop
import com.speda.heartbreaker.designsystem.theme.Tone
import dev.chrisbanes.haze.HazeTint
import dev.chrisbanes.haze.hazeEffect
import com.speda.heartbreaker.designsystem.motion.Motion
import com.speda.heartbreaker.designsystem.theme.LocalHbPalette
import com.speda.heartbreaker.designsystem.theme.ThemeEngine
import com.speda.heartbreaker.designsystem.icons.HbGlyphs
import com.speda.heartbreaker.designsystem.type.HbType
import com.speda.heartbreaker.domain.AppConfig
import com.speda.heartbreaker.domain.FollowedTopic
import com.speda.heartbreaker.domain.Project
import com.speda.heartbreaker.domain.Session
import com.speda.heartbreaker.domain.groupSessions
import com.speda.heartbreaker.i18n.AppStrings
import com.speda.heartbreaker.i18n.LocalStrings
import com.speda.heartbreaker.ui.HbText
import kotlinx.coroutines.delay

/** The mobile drawer sheet fill — `rgba(8, 14, 20, 0.55)` over its own blur. */
private val DRAWER_FILL: Color get() = Tone.inkWell.copy(alpha = 0.55f)
/** No backdrop available (previews): occlude instead, since nothing will frost. */
private val DRAWER_FILL_OPAQUE: Color get() = Tone.inkWell.copy(alpha = 0.94f)

/**
 * The off-canvas sidebar drawer — port of Sidebar.tsx in mobile mode:
 * `min(84vw, 330px)`, sliding on the 0.28s cubic-bezier(0.32,0.72,0.33,1) curve
 * behind a frosted backdrop sheet, and starting closed. Carries the brand header
 * (which opens the agent switcher), search, NEW CONVERSATION, the time-grouped
 * session list with live-run jewels, and the footer profile row.
 */
@Composable
fun SidebarDrawer(
    open: Boolean,
    brand: Brand,
    config: AppConfig,
    api: IgorApi,
    sessions: List<Session>,
    activeSessionId: Int?,
    userName: String,
    onSelectSession: (Int) -> Unit,
    onNewChat: () -> Unit,
    /** Open a pinned project; the grid itself is a tab under the composer. */
    onOpenProjects: (Int) -> Unit,
    /** The news topics the owner follows, with what is new on each. */
    topics: List<FollowedTopic>,
    onOpenTopic: (Int) -> Unit,
    onRenameSession: (Int, String) -> Unit,
    onDeleteSession: (Int) -> Unit,
    onClose: () -> Unit,
    onAgentChange: (String) -> Unit,
    onResetUplink: () -> Unit,
    onOpenSettings: () -> Unit,
    onToggleComms: () -> Unit,
    modifier: Modifier = Modifier,
) {
    val palette = LocalHbPalette.current
    val t = LocalStrings.current
    // The drawer sits OVER the transcript (outside its backdrop), so it refracts it.
    val haze = LocalHazeState.current
    var footerMenuOpen by remember { mutableStateOf(false) }

    // Which sessions still have a turn running server-side (light 8s poll).
    var running by remember { mutableStateOf<Set<Int>>(emptySet()) }
    LaunchedEffect(config, open) {
        if (!open) return@LaunchedEffect
        while (true) {
            running = api.fetchActiveRuns(config).map { it.sessionId }.toSet()
            delay(8_000)
        }
    }

    // The pinned projects shelf. Scoped to the current agent because the fetch
    // is — switching agents swaps this block wholesale, exactly like the session
    // list above it.
    var pinnedProjects by remember { mutableStateOf<List<Project>>(emptyList()) }
    LaunchedEffect(config, open) {
        if (!open) return@LaunchedEffect
        pinnedProjects = api.fetchProjects(config).filter { it.pinned }.take(5)
    }

    var searchOpen by remember { mutableStateOf(false) }
    var search by remember { mutableStateOf("") }
    var agentMenuOpen by remember { mutableStateOf(false) }

    val filtered = remember(sessions, search) {
        if (search.isBlank()) sessions
        else sessions.filter { (it.title ?: "").contains(search, ignoreCase = true) }
    }
    val groups = remember(filtered) { groupSessions(filtered) }

    BoxWithConstraints(modifier.fillMaxSize()) {
        val drawerWidth = minOf(maxWidth * 0.84f, 330.dp)
        val offsetX by animateDpAsState(
            targetValue = if (open) 0.dp else -(drawerWidth + 16.dp),
            animationSpec = tween(Motion.DRAWER_MS, easing = Motion.DrawerEasing),
            label = "drawerSlide",
        )
        val scrim by animateFloatAsState(
            targetValue = if (open) 0.55f else 0f,
            animationSpec = tween(Motion.DRAWER_MS, easing = Motion.DrawerEasing),
            label = "drawerScrim",
        )

        // Frosted backdrop sheet — tap to dismiss (only when actually open).
        if (scrim > 0.01f) {
            Box(
                Modifier
                    .fillMaxSize()
                    .background(Tone.black.copy(alpha = scrim))
                    .clickable(
                        interactionSource = remember { MutableInteractionSource() },
                        indication = null,
                        onClick = onClose,
                    ),
            )
        }

        Column(
            Modifier
                .offset(x = offsetX)
                .width(drawerWidth)
                .fillMaxHeight()
                // A frosted SHEET, not an opaque panel: rgba(8,14,20,0.55) over a
                // blur(28px) of the chat behind it, as the web has it. Without the
                // blur the only way to stop the transcript ghosting through was to
                // crank the fill to ~94% — which reads as a tinted panel, not glass.
                // Stark only: the other themes have their own solid ground.
                .then(
                    if (Look.dos) {
                        Modifier.statusBarsPadding().navigationBarsPadding().padding(6.dp).dosWindow(palette)
                    } else if (Look.id != Look.DEFAULT) {
                        Modifier.background(palette.field.getOrNull(2) ?: palette.base)
                    } else if (haze != null) {
                        Modifier.hazeEffect(state = haze) {
                            blurRadius = 28.dp
                            backgroundColor = palette.void
                            tints = listOf(HazeTint(DRAWER_FILL))
                            noiseFactor = 0f
                        }
                    } else {
                        Modifier.background(DRAWER_FILL_OPAQUE)
                    },
                )
                // AFTER the fill, so the glass still runs to the screen edge
                // while the footer profile row clears the system nav bar.
                .navigationBarsPadding()
                .clickable(
                    interactionSource = remember { MutableInteractionSource() },
                    indication = null,
                    onClick = {},
                ),
        ) {
            // ── Brand header (opens the agent switcher) ──────────────────────
            Box {
                Row(
                    Modifier
                        .fillMaxWidth()
                        .then(if (Look.stealth) Modifier.height(64.dp).padding(start = 20.dp, end = 6.dp) else if (Look.dos) Modifier.height(48.dp).drawBehind { drawRect(palette.accentBright, Offset(0f, size.height - 1.dp.toPx()), Size(size.width, 1.dp.toPx())) }.padding(start = 12.dp, end = 6.dp) else Modifier.height(40.dp).hbSeamBottom().padding(start = 12.dp, end = 6.dp)),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Row(
                        Modifier.weight(1f).clickable { agentMenuOpen = !agentMenuOpen },
                        verticalAlignment = Alignment.Bottom,
                        horizontalArrangement = Arrangement.spacedBy(5.dp),
                    ) {
                        // The mark centres itself against the pair; the rest of
                        // the row stays bottom-aligned so name and model number
                        // keep their shared baseline.
                        if (AgentMarks.has(brand.agentId) && !Look.stealth) {
                            AgentMark(
                                agentId = brand.agentId, color = palette.accent, size = 20.dp,
                                modifier = Modifier.align(Alignment.CenterVertically),
                            )
                        }
                        // Only the name may shrink — the model number never truncates.
                        HbText(
                            brand.name,
                            style = HbType.headerBar.copy(fontSize = if (Look.stealth) 28.sp else 17.sp, fontWeight = if (Look.stealth) FontWeight.Medium else FontWeight.ExtraBold, letterSpacing = (if (Look.stealth) 0.08 else 0.14).tracked),
                            color = Tone.white,
                            caps = true,
                            maxLines = 1,
                            modifier = Modifier.weight(1f, fill = false).then(if (Look.stealth) Modifier.alignByBaseline() else Modifier),
                        )
                        HbText(
                            brand.modelNumber,
                            style = HbType.headerBar.copy(fontSize = 12.sp, fontWeight = FontWeight.ExtraBold, letterSpacing = 0.14.tracked),
                            color = palette.accent,
                            caps = true,
                            modifier = if (Look.stealth) Modifier.alignByBaseline() else Modifier, maxLines = 1,
                        )
                        Box(Modifier.padding(bottom = 3.dp)) { HbGlyphs.ChevronDown(palette.accentDim) }
                    }
                    Box(
                        Modifier.size(28.dp).clickable { searchOpen = !searchOpen; if (!searchOpen) search = "" },
                        contentAlignment = Alignment.Center,
                    ) { HbGlyphs.Search(if (searchOpen) palette.accent else palette.iconDim) }
                    Box(
                        Modifier.size(28.dp).clickable(onClick = onClose),
                        contentAlignment = Alignment.Center,
                    ) { HbGlyphs.Menu(palette.iconDim, size = 13.dp) }
                }

                if (agentMenuOpen) {
                    AgentDropdown(
                        current = brand.agentId,
                        onSelect = { agentMenuOpen = false; onAgentChange(it) },
                        onDismiss = { agentMenuOpen = false },
                    )
                }
            }

            // ── Search ───────────────────────────────────────────────────────
            if (searchOpen) {
                Row(
                    Modifier.fillMaxWidth().hbSeamBottom().padding(start = 12.dp, end = 12.dp, bottom = 8.dp),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(6.dp),
                ) {
                    HbGlyphs.Search(palette.accent, size = 12.dp)
                    BasicTextField(
                        value = search,
                        onValueChange = { search = it },
                        singleLine = true,
                        textStyle = HbType.readout.copy(fontSize = 11.5.sp, letterSpacing = 0.1.tracked)
                            .merge(TextStyle(color = palette.text)),
                        cursorBrush = SolidColor(palette.accentBright),
                        modifier = Modifier.weight(1f),
                        decorationBox = { inner ->
                            if (search.isEmpty()) {
                                HbText(t.sidebar.searchSessions, style = HbType.readout.copy(fontSize = 11.5.sp, letterSpacing = 0.1.tracked), color = palette.textFaint)
                            }
                            inner()
                        },
                    )
                }
            }

            // ── New conversation ─────────────────────────────────────────────
            if (Look.stealth) {
                Row(
                    Modifier.fillMaxWidth().clickable { onNewChat(); onClose() }.padding(horizontal = 20.dp, vertical = 11.dp),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(12.dp),
                ) {
                    HbText(t.sidebar.newConversation, style = LIST_TYPE, color = palette.accentBright)
                    HbGlyphs.Plus(palette.accentBright)
                }
            } else Row(
                Modifier
                    .fillMaxWidth()
                    .hbSeamBottom()
                    .clickable { onNewChat(); onClose() }
                    .padding(horizontal = 12.dp, vertical = 10.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                HbGlyphs.Plus(palette.iconDim)
                HbText(
                    t.sidebar.newConversation,
                    style = HbType.headerBar.copy(fontSize = 12.sp, fontWeight = FontWeight.SemiBold, letterSpacing = 0.14.tracked),
                    color = palette.iconBright,
                    caps = !Look.dos,
                )
            }

            // ── Projects ─────────────────────────────────────────────────────
            // Above the loose chat history for the same reason it sits there in
            // every client that has one: a project is where work lives, the list
            // below is where it lands.
            ProjectsNav(
                pinned = pinnedProjects,
                onOpen = { projectId -> onOpenProjects(projectId); onClose() },
            )
            TopicsNav(topics, onOpen = { id -> onOpenTopic(id); onClose() })

            // ── Session list ─────────────────────────────────────────────────
            if (groups.isEmpty()) {
                Box(Modifier.fillMaxWidth().weight(1f).padding(top = 32.dp), contentAlignment = Alignment.TopCenter) {
                    HbText(
                        if (search.isNotBlank()) "// ${t.sidebar.noResults}" else "// ${t.sidebar.noSessions}",
                        style = HbType.readout.copy(fontSize = 10.sp, letterSpacing = 0.12.tracked),
                        color = palette.iconDim,
                        caps = true,
                    )
                }
            } else {
                LazyColumn(Modifier.weight(1f).fillMaxWidth().padding(horizontal = if (Look.stealth) 0.dp else 6.dp)) {
                    groups.forEach { group ->
                        item(key = "g:${group.label}") { GroupLabel(translateGroupLabel(group.label, t)) }
                        items(group.items, key = { it.id }) { s ->
                            SessionRow(
                                session = s,
                                active = s.id == activeSessionId,
                                running = s.id in running,
                                onClick = { onSelectSession(s.id); onClose() },
                                onRename = { title -> onRenameSession(s.id, title) },
                                onDelete = { onDeleteSession(s.id) },
                                t = t,
                            )
                        }
                    }
                }
            }

            // ── Footer profile row (tap → the profile menu) ──────────────────
            // Mobile-specific: the header can't carry COMMS / SYS and a session
            // title, so they live here — the slot the web gives Settings.
            // No War room entry: the House Party Protocol is a desktop surface.
            if (footerMenuOpen) {
                Column(Modifier.fillMaxWidth().hbGlass(shape = HbGlassShape.Ctl, state = HbGlassState.Menu)) {
                    MenuItem(t.sidebar.settings, { footerMenuOpen = false; onOpenSettings() }) { HbGlyphs.Sliders(it, size = 13.dp) }
                    MenuItem(t.sidebar.comms, { footerMenuOpen = false; onToggleComms() }) { HbGlyphs.Comms(it, size = 13.dp) }
                    MenuItem(t.sidebar.resetUplink, { footerMenuOpen = false; onResetUplink() }) { HbGlyphs.Close(it, size = 13.dp) }
                }
            }
            Row(
                Modifier
                    .fillMaxWidth()
                    .then(if (Look.stealth) Modifier else Modifier.hbSeamTop())
                    .clickable { footerMenuOpen = !footerMenuOpen }
                    .padding(start = if (Look.stealth) 20.dp else 12.dp, end = 10.dp, top = 9.dp, bottom = 9.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(9.dp),
            ) {
                // The agent's mark, bare and full-height. Only the initial
                // fallback keeps a plate, since a lone letter needs one to read.
                if (AgentMarks.has(brand.agentId)) {
                    AgentMark(agentId = brand.agentId, color = palette.accent, size = 30.dp)
                } else {
                    Box(
                        Modifier
                            .size(28.dp)
                            .hbGlass(shape = HbGlassShape.Tile),
                        contentAlignment = Alignment.Center,
                    ) {
                        HbText(
                            (userName.firstOrNull() ?: brand.avatarInitial.first()).uppercase(),
                            style = HbType.headerBar.copy(fontSize = 13.sp, fontWeight = FontWeight.Bold),
                            color = palette.accent,
                        )
                    }
                }
                Column(Modifier.weight(1f)) {
                    HbText(
                        userName.ifBlank { brand.userName },
                        style = HbType.read.copy(fontSize = 13.sp, fontWeight = FontWeight.Medium, lineHeight = 1.2.em),
                        color = palette.textDim,
                        maxLines = 1,
                    )
                    HbText(
                        brand.tagline,
                        style = HbType.read.copy(fontSize = 11.sp, lineHeight = 1.2.em),
                        color = palette.textFaint,
                        maxLines = 1,
                    )
                }
                HbGlyphs.ChevronUp(palette.iconDim)
            }
        }
    }
}

/** One row of the footer profile menu (the web's PopupItem). */
@Composable
private fun MenuItem(label: String, onClick: () -> Unit, glyph: @Composable (Color) -> Unit) {
    val palette = LocalHbPalette.current
    Row(
        Modifier
            .fillMaxWidth()
            .clickable(onClick = onClick)
            .padding(horizontal = 12.dp, vertical = 11.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(9.dp),
    ) {
        glyph(palette.iconDim)
        HbText(
            label,
            style = HbType.headerBar.copy(fontSize = 12.sp, fontWeight = FontWeight.SemiBold, letterSpacing = 0.12.tracked),
            color = palette.iconBright,
            caps = true,
        )
    }
}

/** Stealth's lists: the tall condensed face, one size throughout. */
private val LIST_TYPE get() = HbType.headerBar.copy(fontSize = 21.sp, fontWeight = FontWeight.Medium, letterSpacing = 0.02.tracked)

/** `>>: TODAY ────` group heading. */
@Composable
private fun GroupLabel(label: String) {
    val palette = LocalHbPalette.current
    if (Look.stealth) {
        HbText(label, Modifier.padding(start = 20.dp, top = 20.dp, bottom = 4.dp), HbType.read.copy(fontSize = 13.sp), palette.textFaint)
        return
    }
    Row(
        Modifier.fillMaxWidth().padding(start = 8.dp, end = 8.dp, top = 10.dp, bottom = 4.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        HbText(">>:", style = HbType.readout.copy(fontSize = 10.sp), color = palette.accent.copy(alpha = 0.55f))
        HbText(
            label,
            style = HbType.headerBar.copy(fontSize = 11.sp, fontWeight = FontWeight.Bold, letterSpacing = 0.18.tracked),
            color = if (Look.dos) palette.amberBright else Tone.washPill.copy(alpha = 0.6f),
            caps = true,
        )
        Box(
            Modifier
                .weight(1f)
                .height(1.dp)
                .background(
                    Brush.horizontalGradient(
                        listOf(palette.accent.copy(alpha = 0.28f), palette.accent.copy(alpha = 0.03f)),
                    ),
                ),
        )
    }
}

/**
 * A session row — flat and sharp; the selected row goes AMBER. Long-press opens
 * a menu: Rename (inline edit, commit on ⏎) or Delete (with a confirm step).
 */
/** [com.speda.heartbreaker.domain.groupSessions]'s labels are fixed English
 *  keys (SessionGrouping.kt); translated here at the display edge rather than
 *  in the domain layer, which stays locale-agnostic. */
private fun translateGroupLabel(label: String, t: AppStrings): String = when (label) {
    "Today" -> t.sidebar.groupToday
    "Yesterday" -> t.sidebar.groupYesterday
    "This week" -> t.sidebar.groupWeek
    "This month" -> t.sidebar.groupMonth
    else -> t.sidebar.groupOlder
}

/** Followed news topics; opening one shows how it has developed. */
@Composable
private fun TopicsNav(topics: List<FollowedTopic>, onOpen: (Int) -> Unit) {
    if (topics.isEmpty()) return
    val palette = LocalHbPalette.current
    val t = LocalStrings.current.news
    GroupLabel(t.followed)
    topics.forEach { topic ->
        Row(
            Modifier.fillMaxWidth().clickable { onOpen(topic.id) }.padding(horizontal = if (Look.stealth) 20.dp else 14.dp, vertical = 10.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            HbText(topic.name, Modifier.weight(1f), if (Look.stealth) LIST_TYPE else HbType.read.copy(fontSize = 13.5.sp), palette.textDim, maxLines = 1)
            if (topic.new > 0) HbText(t.newCount(topic.new), style = HbType.read.copy(fontSize = 12.5.sp, fontWeight = FontWeight.SemiBold), color = palette.text)
        }
    }
}

@Composable
private fun ProjectsNav(
    pinned: List<Project>,
    onOpen: (Int) -> Unit,
) {
    val palette = LocalHbPalette.current
    Column(Modifier.fillMaxWidth()) {
        pinned.forEach { project ->
            Row(
                Modifier
                    .fillMaxWidth()
                    .clickable { onOpen(project.id) }
                    .padding(start = 32.dp, end = 10.dp, top = 6.dp, bottom = 6.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                HbText(
                    project.icon.ifBlank { "·" },
                    style = HbType.read.copy(fontSize = 12.sp),
                    color = palette.textFaint,
                )
                Spacer(Modifier.width(7.dp))
                HbText(
                    project.name,
                    style = HbType.read.copy(fontSize = 12.5.sp),
                    color = palette.textFaint,
                    maxLines = 1,
                )
            }
        }
    }
}

@OptIn(ExperimentalFoundationApi::class)
@Composable
private fun SessionRow(
    session: Session,
    active: Boolean,
    running: Boolean,
    onClick: () -> Unit,
    onRename: (String) -> Unit,
    onDelete: () -> Unit,
    t: AppStrings,
) {
    val palette = LocalHbPalette.current
    var menuOpen by remember { mutableStateOf(false) }
    var editing by remember { mutableStateOf(false) }
    var confirmDelete by remember { mutableStateOf(false) }
    var draft by remember(session.title) { mutableStateOf(session.title ?: "") }
    val focus = remember { FocusRequester() }

    fun commitRename() {
        editing = false
        val t = draft.trim()
        if (t.isNotBlank() && t != session.title) onRename(t)
    }

    Column {
        Box(
            Modifier
                .fillMaxWidth()
                .background(if (active && Look.dos) palette.textFaint else if (active && !Look.stealth) Tone.amber.copy(alpha = 0.12f) else Color.Transparent)
                .combinedClickable(
                    onClick = { if (!editing) onClick() },
                    onLongClick = { if (!editing) { menuOpen = true; confirmDelete = false } },
                )
                .then(if (Look.stealth) Modifier.padding(start = 8.dp, end = 12.dp, top = 9.dp, bottom = 9.dp) else Modifier.padding(horizontal = 10.dp, vertical = 9.dp)),
        ) {
            if (active && !Look.dos) {
                Box(
                    Modifier.width(if (Look.stealth) 4.dp else 2.dp).height(20.dp).clip(if (Look.stealth) hbPill() else hbCorner(0.dp))
                        .background(if (Look.stealth) palette.accent else palette.amber).align(Alignment.CenterStart),
                )
            }
            if (editing) {
                LaunchedEffect(Unit) { focus.requestFocus() }
                BasicTextField(
                    value = draft,
                    onValueChange = { draft = it },
                    singleLine = true,
                    textStyle = HbType.read.copy(fontSize = 13.5.sp).merge(TextStyle(color = palette.text)),
                    cursorBrush = SolidColor(palette.accentBright),
                    keyboardOptions = KeyboardOptions(imeAction = ImeAction.Done),
                    keyboardActions = KeyboardActions(onDone = { commitRename() }),
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(start = if (Look.stealth) 12.dp else if (active) 8.dp else 0.dp, end = 8.dp)
                        .focusRequester(focus)
                        .onFocusChanged { if (!it.isFocused && editing) commitRename() },
                )
            } else {
                // A chat that lives in a project says so. It stays in the main
                // history list — hiding project chats here is how you lose one —
                // but it is marked, so the list never implies a conversation was
                // had outside the workspace that shaped it.
                Row(
                    Modifier.padding(start = if (Look.stealth) 12.dp else if (active) 8.dp else 0.dp, end = 16.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    if (session.projectId != null) {
                        HbGlyphs.Folder(palette.accentDim, 11.dp)
                        Spacer(Modifier.width(6.dp))
                    }
                    HbText(
                        session.title ?: t.sidebar.newConversation,
                        style = if (Look.stealth) LIST_TYPE else HbType.read.copy(fontSize = 13.5.sp, fontWeight = if (active) FontWeight.SemiBold else FontWeight.Normal),
                        color = if (active && Look.dos) palette.void else if (active && Look.stealth) palette.text else if (active) Tone.goSelectedText else palette.textDim,
                        maxLines = 1,
                    )
                }
                if (running) {
                    Box(
                        Modifier
                            .align(Alignment.CenterEnd)
                            .size(7.dp)
                            .clip(CircleShape)
                            .background(palette.accentBright),
                    )
                }
            }
        }

        if (menuOpen) {
            Column(Modifier.fillMaxWidth().padding(horizontal = 4.dp).hbGlass(shape = HbGlassShape.Tile, state = HbGlassState.Menu)) {
                if (!confirmDelete) {
                    SessionMenuRow(t.sidebar.rename, palette.iconBright) {
                        menuOpen = false; draft = session.title ?: ""; editing = true
                    }
                    SessionMenuRow(t.sidebar.delete, palette.red) { confirmDelete = true }
                } else {
                    SessionMenuRow(t.sidebar.confirmDelete, palette.red) { menuOpen = false; confirmDelete = false; onDelete() }
                    SessionMenuRow(t.common.cancel, palette.iconDim) { menuOpen = false; confirmDelete = false }
                }
            }
        }
    }
}

/** One action row inside a session's long-press menu. */
@Composable
private fun SessionMenuRow(label: String, color: Color, onClick: () -> Unit) {
    Row(
        Modifier.fillMaxWidth().clickable(onClick = onClick).padding(horizontal = 12.dp, vertical = 9.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        HbText(
            label,
            style = HbType.headerBar.copy(fontSize = 11.sp, fontWeight = FontWeight.SemiBold, letterSpacing = 0.12.tracked),
            color = color,
            caps = true,
        )
    }
}

/** The agent switcher — colour dot, NAME + MARK, domain chip. Occluding glass. */
@Composable
private fun AgentDropdown(current: String, onSelect: (String) -> Unit, onDismiss: () -> Unit) {
    val palette = LocalHbPalette.current
    Column(
        Modifier
            .padding(top = 40.dp)
            .fillMaxWidth()
            .hbGlass(shape = HbGlassShape.Ctl, state = HbGlassState.Menu),
    ) {
        for ((id, b) in Brands.BRANDS) {
            val active = id == current
            val accent = ThemeEngine.parseHex(b.accent)
            if (Look.id != Look.DEFAULT) {
                ThemedAgentRow(b, active) { onSelect(id) }
                continue
            }
            Row(
                Modifier
                    .fillMaxWidth()
                    .background(if (active) palette.accent.copy(alpha = 0.12f) else Color.Transparent)
                    .clickable(enabled = !active) { onSelect(id) }
                    .padding(horizontal = 12.dp, vertical = 7.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(9.dp),
            ) {
                // The agent's own mark carries the colour the dot used to.
                if (AgentMarks.has(id)) {
                    AgentMark(
                        agentId = id, color = accent, size = 16.dp,
                        finish = if (active) Finish.Glass else Finish.Flat,
                    )
                } else {
                    Box(Modifier.size(8.dp).clip(CircleShape).background(accent))
                }
                Row(Modifier.weight(1f), verticalAlignment = Alignment.Bottom, horizontalArrangement = Arrangement.spacedBy(5.dp)) {
                    HbText(
                        b.name,
                        style = HbType.headerBar.copy(fontSize = 12.sp, fontWeight = FontWeight.Bold, letterSpacing = 0.1.tracked),
                        color = if (active) Tone.white else palette.textDim,
                        caps = true,
                        maxLines = 1,
                    )
                    HbText(
                        b.modelNumber,
                        style = HbType.headerBar.copy(fontSize = 10.sp, fontWeight = FontWeight.SemiBold, letterSpacing = 0.08.tracked),
                        color = if (active) accent else palette.textFaint,
                        caps = true,
                        maxLines = 1,
                    )
                }
                HbText(
                    b.tagline.split(' ').take(2).joinToString(" "),
                    style = HbType.readout.copy(fontSize = 9.sp, letterSpacing = 0.04.tracked),
                    color = palette.textFaint,
                    maxLines = 1,
                )
            }
        }
    }
}

/** One agent in the drawer's list, in every theme but Stark. */
@Composable
private fun ThemedAgentRow(brand: Brand, active: Boolean, onClick: () -> Unit) {
    val palette = LocalHbPalette.current
    val terminal = Look.dos
    val lit = active && terminal
    val fill = when {
        lit -> palette.textFaint
        active -> Tone.white.copy(alpha = if (Look.plain) 0.14f else 0.07f)
        else -> Color.Transparent
    }
    val mark = when {
        lit -> palette.void
        Look.plain -> Tone.white
        terminal || active -> palette.accent
        else -> palette.textFaint
    }
    Row(
        Modifier.fillMaxWidth().padding(if (Look.plain) 4.dp else 0.dp).clip(hbCorner(14.dp)).background(fill)
            .clickable(enabled = !active, onClick = onClick).padding(horizontal = 12.dp, vertical = 8.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(13.dp),
    ) {
        AgentMark(brand.agentId, mark, 26.dp, Finish.Flat)
        Column(Modifier.weight(1f)) {
            Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                HbText(
                    if (Look.plain) brand.name else brand.name.uppercase(java.util.Locale.ENGLISH), Modifier.alignByBaseline(),
                    style = HbType.headerBar.copy(fontSize = 16.sp, fontWeight = FontWeight.Bold, letterSpacing = 0.06.tracked),
                    color = if (lit) palette.void else palette.text, maxLines = 1,
                )
                HbText(
                    brand.modelNumber, Modifier.alignByBaseline(),
                    style = HbType.headerBar.copy(fontSize = 13.sp, fontWeight = FontWeight.Normal, letterSpacing = 0.em),
                    color = if (lit) palette.void else if (active && !Look.plain) palette.accent else palette.textDim, maxLines = 1,
                )
            }
            HbText(brand.tagline, style = HbType.read.copy(fontSize = 12.5.sp, lineHeight = 1.35.em), color = if (lit) palette.void else palette.textDim, maxLines = 1)
        }
    }
}
