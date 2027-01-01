// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.ui.systems

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.systemBarsPadding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyListScope
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.toggleable
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.em
import androidx.compose.ui.unit.sp
import com.speda.heartbreaker.data.ContinuityLogSnapshot
import com.speda.heartbreaker.data.IaconSave
import com.speda.heartbreaker.data.IgorApi
import com.speda.heartbreaker.data.MemoryCommitResult
import com.speda.heartbreaker.data.MemoryFileInfo
import com.speda.heartbreaker.data.OwnerModelSnapshot
import com.speda.heartbreaker.designsystem.icons.HbGlyphs
import com.speda.heartbreaker.designsystem.theme.LocalHbPalette
import com.speda.heartbreaker.designsystem.theme.hbCorner
import com.speda.heartbreaker.designsystem.theme.hbPill
import com.speda.heartbreaker.designsystem.type.HbType
import com.speda.heartbreaker.domain.AppConfig
import com.speda.heartbreaker.domain.IaconBoard
import com.speda.heartbreaker.domain.IaconChapter
import com.speda.heartbreaker.domain.IaconOrigin
import com.speda.heartbreaker.domain.IaconRecord
import com.speda.heartbreaker.domain.NAMED_BANKS
import com.speda.heartbreaker.domain.bankRecords
import com.speda.heartbreaker.domain.findRecords
import com.speda.heartbreaker.domain.isOverdue
import com.speda.heartbreaker.domain.recordDate
import com.speda.heartbreaker.i18n.AppStrings
import com.speda.heartbreaker.i18n.LocalStrings
import com.speda.heartbreaker.i18n.Tr
import com.speda.heartbreaker.ui.HbText
import com.speda.heartbreaker.ui.prose.ProseText
import com.speda.heartbreaker.ui.settings.GlassField
import com.speda.heartbreaker.ui.settings.Panel
import com.speda.heartbreaker.ui.settings.SettingsButton
import kotlinx.coroutines.launch

/** Where the owner is in Iacon. Back retraces these one at a time. */
internal sealed interface IaconView {
    data object Home : IaconView
    data object Known : IaconView
    data object NewNote : IaconView
    data class Bank(val id: String) : IaconView
    data class Record(val id: String) : IaconView
    data class Chapter(val id: String) : IaconView
}

private data class Notice(val text: String, val undo: List<String> = emptyList())
private class StateEdit(val file: MemoryFileInfo?)

@Composable
private fun day(date: String?, until: String? = null) = recordDate(date, until, LocalStrings.current === Tr)

/** Iacon's place on the systems board: how much each bank holds, and the way in. */
@Composable
internal fun IaconPanel(config: AppConfig, api: IgorApi, board: IaconBoard?, onBoard: (IaconBoard) -> Unit, onOpen: (IaconView) -> Unit) {
    val palette = LocalHbPalette.current
    val t = LocalStrings.current.iacon
    var failed by remember(config) { mutableStateOf(false) }
    LaunchedEffect(config) { val next = api.iaconBoard(config); failed = next == null; next?.let(onBoard) }
    Panel {
        HbText(
            when { board != null -> t.size(board.records.size, board.chapters.size); failed -> t.offline; else -> t.loading },
            style = HbType.read.copy(fontSize = 14.sp), color = palette.textDim,
        )
        if (board != null) {
            IaconMap(board, null, null, onBank = { onOpen(IaconView.Bank(it)) }, onRecord = { onOpen(IaconView.Record(it.recordId)) }, modifier = Modifier.padding(vertical = 8.dp))
        } else Spacer(Modifier.height(10.dp))
        SettingsButton(t.open, { onOpen(IaconView.Home) }, tint = palette.accentBright)
    }
}

/**
 * Iacon's own face — the phone's counterpart of the desktop's Iacon.tsx: the whole
 * memory as a map, and below it whatever is open.
 */
@Composable
internal fun IaconScreen(
    config: AppConfig, api: IgorApi, first: IaconBoard?, start: IaconView, onBoard: (IaconBoard) -> Unit, onClose: () -> Unit,
) {
    val palette = LocalHbPalette.current
    val t = LocalStrings.current.iacon
    val scope = rememberCoroutineScope()
    val list = rememberLazyListState()
    var board by remember { mutableStateOf(first) }
    var offline by remember { mutableStateOf(false) }
    var trail by remember { mutableStateOf(listOf(IaconView.Home, start).distinct()) }
    var query by remember { mutableStateOf("") }
    var picked by remember { mutableStateOf<Set<String>?>(null) }
    var asking by remember { mutableStateOf<List<String>?>(null) }
    var notice by remember { mutableStateOf<Notice?>(null) }
    var editing by remember { mutableStateOf(false) }
    var busy by remember { mutableStateOf(false) }
    var stateEdit by remember { mutableStateOf<StateEdit?>(null) }

    suspend fun reload() {
        val next = api.iaconBoard(config)
        offline = next == null
        if (next != null) { board = next; onBoard(next) }
    }
    LaunchedEffect(config) { reload() }

    val view = trail.last()
    val searching = query.isNotBlank()
    fun settle() { query = ""; picked = null; asking = null; editing = false; notice = null }
    fun go(next: IaconView) { settle(); trail = trail + next }
    fun openBank(id: String) { settle(); trail = listOf(IaconView.Home, IaconView.Bank(id)) }
    fun open(r: IaconRecord) = go(IaconView.Record(r.recordId))
    fun back() {
        when {
            asking != null -> asking = null
            editing -> editing = false
            searching -> query = ""
            picked != null -> picked = null
            trail.size > 1 -> { notice = null; trail = trail.dropLast(1) }
            else -> onClose()
        }
    }
    BackHandler(onBack = ::back)
    LaunchedEffect(trail, searching, editing) { list.scrollToItem(0) }

    val now = board
    val byId = remember(now) { now?.records?.associateBy { it.recordId }.orEmpty() }
    val found = remember(now, query) { findRecords(now?.records.orEmpty(), query) }
    val record = (view as? IaconView.Record)?.let { byId[it.id] }
    val chapter = (view as? IaconView.Chapter)?.let { v -> now?.chapters?.firstOrNull { it.id == v.id } }
    val bank = (view as? IaconView.Bank)?.id
    val lit = remember(found, searching, record, chapter) {
        when {
            searching -> IaconLit(found.map { it.recordId }.toSet())
            record != null -> IaconLit(record.related.map { it.recordId }.toSet() + record.recordId, record.recordId)
            chapter != null -> IaconLit(chapter.recordIds.toSet())
            else -> null
        }
    }

    fun forget(ids: List<String>) = scope.launch {
        busy = true
        val gone = ids.filter { id -> byId[id]?.let { api.forgetMemory(config, it.path) } == true }
        reload()
        busy = false; asking = null; picked = null
        if (view is IaconView.Record && view.id in gone) trail = trail.dropLast(1)
        notice = Notice(if (gone.size == ids.size) t.forgotten(gone.size) else t.failed, gone)
    }
    fun undo(ids: List<String>) = scope.launch {
        busy = true
        val back = ids.all { id ->
            api.iaconOrigin(config, id)?.history?.firstOrNull { !it.removed }?.let { api.restoreMemoryRevision(config, it.id) } != null
        }
        reload()
        busy = false
        notice = Notice(if (back) t.restored else t.failed)
    }
    fun saved(text: String) { editing = false; scope.launch { reload(); notice = Notice(text) } }

    Column(Modifier.fillMaxSize().background(palette.base).systemBarsPadding().imePadding()) {
        Row(Modifier.fillMaxWidth().padding(start = 16.dp, end = 8.dp, top = 6.dp), verticalAlignment = Alignment.CenterVertically) {
            Column(Modifier.weight(1f).clickable(role = Role.Button) { settle(); trail = listOf(IaconView.Home) }) {
                HbText("Iacon", style = HbType.headerBar.copy(fontSize = 22.sp), modifier = Modifier.semantics { heading() })
                if (now != null) HbText(t.size(now.records.size, now.chapters.size), style = HbType.read.copy(fontSize = 13.sp), color = palette.textDim)
            }
            SettingsButton(t.known, { if (view != IaconView.Known) go(IaconView.Known) })
            TextAction(t.close, onClose)
        }
        Box(Modifier.padding(horizontal = 16.dp, vertical = 10.dp)) {
            GlassField(query, { query = it; picked = null; asking = null; editing = false }, t.search, singleLine = true)
        }
        if (now != null) Banks(now, bank ?: record?.bank.takeIf { !searching }, ::openBank)

        LazyColumn(Modifier.weight(1f).fillMaxWidth(), list, PaddingValues(start = 16.dp, end = 16.dp, bottom = 32.dp)) {
            if (trail.size > 1 || searching) item("back") { BackRow(::back) }
            notice?.let { n ->
                item("notice") { NoticeRow(n.text, if (n.undo.isNotEmpty() && !busy) t.undo else null) { undo(n.undo) } }
            }
            if (now != null && offline) item("offline") { NoticeRow(t.offline, t.retry) { scope.launch { reload() } } }
            val confirm: @Composable () -> Unit = {
                asking?.let { ids -> Confirm(ids.size, busy, onForget = { forget(ids) }, onCancel = { asking = null }) }
            }
            when {
                now == null -> item("wait") {
                    Column(Modifier.padding(top = 32.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                        Quiet(if (offline) t.offline else t.loading)
                        if (offline) SettingsButton(t.retry, { scope.launch { reload() } })
                    }
                }
                editing && record != null -> item("edit") {
                    EditRecord(config, api, record, onCancel = { editing = false }, onSaved = { saved(t.saved) }, onStale = { scope.launch { reload() } })
                }
                view == IaconView.NewNote && !searching -> item("new") {
                    NewNote(config, api, now, onCancel = ::back) { path ->
                        reload()
                        trail = trail.dropLast(1)
                        board?.records?.firstOrNull { it.path == path }?.let { open(it); editing = true }
                    }
                }
                searching -> {
                    map(now, null, lit, ::openBank, ::open)
                    item("count") { if (found.isEmpty()) Quiet(t.none(query.trim())) else Heading(t.results(found.size)) }
                    items(found, key = { it.recordId }) { r -> RecordRow(r, note = t.one[r.bank]) { open(r) } }
                }
                bank != null -> {
                    val rows = bankRecords(now.records, bank)
                    val picking = picked
                    map(now, bank, null, ::openBank, ::open)
                    item("head") {
                        BankHead(t.banks[bank] ?: bank, rows.size) {
                            if (bank == "open") SettingsButton(t.newItem, { stateEdit = StateEdit(null) })
                            if (bank == "original") SettingsButton(t.newNote, { go(IaconView.NewNote) })
                            if (rows.any { it.editable }) SettingsButton(if (picking != null) t.done else t.select, {
                                picked = if (picking != null) null else emptySet(); asking = null
                            })
                        }
                        if (picking != null && asking == null) {
                            NoticeRow(t.selected(picking.size), t.forget.takeIf { picking.isNotEmpty() }, danger = true) { asking = picking.toList() }
                        }
                        confirm()
                        if (rows.isEmpty()) Quiet(t.empty)
                    }
                    items(rows, key = { it.recordId }) { r ->
                        RecordRow(r, on = picking?.contains(r.recordId)) {
                            if (picking == null) open(r)
                            else { asking = null; picked = if (r.recordId in picking) picking - r.recordId else picking + r.recordId }
                        }
                    }
                }
                record != null -> {
                    if (record.related.isNotEmpty()) map(now, null, lit, ::openBank, ::open)
                    item("record:${record.recordId}:${record.version}") {
                        RecordView(config, api, record, now, byId, confirm, busy, ::open,
                            onChapter = { go(IaconView.Chapter(it.id)) },
                            onEdit = { if (record.isState) stateEdit = StateEdit(record.file) else editing = true },
                            onForget = { asking = listOf(record.recordId) }, onRestored = { saved(t.restored) })
                    }
                }
                chapter != null -> {
                    map(now, null, lit, ::openBank, ::open)
                    item("chapter") {
                        Kind(t.chapter); Title(chapter.title)
                        ProseText(chapter.summary)
                        Spacer(Modifier.height(16.dp))
                    }
                    items(chapter.recordIds.mapNotNull(byId::get), key = { it.recordId }) { r -> RecordRow(r, note = t.one[r.bank]) { open(r) } }
                }
                view == IaconView.Known -> item("known") { Known(config, api, byId, ::open) }
                view == IaconView.Home -> home(now, t, ::openBank, ::open) { go(IaconView.Chapter(it.id)) }
                else -> item("gone") { Quiet(t.empty) }
            }
        }
    }
    stateEdit?.let { edit ->
        StateEditorDialog(config, api, edit.file, onClose = { stateEdit = null }, onSaved = { stateEdit = null; saved(t.saved) })
    }
}

private fun LazyListScope.map(board: IaconBoard, bank: String?, lit: IaconLit?, onBank: (String) -> Unit, onRecord: (IaconRecord) -> Unit) =
    item("map") { IaconMap(board, bank, lit, onBank, onRecord, Modifier.padding(vertical = 6.dp)) }

private fun LazyListScope.home(
    board: IaconBoard, t: AppStrings.Iacon, onBank: (String) -> Unit, onRecord: (IaconRecord) -> Unit, onChapter: (IaconChapter) -> Unit,
) {
    val waiting = bankRecords(board.records, "open")
    val look = waiting.filter { isOverdue(it) }.ifEmpty { waiting }.take(6)
    map(board, null, null, onBank, onRecord)
    if (look.isNotEmpty()) {
        item("look") { BankHead(t.needsLook, null) { if (waiting.size > look.size) TextAction(t.allOpen(waiting.size)) { onBank("open") } } }
        items(look, key = { it.recordId }) { r -> RecordRow(r) { onRecord(r) } }
    }
    if (board.chapters.isNotEmpty()) {
        item("chapters") { Heading(t.chapters) }
        items(board.chapters, key = { it.id }) { c -> Line(c.title, c.summary.filter { it !in "#*_`>" }, lines = 3) { onChapter(c) } }
    }
    if (look.isEmpty() && board.chapters.isEmpty()) item("empty") { Quiet(t.empty) }
}

@Composable
private fun Banks(board: IaconBoard, current: String?, onBank: (String) -> Unit) {
    val palette = LocalHbPalette.current
    val t = LocalStrings.current.iacon
    Row(Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()).padding(horizontal = 10.dp)) {
        board.banks.filter { it.count > 0 || it.id == "open" || it.id == "original" }.forEach { b ->
            Row(
                Modifier.heightIn(min = 44.dp).clip(hbPill())
                    .background(if (b.id == current) palette.bgActive else palette.bgActive.copy(alpha = 0f))
                    .clickable(role = Role.Tab) { onBank(b.id) }.padding(horizontal = 10.dp),
                verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(7.dp),
            ) {
                Dot(b.id)
                HbText(t.banks[b.id] ?: b.id, style = HbType.read.copy(fontSize = 14.sp, fontWeight = FontWeight.Medium))
                HbText("${b.count}", style = HbType.read.copy(fontSize = 13.sp), color = palette.textDim)
            }
        }
    }
}

@Composable private fun Dot(bank: String) = Box(Modifier.size(7.dp).background(bankTint(LocalHbPalette.current, bank), CircleShape))

@Composable
private fun Heading(text: String) = HbText(text, Modifier.padding(top = 20.dp, bottom = 6.dp).semantics { heading() },
    HbType.headerBar.copy(fontSize = 17.sp))

@Composable
private fun Title(text: String) = HbText(text, Modifier.padding(top = 2.dp, bottom = 10.dp).semantics { heading() },
    HbType.headerBar.copy(fontSize = 24.sp, lineHeight = 1.2.em))

@Composable private fun Kind(text: String) = HbText(text, Modifier.padding(top = 8.dp), HbType.read.copy(fontSize = 13.sp), LocalHbPalette.current.accentBright)

@Composable
private fun Quiet(text: String) = HbText(text, Modifier.padding(vertical = 6.dp), HbType.read.copy(fontSize = 14.5.sp, lineHeight = 1.5.em), LocalHbPalette.current.textDim)

@Composable
private fun Fault(text: String) = HbText(text, Modifier.semantics { liveRegion = LiveRegionMode.Assertive },
    HbType.read.copy(fontSize = 14.sp, lineHeight = 1.5.em), LocalHbPalette.current.red)

@Composable
private fun TextAction(text: String, onClick: () -> Unit) = Box(
    Modifier.heightIn(min = 44.dp).clickable(role = Role.Button, onClick = onClick).padding(horizontal = 10.dp), Alignment.Center,
) { HbText(text, style = HbType.read.copy(fontSize = 14.sp, fontWeight = FontWeight.Medium), color = LocalHbPalette.current.accentBright) }

@Composable
private fun BackRow(onBack: () -> Unit) {
    val palette = LocalHbPalette.current
    Row(Modifier.heightIn(min = 44.dp).clickable(role = Role.Button, onClick = onBack).padding(end = 14.dp),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        HbGlyphs.ChevronLeft(palette.textDim, size = 16.dp)
        HbText(LocalStrings.current.iacon.back, style = HbType.read.copy(fontSize = 14.sp), color = palette.textDim)
    }
}

@Composable
private fun NoticeRow(text: String, action: String?, danger: Boolean = false, onAction: () -> Unit) {
    val palette = LocalHbPalette.current
    Row(
        Modifier.fillMaxWidth().padding(vertical = 6.dp).clip(hbCorner(12.dp)).background(palette.bgActive)
            .padding(horizontal = 14.dp, vertical = 8.dp).semantics { liveRegion = LiveRegionMode.Polite },
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        HbText(text, Modifier.weight(1f), HbType.read.copy(fontSize = 14.sp))
        if (action != null) SettingsButton(action, onAction, tint = if (danger) palette.red else palette.accentBright)
    }
}

@Composable
private fun Confirm(count: Int, busy: Boolean, onForget: () -> Unit, onCancel: () -> Unit) {
    val palette = LocalHbPalette.current
    val t = LocalStrings.current.iacon
    Column(Modifier.fillMaxWidth().padding(vertical = 8.dp).clip(hbCorner(12.dp)).background(palette.bgActive).padding(14.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp)) {
        HbText(t.forgetAsk(count), style = HbType.read.copy(fontSize = 14.5.sp, lineHeight = 1.5.em))
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            SettingsButton(t.forget, onForget, enabled = !busy, tint = palette.red)
            SettingsButton(t.cancel, onCancel, enabled = !busy)
        }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun BankHead(title: String, count: Int?, actions: @Composable () -> Unit) {
    FlowRow(Modifier.fillMaxWidth().padding(top = 14.dp, bottom = 6.dp), horizontalArrangement = Arrangement.spacedBy(8.dp),
        verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Row(Modifier.weight(1f).heightIn(min = 32.dp).semantics { heading() }, verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            HbText(title, style = HbType.headerBar.copy(fontSize = 17.sp))
            if (count != null) HbText("$count", style = HbType.read.copy(fontSize = 13.sp), color = LocalHbPalette.current.textDim)
        }
        actions()
    }
}

/** One record in a list. [on] is null outside selection. */
@Composable
private fun RecordRow(r: IaconRecord, note: String? = null, on: Boolean? = null, onClick: () -> Unit) {
    val t = LocalStrings.current.iacon
    val late = isOverdue(r)
    val date = if (r.bank == "open") day(r.reviewOn) else day(r.date, r.until)
    Line(r.title, r.text.takeIf { it != r.title }.orEmpty(), note ?: if (late) "$date\n${t.overdue}" else date, warn = late && note == null,
        on = on, enabled = on == null || r.editable, onClick = onClick)
}

@Composable
private fun Line(
    title: String, text: String, side: String = "", warn: Boolean = false, lines: Int = 2, on: Boolean? = null, enabled: Boolean = true,
    onClick: () -> Unit,
) {
    val palette = LocalHbPalette.current
    val tap = if (on == null) Modifier.clickable(enabled = enabled, role = Role.Button, onClick = onClick)
    else Modifier.toggleable(on, enabled = enabled, role = Role.Checkbox) { onClick() }
    Row(Modifier.fillMaxWidth().heightIn(min = 48.dp).then(tap).padding(vertical = 9.dp), horizontalArrangement = Arrangement.spacedBy(12.dp)) {
        if (on != null) Box(
            Modifier.size(22.dp).clip(CircleShape).background(if (on) palette.accentBright else palette.bgInput)
                .border(1.5.dp, if (on) palette.accentBright else palette.textDim, CircleShape), Alignment.Center,
        ) { if (on) HbGlyphs.Check(palette.void, size = 13.dp) }
        Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
            HbText(title, style = HbType.read.copy(fontSize = 15.sp, fontWeight = FontWeight.SemiBold), color = if (enabled) palette.text else palette.textDim)
            if (text.isNotBlank()) HbText(text, style = HbType.read.copy(fontSize = 14.sp, lineHeight = 1.45.em), color = palette.textDim, maxLines = lines)
        }
        if (side.isNotEmpty()) HbText(side, style = HbType.read.copy(fontSize = 12.5.sp, lineHeight = 1.4.em, textAlign = TextAlign.End),
            color = if (warn) palette.amberBright else palette.textDim)
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun RecordView(
    config: AppConfig, api: IgorApi, record: IaconRecord, board: IaconBoard, byId: Map<String, IaconRecord>, confirm: @Composable () -> Unit,
    busy: Boolean, onOpen: (IaconRecord) -> Unit, onChapter: (IaconChapter) -> Unit, onEdit: () -> Unit, onForget: () -> Unit, onRestored: () -> Unit,
) {
    val palette = LocalHbPalette.current
    val t = LocalStrings.current.iacon
    val scope = rememberCoroutineScope()
    var origin by remember { mutableStateOf<IaconOrigin?>(null) }
    var older by remember { mutableStateOf(false) }
    var restoring by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf("") }
    LaunchedEffect(record.recordId) { origin = api.iaconOrigin(config, record.recordId) }
    val waiting = record.bank == "open"
    val facts = listOf(
        t.ask to record.question.takeIf { waiting }, t.endsWhen to record.endsWhen.takeIf { waiting },
        t.review to record.reviewOn?.takeIf { waiting }?.let { day(it) },
        t.countermeasure to record.countermeasure, t.aliases to record.aliases.joinToString(", "),
    ).filter { !it.second.isNullOrBlank() }
    val linked = record.related.mapNotNull { byId[it.recordId] }
    val chapters = board.chapters.filter { record.recordId in it.recordIds }

    Column(Modifier.fillMaxWidth()) {
        Kind(listOfNotNull(t.one[record.bank], record.status?.takeIf { record.isState }?.let { t.status[it] ?: it },
            day(record.date, record.until).ifEmpty { null }).joinToString(" · "))
        Title(record.title)
        when {
            record.isDocument -> ProseText(record.content)
            record.text.isNotBlank() -> HbText(record.text, style = HbType.read.copy(fontSize = 16.sp, lineHeight = 1.55.em))
            else -> Quiet(t.blank)
        }
        facts.forEach { (name, value) ->
            HbText(name, Modifier.padding(top = 14.dp), HbType.read.copy(fontSize = 13.sp), palette.textDim)
            HbText(value.orEmpty(), style = HbType.read.copy(fontSize = 15.sp, lineHeight = 1.5.em))
        }
        Spacer(Modifier.height(16.dp))
        if (record.editable || record.isState) Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            SettingsButton(t.edit, onEdit, enabled = !busy, tint = palette.accentBright)
            if (record.editable) SettingsButton(t.forget, onForget, enabled = !busy)
        } else Quiet(t.readOnly)
        confirm()
        if (error.isNotEmpty()) Fault(error)

        if (linked.isNotEmpty()) {
            Heading(t.connected)
            board.banks.forEach { b ->
                val rows = bankRecords(linked, b.id)
                if (rows.isEmpty()) return@forEach
                HbText(t.banks[b.id] ?: b.id, Modifier.padding(top = 10.dp, bottom = 4.dp), HbType.read.copy(fontSize = 13.sp), palette.textDim)
                if (b.id in NAMED_BANKS) FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    rows.forEach { r ->
                        Row(Modifier.heightIn(min = 40.dp).clip(hbPill()).background(palette.bgActive).clickable(role = Role.Button) { onOpen(r) }
                            .padding(horizontal = 14.dp, vertical = 8.dp),
                            verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            Dot(r.bank); HbText(r.title, style = HbType.read.copy(fontSize = 14.sp))
                        }
                    }
                } else {
                    var all by remember { mutableStateOf(false) }
                    (if (all) rows else rows.take(5)).forEach { r -> RecordRow(r) { onOpen(r) } }
                    if (!all && rows.size > 5) TextAction(t.allOpen(rows.size)) { all = true }
                }
            }
        }
        if (chapters.isNotEmpty()) {
            Heading(t.inChapters)
            chapters.forEach { c -> Line(c.title, "") { onChapter(c) } }
        }
        origin?.said?.takeIf { it.isNotEmpty() }?.let { said ->
            Heading(t.said)
            said.forEach { s ->
                Column(Modifier.padding(vertical = 6.dp)) {
                    HbText("“${s.quote}”", style = HbType.read.copy(fontSize = 15.sp, lineHeight = 1.5.em))
                    HbText("${t.saidBy[s.by] ?: s.by}, ${day(s.at)}", style = HbType.read.copy(fontSize = 13.sp), color = palette.textDim)
                }
            }
        }
        origin?.history?.drop(1)?.takeIf { it.isNotEmpty() }?.let { versions ->
            Spacer(Modifier.height(10.dp))
            Row(Modifier.fillMaxWidth().heightIn(min = 48.dp).clickable(role = Role.Button) { older = !older }, verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                HbText(t.history, style = HbType.headerBar.copy(fontSize = 17.sp))
                HbText("${versions.size}", Modifier.weight(1f), HbType.read.copy(fontSize = 13.sp), palette.textDim)
                if (older) HbGlyphs.ChevronUp(palette.textDim) else HbGlyphs.ChevronDown(palette.textDim, size = 10.dp)
            }
            if (older) versions.forEach { h ->
                Column(Modifier.padding(vertical = 8.dp), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                    HbText(day(h.at), style = HbType.read.copy(fontSize = 13.sp), color = palette.textDim)
                    HbText(h.title.removePrefix("/memories/"), style = HbType.read.copy(fontSize = 15.sp, fontWeight = FontWeight.SemiBold))
                    HbText(if (h.removed) t.removed else h.text, style = HbType.read.copy(fontSize = 14.sp, lineHeight = 1.5.em), color = palette.textDim)
                    if (!h.removed && record.editable) TextAction(t.restore) {
                        if (!restoring) {
                            restoring = true; error = ""
                            scope.launch {
                                if (api.restoreMemoryRevision(config, h.id) != null) onRestored() else error = t.failed
                                restoring = false
                            }
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun EditRecord(
    config: AppConfig, api: IgorApi, record: IaconRecord, onCancel: () -> Unit, onSaved: () -> Unit, onStale: () -> Unit,
) {
    val palette = LocalHbPalette.current
    val t = LocalStrings.current.iacon
    val scope = rememberCoroutineScope()
    val oldName = if (record.isDocument) record.path.removePrefix("/memories/") else record.title
    // Kept across a reload: a newer version of the record must not wipe what was being typed.
    var name by remember(record.recordId) { mutableStateOf(oldName) }
    var text by remember(record.recordId) { mutableStateOf(if (record.isDocument) record.content else record.text) }
    var aliases by remember(record.recordId) { mutableStateOf(record.aliases.joinToString(", ")) }
    var busy by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf("") }

    suspend fun saveDocument(): IaconSave {
        if (text != record.content) when (api.commitMemoryFile(config, record.path, text, record.updatedAt)) {
            is MemoryCommitResult.Ok -> Unit
            is MemoryCommitResult.Conflict -> return IaconSave.Changed
            MemoryCommitResult.Failed -> return IaconSave.Failed
        }
        return if (name.trim() == oldName || api.renameMemory(config, record.path, "/memories/${name.trim()}")) IaconSave.Ok else IaconSave.Failed
    }

    Column(Modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Label(if (record.isDocument) t.notePath else t.name)
        GlassField(name, { if (it.length <= 256) name = it }, "", singleLine = true, enabled = !busy)
        Label(t.text)
        GlassField(text, { if (record.isDocument || it.length <= 8000) text = it }, "", singleLine = false, minHeight = 180.dp, enabled = !busy)
        if (record.kind == "entity") {
            Label(t.aliases)
            GlassField(aliases, { aliases = it }, t.aliasHint, singleLine = true, enabled = !busy)
        }
        if (error.isNotEmpty()) Fault(error)
        Row(Modifier.padding(top = 8.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            SettingsButton(if (busy) t.saving else t.save, {
                busy = true; error = ""
                scope.launch {
                    val result = if (record.isDocument) saveDocument() else api.saveIaconRecord(config, record, name.trim(), text.trim(),
                        if (record.kind == "entity") aliases.split(',').map { it.trim() }.filter { it.isNotEmpty() } else null)
                    busy = false
                    when (result) {
                        IaconSave.Ok -> onSaved()
                        IaconSave.Changed -> { error = t.changed; onStale() }
                        IaconSave.Failed -> error = t.failed
                    }
                }
            }, enabled = !busy && name.isNotBlank() && (record.isDocument || text.isNotBlank()), tint = palette.accentBright)
            SettingsButton(t.cancel, onCancel, enabled = !busy)
        }
    }
}

@Composable private fun Label(text: String) = HbText(text, Modifier.padding(top = 8.dp), HbType.read.copy(fontSize = 13.5.sp), LocalHbPalette.current.textDim)

@Composable
private fun NewNote(config: AppConfig, api: IgorApi, board: IaconBoard, onCancel: () -> Unit, onCreated: suspend (String) -> Unit) {
    val t = LocalStrings.current.iacon
    val scope = rememberCoroutineScope()
    var name by remember { mutableStateOf("") }
    var busy by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf("") }
    Column(Modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Heading(t.newNote)
        Label(t.notePath)
        GlassField(name, { if (it.length <= 200) name = it }, "", singleLine = true, enabled = !busy)
        if (error.isNotEmpty()) Fault(error)
        Row(Modifier.padding(top = 8.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            SettingsButton(t.create, {
                val path = "/memories/${name.trim().trimStart('/').removeSuffix(".md")}.md"
                if (board.records.any { it.path == path }) error = t.taken
                else {
                    busy = true; error = ""
                    scope.launch {
                        when (api.commitMemoryFile(config, path, "# ${path.substringAfterLast('/').removeSuffix(".md")}\n\n", null)) {
                            is MemoryCommitResult.Ok -> onCreated(path)
                            is MemoryCommitResult.Conflict -> error = t.taken
                            MemoryCommitResult.Failed -> error = t.failed
                        }
                        busy = false
                    }
                }
            }, enabled = !busy && name.isNotBlank(), tint = LocalHbPalette.current.accentBright)
            SettingsButton(t.cancel, onCancel, enabled = !busy)
        }
    }
}

/** What every agent is given on every turn, and the items that changed lately. */
@Composable
private fun Known(config: AppConfig, api: IgorApi, byId: Map<String, IaconRecord>, onOpen: (IaconRecord) -> Unit) {
    val t = LocalStrings.current.iacon
    var asked by remember { mutableStateOf(false) }
    var model by remember { mutableStateOf<OwnerModelSnapshot?>(null) }
    var log by remember { mutableStateOf<ContinuityLogSnapshot?>(null) }
    LaunchedEffect(config) {
        model = api.fetchOwnerModel(config); asked = true
        log = api.fetchContinuityLog(config)
    }
    Column(Modifier.fillMaxWidth()) {
        Heading(t.known); Quiet(t.knownNote)
        val known = model
        when {
            !asked -> Quiet("…")
            known == null || !known.enabled || !known.available -> Quiet(t.knownOff)
            known.items.isEmpty() -> Quiet(t.knownNone)
            else -> t.knownKinds.forEach { (kind, title) ->
                val rows = known.items.filter { it.kind == kind }
                if (rows.isNotEmpty()) Heading(title)
                rows.forEach { i -> KnownLine(i.stableKey, i.title, i.text, "", byId, onOpen) }
            }
        }
        log?.takeIf { it.enabled && it.items.isNotEmpty() }?.let { recent ->
            Heading(t.lately)
            recent.items.forEach { i -> KnownLine(i.stableKey, i.title, i.question.orEmpty(), day(i.changedOn), byId, onOpen) }
        }
    }
}

@Composable
private fun KnownLine(key: String, title: String, text: String, side: String, byId: Map<String, IaconRecord>, onOpen: (IaconRecord) -> Unit) {
    val source = byId[key.removePrefix("iacon:")]
    Line(title, text, side, lines = Int.MAX_VALUE, on = null) { source?.let(onOpen) }
}
