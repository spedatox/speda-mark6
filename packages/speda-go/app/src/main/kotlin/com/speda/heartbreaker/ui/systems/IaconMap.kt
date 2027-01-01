// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.ui.systems

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.Shadow
import androidx.compose.ui.graphics.drawscope.DrawScope
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.drawscope.rotate
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.TextMeasurer
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.drawText
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.rememberTextMeasurer
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.speda.heartbreaker.designsystem.theme.HbPalette
import com.speda.heartbreaker.designsystem.theme.LocalHbPalette
import com.speda.heartbreaker.designsystem.type.HbType
import com.speda.heartbreaker.domain.IaconBoard
import com.speda.heartbreaker.domain.IaconRecord
import com.speda.heartbreaker.domain.MAP_RADIUS
import com.speda.heartbreaker.domain.MapPoint
import com.speda.heartbreaker.domain.layoutMap
import com.speda.heartbreaker.domain.mapLabels
import com.speda.heartbreaker.i18n.LocalStrings
import kotlin.math.PI
import kotlin.math.atan2
import kotlin.math.cos
import kotlin.math.hypot
import kotlin.math.sin

/** What the map lights up: everything else steps back. [center] is the record whose threads are drawn. */
data class IaconLit(val ids: Set<String>, val center: String? = null)

/** One colour a family of banks: names, what is settled, what is waiting, what happened. */
internal fun bankTint(palette: HbPalette, bank: String): Color = when (bank) {
    "open" -> palette.amberBright
    "fact", "preference", "pattern" -> palette.green
    "event", "closed", "original" -> palette.textDim
    else -> palette.accentBright
}

/** Everything Iacon knows as one picture: a sector a bank, a point a record. */
@Composable
fun IaconMap(
    board: IaconBoard,
    bank: String?,
    lit: IaconLit?,
    onBank: (String) -> Unit,
    onRecord: (IaconRecord) -> Unit,
    modifier: Modifier = Modifier,
) {
    val palette = LocalHbPalette.current
    val t = LocalStrings.current.iacon
    val measurer = rememberTextMeasurer(cacheSize = 32)
    val layout = remember(board) { layoutMap(board) }
    val at = remember(layout) { layout.points.associateBy { it.record.recordId } }
    val labels = remember(layout) { mapLabels(layout.points, most = 6, tall = 46, wide = 280) }
    val threads = remember(layout) {
        layout.points.flatMap { from ->
            from.record.related.mapNotNull { r -> at[r.recordId]?.takeIf { from.record.recordId < it.record.recordId }?.let { from to it } }
        }
    }
    val openBank by rememberUpdatedState(onBank)
    val openRecord by rememberUpdatedState(onRecord)
    val rim = HbType.read.copy(fontSize = 9.5.sp)
    val name = HbType.read.copy(fontSize = 11.sp, fontWeight = FontWeight.SemiBold,
        shadow = Shadow(palette.void, Offset.Zero, 6f))

    Canvas(
        modifier.fillMaxWidth().aspectRatio(1f).semantics { contentDescription = t.map }.pointerInput(layout) {
            detectTapGestures { tap ->
                val unit = size.width / 2f / FULL
                val x = (tap.x - size.width / 2f) / unit
                val y = (tap.y - size.height / 2f) / unit
                val near = layout.points.minByOrNull { hypot(it.x - x, it.y - y) }
                val reach = 18.dp.toPx() / unit
                if (near != null && hypot(near.x - x, near.y - y) < reach && hypot(x.toDouble(), y.toDouble()) < MAP_RADIUS) openRecord(near.record)
                else layout.sectors.firstOrNull { s ->
                    var angle = atan2(y.toDouble(), x.toDouble())
                    while (angle < s.from) angle += PI * 2
                    angle <= s.to
                }?.let { openBank(it.id) }
            }
        },
    ) {
        val unit = size.width / 2f / FULL
        fun place(p: MapPoint) = Offset(center.x + (p.x * unit).toFloat(), center.y + (p.y * unit).toFloat())
        fun on(p: MapPoint) = when {
            lit != null -> p.record.recordId in lit.ids
            bank != null -> p.record.bank == bank
            else -> true
        }
        val quiet = lit != null || bank != null
        threads.forEach { (a, b) -> thread(place(a), place(b), palette.textDim.copy(alpha = if (quiet) 0.03f else 0.07f), 0.6.dp.toPx()) }

        val edge = (MAP_RADIUS + 8).toFloat() * unit
        layout.sectors.forEach { s ->
            val strong = bank == s.id
            drawArc(
                if (strong) bankTint(palette, s.id) else palette.textDim.copy(alpha = 0.35f),
                Math.toDegrees(s.from).toFloat(), Math.toDegrees(s.to - s.from).toFloat(), false,
                Offset(center.x - edge, center.y - edge), Size(edge * 2, edge * 2), style = Stroke((if (strong) 2 else 1).dp.toPx()),
            )
            rimName(measurer, t.banks[s.id] ?: s.id, rim.copy(color = if (strong) palette.text else palette.textDim), (s.from + s.to) / 2, edge)
        }

        layout.points.forEach { p ->
            drawCircle(bankTint(palette, p.record.bank).copy(alpha = if (on(p)) 1f else 0.22f), maxOf(1.1.dp.toPx(), p.size.toFloat() * unit), place(p))
        }
        val middle = lit?.center?.let(at::get)
        if (middle != null) {
            middle.record.related.mapNotNull { at[it.recordId] }.forEach { other ->
                thread(place(middle), place(other), palette.accentBright.copy(alpha = 0.55f), 1.dp.toPx())
                drawCircle(bankTint(palette, other.record.bank), 2.4.dp.toPx(), place(other))
            }
            drawCircle(palette.text, 5.dp.toPx(), place(middle))
        }
        val named = when {
            middle != null -> listOf(middle)
            quiet -> labels.filter { on(it) }
            else -> labels
        }
        named.forEach { p -> pointName(measurer, p.record.title, name.copy(color = palette.text), place(p)) }
    }
}

/** Room around the circle for the bank names, in map units. */
private const val FULL = (MAP_RADIUS + 58).toFloat()

/** A thread bends toward the middle, so the connections read as a weave and not a scribble. */
private fun DrawScope.thread(a: Offset, b: Offset, color: Color, width: Float) {
    val mid = Offset((a.x + b.x) / 2, (a.y + b.y) / 2)
    val pull = Offset(mid.x + (center.x - mid.x) * 0.35f, mid.y + (center.y - mid.y) * 0.35f)
    drawPath(Path().apply { moveTo(a.x, a.y); quadraticTo(pull.x, pull.y, b.x, b.y) }, color, style = Stroke(width))
}

/** A bank's name along the rim, turned so it never stands on its head. */
private fun DrawScope.rimName(measurer: TextMeasurer, text: String, style: TextStyle, angle: Double, edge: Float) {
    val drawn = measurer.measure(text, style, maxLines = 1)
    val far = edge + drawn.size.height * 0.75f
    val spot = Offset(center.x + (cos(angle) * far).toFloat(), center.y + (sin(angle) * far).toFloat())
    val turn = Math.toDegrees(angle).toFloat() + if (sin(angle) > 0) -90f else 90f
    rotate(turn, spot) { drawText(drawn, topLeft = Offset(spot.x - drawn.size.width / 2f, spot.y - drawn.size.height / 2f)) }
}

private fun DrawScope.pointName(measurer: TextMeasurer, text: String, style: TextStyle, at: Offset) {
    val short = if (text.length > 24) text.take(23).trimEnd() + "…" else text
    val drawn = measurer.measure(short, style, maxLines = 1)
    val x = (at.x - drawn.size.width / 2f).coerceIn(0f, maxOf(0f, size.width - drawn.size.width))
    drawText(drawn, topLeft = Offset(x, at.y - drawn.size.height - 4.dp.toPx()))
}
