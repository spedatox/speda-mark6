package com.speda.heartbreaker.bridge

import com.speda.heartbreaker.i18n.En
import com.speda.heartbreaker.i18n.Tr
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.jsonObject
import org.junit.Assert.*
import org.junit.Test

class CallLogTest {
    /** Statuses and verdicts of app/services/calls.py. Heartbreaker's phone-bridge test holds the same lists. */
    @Test fun every_outcome_and_verdict_is_written_in_both_languages() {
        val statuses = setOf("waiting", "checking", "seen", "dropped", "ringing", "answered", "declined", "missed", "busy",
            "not_reached", "unknown", "failed", "feedback")
        for (t in listOf(En.settingsConnections, Tr.settingsConnections)) {
            assertEquals(statuses, t.callStatuses.keys)
            assertEquals(setOf("wanted", "unwanted"), t.callReactions.keys)
        }
    }

    @Test fun reads_what_the_server_sends_and_offers_a_verdict_only_on_calls_agents_chose() {
        val log = CallLog.of(Json.parseToJsonElement("""{"rules":[{"id":"r","words":"Call me if it breaks","once":true,"at_night":false,"agent":"orion"}],
            "calls":[{"id":"a","agent":"orion","at":"2026-12-27 18:00","reason":"rule","matter":"Down","status":"answered","reaction":null},
            {"id":"b","agent":"speda","at":"2026-12-27 17:00","reason":"asked","matter":"Test","status":"missed","reaction":null},
            {"id":"c","agent":"orion","at":"2026-12-27 16:00","reason":"deadline","matter":"Fee","status":"waiting","reaction":null}]}""").jsonObject)
        assertEquals(CallRule("r", "Call me if it breaks", once = true, atNight = false), log.rules.single())
        assertEquals(listOf(true, false, false), log.calls.map { it.canReact })
        assertNull(log.calls.first().reaction)
    }
}
