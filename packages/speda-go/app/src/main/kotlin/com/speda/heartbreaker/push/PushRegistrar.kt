// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.push

import android.content.Context
import android.os.Build
import android.util.Log
import com.google.firebase.FirebaseApp
import com.google.android.gms.tasks.Task
import com.google.firebase.installations.FirebaseInstallations
import com.google.firebase.messaging.FirebaseMessaging
import com.speda.heartbreaker.BuildConfig
import com.speda.heartbreaker.data.IgorApi
import com.speda.heartbreaker.data.UplinkState
import com.speda.heartbreaker.data.UplinkStore
import com.speda.heartbreaker.domain.AppConfig
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlin.coroutines.resume

/**
 * Tells Igor where to push.
 *
 * Registration is by **Firebase Installation ID**, not a registration token:
 * firebase-messaging 25.1.x deprecated `getToken`/`onNewToken` outright and the
 * Admin SDKs moved to `Message(fid=…)` to match. Ultron Wear registers the same
 * way against the same `/devices/register` endpoint — `platform` is the only
 * thing separating the two, and it is what keeps a health-sync wake from
 * vibrating the watch.
 *
 * An installation ID only receives messages once Firebase Messaging has registered
 * it, which needs `firebase_messaging_installation_id_enabled` in the manifest.
 *
 * Everything here is best-effort and silent on failure. Push is a convenience
 * over the 15-minute demand poll, not a dependency of it: a build with no
 * google-services.json, a device with no Play Services, or a server that cannot
 * be reached must all leave the app working exactly as before.
 */
class PushRegistrar(
    private val context: Context,
    private val uplink: UplinkStore,
    private val api: IgorApi,
) {

    /** Register this installation with Igor, if push is available at all. */
    suspend fun register() {
        if (!BuildConfig.PUSH_ENABLED) {
            Log.d(TAG, "push disabled at build time (no google-services.json)")
            return
        }
        // Firebase auto-init reads google_app_id out of the generated resources.
        // Absent or malformed, getInstance() throws rather than returning null —
        // hence the check instead of a null test.
        if (FirebaseApp.getApps(context).isEmpty()) {
            Log.w(TAG, "Firebase did not initialise; push unavailable")
            return
        }

        // An ID that Firebase has not registered cannot be reached, so Igor is not told about it.
        // Firebase keeps trying by itself; success arrives in SpedaMessagingService.onRegistered.
        if (!registerWithFirebase()) return
        installationId()?.let { announce(it) }
    }

    /** Tell Igor this installation can now be pushed to. */
    suspend fun announce(fid: String) {
        val state = uplink.state.first()
        val configured = (state as? UplinkState.Configured)?.uplink ?: return
        val config = AppConfig(
            apiBase = configured.apiBase,
            apiKey = configured.apiKey,
            agentId = "atomix",
        )

        val ok = api.registerDevice(config, Companion.deviceId(), PLATFORM, fid)
        Log.i(TAG, if (ok) "registered for push" else "push registration rejected")
    }

    private suspend fun registerWithFirebase(): Boolean =
        finish("register for messages") { FirebaseMessaging.getInstance().register() }.isSuccess

    private suspend fun installationId(): String? =
        finish("read installation id") { FirebaseInstallations.getInstance().id }.getOrNull()

    private suspend fun <T> finish(what: String, start: () -> Task<T>): Result<T> =
        suspendCancellableCoroutine { cont ->
            runCatching {
                start().addOnCompleteListener { task ->
                    cont.resume(if (task.isSuccessful) Result.success(task.result)
                        else Result.failure(task.exception ?: IllegalStateException("cancelled")))
                }
            }.onFailure { cont.resume(Result.failure(it)) }
        }.onFailure { Log.w(TAG, "could not $what: ${it.message}") }

    companion object {
        /**
         * Stable per install, and distinct from the watch's. Igor keys devices on
         * this, so it must not change between launches — model alone would collide
         * if the owner ever ran Speda GO on two identical handsets. The device
         * bridge enrolls under the same id, which is how the server finds the
         * push identity that wakes the phone for a command.
         */
        fun deviceId(): String =
            "speda-go-${Build.MANUFACTURER}-${Build.MODEL}"
                .lowercase()
                .replace(Regex("[^a-z0-9-]+"), "-")
                .trim('-')
                .take(64)

        private const val TAG = "SpedaPush"
        // NOT "wear" — the academic attendance push targets that platform, and
        // a phone answering an attendance ask would be a silent wrong answer.
        private const val PLATFORM = "phone"
    }
}
