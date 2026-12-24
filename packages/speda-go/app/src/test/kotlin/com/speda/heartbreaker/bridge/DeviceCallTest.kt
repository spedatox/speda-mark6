// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.bridge

import kotlinx.coroutines.test.currentTime
import kotlinx.coroutines.test.runTest
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File
import java.io.IOException

class DeviceCallTest {

    private class Desk(vararg ends: CallEnd) : CallDesk {
        val rung = mutableListOf<AgentCall>()
        private val script = ArrayDeque(ends.toList())
        override fun ready() = true
        override suspend fun ring(call: AgentCall): CallEnd {
            assertTrue("the recording must be on the phone before it rings", call.recording.exists())
            rung += call
            return script.removeFirst()
        }
    }

    private fun recording() = File.createTempFile("agent_call", ".mp3")

    private fun command(urgency: String = "important", before: Long = 1_000) = buildJsonObject {
        put("call_id", "a".repeat(32)); put("caller", "ORION"); put("number", "+12025550106")
        put("urgency", urgency); put("ring_before", before)
    }

    private fun JsonObject.str(key: String) = this[key]?.jsonPrimitive?.content

    @Test fun an_answered_call_reports_what_the_owner_did() = runTest {
        val desk = Desk(CallEnd("answered", seconds = 14, heardAll = true, keys = "1"))
        val file = recording()
        val result = DeviceCallTool(desk, { 900 }) { file }.run(command())
        assertEquals("ORION" to "+12025550106", desk.rung.single().let { it.caller to it.number })
        assertEquals(listOf("ok", "answered", "true", "1", "14"), listOf("status", "outcome", "heard_all", "keys", "seconds").map { result.str(it) })
        assertFalse("the recording is not kept", file.exists())
    }

    @Test fun only_a_missed_critical_call_rings_twice() = runTest {
        val critical = Desk(CallEnd("missed"), CallEnd("answered"))
        val result = DeviceCallTool(critical, { 0 }) { recording() }.run(command("critical"))
        assertEquals("answered" to "2", result.str("outcome") to result.str("rings"))
        assertEquals(15_000L, currentTime)
        for ((urgency, first) in listOf("important" to "missed", "critical" to "declined", "critical" to "busy")) {
            val once = Desk(CallEnd(first))
            val end = DeviceCallTool(once, { 0 }) { recording() }.run(command(urgency))
            assertEquals(first to 1, end.str("outcome") to once.rung.size)
            assertNull(end.str("heard_all"))
        }
    }

    @Test fun a_late_call_or_one_without_its_message_never_rings() = runTest {
        val desk = Desk()
        assertEquals("too_late", DeviceCallTool(desk, { 1_001 }) { recording() }.run(command()).str("code"))
        assertEquals("recording_unavailable",
            DeviceCallTool(desk, { 0 }) { throw BridgeHttpError(404, null, "gone") }.run(command()).str("code"))
        var tries = 0
        assertEquals("recording_unavailable",
            DeviceCallTool(desk, { 0 }) { tries++; throw IOException("offline") }.run(command()).str("code"))
        assertEquals(3, tries)
        assertEquals("bad_arguments", DeviceCallTool(desk, { 0 }) { recording() }.run(JsonObject(emptyMap())).str("code"))
        assertTrue(desk.rung.isEmpty())
    }

    @Test fun a_call_android_did_not_show_is_a_failure_not_a_missed_call() = runTest {
        val result = DeviceCallTool(Desk(CallEnd("not_shown")), { 0 }) { recording() }.run(command())
        assertEquals("failed" to "not_shown", result.str("status") to result.str("code"))
    }
}
