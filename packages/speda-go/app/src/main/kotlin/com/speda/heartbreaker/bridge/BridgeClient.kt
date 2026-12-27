// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.bridge

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.double
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.long
import kotlinx.serialization.json.put
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import java.io.File

data class QueuedCommand(val operationId: String, val tool: String, val deadline: Double)

data class ClaimedCommand(
    val operationId: String,
    val fingerprint: String,
    val executor: String,
    val tool: String,
    val arguments: JsonObject,
    val deadline: Double,
)

/** A bridge request the server answered with an error; [code] is the server's `code`. */
class BridgeHttpError(val status: Int, val code: String?, message: String) : Exception(message)

/** What the phone's half of the bridge needs from the server (BRIDGE_DESIGN §14). */
interface BridgeTransport {
    suspend fun commands(waitSeconds: Int): List<QueuedCommand>
    suspend fun claim(operationId: String): ClaimedCommand
    suspend fun report(envelope: JsonObject): Long
    suspend fun acknowledgedSequence(): Long
    suspend fun publishManifest(version: Int, capabilities: JsonObject, appVersion: String)
}

/**
 * Signed OkHttp transport. Every phone request carries the API key plus a
 * Keystore signature over enrollment, method, path, timestamp and body hash.
 * The signed path is the request URL's path exactly as the server will see it.
 */
class BridgeClient(
    private val http: OkHttpClient,
    private val apiBase: String,
    private val apiKey: String,
    private val enrollmentId: String,
    private val signer: BridgeSigner,
    private val clock: () -> Long = { System.currentTimeMillis() / 1000 },
) : BridgeTransport {

    private val json = Json { ignoreUnknownKeys = true }
    private val media = "application/json".toMediaType()

    override suspend fun commands(waitSeconds: Int): List<QueuedCommand> {
        val body = call("GET", "/device-bridge/commands", query = if (waitSeconds > 0) "wait=$waitSeconds" else null)
        return body["commands"]!!.let { it as kotlinx.serialization.json.JsonArray }.map {
            val o = it.jsonObject
            QueuedCommand(o["operation_id"]!!.jsonPrimitive.content, o["tool"]!!.jsonPrimitive.content,
                o["deadline"]!!.jsonPrimitive.double)
        }
    }

    override suspend fun claim(operationId: String): ClaimedCommand {
        val o = call("POST", "/device-bridge/commands/$operationId/claim", body = JsonObject(emptyMap()))
        return ClaimedCommand(
            o["operation_id"]!!.jsonPrimitive.content, o["fingerprint"]!!.jsonPrimitive.content,
            o["executor"]!!.jsonPrimitive.content, o["tool"]!!.jsonPrimitive.content,
            o["arguments"]?.jsonObject ?: JsonObject(emptyMap()), o["deadline"]!!.jsonPrimitive.double,
        )
    }

    override suspend fun report(envelope: JsonObject): Long =
        call("POST", "/device-bridge/events", body = envelope)["ack"]!!.jsonPrimitive.long

    override suspend fun acknowledgedSequence(): Long =
        call("GET", "/device-bridge/state")["sequence"]!!.jsonPrimitive.long

    override suspend fun publishManifest(version: Int, capabilities: JsonObject, appVersion: String) {
        call("PUT", "/device-bridge/manifest", body = buildJsonObject {
            put("manifest_version", version)
            put("capabilities", capabilities)
            put("app_version", appVersion)
        })
    }

    /** Register this Keystore key. Signed with the key being registered, so the server sees possession. */
    suspend fun enroll(deviceId: String, label: String, appVersion: String): JsonObject =
        call("POST", "/device-bridge/enroll", body = buildJsonObject {
            put("enrollment_id", enrollmentId)
            put("device_id", deviceId)
            put("public_key", signer.publicKey)
            put("label", label)
            put("app_version", appVersion)
        })

    /** Owner route: turn the bridge on or off for this enrollment (API key only). */
    suspend fun setEnabled(enabled: Boolean): JsonObject =
        call("POST", "/device-bridge/enrollments/$enrollmentId/enabled",
            body = buildJsonObject { put("enabled", enabled) }, signed = false)

    /** Owner route: every enrollment, for the settings screen. */
    suspend fun enrollments(): JsonObject = call("GET", "/device-bridge/enrollments", signed = false)

    /** Owner route: stop listing a command whose outcome is unknown, once the owner has checked. */
    suspend fun resolve(operationId: String): JsonObject =
        call("POST", "/device-bridge/enrollments/$enrollmentId/commands/$operationId/resolve", signed = false)

    /** Owner route: the owner's call rules and how recent agent calls went. */
    suspend fun calls(): CallLog = CallLog.of(call("GET", "/calls", signed = false))

    suspend fun endCallRule(id: String): JsonObject = call("DELETE", "/calls/rules/$id", signed = false)

    suspend fun reactToCall(id: String, reaction: String): JsonObject =
        call("POST", "/calls/$id/reaction", body = buildJsonObject { put("reaction", reaction) }, signed = false)

    /** Download what the agent says on a claimed call. */
    suspend fun recording(operationId: String, into: File): File = withContext(Dispatchers.IO) {
        val url = "${apiBase.trimEnd('/')}/device-bridge/commands/$operationId/recording".toHttpUrl()
        val request = signed(Request.Builder().url(url).header("X-API-Key", apiKey), "GET", url.encodedPath, ByteArray(0)).get().build()
        http.newCall(request).execute().use { response ->
            if (!response.isSuccessful) throw BridgeHttpError(response.code, null, "HTTP ${response.code}")
            into.outputStream().use { out -> response.body!!.byteStream().copyTo(out) }
        }
        into
    }

    private fun signed(builder: Request.Builder, method: String, path: String, raw: ByteArray): Request.Builder {
        val timestamp = clock().toString()
        return builder.header("X-Device-Enrollment", enrollmentId)
            .header("X-Device-Timestamp", timestamp)
            .header("X-Device-Signature", signer.sign(BridgeProtocol.signingPayload(enrollmentId, method, path, timestamp, raw)))
    }

    private suspend fun call(
        method: String,
        path: String,
        body: JsonObject? = null,
        query: String? = null,
        signed: Boolean = true,
    ): JsonObject = withContext(Dispatchers.IO) {
        val url = ("${apiBase.trimEnd('/')}$path" + (query?.let { "?$it" } ?: "")).toHttpUrl()
        val raw = body?.toString()?.toByteArray(Charsets.UTF_8) ?: ByteArray(0)
        val builder = Request.Builder().url(url).header("X-API-Key", apiKey)
        if (signed) signed(builder, method, url.encodedPath, raw)
        when (method) {
            "GET" -> builder.get()
            else -> builder.method(method, raw.toRequestBody(media))
        }
        http.newCall(builder.build()).execute().use { response ->
            val text = response.body?.string().orEmpty()
            val parsed = runCatching { json.parseToJsonElement(text).jsonObject }.getOrNull()
            if (!response.isSuccessful) {
                throw BridgeHttpError(response.code, parsed?.get("code")?.jsonPrimitive?.content,
                    parsed?.get("detail")?.jsonPrimitive?.content ?: "HTTP ${response.code}")
            }
            parsed ?: throw BridgeHttpError(response.code, "bad_json", "The server did not answer with JSON")
        }
    }
}
