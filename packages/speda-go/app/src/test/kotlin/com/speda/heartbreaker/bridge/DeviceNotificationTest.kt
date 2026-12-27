// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.bridge

import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.async
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.runTest
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.time.ZoneId

class DeviceNotificationTest {

    private val whatsapp = InstalledApp("WhatsApp", "com.whatsapp")
    private val ali = PhoneNotice("aaaaaaaaaaaa", whatsapp, "Ali", "Geliyor musun?", 1_766_800_000_000,
        listOf(NoticeMessage("Ali", "Geliyor musun?", 1_766_800_000_000)), canReply = true)

    private inner class FakeInbox(var notices: List<PhoneNotice>? = listOf(ali)) : Inbox {
        val sent = mutableListOf<Pair<String, String>>()
        val held = mutableSetOf<String>()
        var ready = true
        var gate: CompletableDeferred<Unit>? = null
        override fun ready() = ready
        override fun apps() = listOf(whatsapp)
        override suspend fun read() = notices
        override suspend fun hold(id: String) = notices?.firstOrNull { it.id == id }?.also { held += id }
        override suspend fun reply(id: String, message: String): Boolean {
            gate?.await()
            if (id !in held && notices.orEmpty().none { it.id == id }) return false
            sent += id to message
            return true
        }
        override fun release(id: String) { held -= id }
    }

    private class FakeDesk : ConfirmDesk {
        val shown = mutableListOf<Confirmation>()
        val closed = mutableListOf<Pair<String, Boolean>>()
        override fun ready() = true
        override suspend fun show(request: Confirmation) { shown += request }
        override suspend fun close(operationId: String, failedAfterApproval: Boolean) { closed += operationId to failedAfterApproval }
    }

    /** Hands out one reply command, then nothing, under the real claim and sequence rules. */
    private class ReplyServer(private val inner: FakeServer) : BridgeTransport by inner {
        override suspend fun claim(operationId: String) = inner.claim(operationId).copy(tool = "device_notification_reply",
            arguments = buildJsonObject { put("notification", "aaaaaaaaaaaa"); put("message", "Yoldayım") })
    }

    private class Clock(var now: Double = 1_000.0)

    private fun phone(store: MemoryStore, inbox: Inbox, desk: ConfirmDesk, clock: Clock = Clock()): BridgeExecutor {
        val tools = listOf(DeviceNotificationReplyTool(inbox, desk), FakeTool()).associateBy { it.name }
        return BridgeExecutor(BridgeJournal(store), tools) { clock.now }
    }

    private fun result(server: FakeServer, index: Int = 0) = server.reports[index]["result"]!!.jsonObject
    private fun JsonObject.field(name: String) = this[name]?.jsonPrimitive?.content

    @Test
    fun nothingIsSentUntilTheOwnerPressesSendAndOnlyOnce() = runTest {
        val inner = FakeServer().apply { queue += "a" }
        val server = ReplyServer(inner)
        val inbox = FakeInbox(); val desk = FakeDesk()
        val executor = phone(MemoryStore(), inbox, desk)
        repeat(3) { executor.runOnce(server) }
        assertTrue(inbox.sent.isEmpty() && inner.reports.isEmpty())
        // The owner sees the exact person, app and message, once.
        assertEquals(listOf(Confirmation("a", "Ali", "WhatsApp", "Yoldayım", 1_060.0)), desk.shown)

        assertEquals("ok", executor.decide("a", true)!!.field("status"))
        assertNull(executor.decide("a", true))
        assertNull(executor.decide("a", false))
        executor.flush(server)
        assertEquals(listOf("aaaaaaaaaaaa" to "Yoldayım"), inbox.sent)
        assertEquals("handed_to_app", result(inner).field("delivered"))
        assertEquals(listOf("a" to false), desk.closed)
        assertEquals(1, inner.reports.size)
    }

    @Test
    fun decliningOrNotAnsweringIsADefiniteNoSend() = runTest {
        for ((late, code) in listOf(false to "owner_declined", true to "not_confirmed")) {
            val inner = FakeServer().apply { queue += "a" }
            val inbox = FakeInbox(); val clock = Clock()
            val executor = phone(MemoryStore(), inbox, FakeDesk(), clock)
            executor.runOnce(ReplyServer(inner))
            if (late) clock.now = 1_061.0
            // Pressing Send after the deadline sends nothing either.
            executor.decide("a", approve = late)
            executor.flush(ReplyServer(inner))
            assertEquals(code, result(inner).field("code"))
            assertTrue(inbox.sent.isEmpty())
        }
    }

    @Test
    fun anExpiredQuestionIsSettledByTheNextPass() = runTest {
        val inner = FakeServer().apply { queue += "a" }
        val clock = Clock(); val desk = FakeDesk()
        val executor = phone(MemoryStore(), FakeInbox(), desk, clock)
        executor.runOnce(ReplyServer(inner))
        clock.now = 1_060.0
        executor.runOnce(ReplyServer(inner))
        assertEquals("not_confirmed", result(inner).field("code"))
        assertEquals(listOf("a" to false), desk.closed)
    }

    @Test
    fun aRestartAsksAgainInsteadOfSendingOrGivingUp() = runTest {
        val store = MemoryStore()
        val inner = FakeServer().apply { queue += "a" }
        val inbox = FakeInbox(); val desk = FakeDesk()
        phone(store, inbox, desk).runOnce(ReplyServer(inner))
        val restarted = phone(store, inbox, desk)
        restarted.runOnce(ReplyServer(inner))
        assertEquals(2, desk.shown.size)
        assertTrue(inbox.sent.isEmpty() && inner.reports.isEmpty())
        // The first press may also arrive before any pass has run.
        assertEquals("ok", phone(store, inbox, desk).decide("a", true)!!.field("status"))
        assertEquals(1, inbox.sent.size)
    }

    @Test
    fun otherToolsKeepWorkingWhileTheOwnerDecides() = runTest {
        val inner = FakeServer().apply { queue += listOf("a", "b") }
        val server = object : BridgeTransport by inner {
            override suspend fun claim(operationId: String) =
                if (operationId == "a") ReplyServer(inner).claim(operationId) else inner.claim(operationId)
        }
        phone(MemoryStore(), FakeInbox(), FakeDesk()).runOnce(server)
        assertEquals(listOf("b"), inner.reports.map { it["operation_id"]!!.jsonPrimitive.content })
    }

    @Test
    fun aPassDuringTheSendDoesNotCallItInterrupted() = runTest {
        val inner = FakeServer().apply { queue += "a" }
        val inbox = FakeInbox().apply { gate = CompletableDeferred() }
        val store = MemoryStore()
        val journal = BridgeJournal(store)
        val executor = BridgeExecutor(journal, listOf(DeviceNotificationReplyTool(inbox, FakeDesk())).associateBy { it.name }) { 1_000.0 }
        executor.runOnce(ReplyServer(inner))
        val press = async { executor.decide("a", true) }
        runCurrent()
        assertEquals(BridgeJournal.STATE_STARTED, BridgeJournal(store).entry("a")?.state)
        val pass = async { executor.runOnce(ReplyServer(inner)) }
        runCurrent()
        inbox.gate!!.complete(Unit)
        press.await(); pass.await()
        assertEquals("ok", journal.entry("a")!!.result!!.field("status"))
    }

    @Test
    fun aConversationThatChangedOrLostAccessIsNeverRepliedTo() = runTest {
        assertNotEquals(noticeId("0|com.whatsapp|1|null|10", "ali"), noticeId("0|com.whatsapp|1|null|10", "veli"))
        // Gone before asking: the owner is not bothered.
        val gone = FakeServer().apply { queue += "a" }; val desk = FakeDesk()
        phone(MemoryStore(), FakeInbox(emptyList()), desk).runOnce(ReplyServer(gone))
        assertEquals("notification_gone", result(gone).field("code"))
        assertTrue(desk.shown.isEmpty())
        // Access withdrawn between asking and pressing: nothing is sent, and the owner is told.
        val inbox = FakeInbox(); val asked = FakeDesk()
        val executor = phone(MemoryStore(), inbox, asked)
        executor.runOnce(ReplyServer(FakeServer().apply { queue += "a" }))
        inbox.ready = false
        assertEquals("permission_missing", executor.decide("a", true)!!.field("code"))
        assertTrue(inbox.sent.isEmpty())
        assertEquals(listOf("a" to true), asked.closed)
    }

    @Test
    fun readingListsChosenAppsAndStaysWithinItsBudget() = runTest {
        val tool = DeviceNotificationsTool(FakeInbox()) { ZoneId.of("Europe/Istanbul") }
        val one = tool.run(JsonObject(emptyMap()))
        val item = one["notifications"]!!.jsonArray.single().jsonObject
        assertEquals("Ali", item.field("title"))
        assertNull(item["text"])
        assertEquals("Geliyor musun?", item["messages"]!!.jsonArray.single().jsonObject.field("text"))
        BridgeProtocol.digest(one)   // Integers only, so the server can recompute the hash.
        assertEquals("app_not_allowed", tool.run(buildJsonObject { put("app", "Bank") }).field("code"))
        assertEquals("reader_not_connected", DeviceNotificationsTool(FakeInbox(null)).run(JsonObject(emptyMap())).field("code"))

        val long = List(40) { ali.copy(messages = emptyList(), text = "😀".repeat(2_000)) }
        val many = DeviceNotificationsTool(FakeInbox(long)).run(buildJsonObject { put("limit", 50) })
        val shown = many["notifications"]!!.jsonArray
        assertTrue(shown.isNotEmpty() && many.toString().length < 16_000)
        assertEquals(40 - shown.size, many.field("not_shown")!!.toInt())
        assertEquals("😀".repeat(600) + "…", shown.first().jsonObject.field("text"))
    }
}
