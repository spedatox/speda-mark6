// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.bridge

import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.add
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put
import java.time.Instant
import java.time.LocalDate
import java.time.LocalTime
import java.time.ZonedDateTime
import java.time.format.DateTimeFormatter

internal fun JsonObject.text(key: String): String? = (this[key] as? JsonPrimitive)?.contentOrNull?.ifBlank { null }
internal fun JsonObject.int(key: String): Int? = (this[key] as? JsonPrimitive)?.intOrNull
internal fun refused(code: String, message: String) = BridgeJournal.outcome("failed", code, message)

/** What the alarm tool needs from the phone; [PhoneAlarms] in the app, a double in tests. */
interface AlarmDesk {
    fun canRing(): Boolean
    fun list(): List<PhoneAlarm>
    fun set(alarm: PhoneAlarm)
    fun cancel(id: String): PhoneAlarm?
}

/** `device_alarm`: real alarms and timers, kept and rung by SPEDA Go itself. */
class DeviceAlarmTool(
    private val desk: AlarmDesk,
    private val now: () -> ZonedDateTime = { ZonedDateTime.now() },
) : DeviceTool {

    override val name = "device_alarm"
    override val capability = "device.alarm"
    override val effect = true

    override fun granted() = desk.canRing()

    override suspend fun run(arguments: JsonObject): JsonObject = when (arguments.text("action")) {
        "set_alarm" -> alarm(arguments)
        "set_timer" -> {
            val seconds = arguments.int("seconds")
            if (seconds == null || seconds !in 1..86_400) refused("bad_arguments", "A timer needs seconds from 1 to 86400.")
            else set(PhoneAlarm(BridgeJournal.shortId(), "timer", now().toEpochSecond() + seconds, label(arguments)))
        }
        "list" -> buildJsonObject {
            put("status", "ok")
            put("alarms", buildJsonArray { desk.list().forEach { add(describe(it)) } })
        }
        "cancel" -> arguments.text("id")?.let(desk::cancel)?.let { result(it) { put("cancelled", true) } }
            ?: refused("not_found", "No alarm or timer has that id. It may have rung already.")
        else -> refused("bad_arguments", "Unknown action.")
    }

    private fun alarm(arguments: JsonObject): JsonObject {
        val date = arguments.text("date")
        val days = arguments["days"]?.jsonArray?.mapNotNull { it.jsonPrimitive.intOrNull }.orEmpty().distinct().sorted()
        if (date != null && days.isNotEmpty()) return refused("bad_arguments", "Use either a date or repeating days.")
        if (days.any { it !in 1..7 }) return refused("bad_arguments", "Days run from 1 (Monday) to 7 (Sunday).")
        val draft = runCatching {
            PhoneAlarm(BridgeJournal.shortId(), "alarm", 0, label(arguments), LocalTime.parse(arguments.text("time")!!).toString(),
                date?.let { LocalDate.parse(it).toString() }, days)
        }.getOrNull() ?: return refused("bad_arguments", "An alarm needs a real time (HH:MM) and, if given, a real date.")
        val at = draft.nextAfter(now()) ?: return refused("in_the_past", "That moment has already passed on this phone.")
        return set(draft.copy(at = at))
    }

    private fun set(alarm: PhoneAlarm): JsonObject {
        if (desk.list().size >= LIMIT) return refused("too_many", "This phone already holds $LIMIT alarms. Cancel some first.")
        desk.set(alarm)
        return result(alarm)
    }

    private fun label(arguments: JsonObject) = arguments.text("label").orEmpty().take(120)

    private fun result(alarm: PhoneAlarm, more: kotlinx.serialization.json.JsonObjectBuilder.() -> Unit = {}) = buildJsonObject {
        put("status", "ok")
        describe(alarm).forEach { (key, value) -> put(key, value) }
        more()
    }

    private fun describe(alarm: PhoneAlarm) = buildJsonObject {
        put("id", alarm.id)
        put("kind", alarm.kind)
        put("rings_at", Instant.ofEpochSecond(alarm.at).atZone(now().zone).format(DateTimeFormatter.ISO_OFFSET_DATE_TIME))
        if (alarm.label.isNotEmpty()) put("label", alarm.label)
        if (alarm.repeats) put("days", buildJsonArray { alarm.days.forEach { add(it) } })
    }

    private companion object { const val LIMIT = 50 }
}
