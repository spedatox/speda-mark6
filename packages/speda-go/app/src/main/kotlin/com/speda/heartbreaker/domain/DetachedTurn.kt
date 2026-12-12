// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.domain

import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put

/**
 * A turn the owner sent that has not yet been seen to finish.
 *
 * The agent's work never lives on the phone: the backend runs the turn in its
 * coordinator and the SSE stream is only a window onto it. Only an explicit
 * Stop (POST /chat/cancel) ends the work. Leaving the chat, backgrounding the app
 * or Android killing the process just closes the window. This record is what
 * reopens it: it is written when the turn is sent, gets its session id from the
 * first `start` event, and is cleared only when the backend reports the turn
 * over (a `done`/`error` frame, or it is no longer active and the transcript
 * was reloaded) or the owner stops it.
 */
data class PendingTurn(
    val requestId: String,
    val agentId: String,
    val apiBase: String,
    /** Null until the backend assigns one. A turn sent from a new chat has no
     *  session until its first `start` event. */
    val sessionId: Int? = null,
) {
    fun encode(): JsonObject = buildJsonObject {
        put("request_id", requestId)
        put("agent_id", agentId)
        put("api_base", apiBase)
        sessionId?.let { put("session_id", it) }
    }

    /** Is this record for the uplink and agent now in view? A record from
     *  another backend must never be attached with this one's key. */
    fun belongsTo(config: AppConfig) = agentId == config.agentId && apiBase == config.apiBase

    companion object {
        fun decode(o: JsonObject): PendingTurn? {
            val requestId = o["request_id"]?.jsonPrimitive?.contentOrNull?.takeIf { it.isNotBlank() } ?: return null
            val agentId = o["agent_id"]?.jsonPrimitive?.contentOrNull ?: return null
            val apiBase = o["api_base"]?.jsonPrimitive?.contentOrNull ?: return null
            return PendingTurn(requestId, agentId, apiBase, o["session_id"]?.jsonPrimitive?.intOrNull?.takeIf { it > 0 })
        }
    }
}

/** Decisions about a turn whose local stream ended without a terminal frame. */
object TurnDetach {

    /**
     * Should a dropped stream be PARKED (the bubble keeps "working in the
     * background", the answer is fetched on return) rather than painted as a
     * failure?
     *
     * Yes whenever the app left the foreground at any point during the stream:
     * Android drops sockets, defers network and freezes cached processes, so
     * every reconnect attempt made while away fails for reasons that say
     * nothing about the turn. The same failure seen in the foreground with no
     * absence in between is still reported as before.
     */
    fun shouldPark(
        hasRequestId: Boolean,
        userStopped: Boolean,
        foreground: Boolean,
        leftForegroundDuringStream: Boolean,
    ): Boolean = hasRequestId && !userStopped && (!foreground || leftForegroundDuringStream)

    /** What the backend says about a parked turn, once it can be asked. */
    sealed interface Status {
        /** Still running: re-attach and keep streaming. */
        data class Running(val sessionId: Int) : Status
        /** Finished while away: its answer is in the session's transcript. */
        data class Finished(val sessionId: Int) : Status
        /** The backend has no such turn (never admitted). Offer a resend. */
        data object Unknown : Status
        /** The backend could not be reached. Ask again later; never give up
         *  on a turn because the phone was offline. */
        data object Unreachable : Status
    }

    /**
     * Classify a parked turn from what the backend returned.
     * [activeSessionId] is the session the backend lists it as running in, or
     * null if it is not active. [knownSessionId] is the session it was last seen
     * in, or the one `attach` reports. [unreachable] wins over everything: no
     * answer is not a finished answer.
     */
    fun classify(unreachable: Boolean, activeSessionId: Int?, knownSessionId: Int?): Status = when {
        unreachable -> Status.Unreachable
        activeSessionId != null && activeSessionId > 0 -> Status.Running(activeSessionId)
        knownSessionId != null && knownSessionId > 0 -> Status.Finished(knownSessionId)
        else -> Status.Unknown
    }
}
