// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.bridge

import android.os.ParcelFileDescriptor
import android.telecom.TelecomManager
import android.telephony.TelephonyManager
import android.util.Log
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import com.speda.heartbreaker.HeartbreakerApp
import kotlinx.coroutines.async
import kotlinx.coroutines.delay
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import java.io.File
import java.io.RandomAccessFile

/**
 * Rings the real phone app through Android Telecom. Needs a device or emulator that is
 * not in a call; the shell switches the calling account on, as the owner would in settings.
 */
@RunWith(AndroidJUnit4::class)
class AgentCallDeviceTest {

    private val instrumentation = InstrumentationRegistry.getInstrumentation()
    private val app = instrumentation.targetContext.applicationContext as HeartbreakerApp
    private val calls get() = app.graph.calls
    private val telecom = app.getSystemService(TelecomManager::class.java)

    private fun shell(command: String): String =
        ParcelFileDescriptor.AutoCloseInputStream(instrumentation.uiAutomation.executeShellCommand(command))
            .bufferedReader().use { it.readText() }.also { Log.i("AgentCallTest", "$command -> ${it.take(300)}") }

    @Before fun allowCalls() {
        for (permission in listOf("READ_PHONE_NUMBERS", "READ_CONTACTS", "WRITE_CONTACTS")) shell("pm grant ${app.packageName} android.permission.$permission")
        shell("telecom set-phone-account-enabled ${app.packageName}/${AgentConnectionService::class.java.name} agents 0")
        instrumentation.uiAutomation.adoptShellPermissionIdentity()
        assertTrue("the calling account is on", calls.ready())
    }

    /** Four seconds of a quiet tone as WAV. */
    private fun recording(seconds: Int = 4) = File(app.cacheDir, "call_test.wav").also { file ->
        val rate = 16_000
        val data = ByteArray(rate * 2 * seconds)
        for (i in 0 until rate * seconds) {
            val v = (3000 * Math.sin(2 * Math.PI * 440 * i / rate)).toInt()
            data[i * 2] = v.toByte(); data[i * 2 + 1] = (v shr 8).toByte()
        }
        file.delete()
        RandomAccessFile(file, "rw").use { out ->
            fun le(v: Int, n: Int) = repeat(n) { out.write(v shr (8 * it)) }
            out.writeBytes("RIFF"); le(36 + data.size, 4); out.writeBytes("WAVEfmt "); le(16, 4); le(1, 2); le(1, 2)
            le(rate, 4); le(rate * 2, 4); le(2, 2); le(16, 2); out.writeBytes("data"); le(data.size, 4); out.write(data)
        }
    }

    @Suppress("DEPRECATION")
    private fun ringing() = app.getSystemService(TelephonyManager::class.java).callState == TelephonyManager.CALL_STATE_RINGING

    private fun call(id: String) = AgentCall(id, "orion", "Orion", "+12025550106", recording())

    private suspend fun waitFor(what: String, check: () -> Boolean) {
        repeat(80) { if (check()) return; delay(100) }
        throw AssertionError("never happened: $what")
    }

    @Suppress("DEPRECATION")
    @Test fun an_answered_call_plays_to_the_end_and_hangs_up_by_itself() = runBlocking {
        val end = async { calls.ring(call("answered")) }
        waitFor("ringing") { ringing() }
        delay(1500)
        telecom.acceptRingingCall()
        waitFor("in call") { telecom.isInCall && !ringing() }
        delay(2500)
        val audio = shell("dumpsys audio")
        assertTrue("the message plays as call audio", audio.lineSequence().any {
            it.contains("USAGE_VOICE_COMMUNICATION") && it.contains("state:started") })
        val result = end.await()
        assertEquals("answered" to true, result.outcome to result.heardAll)
        assertTrue("4 s message plus the wait for keys, was ${result.seconds}", result.seconds in 10..14)
        waitFor("line free") { !telecom.isInCall }
    }

    @Suppress("DEPRECATION")
    @Test fun a_rejected_call_is_declined_and_the_line_is_free_for_the_next() = runBlocking {
        for (id in listOf("first", "second")) {
            val end = async { calls.ring(call(id)) }
            waitFor("ringing") { ringing() }
            delay(800)
            telecom.endCall()
            assertEquals("declined", end.await().outcome)
            waitFor("line free") { !telecom.isInCall }
        }
    }

    @Suppress("DEPRECATION")
    @Test fun a_locked_phone_rings_and_keys_reach_the_agent() = runBlocking {
        shell("input keyevent KEYCODE_SLEEP")
        delay(1000)
        val end = async { calls.ring(call("keys")) }
        waitFor("ringing") { ringing() }
        waitFor("screen on") { app.getSystemService(android.os.PowerManager::class.java).isInteractive }
        delay(1500)
        telecom.acceptRingingCall()
        waitFor("in call") { telecom.isInCall && !ringing() }
        delay(1500)
        val connection = requireNotNull(calls.connectionOf("keys"))
        // Star during the message starts it again, so the call outlasts one playing of it.
        instrumentation.runOnMainSync { connection.onPlayDtmfTone('*'); connection.onPlayDtmfTone('2') }
        delay(6000)
        instrumentation.runOnMainSync { connection.onPlayDtmfTone('#') }
        val result = end.await()
        assertEquals(CallEnd("answered", result.seconds, heardAll = true, keys = "2#"), result)
        assertTrue("replayed, then hung up 3 s after the last key; was ${result.seconds}", result.seconds in 9..13)
        shell("input keyevent KEYCODE_WAKEUP")
        Unit
    }

    @Test fun an_unanswered_call_is_missed_after_45_seconds() = runBlocking {
        val started = System.currentTimeMillis()
        assertEquals("missed", calls.ring(call("missed")).outcome)
        assertTrue(System.currentTimeMillis() - started in 44_000..50_000)
        assertTrue("Android logs it as a missed call", shell("dumpsys telecom").contains("MISSED"))
    }
}
