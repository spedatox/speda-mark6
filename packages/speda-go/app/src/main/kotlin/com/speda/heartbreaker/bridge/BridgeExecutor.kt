// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.bridge

import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import kotlinx.serialization.json.JsonObject

/** One capability the agent can use on this phone. */
interface DeviceTool {
    /** The server catalogue's tool name, e.g. `device_status`. */
    val name: String
    /** The manifest key that offers it, e.g. `device.status`. */
    val capability: String
    /**
     * True when running it changes something outside the phone's own reading of
     * itself. An effect that throws after it started is reported as unknown, never
     * as failed, because it may already have happened.
     */
    val effect: Boolean
    /** Whether the permissions and settings it needs are granted right now. */
    fun granted(): Boolean
    suspend fun run(arguments: JsonObject): JsonObject
}

/**
 * Runs bridge commands at most once (BRIDGE_DESIGN §5).
 *
 * Claim on the server, journal `claimed`, journal `started`, run, journal the
 * result with its sequence, then send it until acknowledged. Only one pass runs
 * at a time, whether a push, the foreground long-poll or the recovery worker
 * started it. A pass is never cancelled between `started` and `finished`.
 */
class BridgeExecutor(
    private val journal: BridgeJournal,
    private val tools: Map<String, DeviceTool>,
    private val now: () -> Double = { System.currentTimeMillis() / 1000.0 },
) {
    private val lock = Mutex()

    /** Process queued commands until none remain. [waitSeconds] long-polls the first fetch. */
    suspend fun runOnce(transport: BridgeTransport, waitSeconds: Int = 0): Int = lock.withLock {
        journal.recover()
        flush(transport)
        var handled = 0
        var wait = waitSeconds
        while (true) {
            val queued = transport.commands(wait)
            wait = 0
            if (queued.isEmpty()) break
            for (command in queued) {
                if (journal.entry(command.operationId) != null) continue
                if (execute(transport, command)) handled++
            }
        }
        handled
    }

    /** Send unacknowledged results in order; stop at the first that does not go through. */
    suspend fun flush(transport: BridgeTransport) {
        for (entry in journal.outbox()) {
            val sequence = requireNotNull(entry.sequence)
            try {
                journal.acknowledge(transport.report(journal.envelope(entry)))
            } catch (error: BridgeHttpError) {
                // A gap or duplicate: ask how far the server got. If it already holds
                // this sequence the result was delivered earlier; otherwise stop here
                // and keep the envelope for the next pass.
                if (error.status != 409) return
                val acknowledged = transport.acknowledgedSequence()
                journal.acknowledge(acknowledged)
                if (acknowledged < sequence) return
            }
        }
    }

    private suspend fun execute(transport: BridgeTransport, queued: QueuedCommand): Boolean {
        val command = try {
            transport.claim(queued.operationId)
        } catch (error: BridgeHttpError) {
            // Expired, withdrawn, disabled or taken: the server settles it, nothing ran.
            if (error.status == 409 || error.status == 404) return false
            throw error
        }
        journal.claimed(command)
        val tool = tools[command.tool]
        if (tool == null || !tool.granted()) {
            journal.finished(command.operationId, BridgeJournal.outcome("denied",
                if (tool == null) "unsupported_tool" else "permission_missing",
                if (tool == null) "This version of SPEDA Go cannot run ${command.tool}."
                else "The phone has not granted what ${command.tool} needs."))
            flush(transport)
            return true
        }
        journal.started(command.operationId)
        // From here the result must be recorded even if the caller is cancelled:
        // a started command with no recorded outcome would later read as unknown.
        val result = withContext(NonCancellable) {
            val budget = ((command.deadline - now()) * 1000).toLong()
            try {
                if (budget <= 0) BridgeJournal.outcome("timeout", "deadline_passed", "The deadline passed before the phone could run it.")
                else withTimeoutOrNull(budget) { tool.run(command.arguments) }
                    ?: BridgeJournal.outcome(if (tool.effect) "unknown" else "timeout", "deadline_passed",
                        if (tool.effect) "The phone ran out of time mid-action; it may or may not have taken effect."
                        else "The phone could not finish reading in time.")
            } catch (error: CancellationException) {
                throw error
            } catch (error: Exception) {
                BridgeJournal.outcome(if (tool.effect) "unknown" else "failed", "tool_error",
                    "${error::class.simpleName}: ${error.message.orEmpty().take(200)}")
            }
        }
        journal.finished(command.operationId, result)
        flush(transport)
        return true
    }

    /** The manifest capabilities this build can offer right now. */
    fun capabilities(): Map<String, Boolean> = tools.values.associate { it.capability to it.granted() }
}
