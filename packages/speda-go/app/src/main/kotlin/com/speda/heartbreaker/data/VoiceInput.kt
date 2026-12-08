// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.data

import android.content.Context
import android.content.Intent
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.speech.RecognitionListener
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import com.speda.heartbreaker.domain.MicState
import com.speda.heartbreaker.i18n.AppLocale
import com.speda.heartbreaker.i18n.localeFromWire
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow

/** The BCP-47 tag each language is heard in. Same pair as the backend derives
 *  from `agent_language` (app/services/language.py) — the phone's recognizer
 *  has to be told the same thing Azure is. */
fun speechTag(wire: String): String = if (localeFromWire(wire) == AppLocale.EN) "en-US" else "tr-TR"

/**
 * The hands-free microphone for voice mode — the phone's `MicSession`
 * (heartbreaker `lib/mic.ts`).
 *
 * An in-app [SpeechRecognizer], not the system dictation dialog: the dialog
 * covers the board, needs a tap per sentence and cannot report speech ONSET,
 * which is what barge-in needs. Android recognizes one utterance per
 * `startListening`, so an open mic is a loop — listen, deliver, listen again —
 * until [stop].
 *
 * Three things leave through it:
 *  - [state], so the status line can tell an open mic from one that is
 *    actually hearing speech (identical-looking states are why people talk to a
 *    muted machine);
 *  - [level], the owner's input level, so the orb reacts to both voices;
 *  - [onTranscript] and [onSpeechStart]. Onset is reported only while the agent
 *    is speaking ([setAgentSpeaking]), because that is when it means "stop
 *    talking"; it fires on onset rather than on the transcript, which is a
 *    round trip too late.
 *
 * Every call must come from the main thread; so do the callbacks.
 */
class VoiceInput(private val context: Context) {

    private val _state = MutableStateFlow(MicState.OFF)
    val state: StateFlow<MicState> = _state.asStateFlow()

    private val _level = MutableStateFlow(0f)
    val level: StateFlow<Float> = _level.asStateFlow()

    /** A finished utterance with text. Blank results never reach here. */
    var onTranscript: (String) -> Unit = {}

    /** Speech began while the agent was speaking — the barge-in signal. */
    var onSpeechStart: () -> Unit = {}

    private val main = Handler(Looper.getMainLooper())
    private var recognizer: SpeechRecognizer? = null
    private var open = false
    private var language = "tr"
    private var agentSpeaking = false
    private var failures = 0

    /** False on a device with no recognition service; the mic control hides. */
    fun available(): Boolean = SpeechRecognizer.isRecognitionAvailable(context)

    val isOpen: Boolean get() = open

    fun setAgentSpeaking(speaking: Boolean) {
        agentSpeaking = speaking
    }

    /** Open the mic in [wire]'s language. Opening an open mic does nothing. */
    fun start(wire: String) {
        if (open || !available()) return
        open = true
        language = wire
        failures = 0
        listen()
    }

    /** Follow the master language switch without closing the mic. */
    fun setLanguage(wire: String) {
        if (wire == language) return
        language = wire
        if (open) {
            recognizer?.cancel()
            listen()
        }
    }

    /** Close the mic and release the recognizer. Safe to call when closed. */
    fun stop() {
        open = false
        main.removeCallbacksAndMessages(null)
        recognizer?.cancel()
        recognizer?.destroy()
        recognizer = null
        _state.value = MicState.OFF
        _level.value = 0f
    }

    private fun listen() {
        if (!open) return
        val r = recognizer ?: SpeechRecognizer.createSpeechRecognizer(context).also {
            it.setRecognitionListener(listener)
            recognizer = it
        }
        _state.value = MicState.LISTENING
        runCatching { r.startListening(intent()) }.onFailure { fail() }
    }

    private fun again(afterMs: Long) {
        main.removeCallbacksAndMessages(null)
        main.postDelayed({ listen() }, afterMs)
    }

    /** A real failure: rebuild the recognizer and back off; give up after a few
     *  in a row rather than spin a broken service forever. */
    private fun fail() {
        failures++
        if (failures >= MAX_FAILURES) { stop(); return }
        recognizer?.destroy()
        recognizer = null
        _state.value = MicState.LISTENING
        again(RETRY_MS * failures)
    }

    private fun intent() = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH).apply {
        putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
        putExtra(RecognizerIntent.EXTRA_LANGUAGE, speechTag(language))
        putExtra(RecognizerIntent.EXTRA_LANGUAGE_PREFERENCE, speechTag(language))
        putExtra(RecognizerIntent.EXTRA_CALLING_PACKAGE, context.packageName)
        putExtra(RecognizerIntent.EXTRA_MAX_RESULTS, 1)
        // The desktop's hangover: how long a pause ends a sentence. A hint —
        // recognition services are free to ignore it.
        putExtra(RecognizerIntent.EXTRA_SPEECH_INPUT_COMPLETE_SILENCE_LENGTH_MILLIS, HANGOVER_MS)
    }

    private val listener = object : RecognitionListener {
        override fun onReadyForSpeech(params: Bundle?) {
            if (open) _state.value = MicState.LISTENING
        }

        override fun onBeginningOfSpeech() {
            if (!open) return
            _state.value = MicState.HEARING
            if (agentSpeaking) onSpeechStart()
        }

        override fun onRmsChanged(rmsdB: Float) {
            // Roughly -2..10 dB from the platform; mapped to 0..1 and shaped
            // like the orb's own amplitude: attack fast, release slow.
            val target = ((rmsdB + 2f) / 12f).coerceIn(0f, 1f)
            val cur = _level.value
            _level.value = cur + (target - cur) * (if (target > cur) 0.5f else 0.1f)
        }

        override fun onEndOfSpeech() {
            if (!open) return
            _state.value = MicState.RECOGNIZING
            _level.value = 0f
        }

        override fun onResults(results: Bundle?) {
            if (!open) return
            failures = 0
            val said = results
                ?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)
                ?.firstOrNull()
                ?.trim()
                .orEmpty()
            if (said.isNotEmpty()) onTranscript(said)
            again(RELISTEN_MS)
        }

        override fun onError(error: Int) {
            if (!open) return
            _level.value = 0f
            when (error) {
                // Nothing was said, or nothing intelligible: just keep listening.
                SpeechRecognizer.ERROR_NO_MATCH, SpeechRecognizer.ERROR_SPEECH_TIMEOUT -> {
                    _state.value = MicState.LISTENING
                    again(RELISTEN_MS)
                }
                SpeechRecognizer.ERROR_RECOGNIZER_BUSY -> {
                    recognizer?.cancel()
                    again(BUSY_MS)
                }
                // Permission was revoked under us: nothing a retry can fix.
                SpeechRecognizer.ERROR_INSUFFICIENT_PERMISSIONS -> stop()
                else -> fail()
            }
        }

        override fun onPartialResults(partialResults: Bundle?) = Unit
        override fun onBufferReceived(buffer: ByteArray?) = Unit
        override fun onEvent(eventType: Int, params: Bundle?) = Unit
    }

    private companion object {
        const val HANGOVER_MS = 900
        const val RELISTEN_MS = 120L
        const val BUSY_MS = 400L
        const val RETRY_MS = 600L
        const val MAX_FAILURES = 5
    }
}
