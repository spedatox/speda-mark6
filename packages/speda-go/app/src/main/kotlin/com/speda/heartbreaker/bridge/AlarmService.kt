// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.bridge

import android.app.Service
import android.content.Intent
import android.content.pm.ServiceInfo
import android.media.AudioAttributes
import android.media.MediaPlayer
import android.media.RingtoneManager
import android.os.PowerManager
import android.os.VibrationAttributes
import android.os.VibrationEffect
import android.os.VibratorManager
import android.util.Log
import com.speda.heartbreaker.HeartbreakerApp
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch

/**
 * Makes the noise while anything in [PhoneAlarms.ringing] is unanswered. The sound
 * is played here, not by the notification: Android 16 folds an app's notifications
 * into a group and mutes the ones it folds, which silenced alarms.
 */
class AlarmService : Service() {

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    private val alarms by lazy { (application as HeartbreakerApp).graph.alarms }
    private val vibrator by lazy { getSystemService(VibratorManager::class.java).defaultVibrator }
    private var player: MediaPlayer? = null
    private var watching: Job? = null
    private val limits = mutableMapOf<String, Job>()

    override fun onBind(intent: Intent?) = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        // Required within seconds of every start, even if the alarm was answered meanwhile.
        startForeground(PhoneAlarms.RING_NOTICE, alarms.ringingNotice(), ServiceInfo.FOREGROUND_SERVICE_TYPE_SYSTEM_EXEMPTED)
        if (watching == null) watching = scope.launch {
            alarms.ringing.collect { ringing ->
                limits.keys.filter { it !in ringing }.forEach { limits.remove(it)?.cancel() }
                if (ringing.isEmpty()) {
                    stopForeground(STOP_FOREGROUND_REMOVE)
                    stopSelf()
                    return@collect
                }
                ringing.keys.filter { it !in limits }.forEach { id ->
                    limits[id] = launch { delay(RING_LIMIT_MS); alarms.unanswered(id) }
                }
                startForeground(PhoneAlarms.RING_NOTICE, alarms.ringingNotice(), ServiceInfo.FOREGROUND_SERVICE_TYPE_SYSTEM_EXEMPTED)
                if (player == null) makeNoise()
            }
        }
        return START_NOT_STICKY
    }

    private fun makeNoise() {
        val sound = AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_ALARM)
            .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION).build()
        // The owner's alarm sound may be unset or unreadable; any sound beats none.
        player = listOf(RingtoneManager.TYPE_ALARM, RingtoneManager.TYPE_RINGTONE, RingtoneManager.TYPE_NOTIFICATION)
            .firstNotNullOfOrNull { type ->
                val uri = RingtoneManager.getDefaultUri(type) ?: return@firstNotNullOfOrNull null
                val candidate = MediaPlayer()
                runCatching {
                    candidate.setAudioAttributes(sound)
                    candidate.setWakeMode(this, PowerManager.PARTIAL_WAKE_LOCK)
                    candidate.setDataSource(this, uri)
                    candidate.isLooping = true
                    candidate.prepare()
                    candidate.start()
                    candidate
                }.onFailure { candidate.release(); Log.w("PhoneAlarms", "sound $uri unusable", it) }.getOrNull()
            }
        vibrator.vibrate(VibrationEffect.createWaveform(longArrayOf(0, 600, 400), 0),
            VibrationAttributes.createForUsage(VibrationAttributes.USAGE_ALARM))
    }

    override fun onDestroy() {
        scope.cancel()
        vibrator.cancel()
        player?.release()
        super.onDestroy()
    }

    private companion object { const val RING_LIMIT_MS = 10 * 60 * 1000L }
}
