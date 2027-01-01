// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.ui.systems

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.speda.heartbreaker.data.IgorApi
import com.speda.heartbreaker.data.UsageCall
import com.speda.heartbreaker.data.UsageGroup
import com.speda.heartbreaker.data.UsageSummary
import com.speda.heartbreaker.designsystem.glass.HbGlassShape
import com.speda.heartbreaker.designsystem.glass.hbGlass
import com.speda.heartbreaker.designsystem.icons.HbGlyphs
import com.speda.heartbreaker.designsystem.theme.LocalHbPalette
import com.speda.heartbreaker.designsystem.type.HbType
import com.speda.heartbreaker.domain.AppConfig
import com.speda.heartbreaker.i18n.AppStrings
import com.speda.heartbreaker.i18n.LocalStrings
import com.speda.heartbreaker.ui.HbText
import com.speda.heartbreaker.ui.settings.Panel
import com.speda.heartbreaker.ui.settings.SectionHeader
import kotlinx.coroutines.launch
import java.time.OffsetDateTime
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.util.Locale

/**
 * Token ledger — mobile port of TokenLedger.tsx. Tapping any breakdown row
 * filters everything else by it; tapping a call opens what it was made of.
 */
private val RANGES = listOf(1, 7, 30, 90)
private val DIMENSIONS = listOf("purpose", "model", "agent_id", "cache_reason", "day")
private const val PAGE = 50
private val CLOCK = DateTimeFormatter.ofPattern("dd.MM HH:mm")

private fun tokens(n: Long): String = when {
    n >= 1_000_000 -> String.format(Locale.US, "%.2fM", n / 1e6)
    n >= 10_000 -> String.format(Locale.US, "%.1fk", n / 1e3)
    else -> n.toString()
}

private fun money(micro: Long?): String =
    if (micro == null) "—" else String.format(Locale.US, if (micro < 1_000_000) "$%.4f" else "$%.2f", micro / 1e6)

private fun hit(cached: Long, input: Long): String = if (input == 0L) "—" else "${Math.round(cached * 100.0 / input)}%"

private fun clock(iso: String): String =
    runCatching { OffsetDateTime.parse(iso).atZoneSameInstant(ZoneId.systemDefault()).format(CLOCK) }.getOrDefault(iso)

private fun AppStrings.Usage.label(dimension: String, key: String): String = when (dimension) {
    "cache_reason" -> reasons[key] ?: key
    "purpose" -> purposes[key]
        ?: if (key.startsWith("auto:")) "$automation: ${key.removePrefix("auto:").replace('_', ' ')}" else key.replace('_', ' ')
    "request_id" -> oneTurn
    else -> key
}

@Composable
internal fun TokenLedgerScreen(config: AppConfig, api: IgorApi, onClose: () -> Unit) {
    val palette = LocalHbPalette.current
    val t = LocalStrings.current.usage
    val scope = rememberCoroutineScope()
    var days by remember { mutableIntStateOf(7) }
    var filters by remember { mutableStateOf<Map<String, String>>(emptyMap()) }
    var missed by remember { mutableStateOf(false) }
    var by by remember { mutableStateOf("purpose") }
    var summary by remember { mutableStateOf<UsageSummary?>(null) }
    var calls by remember { mutableStateOf<List<UsageCall>>(emptyList()) }
    var more by remember { mutableStateOf(false) }
    var open by remember { mutableStateOf<String?>(null) }
    var failed by remember { mutableStateOf(false) }
    var reload by remember { mutableIntStateOf(0) }

    LaunchedEffect(config, days, filters, missed, reload) {
        failed = false
        val nextSummary = api.usageSummary(config, days, filters)
        val nextCalls = api.usageCalls(config, days, filters, missed, 0, PAGE)
        if (nextSummary == null || nextCalls == null) {
            failed = true
        } else {
            summary = nextSummary
            calls = nextCalls
            more = nextCalls.size == PAGE
        }
    }

    fun pick(key: String, value: String) {
        filters = if (filters[key] == value) filters - key else filters + (key to value)
    }

    fun wholeTurn(id: String) {
        missed = false
        filters = mapOf("request_id" to id)
    }

    BackHandler { if (filters.isNotEmpty()) filters = emptyMap() else onClose() }

    Column(Modifier.fillMaxSize().background(palette.base).statusBarsPadding().navigationBarsPadding()) {
        Row(
            Modifier.fillMaxWidth().height(48.dp).padding(horizontal = 12.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            Box(
                Modifier.size(36.dp).hbGlass(shape = HbGlassShape.Tile).clickable(onClick = onClose),
                contentAlignment = Alignment.Center,
            ) { HbGlyphs.Close(palette.iconBright, size = 13.dp) }
            HbText(t.title, style = HbType.headerBar.copy(fontSize = 17.sp), color = palette.text)
        }
        LazyColumn(Modifier.weight(1f).fillMaxWidth().padding(horizontal = 14.dp)) {
            item {
                Chips(RANGES.map { it.toString() to if (it == 1) t.today else t.days(it) }, days.toString()) { days = it.toInt() }
                if (filters.isNotEmpty()) {
                    Chips(filters.map { (key, value) -> key to "${t.label(key, value)} ×" } + ("" to t.clear), null) { key ->
                        filters = if (key.isEmpty()) emptyMap() else filters - key
                    }
                }
            }
            val current = summary
            if (failed) {
                item {
                    Note(t.failed)
                    Chips(listOf("" to t.retry), null) { reload++ }
                }
            } else if (current == null) {
                item { Note(t.loading) }
            } else {
                item { Totals(current.totals, t) }
                item {
                    SectionHeader(t.by[by].orEmpty())
                    Chips(DIMENSIONS.map { it to t.by[it].orEmpty() }, by) { by = it }
                    Panel {
                        current.groups[by].orEmpty().forEach { group ->
                            Entry(
                                t.label(by, group.key), if (group.calls == group.unpricedCalls) "—" else money(group.costMicrodollars),
                                "${group.calls} ${t.callsWord} · ${tokens(group.inputTokens)} ${t.input} · ${hit(group.cachedTokens, group.inputTokens)} ${t.fromCache}",
                                selected = filters[by] == group.key,
                            ) { if (group.key != "not_recorded") pick(by, group.key) }
                        }
                    }
                }
                if (current.composition.isNotEmpty()) item {
                    SectionHeader(t.inside)
                    Note(t.insideNote)
                    val total = current.composition.sumOf { it.estimatedTokens }.coerceAtLeast(1)
                    Panel {
                        current.composition.forEach { part ->
                            val share = part.estimatedTokens.toFloat() / total
                            Fact(t.parts[part.kind] ?: part.kind, "${Math.round(share * 100)}% · ${tokens(part.estimatedTokens)}")
                            Box(Modifier.fillMaxWidth().height(4.dp).background(palette.accent.copy(alpha = 0.12f))) {
                                Box(Modifier.fillMaxWidth(share.coerceIn(0f, 1f)).height(4.dp).background(palette.accent))
                            }
                        }
                    }
                }
                if (current.turns.isNotEmpty() && "request_id" !in filters) item {
                    SectionHeader(t.turns)
                    Panel {
                        current.turns.forEach { turn ->
                            Entry(
                                "${turn.agentId} · ${t.label("purpose", turn.purpose)}", money(turn.costMicrodollars),
                                listOfNotNull(clock(turn.createdAt), turn.detail, "${turn.calls} ${t.callsWord}",
                                    "${tokens(turn.inputTokens)} ${t.input}", "${hit(turn.cachedTokens, turn.inputTokens)} ${t.fromCache}").joinToString(" · "),
                            ) { if (turn.purpose != "agent_turn") wholeTurn(turn.turn) }
                        }
                    }
                }
                item {
                    SectionHeader(t.every)
                    Chips(listOf("" to t.allCalls, "missed" to t.onlyMissed), if (missed) "missed" else "") { missed = it == "missed" }
                    if (calls.isEmpty()) Note(t.empty)
                }
                items(calls, key = { it.id }) { call ->
                    Entry(
                        "${call.agentId} · ${t.label("purpose", call.purpose)}", money(call.costMicrodollars),
                        listOf(
                            clock(call.createdAt), call.model.substringAfter(':'),
                            if (call.reported) "${tokens(call.inputTokens)} → ${tokens(call.outputTokens)}" else "?",
                            if (call.status == "rejected") t.refused(call.errorCode.orEmpty())
                            else "${hit(call.cachedTokens, call.inputTokens)} ${t.fromCache}",
                        ).joinToString(" · "),
                        selected = open == call.id,
                    ) { open = if (open == call.id) null else call.id }
                    if (open == call.id) Detail(call, t, "request_id" in filters) { wholeTurn(it) }
                }
                if (more) item {
                    Chips(listOf("" to t.more), null) {
                        scope.launch {
                            val next = api.usageCalls(config, days, filters, missed, calls.size, PAGE)
                            if (next == null) failed = true else {
                                // New calls arrive at the top meanwhile, which shifts later pages.
                                val known = calls.map { it.id }.toSet()
                                calls = calls + next.filter { it.id !in known }
                                more = next.size == PAGE
                            }
                        }
                    }
                }
            }
            item { Spacer(Modifier.height(24.dp)) }
        }
    }
}

@Composable
private fun Totals(s: UsageGroup, t: AppStrings.Usage) {
    Panel {
        Fact(t.cost, money(s.costMicrodollars))
        Fact(t.input, tokens(s.inputTokens))
        Fact(t.fromCache, "${hit(s.cachedTokens, s.inputTokens)} · ${tokens(s.cachedTokens)}")
        Fact(t.fresh, tokens(s.inputTokens - s.cachedTokens))
        Fact(t.output, "${tokens(s.outputTokens)} (${tokens(s.reasoningTokens)} ${t.thinking})")
        Fact(t.callsWord.replaceFirstChar { it.uppercase() }, "${s.calls} (${s.missedCalls} ${t.noCache})")
    }
    if (s.unreportedCalls > 0) Note(t.unreported(s.unreportedCalls))
    if (s.unpricedCalls > 0) Note(t.unpriced(s.unpricedCalls))
    if (s.rejectedCalls > 0) Note(t.rejected(s.rejectedCalls))
}

@Composable
private fun Detail(call: UsageCall, t: AppStrings.Usage, oneTurn: Boolean, onTurn: (String) -> Unit) {
    Panel {
        call.detail?.let { Fact(t.job, it) }
        call.cacheReason?.let { Fact(t.by["cache_reason"].orEmpty(), t.label("cache_reason", it)) }
        call.cacheChanged?.let { Fact(t.changed, it) }
        call.reusableTokens?.let { Fact(t.reusable, "~${tokens(it)}") }
        call.idleSeconds?.let { Fact(t.idle, String.format(Locale.US, "%.1f min", it / 60.0)) }
        if (call.reported) {
            Fact(t.fromCache, tokens(call.cachedTokens))
            Fact(t.fresh, tokens(call.inputTokens - call.cachedTokens))
            Fact(t.output, "${tokens(call.outputTokens)} (${tokens(call.reasoningTokens)} ${t.thinking})")
            call.parts.orEmpty().entries.sortedByDescending { it.value }.forEach { (kind, size) ->
                Fact(t.parts[kind] ?: kind, "~${tokens(call.inputTokens * size / call.requestBytes.coerceAtLeast(1))}")
            }
        }
        call.durationMs?.let { Fact(t.took, String.format(Locale.US, "%.1f s", it / 1000.0)) }
        val turn = call.requestId
        if (turn != null && !oneTurn) Chips(listOf(turn to t.wholeTurn), null, onTurn)
    }
}

@Composable
private fun Chips(options: List<Pair<String, String>>, selected: String?, onPick: (String) -> Unit) {
    val palette = LocalHbPalette.current
    Row(
        Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()).padding(vertical = 8.dp),
        horizontalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        options.forEach { (key, text) ->
            Box(
                Modifier.height(36.dp).background(palette.accent.copy(alpha = if (key == selected) 0.3f else 0.1f))
                    .clickable { onPick(key) }.padding(horizontal = 12.dp),
                contentAlignment = Alignment.Center,
            ) { HbText(text, style = HbType.read.copy(fontSize = 13.sp), color = palette.text, maxLines = 1) }
        }
    }
}

@Composable
private fun Entry(title: String, value: String, note: String, selected: Boolean = false, onClick: () -> Unit) {
    val palette = LocalHbPalette.current
    Column(
        Modifier.fillMaxWidth().background(palette.accent.copy(alpha = if (selected) 0.16f else 0f))
            .clickable(onClick = onClick).padding(vertical = 8.dp, horizontal = 4.dp),
    ) {
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            HbText(title, style = HbType.read.copy(fontSize = 14.sp), color = palette.text, modifier = Modifier.weight(1f))
            HbText(value, style = HbType.read.copy(fontSize = 14.sp), color = palette.text, maxLines = 1)
        }
        HbText(note, style = HbType.read.copy(fontSize = 12.sp), color = palette.textDim)
    }
}

@Composable
private fun Fact(name: String, value: String) {
    val palette = LocalHbPalette.current
    Row(Modifier.fillMaxWidth().padding(vertical = 4.dp), horizontalArrangement = Arrangement.spacedBy(12.dp)) {
        HbText(name, style = HbType.read.copy(fontSize = 13.sp), color = palette.textDim, modifier = Modifier.weight(1f))
        HbText(value, style = HbType.read.copy(fontSize = 13.sp), color = palette.text)
    }
}

@Composable
private fun Note(text: String) {
    HbText(text, style = HbType.read.copy(fontSize = 13.sp), color = LocalHbPalette.current.textDim, modifier = Modifier.padding(vertical = 6.dp))
}
