// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.bridge

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import java.security.MessageDigest

/**
 * The device bridge wire contract, kept free of Android types so the JVM tests
 * pin it against the server (docs/architecture/device/BRIDGE_DESIGN.md §14).
 *
 * Two byte-exact agreements live here:
 * - the signed request payload the server verifies, and
 * - the result hash `OperationWaits.accept` recomputes with Python's
 *   `json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))`.
 * A one-character difference in either makes every report from the phone fail,
 * so both are covered by the shared vectors in `device_bridge_v1.json`.
 */
object BridgeProtocol {

    const val EXECUTOR_PREFIX = "speda-go:"

    fun executor(enrollmentId: String) = EXECUTOR_PREFIX + enrollmentId

    fun sha256Hex(bytes: ByteArray): String =
        MessageDigest.getInstance("SHA-256").digest(bytes).joinToString("") { "%02x".format(it) }

    fun signingPayload(enrollmentId: String, method: String, path: String, timestamp: String, body: ByteArray): ByteArray =
        listOf(enrollmentId, method.uppercase(), path, timestamp, sha256Hex(body))
            .joinToString("\n").toByteArray(Charsets.UTF_8)

    /** Python's canonical `digest()` over a JSON value. */
    fun digest(value: JsonElement): String = sha256Hex(canonical(value).toByteArray(Charsets.UTF_8))

    fun canonical(value: JsonElement): String = StringBuilder().also { write(value, it) }.toString()

    private fun write(value: JsonElement, out: StringBuilder) {
        when (value) {
            is JsonNull -> out.append("null")
            is JsonObject -> {
                out.append('{')
                // Python sorts by code point; String.compareTo is UTF-16 order, which
                // differs only for astral-plane keys. Keys here are ASCII protocol names.
                value.keys.sorted().forEachIndexed { i, key ->
                    if (i > 0) out.append(',')
                    string(key, out)
                    out.append(':')
                    write(value.getValue(key), out)
                }
                out.append('}')
            }
            is JsonArray -> {
                out.append('[')
                value.forEachIndexed { i, item ->
                    if (i > 0) out.append(',')
                    write(item, out)
                }
                out.append(']')
            }
            is JsonPrimitive -> when {
                value.isString -> string(value.content, out)
                value.content == "true" || value.content == "false" -> out.append(value.content)
                else -> {
                    // Integers print identically in both languages.
                    // Fractions do not (Python repr vs Kotlin toString), so results
                    // never carry them: report integers (percent, millis, metres).
                    require(value.content.none { it == '.' || it == 'e' || it == 'E' }) {
                        "Bridge results must not carry fractional numbers: ${value.content}"
                    }
                    out.append(value.content)
                }
            }
        }
    }

    /** `json.dumps(ensure_ascii=False)` string escaping. */
    private fun string(s: String, out: StringBuilder) {
        out.append('"')
        for (c in s) {
            when (c) {
                '"' -> out.append("\\\"")
                '\\' -> out.append("\\\\")
                '\n' -> out.append("\\n")
                '\r' -> out.append("\\r")
                '\t' -> out.append("\\t")
                '\b' -> out.append("\\b")
                '\u000C' -> out.append("\\f")
                else -> if (c < ' ') out.append("\\u%04x".format(c.code)) else out.append(c)
            }
        }
        out.append('"')
    }
}
