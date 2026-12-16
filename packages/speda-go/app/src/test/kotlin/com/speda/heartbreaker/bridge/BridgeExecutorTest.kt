// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.bridge

import kotlinx.coroutines.test.runTest
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.long
import kotlinx.serialization.json.put
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.IOException

class MemoryStore : JournalStore {
    var text: String? = null
    var writes = 0
    override fun read() = text
    override fun write(text: String) { this.text = text; writes++ }
}

/** A server double with the claim and inbox rules the real one enforces. */
class FakeServer(private val now: Double = 1_000.0) : BridgeTransport {
    val queue = mutableListOf<String>()
    val claimed = mutableSetOf<String>()
    val reports = mutableListOf<JsonObject>()
    var cursor = 0L
    var failReports = 0
    var deadline = now + 60

    override suspend fun commands(waitSeconds: Int) =
        queue.filter { it !in claimed }.map { QueuedCommand(it, "device_status", deadline) }

    override suspend fun claim(operationId: String): ClaimedCommand {
        if (operationId in claimed || operationId !in queue) throw BridgeHttpError(409, "not_claimable", "taken")
        claimed += operationId
        return ClaimedCommand(operationId, "fp-$operationId", "speda-go:e", "device_status", JsonObject(emptyMap()), deadline)
    }

    override suspend fun report(envelope: JsonObject): Long {
        if (failReports > 0) { failReports--; throw IOException("offline") }
        val sequence = envelope["sequence"]!!.jsonPrimitive.long
        val result = envelope["result"]!!.jsonObject
        assertEquals(BridgeProtocol.digest(result), envelope["result_hash"]!!.jsonPrimitive.content)
        if (sequence <= cursor) return cursor
        if (sequence != cursor + 1) throw BridgeHttpError(409, "rejected_event", "Non-contiguous event sequence")
        cursor = sequence
        reports += envelope
        return cursor
    }

    override suspend fun acknowledgedSequence() = cursor
    override suspend fun publishManifest(version: Int, capabilities: JsonObject, appVersion: String) = Unit
}

class FakeTool(
    override val effect: Boolean = false,
    var granted: Boolean = true,
    var failure: Exception? = null,
) : DeviceTool {
    override val name = "device_status"
    override val capability = "device.status"
    var runs = 0
    override fun granted() = granted
    override suspend fun run(arguments: JsonObject): JsonObject {
        runs++
        failure?.let { throw it }
        return buildJsonObject { put("status", "ok"); put("battery", 81) }
    }
}

class BridgeExecutorTest {

    private fun executor(store: MemoryStore, tool: FakeTool, now: Double = 1_000.0) =
        BridgeExecutor(BridgeJournal(store), mapOf(tool.name to tool)) { now }

    private fun status(server: FakeServer, index: Int) =
        server.reports[index]["result"]!!.jsonObject["status"]!!.jsonPrimitive.content

    @Test
    fun claimsRunsOnceAndReportsWithContiguousSequences() = runTest {
        val server = FakeServer().apply { queue += listOf("a", "b") }
        val tool = FakeTool()
        val store = MemoryStore()
        assertEquals(2, executor(store, tool).runOnce(server))
        assertEquals(2, tool.runs)
        assertEquals(listOf(1L, 2L), server.reports.map { it["sequence"]!!.jsonPrimitive.long })
        assertEquals("ok", status(server, 0))
        // A second pass finds nothing new and runs nothing again.
        assertEquals(0, executor(store, tool).runOnce(server))
        assertEquals(2, tool.runs)
    }

    @Test
    fun aCommandAnotherPassAlreadyClaimedIsSkipped() = runTest {
        val server = FakeServer().apply { queue += "a"; claimed += "a" }
        val tool = FakeTool()
        assertEquals(0, executor(MemoryStore(), tool).runOnce(server))
        assertEquals(0, tool.runs)
    }

    @Test
    fun deathAfterClaimIsADefiniteNoOpAndDeathAfterStartIsUnknown() = runTest {
        val store = MemoryStore()
        val journal = BridgeJournal(store)
        val command = { id: String -> ClaimedCommand(id, "fp-$id", "speda-go:e", "device_status", JsonObject(emptyMap()), 2_000.0) }
        journal.claimed(command("before"))
        journal.claimed(command("during"))
        journal.started("during")
        // The process dies here; a new process reads the same journal.
        val server = FakeServer().apply { cursor = 0 }
        val tool = FakeTool()
        executor(store, tool).runOnce(server)
        assertEquals(0, tool.runs)
        val outcomes = server.reports.associate {
            it["operation_id"]!!.jsonPrimitive.content to it["result"]!!.jsonObject["status"]!!.jsonPrimitive.content
        }
        assertEquals(mapOf("before" to "cancelled", "during" to "unknown"), outcomes)
    }

    @Test
    fun resultsSurviveAnOfflineServerAndAreSentInOrderLater() = runTest {
        val server = FakeServer().apply { queue += listOf("a", "b"); failReports = 10 }
        val store = MemoryStore()
        val tool = FakeTool()
        val failed = runCatching { executor(store, tool).runOnce(server) }
        assertTrue(failed.isFailure)
        assertTrue(server.reports.isEmpty())
        assertEquals(1, tool.runs)
        server.failReports = 0
        executor(store, tool).runOnce(server)
        // "a" is resent from the journal, not run again; "b" runs after it.
        assertEquals(listOf("a", "b"), server.reports.map { it["operation_id"]!!.jsonPrimitive.content })
        assertEquals(listOf(1L, 2L), server.reports.map { it["sequence"]!!.jsonPrimitive.long })
        assertEquals(2, tool.runs)
        assertTrue(BridgeJournal(store).outbox().isEmpty())
    }

    @Test
    fun aResultTheServerAlreadyHasIsAcknowledgedAfterResync() = runTest {
        val store = MemoryStore()
        val journal = BridgeJournal(store)
        journal.claimed(ClaimedCommand("a", "fp-a", "speda-go:e", "device_status", JsonObject(emptyMap()), 2_000.0))
        journal.started("a")
        journal.finished("a", buildJsonObject { put("status", "ok") })
        // The server stored it, but the acknowledgement was lost on the way back.
        val server = FakeServer().apply { cursor = 1 }
        BridgeExecutor(BridgeJournal(store), emptyMap()) { 1_000.0 }.flush(server)
        assertTrue(BridgeJournal(store).outbox().isEmpty())
        assertTrue(server.reports.isEmpty())
    }

    @Test
    fun anEffectThatThrowsIsUnknownButAReadThatThrowsFailed() = runTest {
        val read = FakeServer().apply { queue += "a" }
        executor(MemoryStore(), FakeTool(effect = false, failure = IllegalStateException("boom"))).runOnce(read)
        assertEquals("failed", status(read, 0))
        val effect = FakeServer().apply { queue += "a" }
        executor(MemoryStore(), FakeTool(effect = true, failure = IllegalStateException("boom"))).runOnce(effect)
        assertEquals("unknown", status(effect, 0))
    }

    @Test
    fun aMissingPermissionIsDeniedWithoutRunning() = runTest {
        val server = FakeServer().apply { queue += "a" }
        val tool = FakeTool(granted = false)
        executor(MemoryStore(), tool).runOnce(server)
        assertEquals(0, tool.runs)
        assertEquals("denied", status(server, 0))
        assertEquals("permission_missing", server.reports[0]["result"]!!.jsonObject["code"]!!.jsonPrimitive.content)
    }

    @Test
    fun aPassedDeadlineTimesOutWithoutRunning() = runTest {
        val server = FakeServer().apply { queue += "a"; deadline = 900.0 }
        val tool = FakeTool()
        executor(MemoryStore(), tool, now = 1_000.0).runOnce(server)
        assertEquals(0, tool.runs)
        assertEquals("timeout", status(server, 0))
    }

    @Test
    fun startedIsOnDiskBeforeTheToolRuns() = runTest {
        val store = MemoryStore()
        val server = FakeServer().apply { queue += "a" }
        var seen: String? = null
        val tool = object : DeviceTool {
            override val name = "device_status"
            override val capability = "device.status"
            override val effect = true
            override fun granted() = true
            override suspend fun run(arguments: JsonObject): JsonObject {
                seen = BridgeJournal(store).entry("a")?.state
                return buildJsonObject { put("status", "ok") }
            }
        }
        BridgeExecutor(BridgeJournal(store), mapOf(tool.name to tool)) { 1_000.0 }.runOnce(server)
        assertEquals(BridgeJournal.STATE_STARTED, seen)
        assertNull(BridgeJournal(store).outbox().firstOrNull())
        assertFalse(BridgeJournal(store).entries.isEmpty())
    }
}
