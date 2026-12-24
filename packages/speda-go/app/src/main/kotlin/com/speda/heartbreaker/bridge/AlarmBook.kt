// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.bridge

import kotlinx.serialization.Serializable
import kotlinx.serialization.builtins.ListSerializer
import kotlinx.serialization.json.Json
import java.time.LocalDate
import java.time.LocalTime
import java.time.ZonedDateTime

/**
 * One alarm or timer this phone owes the owner. [at] is the next moment it rings.
 * [time] (and [date] or [days]) is kept for alarms because they mean a wall-clock
 * time: after a time-zone change 07:30 is still 07:30. Timers and snoozes have
 * only [at].
 */
@Serializable
data class PhoneAlarm(
    val id: String,
    val kind: String,
    /** Epoch seconds. */
    val at: Long,
    val label: String = "",
    val time: String? = null,
    val date: String? = null,
    /** ISO weekdays, 1 = Monday; empty for a one-off. */
    val days: List<Int> = emptyList(),
) {
    val repeats: Boolean get() = days.isNotEmpty()

    /** The next ring strictly after [now]; null once a dated or relative alarm has passed. */
    fun nextAfter(now: ZonedDateTime): Long? {
        val clock = time?.let(LocalTime::parse) ?: return at.takeIf { it > now.toEpochSecond() }
        val dates = date?.let { sequenceOf(LocalDate.parse(it)) }
            ?: (0L..7L).asSequence().map { now.toLocalDate().plusDays(it) }
                .filter { days.isEmpty() || it.dayOfWeek.value in days }
        return dates.map { ZonedDateTime.of(it, clock, now.zone).toEpochSecond() }.firstOrNull { it > now.toEpochSecond() }
    }
}

/**
 * The durable list behind the phone's alarms. AlarmManager forgets everything on
 * reboot, app update and force stop, so this file, not AlarmManager, is what
 * `list` reports and what gets re-armed.
 */
class AlarmBook(private val store: JournalStore) {

    private val json = Json { ignoreUnknownKeys = true }
    private val format = ListSerializer(PhoneAlarm.serializer())
    private var alarms: List<PhoneAlarm> = store.read()?.let { json.decodeFromString(format, it) } ?: emptyList()

    @Synchronized fun all(): List<PhoneAlarm> = alarms.sortedBy { it.at }

    @Synchronized fun put(alarm: PhoneAlarm) = save(alarms.filter { it.id != alarm.id } + alarm)

    @Synchronized fun remove(id: String): PhoneAlarm? =
        alarms.firstOrNull { it.id == id }?.also { gone -> save(alarms - gone) }

    /**
     * Take alarm [id] if it is due, moving a repeating one to its next day. Only the
     * first caller gets it, so a broadcast and a re-arm racing at start ring it once.
     */
    @Synchronized fun takeDue(id: String, now: ZonedDateTime): PhoneAlarm? {
        // One second of slack: AlarmManager may deliver a moment early.
        val due = alarms.firstOrNull { it.id == id && it.at <= now.toEpochSecond() + 1 } ?: return null
        val next = if (due.repeats) due.nextAfter(now.plusSeconds(1)) else null
        save(alarms - due + listOfNotNull(next?.let { due.copy(at = it) }))
        return due
    }

    /** Re-read wall-clock alarms in the zone of [now], after the clock or zone changed. */
    @Synchronized fun reclock(now: ZonedDateTime) =
        save(alarms.map { alarm -> if (alarm.time == null) alarm else alarm.nextAfter(now)?.let { alarm.copy(at = it) } ?: alarm })

    private fun save(next: List<PhoneAlarm>) {
        store.write(json.encodeToString(format, next))
        alarms = next
    }
}
