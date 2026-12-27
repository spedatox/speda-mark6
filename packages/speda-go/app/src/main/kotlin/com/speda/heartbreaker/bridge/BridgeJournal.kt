// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.bridge

import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import java.util.UUID

/** Where the journal's bytes live. Android uses an fsync'd AtomicFile; tests use memory. */
interface JournalStore {
    fun read(): String?
    fun write(text: String)
}

@Serializable
data class JournalEntry(
    val operationId: String,
    val fingerprint: String,
    val executor: String,
    val tool: String,
    val arguments: JsonObject,
    val deadline: Double,
    /** claimed → [confirming →] started → finished. Nothing runs before `started` is on disk. */
    val state: String,
    val result: JsonObject? = null,
    val sequence: Long? = null,
    val eventId: String? = null,
    val acked: Boolean = false,
)

@Serializable
data class JournalState(val nextSequence: Long = 1, val entries: List<JournalEntry> = emptyList())

/**
 * The phone's pre-effect record (BRIDGE_DESIGN §5.3).
 *
 * Every transition is written to disk before the step it guards: `started`
 * before the tool runs, and `finished` with its sequence number before the
 * envelope is sent. After a process death, a `claimed` command provably did
 * not run, and a `started` one may have, so it is reported as unknown and never
 * run again. `confirming` waits for the owner's press, so it also provably did not
 * run, and it outlives the process: the owner may answer after a restart.
 * Safe to call from a pass and an approval at once. Sequence numbers are assigned here, contiguously, because the
 * server's inbox rejects gaps.
 */
class BridgeJournal(private val store: JournalStore) {

    private val json = Json { ignoreUnknownKeys = true; encodeDefaults = true }
    private var state: JournalState = store.read()?.let {
        runCatching { json.decodeFromString(JournalState.serializer(), it) }.getOrNull()
    } ?: JournalState()

    val entries: List<JournalEntry> get() = state.entries

    @Synchronized
    fun entry(operationId: String) = state.entries.firstOrNull { it.operationId == operationId }

    @Synchronized
    fun claimed(command: ClaimedCommand) {
        if (entry(command.operationId) != null) return
        save(state.copy(entries = state.entries + JournalEntry(command.operationId, command.fingerprint,
            command.executor, command.tool, command.arguments, command.deadline, STATE_CLAIMED)))
    }

    /** The owner is being asked. Repeatable, because a restart asks again. */
    @Synchronized
    fun confirming(operationId: String) = update(operationId) {
        require(it.state == STATE_CLAIMED || it.state == STATE_CONFIRMING) { "Only a claimed command can be confirmed (was ${it.state})" }
        it.copy(state = STATE_CONFIRMING)
    }

    @Synchronized
    fun started(operationId: String) = update(operationId) {
        require(it.state == STATE_CLAIMED || it.state == STATE_CONFIRMING) { "Only a claimed command can start (was ${it.state})" }
        it.copy(state = STATE_STARTED)
    }

    /** Record the outcome with the next contiguous sequence. Idempotent per operation. */
    @Synchronized
    fun finished(operationId: String, result: JsonObject) {
        val current = entry(operationId) ?: error("Unknown operation $operationId")
        if (current.state == STATE_FINISHED) return
        val sequence = state.nextSequence
        save(state.copy(nextSequence = sequence + 1, entries = state.entries.map {
            if (it.operationId != operationId) it
            else it.copy(state = STATE_FINISHED, result = result, sequence = sequence,
                eventId = UUID.randomUUID().toString().replace("-", ""))
        }))
    }

    /** Settle anything a process death interrupted, except what is [running] right now. Never re-runs a command. */
    @Synchronized
    fun recover(running: Set<String> = emptySet()) {
        for (entry in state.entries) {
            if (entry.operationId in running) continue
            when (entry.state) {
                STATE_CLAIMED -> finished(entry.operationId, outcome("cancelled", "interrupted_before_start",
                    "The phone took the command but stopped before running it. Nothing ran."))
                STATE_STARTED -> finished(entry.operationId, outcome("unknown", "interrupted",
                    "The phone stopped while running the command. It may or may not have taken effect."))
            }
        }
    }

    /** Finished, unacknowledged envelopes in sequence order: the server needs them contiguous. */
    @Synchronized
    fun outbox(): List<JournalEntry> =
        state.entries.filter { it.state == STATE_FINISHED && !it.acked }.sortedBy { it.sequence }

    /** The server has everything up to and including [sequence]. */
    @Synchronized
    fun acknowledge(sequence: Long) {
        val acked = state.entries.map {
            if (it.state == STATE_FINISHED && !it.acked && (it.sequence ?: Long.MAX_VALUE) <= sequence) it.copy(acked = true) else it
        }
        // Keep the recent acknowledged history for diagnosis; drop the rest.
        val keep = acked.filter { !it.acked } + acked.filter { it.acked }.takeLast(KEEP_ACKED)
        save(state.copy(entries = acked.filter { it in keep }))
    }

    fun envelope(entry: JournalEntry): JsonObject {
        val result = requireNotNull(entry.result)
        return buildJsonObject {
            put("schema_version", 1)
            put("executor", entry.executor)
            put("event_id", requireNotNull(entry.eventId))
            put("sequence", requireNotNull(entry.sequence))
            put("operation_id", entry.operationId)
            put("fingerprint", entry.fingerprint)
            put("state_version", 1)
            put("result", result)
            put("result_hash", BridgeProtocol.digest(result))
        }
    }

    private fun update(operationId: String, change: (JournalEntry) -> JournalEntry) {
        require(entry(operationId) != null) { "Unknown operation $operationId" }
        save(state.copy(entries = state.entries.map { if (it.operationId == operationId) change(it) else it }))
    }

    private fun save(next: JournalState) {
        store.write(json.encodeToString(JournalState.serializer(), next))
        state = next
    }

    companion object {
        const val STATE_CLAIMED = "claimed"
        const val STATE_CONFIRMING = "confirming"
        const val STATE_STARTED = "started"
        const val STATE_FINISHED = "finished"
        private const val KEEP_ACKED = 50

        /** Eight hex characters: short enough for an agent to repeat back. */
        fun shortId(): String = java.util.UUID.randomUUID().toString().take(8)

        fun outcome(status: String, code: String? = null, message: String? = null): JsonObject = buildJsonObject {
            put("status", status)
            code?.let { put("code", JsonPrimitive(it)) }
            message?.let { put("message", JsonPrimitive(it)) }
        }
    }
}
