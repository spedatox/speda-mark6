// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.domain

import com.speda.heartbreaker.data.IgorApi
import com.speda.heartbreaker.data.IaconSave
import kotlinx.coroutines.runBlocking
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Protocol
import okhttp3.Response
import okhttp3.ResponseBody.Companion.toResponseBody
import okio.Buffer
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import kotlin.math.PI
import kotlin.math.atan2
import kotlin.math.hypot

/** The same memory as Heartbreaker's iacon.test.cjs, so both apps find, order and draw it alike. */
class IaconTest {
    private fun linked(vararg ids: String) = ids.map { IaconRelated(it) }
    private val mert = IaconRecord("a1", "person", "Işıl Çınar", version = 3, kind = "entity", aliases = listOf("Hocam"), related = linked("b1", "b2"))
    private val camp = IaconRecord("b1", "event", "Yaz kampı", text = "Işıl Çınar ile gidildi.", date = "2026-08-01", related = linked("a1"))
    private val exam = IaconRecord("b2", "event", "Final", date = "2026-12-20", related = linked("a1"))
    private val late = IaconRecord("c1", "open", "Kargo", reviewOn = "2026-12-30")
    private val soon = IaconRecord("c2", "open", "Rapor", reviewOn = "2027-01-04")
    private val board = IaconBoard(
        listOf(IaconBank("person", 1), IaconBank("place", 0), IaconBank("event", 2), IaconBank("open", 2)),
        listOf(camp, exam, soon, mert, late),
    )

    private fun ids(rows: List<IaconRecord>) = rows.map { it.recordId }

    @Test
    fun `search ignores case and accents, and names come before mentions`() {
        assertEquals(listOf("a1", "b1"), ids(findRecords(board.records, "isil CINAR")))
        assertEquals(listOf("a1"), ids(findRecords(board.records, "hocam")))
        assertEquals(emptyList<String>(), ids(findRecords(board.records, "  ")))
    }

    @Test
    fun `open items come by when they need a look, events newest first`() {
        assertEquals(listOf("c1", "c2"), ids(bankRecords(board.records, "open")))
        assertEquals(listOf("b2", "b1"), ids(bankRecords(board.records, "event")))
        assertEquals(listOf(true, false, false), listOf(late, soon, exam).map { isOverdue(it, "2027-01-01") })
    }

    @Test
    fun `dates read as dates`() {
        assertEquals("1 Aug 2026 – 5 Aug 2026", recordDate("2026-08-01", "2026-08-05", false))
        assertEquals("1 Ağu 2026", recordDate("2026-08-01", null, true))
        assertEquals("", recordDate(null, null, true))
    }

    @Test
    fun `the map holds every record once, in its own sector, where the desktop puts it`() {
        val (points, sectors) = layoutMap(board)
        assertEquals(listOf("person", "event", "open"), sectors.map { it.id })
        assertEquals(5, points.map { it.record.recordId }.toSet().size)
        for (p in points) {
            assertTrue(hypot(p.x, p.y) < MAP_RADIUS)
            val s = sectors.first { it.id == p.record.bank }
            var angle = atan2(p.y, p.x)
            while (angle < s.from) angle += PI * 2
            assertTrue(angle in s.from..s.to)
        }
        val isil = points.first { it.record == mert }
        assertEquals(246.77, isil.x, 0.005)
        assertEquals(-149.35, isil.y, 0.005)
        assertEquals(listOf("a1"), ids(mapLabels(points).map { it.record }))
    }

    private val config = AppConfig("https://fixture.invalid", "test-key", "speda")
    private val calls = mutableListOf<String>()
    private fun api(code: Int = 200, body: String = "{}") = OkHttpClient.Builder().addInterceptor { chain ->
        val request = chain.request()
        val sent = Buffer().also { request.body?.writeTo(it) }.readUtf8()
        calls += "${request.method} ${request.url.encodedPath}${request.url.encodedQuery?.let { "?$it" }.orEmpty()} $sent".trim()
        Response.Builder().request(request).protocol(Protocol.HTTP_1_1).code(code).message("x")
            .body(body.toResponseBody("application/json".toMediaType())).build()
    }.build().let { IgorApi(it, it) }

    @Test
    fun `an edit names the version it was made on, and a newer one is not overwritten`() = runBlocking {
        assertEquals(IaconSave.Ok, api().saveIaconRecord(config, mert, "Işıl", "Hoca.", emptyList()))
        assertEquals(IaconSave.Changed, api(409).saveIaconRecord(config, mert, "x", "y", null))
        assertEquals(IaconSave.Failed, api(500).saveIaconRecord(config, mert, "x", "y", null))
        assertEquals("""PUT /memory/records/a1 {"expected_version":3,"title":"Işıl","text":"Hoca.","aliases":[]}""", calls[0])
        assertEquals("""PUT /memory/records/a1 {"expected_version":3,"title":"x","text":"y"}""", calls[1])
    }

    @Test
    fun `forgetting, renaming and reading ask for exactly that`() = runBlocking {
        val igor = api()
        assertTrue(igor.forgetMemory(config, "/memories/a b.md"))
        assertTrue(igor.renameMemory(config, "/memories/a.md", "/memories/b.md"))
        igor.iaconOrigin(config, "a1")
        assertEquals(listOf("DELETE /memory/files?path=%2Fmemories%2Fa+b.md",
            """POST /memory/files/rename {"old_path":"/memories/a.md","new_path":"/memories/b.md"}""",
            "GET /memory/records/a1/origin"), calls)
        assertNull(api(503).iaconBoard(config))
    }
}
