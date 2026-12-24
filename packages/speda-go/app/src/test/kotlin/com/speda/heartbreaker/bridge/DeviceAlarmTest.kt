// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.bridge

import kotlinx.coroutines.test.runTest
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonObjectBuilder
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.add
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Test
import java.time.ZoneId
import java.time.ZonedDateTime

class DeviceAlarmTest {

    private val istanbul = ZoneId.of("Europe/Istanbul")
    /** A Thursday evening. */
    private val evening = ZonedDateTime.of(2026, 12, 24, 22, 0, 0, 0, istanbul)

    private class Desk(store: JournalStore = MemoryStore()) : AlarmDesk {
        val book = AlarmBook(store)
        override fun canRing() = true
        override fun list() = book.all()
        override fun set(alarm: PhoneAlarm) = book.put(alarm)
        override fun cancel(id: String) = book.remove(id)
    }

    private suspend fun DeviceAlarmTool.call(action: String, more: JsonObjectBuilder.() -> Unit = {}): JsonObject =
        run(buildJsonObject { put("action", action); more() })

    private fun JsonObject.str(key: String) = this[key]?.jsonPrimitive?.content

    @Test fun an_alarm_rings_at_the_next_occurrence_in_the_phones_zone() = runTest {
        val tool = DeviceAlarmTool(Desk()) { evening }
        assertEquals("2026-12-25T07:30:00+03:00", tool.call("set_alarm") { put("time", "07:30") }.str("rings_at"))
        assertEquals("2026-12-24T23:15:00+03:00", tool.call("set_alarm") { put("time", "23:15") }.str("rings_at"))
        // Exactly now means tomorrow, not an alarm that never rings.
        assertEquals("2026-12-25T22:00:00+03:00", tool.call("set_alarm") { put("time", "22:00") }.str("rings_at"))
        val monday = tool.call("set_alarm") { put("time", "07:00"); put("days", buildJsonArray { add(5); add(1) }) }
        assertEquals("2026-12-25T07:00:00+03:00", monday.str("rings_at"))
        assertEquals("2027-01-03T09:00:00+03:00",
            tool.call("set_alarm") { put("time", "09:00"); put("date", "2027-01-03") }.str("rings_at"))
        assertEquals("2026-12-24T22:10:00+03:00", tool.call("set_timer") { put("seconds", 600) }.str("rings_at"))
    }

    @Test fun a_request_that_cannot_ring_is_refused_and_leaves_nothing_behind() = runTest {
        val desk = Desk()
        val tool = DeviceAlarmTool(desk) { evening }
        val refusals = listOf(
            tool.call("set_alarm") { put("time", "21:00"); put("date", "2026-12-24") } to "in_the_past",
            tool.call("set_alarm") { put("time", "09:00"); put("date", "2027-02-30") } to "bad_arguments",
            tool.call("set_alarm") { put("time", "09:00"); put("date", "2027-01-03"); put("days", buildJsonArray { add(1) }) } to "bad_arguments",
            tool.call("set_alarm") { put("time", "09:00"); put("days", buildJsonArray { add(8) }) } to "bad_arguments",
            tool.call("set_alarm") to "bad_arguments",
            tool.call("set_timer") { put("seconds", 0) } to "bad_arguments",
            tool.call("cancel") { put("id", "deadbeef") } to "not_found",
        )
        refusals.forEach { (result, code) -> assertEquals(code, result.str("code")); assertEquals("failed", result.str("status")) }
        assertEquals(emptyList<PhoneAlarm>(), desk.list())
    }

    @Test fun alarms_are_listed_and_cancelled_by_id_and_survive_a_restart() = runTest {
        val store = MemoryStore()
        val set = DeviceAlarmTool(Desk(store)) { evening }.call("set_alarm") { put("time", "07:30"); put("label", "Gym") }
        val tool = DeviceAlarmTool(Desk(store)) { evening }
        val listed = tool.call("list")["alarms"]!!.jsonArray.single().jsonObject
        assertEquals(set.str("id"), listed.str("id"))
        assertEquals("Gym", listed.str("label"))
        // The result hash both sides compute accepts what the tool returns.
        BridgeProtocol.digest(tool.call("list"))
        assertEquals("true", tool.call("cancel") { put("id", set.str("id")!!) }.str("cancelled"))
        assertEquals(emptyList<PhoneAlarm>(), Desk(store).list())
    }

    @Test fun a_due_alarm_is_handed_out_once_and_a_repeating_one_moves_on() {
        val book = AlarmBook(MemoryStore())
        val ring = ZonedDateTime.of(2026, 12, 25, 7, 0, 0, 0, istanbul)
        book.put(PhoneAlarm("once", "alarm", ring.toEpochSecond(), time = "07:00"))
        book.put(PhoneAlarm("week", "alarm", ring.toEpochSecond(), time = "07:00", days = listOf(1, 5)))
        assertNull(book.takeDue("once", ring.minusMinutes(1)))
        // AlarmManager may be a second early; that must not ring the same day twice.
        assertNotNull(book.takeDue("once", ring.minusSeconds(1)))
        assertNotNull(book.takeDue("week", ring.minusSeconds(1)))
        assertNull(book.takeDue("once", ring))
        assertNull(book.takeDue("week", ring))
        assertEquals(ZonedDateTime.of(2026, 12, 28, 7, 0, 0, 0, istanbul).toEpochSecond(), book.all().single().at)
    }

    @Test fun travelling_keeps_the_wall_clock_time_but_not_for_timers() {
        val book = AlarmBook(MemoryStore())
        val at = ZonedDateTime.of(2026, 12, 25, 7, 30, 0, 0, istanbul).toEpochSecond()
        book.put(PhoneAlarm("alarm", "alarm", at, time = "07:30"))
        book.put(PhoneAlarm("timer", "timer", at))
        book.reclock(evening.withZoneSameInstant(ZoneId.of("Europe/London")))
        assertEquals(mapOf("alarm" to at + 3 * 3600, "timer" to at), book.all().associate { it.id to it.at })
    }

    @Test fun an_app_is_matched_by_its_exact_name_or_package_only() {
        val apps = listOf(InstalledApp("Spotify", "com.spotify.music"), InstalledApp("Maps", "a.maps"), InstalledApp("Maps", "b.maps"))
        assertEquals(listOf("com.spotify.music"), matchApps(" spotify ", apps).map { it.packageName })
        assertEquals(listOf("b.maps"), matchApps("b.maps", apps).map { it.packageName })
        assertEquals(2, matchApps("Maps", apps).size)
        assertEquals(0, matchApps("Spot", apps).size)
    }
}
