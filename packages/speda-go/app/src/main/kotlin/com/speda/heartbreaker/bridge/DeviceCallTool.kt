// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.bridge

import kotlinx.coroutines.delay
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.longOrNull
import kotlinx.serialization.json.put
import java.io.File
import java.io.IOException

/** `device_call`: an agent phones the owner and speaks its recorded message (BRIDGE_DESIGN §15). */
class DeviceCallTool(
    private val desk: CallDesk,
    private val now: () -> Long = { System.currentTimeMillis() / 1000 },
    /** Fetches the recording of the claimed call from the server. */
    private val recording: suspend (String) -> File,
) : DeviceTool {

    override val name = "device_call"
    override val capability = "device.call"
    override val effect = true

    override fun granted() = desk.ready()

    override suspend fun run(arguments: JsonObject): JsonObject {
        val id = arguments.text("call_id")
        val caller = arguments.text("caller")
        val number = arguments.text("number")
        val before = (arguments["ring_before"] as? JsonPrimitive)?.longOrNull
        if (id == null || caller == null || number == null || before == null) {
            return refused("bad_arguments", "A call needs an id, a caller, a number and a time limit.")
        }
        if (now() > before) return tooLate()
        val file = fetch(id) ?: return refused("recording_unavailable", "The phone could not download the message, so it did not ring.")
        try {
            if (now() > before) return tooLate()
            val call = AgentCall(id, arguments.text("agent").orEmpty(), caller, number, file)
            var end = desk.ring(call)
            var rings = 1
            // Two calls close together from one number also pass Do Not Disturb where the owner allows repeat callers.
            if (end.outcome == "missed" && arguments.text("urgency") == "critical") {
                delay(SECOND_TRY_MS)
                end = desk.ring(call)
                rings++
            }
            if (end.outcome == "not_shown") return refused("not_shown", "Android did not show the call, so the phone did not ring.")
            return buildJsonObject {
                put("status", "ok")
                put("outcome", end.outcome)
                put("rings", rings)
                if (end.outcome == "answered") {
                    put("seconds", end.seconds)
                    put("heard_all", end.heardAll)
                    if (end.keys.isNotEmpty()) put("keys", end.keys)
                }
            }
        } finally {
            file.delete()
        }
    }

    private suspend fun fetch(id: String): File? {
        repeat(ATTEMPTS) { attempt ->
            try {
                return recording(id)
            } catch (error: BridgeHttpError) {
                return null
            } catch (error: IOException) {
                if (attempt < ATTEMPTS - 1) delay(RETRY_MS)
            }
        }
        return null
    }

    private fun tooLate() = refused("too_late", "The phone was reached too late for this call, so it did not ring.")

    private companion object {
        const val ATTEMPTS = 3
        const val RETRY_MS = 1_500L
        const val SECOND_TRY_MS = 15_000L
    }
}
