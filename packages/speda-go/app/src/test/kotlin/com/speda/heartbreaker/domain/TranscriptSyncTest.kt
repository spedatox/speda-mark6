// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.domain

import java.time.Instant
import java.time.ZoneOffset
import kotlinx.serialization.json.buildJsonObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/** The same cases as Heartbreaker's transcript-sync.test.cjs. */
class TranscriptSyncTest {
    private fun msg(id: String, server: Int? = null) = ChatMessage(id, Role.User, "", serverMessageId = server)

    @Test fun a_turn_streamed_here_is_not_a_change() {
        val shown = listOf(msg("mk3x", 1), msg("coord:s", 2), msg("coord:w").copy(isWorkerAnchor = true))
        assertFalse(transcriptChanged(shown, listOf(msg("1"), msg("2"), msg("room:r:4").copy(roomNotice = buildJsonObject {}))))
    }
    @Test fun a_turn_made_on_another_device_is_a_change() =
        assertTrue(transcriptChanged(listOf(msg("1"), msg("2")), listOf(msg("1"), msg("2"), msg("3"), msg("4"))))
    @Test fun a_turn_missed_before_our_own_is_still_a_change() =
        assertTrue(transcriptChanged(listOf(msg("1"), msg("mk3x", 5)), listOf(msg("1"), msg("3"), msg("5"))))
    @Test fun an_answer_regenerated_on_another_device_is_a_change() =
        assertTrue(transcriptChanged(listOf(msg("1"), msg("2")), listOf(msg("1"), msg("3"))))
    @Test fun an_unsent_prompt_is_never_replaced() =
        assertFalse(transcriptChanged(listOf(msg("1"), msg("mk3x").copy(unsent = true)), listOf(msg("1"), msg("2"))))

    @Test fun an_old_chat_written_in_today_is_listed_under_today() {
        val old = Session(1, "Old", "2020-01-01T10:00:00", lastActivityAt = Instant.now().toString())
        assertEquals("Today", groupSessions(listOf(old), ZoneOffset.UTC).single().label)
        assertEquals("Older", groupSessions(listOf(old.copy(lastActivityAt = null)), ZoneOffset.UTC).single().label)
    }
}
