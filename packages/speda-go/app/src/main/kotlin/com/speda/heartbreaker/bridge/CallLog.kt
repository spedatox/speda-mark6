// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.bridge

import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive

/** Something the owner asked to be called about, kept on the server and shared by all agents. */
data class CallRule(val id: String, val words: String, val once: Boolean, val atNight: Boolean)

data class PastCall(val id: String, val agent: String, val at: String, val matter: String, val status: String,
                    val reaction: String?, val canReact: Boolean)

data class CallLog(val rules: List<CallRule>, val calls: List<PastCall>) {
    companion object {
        /** Only a call that rang can be judged. */
        private val RANG = setOf("answered", "declined", "missed", "busy")

        fun of(body: JsonObject): CallLog {
            fun JsonObject.text(key: String) = this[key]?.jsonPrimitive?.contentOrNull
            return CallLog(
                body["rules"]?.jsonArray.orEmpty().map { it.jsonObject }.map {
                    CallRule(it.text("id").orEmpty(), it.text("words").orEmpty(), it.text("once") == "true", it.text("at_night") == "true")
                },
                body["calls"]?.jsonArray.orEmpty().map { it.jsonObject }.map {
                    PastCall(it.text("id").orEmpty(), it.text("agent").orEmpty(), it.text("at").orEmpty(), it.text("matter").orEmpty(),
                        it.text("status").orEmpty(), it.text("reaction"), it.text("reason") != "asked" && it.text("status") in RANG)
                },
            )
        }
    }
}
