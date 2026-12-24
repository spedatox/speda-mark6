// SPDX-FileCopyrightText: 2026 DDOneApps and the Phony contributors
// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later
//
// The Telecom connection here is adapted from Phony (https://github.com/DDOneApps/Phony,
// commit 2b7d452, FakeConnection.kt and FakeCallConnectionService.kt), licensed under
// GPL-3.0 and combined under AGPL-3.0 as section 13 of both licences allows.

package com.speda.heartbreaker.bridge

import android.content.Context
import android.media.AudioAttributes
import android.media.AudioManager
import android.media.MediaPlayer
import android.net.Uri
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.telecom.CallAudioState
import android.telecom.Connection
import android.telecom.ConnectionRequest
import android.telecom.ConnectionService
import android.telecom.DisconnectCause
import android.telecom.PhoneAccount
import android.telecom.PhoneAccountHandle
import android.telecom.TelecomManager
import android.util.Log
import com.speda.heartbreaker.HeartbreakerApp
import java.io.File

/** Where Telecom asks SPEDA Go for the connection behind an incoming agent call. */
class AgentConnectionService : ConnectionService() {

    private val calls get() = (application as HeartbreakerApp).graph.calls

    private fun ConnectionRequest?.callId(): String? {
        val extras = this?.extras ?: return null
        return (extras.getBundle(TelecomManager.EXTRA_INCOMING_CALL_EXTRAS) ?: extras).getString(AgentCalls.EXTRA_CALL_ID)
    }

    override fun onCreateIncomingConnection(account: PhoneAccountHandle?, request: ConnectionRequest?): Connection =
        // No waiting call means the process died in between: there is nothing left to say.
        calls.connect(this, request.callId()) ?: Connection.createFailedConnection(DisconnectCause(DisconnectCause.CANCELED))

    /** Android would not let it ring, normally because another call is in the way. */
    override fun onCreateIncomingConnectionFailed(account: PhoneAccountHandle?, request: ConnectionRequest?) =
        calls.refused(request.callId())
}

/** One agent call: rings, plays [recording] once answered, collects keys, and hangs up. Main thread only. */
class AgentConnection(
    context: Context,
    call: AgentCall,
    private val ended: (CallEnd) -> Unit,
) : Connection() {

    private val audio = context.getSystemService(AudioManager::class.java)
    private val main = Handler(Looper.getMainLooper())
    private val player: MediaPlayer? = prepare(call.recording)
    private val keys = StringBuilder()
    private var answeredAt = 0L
    private var heardAll = false
    private var over = false

    init {
        setAddress(Uri.fromParts(PhoneAccount.SCHEME_TEL, call.number, null), TelecomManager.PRESENTATION_ALLOWED)
        setCallerDisplayName(call.caller, TelecomManager.PRESENTATION_ALLOWED)
        connectionCapabilities = CAPABILITY_MUTE
        audioModeIsVoip = true
        setInitializing()
        setRinging()
        main.postDelayed({ if (answeredAt == 0L) finish(DisconnectCause.MISSED, "missed") }, RING_MS)
    }

    /** Ready before anyone answers, so the agent speaks as soon as the line opens. */
    private fun prepare(recording: File): MediaPlayer? = runCatching {
        MediaPlayer().apply {
            setAudioAttributes(AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_VOICE_COMMUNICATION)
                .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build())
            setDataSource(recording.path)
            setOnCompletionListener { heardAll = true; hangUpAfter(KEY_WAIT_MS) }
            setOnErrorListener { _, what, extra ->
                Log.e(TAG, "playback failed: $what/$extra")
                hangUpAfter(0)
                true
            }
            prepare()
        }
    }.onFailure { Log.e(TAG, "recording could not be prepared", it) }.getOrNull()

    override fun onAnswer() {
        if (over || answeredAt != 0L) return
        answeredAt = SystemClock.elapsedRealtime()
        setActive()
        // The earpiece, speaker, headset or car has to be connected before the first word.
        main.postDelayed({ if (!over) player?.start() ?: hangUpAfter(0) }, LEAD_IN_MS)
        main.postDelayed({ finish(DisconnectCause.REMOTE, "answered") }, CALL_LIMIT_MS)
    }

    // Phone apps differ in which of these they use.
    override fun onReject() = finish(DisconnectCause.REJECTED, "declined")
    override fun onReject(rejectReason: Int) = finish(DisconnectCause.REJECTED, "declined")
    override fun onReject(replyMessage: String?) = finish(DisconnectCause.REJECTED, "declined")

    override fun onDisconnect() = finish(DisconnectCause.LOCAL, if (answeredAt == 0L) "declined" else "answered")
    override fun onAbort() = finish(DisconnectCause.CANCELED, if (answeredAt == 0L) "missed" else "answered")

    /** Android picks the route (headset, car, earpiece). Follow the phone app's speaker and mute buttons. */
    @Deprecated("Deprecated in Java")
    override fun onCallAudioStateChanged(state: CallAudioState) {
        if (answeredAt == 0L || over) return
        runCatching { audio.isSpeakerphoneOn = state.route == CallAudioState.ROUTE_SPEAKER }
    }

    override fun onPlayDtmfTone(c: Char) {
        if (answeredAt == 0L || over) return
        if (c == '*') {
            main.removeCallbacksAndMessages(HANG_UP)
            player?.runCatching { seekTo(0); start() }
            return
        }
        if (keys.length < MAX_KEYS) keys.append(c)
        // During the message a key must not cut it short; afterwards leave time for the next one.
        if (heardAll && player?.isPlaying != true) hangUpAfter(NEXT_KEY_MS)
    }

    fun cancel() = finish(DisconnectCause.CANCELED, if (answeredAt == 0L) "missed" else "answered")

    private fun hangUpAfter(delay: Long) {
        main.removeCallbacksAndMessages(HANG_UP)
        main.postDelayed({ finish(DisconnectCause.REMOTE, "answered") }, HANG_UP, delay)
    }

    private fun finish(cause: Int, outcome: String) {
        if (over) return
        over = true
        main.removeCallbacksAndMessages(null)
        player?.runCatching { release() }
        runCatching { audio.isSpeakerphoneOn = false }
        setDisconnected(DisconnectCause(cause))
        destroy()
        val seconds = if (answeredAt == 0L) 0 else ((SystemClock.elapsedRealtime() - answeredAt) / 1000).toInt()
        ended(CallEnd(outcome, seconds, heardAll, keys.toString()))
    }

    private companion object {
        const val TAG = "AgentCall"
        const val HANG_UP = "hang-up"
        const val RING_MS = 45_000L
        const val LEAD_IN_MS = 700L
        const val KEY_WAIT_MS = 7_000L
        const val NEXT_KEY_MS = 3_000L
        const val CALL_LIMIT_MS = 170_000L
        const val MAX_KEYS = 20
    }
}
