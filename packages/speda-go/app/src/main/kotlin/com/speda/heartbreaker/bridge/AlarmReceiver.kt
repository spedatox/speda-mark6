// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.bridge

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.util.Log
import com.speda.heartbreaker.HeartbreakerApp
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch

/** Alarm fires, the ringing notification's buttons, and every event that wipes or shifts armed alarms. */
class AlarmReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val alarms = (context.applicationContext as? HeartbreakerApp)?.graph?.alarms ?: return
        val id = intent.data?.schemeSpecificPart
        val pending = goAsync()
        CoroutineScope(Dispatchers.IO).launch {
            try {
                when (intent.action) {
                    PhoneAlarms.ACTION_FIRE -> id?.let { alarms.fire(it) }
                    PhoneAlarms.ACTION_DISMISS -> id?.let { alarms.dismiss(it) }
                    PhoneAlarms.ACTION_SNOOZE -> id?.let {
                        alarms.snooze(it, intent.getStringExtra(PhoneAlarms.EXTRA_LABEL).orEmpty())
                    }
                    Intent.ACTION_TIME_CHANGED, Intent.ACTION_TIMEZONE_CHANGED -> alarms.rearm(clockChanged = true)
                    Intent.ACTION_BOOT_COMPLETED, Intent.ACTION_MY_PACKAGE_REPLACED -> alarms.rearm()
                }
            } catch (error: Exception) {
                Log.e("PhoneAlarms", "${intent.action} failed", error)
            } finally {
                pending.finish()
            }
        }
    }
}
