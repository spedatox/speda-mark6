// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.bridge

import android.content.Context
import android.media.AudioManager
import android.view.KeyEvent
import kotlinx.coroutines.delay
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put

/**
 * `device_media`: the phone's media keys and media volume. A key press has no
 * reply, so the result reports what the phone was doing afterwards, never that
 * the player obeyed.
 */
class DeviceMediaTool(context: Context) : DeviceTool {

    private val audio = context.applicationContext.getSystemService(AudioManager::class.java)

    override val name = "device_media"
    override val capability = "device.media"
    override val effect = true

    override fun granted() = true

    override suspend fun run(arguments: JsonObject): JsonObject {
        val action = arguments.text("action")
        val before = audio.isMusicActive
        when (action) {
            "status" -> Unit
            "volume" -> {
                val percent = arguments.int("percent")
                if (percent == null || percent !in 0..100) return refused("bad_arguments", "Volume needs percent from 0 to 100.")
                val max = audio.getStreamMaxVolume(AudioManager.STREAM_MUSIC)
                audio.setStreamVolume(AudioManager.STREAM_MUSIC, (percent * max + 50) / 100, 0)
            }
            else -> {
                val key = KEYS[action] ?: return refused("bad_arguments", "Unknown action.")
                audio.dispatchMediaKeyEvent(KeyEvent(KeyEvent.ACTION_DOWN, key))
                audio.dispatchMediaKeyEvent(KeyEvent(KeyEvent.ACTION_UP, key))
                // Players take a moment to start or fall silent.
                val wanted = when (action) { "play" -> true; "pause", "stop" -> false; else -> null }
                var waited = 0
                while (waited < SETTLE_MS && (wanted == null || audio.isMusicActive != wanted)) { delay(STEP_MS); waited += STEP_MS.toInt() }
            }
        }
        return buildJsonObject {
            put("status", "ok")
            put("was_playing", before)
            put("playing", audio.isMusicActive)
            put("volume_percent", audio.getStreamVolume(AudioManager.STREAM_MUSIC) * 100 / audio.getStreamMaxVolume(AudioManager.STREAM_MUSIC))
        }
    }

    private companion object {
        const val SETTLE_MS = 2_000
        const val STEP_MS = 200L
        val KEYS = mapOf("play" to KeyEvent.KEYCODE_MEDIA_PLAY, "pause" to KeyEvent.KEYCODE_MEDIA_PAUSE,
            "next" to KeyEvent.KEYCODE_MEDIA_NEXT, "previous" to KeyEvent.KEYCODE_MEDIA_PREVIOUS,
            "stop" to KeyEvent.KEYCODE_MEDIA_STOP)
    }
}
