package com.speda.heartbreaker.domain

import com.speda.heartbreaker.data.MessageCache
import kotlinx.coroutines.test.runTest
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.junit.Assert.*
import org.junit.Test
import java.nio.file.Files

class DetachedTurnTest {
    private val cfg = AppConfig("https://igor.example", "key", "speda")

    @Test fun `a stream lost while away is parked, never failed`() {
        assertTrue(TurnDetach.shouldPark(hasRequestId = true, userStopped = false, foreground = false, leftForegroundDuringStream = true))
        // The failure only surfaced after coming back — still the absence's fault.
        assertTrue(TurnDetach.shouldPark(hasRequestId = true, userStopped = false, foreground = true, leftForegroundDuringStream = true))
    }

    @Test fun `a foreground failure with no absence is still reported`() {
        assertFalse(TurnDetach.shouldPark(hasRequestId = true, userStopped = false, foreground = true, leftForegroundDuringStream = false))
    }

    @Test fun `only an explicit stop ends a parked turn`() {
        assertFalse(TurnDetach.shouldPark(hasRequestId = true, userStopped = true, foreground = false, leftForegroundDuringStream = true))
        assertFalse(TurnDetach.shouldPark(hasRequestId = false, userStopped = false, foreground = false, leftForegroundDuringStream = true))
    }

    @Test fun `no answer from the backend is never read as finished`() {
        assertEquals(TurnDetach.Status.Unreachable, TurnDetach.classify(unreachable = true, activeSessionId = null, knownSessionId = 7))
        assertEquals(TurnDetach.Status.Unreachable, TurnDetach.classify(unreachable = true, activeSessionId = 7, knownSessionId = 7))
    }

    @Test fun `running beats finished and names its session`() {
        assertEquals(TurnDetach.Status.Running(9), TurnDetach.classify(false, activeSessionId = 9, knownSessionId = null))
        assertEquals(TurnDetach.Status.Finished(7), TurnDetach.classify(false, activeSessionId = null, knownSessionId = 7))
        assertEquals(TurnDetach.Status.Unknown, TurnDetach.classify(false, activeSessionId = null, knownSessionId = null))
        assertEquals(TurnDetach.Status.Unknown, TurnDetach.classify(false, activeSessionId = 0, knownSessionId = 0))
    }

    @Test fun `pending turn round-trips and is bound to its uplink`() {
        val turn = PendingTurn("req-1", "speda", cfg.apiBase, 42)
        assertEquals(turn, PendingTurn.decode(turn.encode()))
        assertEquals(turn.copy(sessionId = null), PendingTurn.decode(turn.copy(sessionId = null).encode()))
        assertTrue(turn.belongsTo(cfg))
        assertFalse(turn.belongsTo(cfg.copy(apiBase = "https://other.example")))
        assertFalse(turn.belongsTo(cfg.copy(agentId = "optimus")))
        assertNull(PendingTurn.decode(buildJsonObject { put("agent_id", "speda"); put("api_base", cfg.apiBase) }))
    }

    @Test fun `pending turn survives a new cache instance and clears`() = runTest {
        val root = Files.createTempDirectory("pending-turn").toFile()
        try {
            val turn = PendingTurn("req-2", "speda", cfg.apiBase, null)
            MessageCache(root).writePendingTurn("speda", turn)
            // A cold start after the process was killed reads it back.
            assertEquals(turn, MessageCache(root).loadPendingTurn("speda"))
            assertNull(MessageCache(root).loadPendingTurn("optimus"))
            MessageCache(root).writePendingTurn("speda", null)
            assertNull(MessageCache(root).loadPendingTurn("speda"))
        } finally {
            root.deleteRecursively()
        }
    }
}
