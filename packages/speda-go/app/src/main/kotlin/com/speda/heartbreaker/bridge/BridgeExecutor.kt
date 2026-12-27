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
import kotlinx.serialization.json.jsonPrimitive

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
 * An outbound action: something sent as the owner. The executor never runs one
 * without the owner's press on this phone (BRIDGE_DESIGN §7). There is no setting,
 * argument or server flag that skips it.
 */
interface ConfirmedTool : DeviceTool {
    /** Put the exact effect to the owner. Null once they are being asked; otherwise why it cannot be done. */
    suspend fun ask(operationId: String, arguments: JsonObject, deadline: Double): JsonObject?
    /** Take the question away. [failedAfterApproval]: the owner said yes but nothing was sent, so tell them. */
    suspend fun close(operationId: String, arguments: JsonObject, failedAfterApproval: Boolean = false)
}

/**
 * Runs bridge commands at most once (BRIDGE_DESIGN §5).
 *
 * Claim on the server, journal `claimed`, journal `started`, run, journal the
 * result with its sequence, then send it until acknowledged. Only one pass runs
 * at a time, whether a push, the foreground long-poll or the recovery worker
 * started it. A pass is never cancelled between `started` and `finished`.
 * A [ConfirmedTool] does not hold a pass while the owner decides: the pass moves on
 * and [decide] finishes the command when they press.
 */
class BridgeExecutor(
    private val journal: BridgeJournal,
    private val tools: Map<String, DeviceTool>,
    private val now: () -> Double = { System.currentTimeMillis() / 1000.0 },
) {
    private val lock = Mutex()
    /** Guards questions to the owner. Taken inside a pass, never the other way round. */
    private val decisions = Mutex()
    private val sending = Mutex()
    private val asked = mutableSetOf<String>()
    /** The approved command being run by [decide], which recovery must not mistake for a crashed one. */
    @Volatile private var approved: String? = null

    /** Process queued commands until none remain. [waitSeconds] long-polls the first fetch. */
    suspend fun runOnce(transport: BridgeTransport, waitSeconds: Int = 0): Int = lock.withLock {
        journal.recover(setOfNotNull(approved))
        restoreConfirmations()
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
    suspend fun flush(transport: BridgeTransport): Unit = sending.withLock {
        for (entry in journal.outbox()) {
            val sequence = requireNotNull(entry.sequence)
            try {
                journal.acknowledge(transport.report(journal.envelope(entry)))
            } catch (error: BridgeHttpError) {
                // A gap or duplicate: ask how far the server got. If it already holds
                // this sequence the result was delivered earlier; otherwise stop here
                // and keep the envelope for the next pass.
                if (error.status != 409) return@withLock
                val acknowledged = transport.acknowledgedSequence()
                journal.acknowledge(acknowledged)
                if (acknowledged < sequence) return@withLock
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
            journal.finished(command.operationId, if (tool != null) notGranted(command.tool)
                else BridgeJournal.outcome("denied", "unsupported_tool", "This version of SPEDA Go cannot run ${command.tool}."))
            flush(transport)
            return true
        }
        if (tool is ConfirmedTool) {
            decisions.withLock { ask(tool, command.operationId, command.arguments, command.deadline) }
            flush(transport)
            return true
        }
        journal.started(command.operationId)
        // From here the result must be recorded even if the caller is cancelled:
        // a started command with no recorded outcome would later read as unknown.
        val result = withContext(NonCancellable) { perform(tool, command.arguments, command.deadline) }
        journal.finished(command.operationId, result)
        flush(transport)
        return true
    }

    private suspend fun perform(tool: DeviceTool, arguments: JsonObject, deadline: Double): JsonObject {
        val budget = ((deadline - now()) * 1000).toLong()
        return try {
            if (budget <= 0) BridgeJournal.outcome("timeout", "deadline_passed", "The deadline passed before the phone could run it.")
            else withTimeoutOrNull(budget) { tool.run(arguments) }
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

    /** Ask the owner. Journalled first, so a press always finds the command. */
    private suspend fun ask(tool: ConfirmedTool, id: String, arguments: JsonObject, deadline: Double) {
        journal.confirming(id)
        val refusal = try {
            if (now() >= deadline) notConfirmed() else tool.ask(id, arguments, deadline)
        } catch (error: CancellationException) {
            throw error
        } catch (error: Exception) {
            BridgeJournal.outcome("failed", "tool_error", "${error::class.simpleName}: ${error.message.orEmpty().take(200)}")
        }
        if (refusal == null) { asked += id; return }
        tool.close(id, arguments)
        journal.finished(id, refusal)
    }

    /**
     * Settle questions that ran out of time, and ask again those a restart took off
     * the screen. Nothing was sent for any of them.
     */
    suspend fun restoreConfirmations() = decisions.withLock {
        for (entry in journal.entries.filter { it.state == BridgeJournal.STATE_CONFIRMING }) {
            val tool = tools[entry.tool] as? ConfirmedTool
            when {
                now() >= entry.deadline -> { tool?.close(entry.operationId, entry.arguments); journal.finished(entry.operationId, notConfirmed()) }
                entry.operationId in asked -> Unit
                tool == null || !tool.granted() -> journal.finished(entry.operationId, notGranted(entry.tool))
                else -> ask(tool, entry.operationId, entry.arguments, entry.deadline)
            }
        }
    }

    /**
     * The owner's answer on this phone. Returns the recorded result, or null when the
     * command was already settled, so a second press does nothing.
     */
    suspend fun decide(operationId: String, approve: Boolean): JsonObject? = withContext(NonCancellable) {
        decisions.withLock {
            val entry = journal.entry(operationId)?.takeIf { it.state == BridgeJournal.STATE_CONFIRMING } ?: return@withLock null
            val tool = tools[entry.tool] as? ConfirmedTool
            val result = when {
                now() >= entry.deadline -> notConfirmed()
                !approve -> BridgeJournal.outcome("denied", "owner_declined", "The owner declined on the phone. Nothing was sent.")
                tool == null || !tool.granted() -> notGranted(entry.tool)
                else -> {
                    approved = operationId
                    journal.started(operationId)
                    perform(tool, entry.arguments, entry.deadline)
                }
            }
            journal.finished(operationId, result)
            approved = null
            asked -= operationId
            tool?.close(operationId, entry.arguments,
                // An unknown outcome may have been sent; the settings page asks the owner to check it.
                failedAfterApproval = approve && result["status"]?.jsonPrimitive?.content !in setOf("ok", "unknown"))
            result
        }
    }

    private fun notConfirmed() = BridgeJournal.outcome("timeout", "not_confirmed",
        "The owner did not answer on the phone in time. Nothing was sent.")

    private fun notGranted(tool: String) = BridgeJournal.outcome("denied", "permission_missing",
        "The phone has not granted what $tool needs.")

    /** The manifest capabilities this build can offer right now. */
    fun capabilities(): Map<String, Boolean> = tools.values.associate { it.capability to it.granted() }
}
