// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker

import android.content.Context
import com.speda.heartbreaker.bridge.DeviceBridge
import com.speda.heartbreaker.bridge.PhoneAlarms
import com.speda.heartbreaker.data.Downloader
import com.speda.heartbreaker.data.HealthPoller
import com.speda.heartbreaker.data.IgorApi
import com.speda.heartbreaker.data.MessageCache
import com.speda.heartbreaker.data.PlatformContextProvider
import com.speda.heartbreaker.data.SettingsStore
import com.speda.heartbreaker.data.UplinkStore
import com.speda.heartbreaker.data.VoiceLevels
import com.speda.heartbreaker.health.HealthSyncManager
import com.speda.heartbreaker.push.PushRegistrar
import okhttp3.ConnectionPool
import okhttp3.OkHttpClient
import java.util.concurrent.TimeUnit

/**
 * Manual dependency graph (plan §2 — Hilt is ceremony a solo, single-activity app
 * doesn't need). Constructed once in [HeartbreakerApp] and read from the Activity.
 */
class AppGraph(context: Context) {

    private val appContext = context.applicationContext

    val uplink: UplinkStore = UplinkStore(appContext)
    val settings: SettingsStore = SettingsStore(appContext)
    val platform: PlatformContextProvider = PlatformContextProvider(appContext)

    // The spoken-output meter the orb reacts to. Built here because it needs a
    // Context and a session id that outlives any one turn; silent and harmless
    // until the RECORD_AUDIO permission is granted (see VoiceLevels).
    val voiceLevels: VoiceLevels = VoiceLevels(appContext)

    // Short-lived REST + /health client (ordinary timeouts).
    private val restClient: OkHttpClient = OkHttpClient.Builder()
        .connectTimeout(10, TimeUnit.SECONDS)
        .readTimeout(10, TimeUnit.SECONDS)
        .callTimeout(15, TimeUnit.SECONDS)
        .build()

    // Streaming client — reads idle for the length of a turn; the watchdog owns
    // liveness, so read/call timeouts are disabled (plan §4.1).
    // retryOnConnectionFailure lets OkHttp transparently retry when the mobile
    // network transitions (WiFi ↔ cellular) drop the socket mid-turn.
    private val streamClient: OkHttpClient = OkHttpClient.Builder()
        .connectTimeout(15, TimeUnit.SECONDS)
        .readTimeout(0, TimeUnit.MILLISECONDS)
        .callTimeout(0, TimeUnit.MILLISECONDS)
        .retryOnConnectionFailure(true)
        .connectionPool(ConnectionPool(2, 30, TimeUnit.SECONDS))
        .build()

    val health: HealthPoller = HealthPoller(restClient)
    val api: IgorApi = IgorApi(streamClient = streamClient, restClient = restClient)
    val messageCache: MessageCache = MessageCache(appContext.cacheDir)
    val downloader: Downloader = Downloader(appContext, restClient)

    /** Atomix health sync — Health Connect → Igor (docs/ATOMIX_HEALTH_SYNC.md). */
    val healthSync: HealthSyncManager = HealthSyncManager(appContext, settings, api)

    /** FCM registration — Igor's wake channel for an on-demand health sync. */
    val push: PushRegistrar = PushRegistrar(appContext, uplink, api)

    // The bridge's long-poll holds a request open for up to 25 s while the app is
    // in front, so it gets its own read timeout above that.
    private val bridgeClient: OkHttpClient = restClient.newBuilder()
        .readTimeout(40, TimeUnit.SECONDS)
        .callTimeout(45, TimeUnit.SECONDS)
        .build()

    /** Device bridge — agent tools that run on this phone (docs/architecture/device/BRIDGE_DESIGN.md). */
    val alarms: PhoneAlarms = PhoneAlarms(appContext, settings)
    val bridge: DeviceBridge = DeviceBridge(appContext, uplink, bridgeClient, settings, alarms)
}
