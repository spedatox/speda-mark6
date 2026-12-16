// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.bridge

import android.app.NotificationManager
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.media.AudioManager
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import android.os.BatteryManager
import android.os.PowerManager
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put

/**
 * `device_status`: the phone's live state, read without any runtime permission.
 * Every number is an integer, as the result hash requires (BridgeProtocol).
 */
class DeviceStatusTool(context: Context) : DeviceTool {

    private val app = context.applicationContext

    override val name = "device_status"
    override val capability = "device.status"
    override val effect = false

    override fun granted() = true

    override suspend fun run(arguments: JsonObject): JsonObject {
        val battery = app.registerReceiver(null, IntentFilter(Intent.ACTION_BATTERY_CHANGED))
        val level = battery?.let {
            val scale = it.getIntExtra(BatteryManager.EXTRA_SCALE, -1)
            val raw = it.getIntExtra(BatteryManager.EXTRA_LEVEL, -1)
            if (scale > 0 && raw >= 0) raw * 100 / scale else null
        }
        val plugged = (battery?.getIntExtra(BatteryManager.EXTRA_PLUGGED, 0) ?: 0) != 0

        val connectivity = app.getSystemService(ConnectivityManager::class.java)
        val caps = connectivity?.getNetworkCapabilities(connectivity.activeNetwork)
        val network = when {
            caps == null -> "none"
            caps.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) -> "wifi"
            caps.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR) -> "cellular"
            caps.hasTransport(NetworkCapabilities.TRANSPORT_ETHERNET) -> "ethernet"
            else -> "other"
        }

        val ringer = when (app.getSystemService(AudioManager::class.java)?.ringerMode) {
            AudioManager.RINGER_MODE_SILENT -> "silent"
            AudioManager.RINGER_MODE_VIBRATE -> "vibrate"
            AudioManager.RINGER_MODE_NORMAL -> "normal"
            else -> "unknown"
        }
        val filter = app.getSystemService(NotificationManager::class.java)?.currentInterruptionFilter
        val dnd = filter != null && filter != NotificationManager.INTERRUPTION_FILTER_ALL &&
            filter != NotificationManager.INTERRUPTION_FILTER_UNKNOWN
        val screenOn = app.getSystemService(PowerManager::class.java)?.isInteractive == true

        return buildJsonObject {
            put("status", "ok")
            level?.let { put("battery", it) }
            put("charging", plugged)
            put("network", network)
            put("ringer", ringer)
            put("dnd", dnd)
            put("screen_on", screenOn)
        }
    }
}
