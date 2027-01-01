// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.domain

import com.speda.heartbreaker.data.MemoryFileInfo
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import java.text.Normalizer
import java.time.LocalDate
import java.time.format.DateTimeFormatter
import java.util.Locale
import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.cos
import kotlin.math.min
import kotlin.math.sin
import kotlin.math.sqrt

/** Iacon as its banks (GET /memory/board). The desktop's twin is lib/iacon.ts: same shapes, same rules. */
@Serializable
data class IaconBoard(
    val banks: List<IaconBank> = emptyList(),
    val records: List<IaconRecord> = emptyList(),
    val chapters: List<IaconChapter> = emptyList(),
)

@Serializable data class IaconBank(val id: String, val count: Int)
@Serializable data class IaconRelated(@SerialName("record_id") val recordId: String, val relation: String = "")

@Serializable
data class IaconRecord(
    @SerialName("record_id") val recordId: String,
    val bank: String,
    val title: String,
    val version: Int = 1,
    val kind: String = "",
    val path: String = "",
    val content: String = "",
    @SerialName("display_title") val displayTitle: String? = null,
    @SerialName("updated_at") val updatedAt: String? = null,
    val editable: Boolean = false,
    val text: String = "",
    val aliases: List<String> = emptyList(),
    val date: String? = null,
    val until: String? = null,
    val status: String? = null,
    @SerialName("review_on") val reviewOn: String? = null,
    val question: String? = null,
    @SerialName("ends_when") val endsWhen: String? = null,
    val countermeasure: String? = null,
    val related: List<IaconRelated> = emptyList(),
) {
    val isDocument get() = bank == "original"
    val isState get() = kind == "state"
    val file get() = MemoryFileInfo(path, content, updatedAt, editable, displayTitle, recordId, kind, version)
}

@Serializable
data class IaconChapter(
    val id: String,
    val title: String,
    val summary: String,
    @SerialName("record_ids") val recordIds: List<String> = emptyList(),
)

@Serializable
data class IaconOrigin(val said: List<IaconQuote> = emptyList(), val history: List<IaconVersion> = emptyList())

@Serializable data class IaconQuote(val quote: String, val by: String, val at: String)

@Serializable
data class IaconVersion(
    val id: Int, val by: String, val at: String, val title: String, val removed: Boolean = false, val text: String = "",
)

val NAMED_BANKS = setOf("person", "organization", "place", "project", "course")

private val TURKISH = Locale.forLanguageTag("tr")

/** Letters as a person types them in a search box: no case, no accents, ı and i alike. */
fun fold(text: String): String =
    Normalizer.normalize(text.lowercase(TURKISH).replace('ı', 'i'), Normalizer.Form.NFD).replace(Regex("\\p{M}"), "")

/** Every word has to appear; a match in the name comes before one in the text. */
fun findRecords(records: List<IaconRecord>, query: String): List<IaconRecord> {
    val words = fold(query).split(Regex("\\s+")).filter { it.isNotEmpty() }
    if (words.isEmpty()) return emptyList()
    val (named, rest) = records.partition { r ->
        val name = fold((listOf(r.title) + r.aliases).joinToString(" "))
        words.all { it in name }
    }
    return named + rest.filter { r ->
        val all = fold((listOf(r.title) + r.aliases + r.text + if (r.isDocument) r.content else "").joinToString(" "))
        words.all { it in all }
    }
}

fun isOverdue(r: IaconRecord, today: String = LocalDate.now().toString()): Boolean =
    r.bank == "open" && r.reviewOn != null && r.reviewOn < today

/** Names in order, happenings newest first, open items by when they need a look. */
fun bankRecords(records: List<IaconRecord>, bank: String): List<IaconRecord> {
    val rows = records.filter { it.bank == bank }
    return when (bank) {
        "open" -> rows.sortedBy { it.reviewOn ?: "9" }
        "event", "closed" -> rows.sortedByDescending { it.date ?: it.updatedAt.orEmpty() }
        else -> rows
    }
}

/** "12 Dec 2026", or "12 Dec 2026 – 3 Jan 2027". */
fun recordDate(date: String?, until: String?, turkish: Boolean): String {
    val format = DateTimeFormatter.ofPattern("d MMM yyyy", if (turkish) TURKISH else Locale.ENGLISH)
    fun day(iso: String) = runCatching { LocalDate.parse(iso.take(10)).format(format) }.getOrDefault(iso)
    if (date == null) return ""
    return if (until != null && until != date) "${day(date)} – ${day(until)}" else day(date)
}

data class MapPoint(val record: IaconRecord, val x: Double, val y: Double, val size: Double)
data class MapSector(val id: String, val from: Double, val to: Double)
data class IaconMapLayout(val points: List<MapPoint>, val sectors: List<MapSector>)

const val MAP_RADIUS = 400.0
private const val INNER = 0.2
private const val GAP = 0.03
private const val LEAST = 0.2
private const val TURN = PI * 2
private const val GOLDEN = 0.6180339887498949

/** Iacon drawn whole: one sector a bank, and the more a record is connected the nearer
 *  the middle it sits. The same memory always gives the same picture, on both clients. */
fun layoutMap(board: IaconBoard): IaconMapLayout {
    val banks = board.banks.filter { it.count > 0 }
    // Square roots, so four people are not lost beside four hundred events.
    val total = banks.sumOf { sqrt(it.count.toDouble()) }
    val gap = if (banks.size > 1) GAP else 0.0
    // Each bank gets room for its name; the rest is shared out by size.
    val free = TURN - (gap + LEAST) * banks.size
    val points = mutableListOf<MapPoint>()
    val sectors = mutableListOf<MapSector>()
    var at = -TURN / 4
    for (bank in banks) {
        val span = LEAST + free * sqrt(bank.count.toDouble()) / total
        sectors += MapSector(bank.id, at, at + span)
        val rows = board.records.filter { it.bank == bank.id }
            .sortedWith(compareByDescending<IaconRecord> { it.related.size }.thenBy { it.recordId })
        rows.forEachIndexed { i, record ->
            val far = MAP_RADIUS * sqrt(INNER * INNER + (1 - INNER * INNER) * (i + 0.5) / rows.size)
            val angle = at + span * (((i + 1) * GOLDEN) % 1)
            points += MapPoint(record, far * cos(angle), far * sin(angle),
                2.2 + min(7.0, sqrt(record.related.size.toDouble()) * 1.5))
        }
        at += span + gap
    }
    return IaconMapLayout(points, sectors)
}

/** The best-connected names, leaving out any that would print over another.
 *  A phone's map is small, so it asks for fewer names set further apart. */
fun mapLabels(points: List<MapPoint>, most: Int = 10, tall: Int = 30, wide: Int = 180): List<MapPoint> {
    val shown = mutableListOf<MapPoint>()
    points.filter { it.record.related.size > 1 && it.record.bank in NAMED_BANKS }
        .sortedWith(compareByDescending<MapPoint> { it.record.related.size }.thenBy { it.record.recordId })
        .forEach { p -> if (shown.size < most && shown.all { abs(it.y - p.y) > tall || abs(it.x - p.x) > wide }) shown += p }
    return shown
}
