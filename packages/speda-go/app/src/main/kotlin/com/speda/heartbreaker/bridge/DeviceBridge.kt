// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.bridge

import android.content.Context
import android.os.Build
import android.util.AtomicFile
import android.util.Log
import androidx.work.BackoffPolicy
import androidx.work.Constraints
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.OutOfQuotaPolicy
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import com.speda.heartbreaker.BuildConfig
import com.speda.heartbreaker.data.SettingsStore
import com.speda.heartbreaker.data.UplinkState
import com.speda.heartbreaker.data.UplinkStore
import com.speda.heartbreaker.push.PushRegistrar
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.isActive
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withTimeoutOrNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import okhttp3.OkHttpClient
import java.io.File
import java.security.SecureRandom
import java.util.concurrent.TimeUnit
import kotlin.coroutines.coroutineContext

/** What the settings screen shows. */
data class BridgeStatus(
    val enrolled: Boolean = false,
    val enabled: Boolean = false,
    val push: Boolean = BuildConfig.PUSH_ENABLED,
    val openCommands: Int = 0,
    /** Operation ids whose outcome is unknown until the owner looks. */
    val unknown: List<String> = emptyList(),
    val message: String? = null,
)

/**
 * SPEDA Go's half of the device bridge: enrollment, the manifest, and the three
 * ways a pass starts (push wake, foreground long-poll, 15-minute recovery).
 */
class DeviceBridge(
    context: Context,
    private val uplink: UplinkStore,
    private val http: OkHttpClient,
    settings: SettingsStore,
    alarms: PhoneAlarms,
    calls: AgentCalls,
    inbox: Inbox,
    confirmations: ConfirmDesk,
) {
    private val app = context.applicationContext
    /** Whether SPEDA Go is on screen, which decides if Android lets it open another one. */
    @Volatile var inFront = false
    private val manifestLock = Mutex()
    private val prefs = app.getSharedPreferences("device_bridge", Context.MODE_PRIVATE)
    private val signer = KeystoreBridgeSigner()
    private val journal = BridgeJournal(AtomicJournalStore(File(app.filesDir, "device_bridge_journal.json")))
    private val tools: Map<String, DeviceTool> = listOf(
        DeviceStatusTool(app),
        DeviceAlarmTool(alarms),
        DeviceMediaTool(app),
        DeviceOpenTool(app, settings) { inFront },
        DeviceCallTool(calls) { id ->
            (client() ?: throw java.io.IOException("not connected")).recording(id, File(app.cacheDir, "agent_call_$id.mp3"))
        },
        DeviceNotificationsTool(inbox),
        DeviceNotificationReplyTool(inbox, confirmations),
    ).associateBy { it.name }
    val executor = BridgeExecutor(journal, tools)

    private val _status = MutableStateFlow(BridgeStatus(enrolled = enrollmentId != null, enabled = enabledLocally))
    val status: StateFlow<BridgeStatus> = _status

    private val enrollmentId: String? get() = prefs.getString(KEY_ENROLLMENT, null)
    private val enabledLocally: Boolean get() = prefs.getBoolean(KEY_ENABLED, false)

    private suspend fun client(): BridgeClient? {
        val configured = (uplink.state.first() as? UplinkState.Configured)?.uplink ?: return null
        val id = enrollmentId ?: return null
        return BridgeClient(http, configured.apiBase, configured.apiKey, id, signer)
    }

    /**
     * Turn the bridge on: enroll this phone's key if needed, publish what it can do,
     * then ask the server to enable it. The server refuses without a push identity,
     * and that refusal is shown as is.
     */
    suspend fun enable(): BridgeStatus {
        val configured = (uplink.state.first() as? UplinkState.Configured)?.uplink
            ?: return publish(message = "Connect SPEDA Go to the server first.")
        if (!BuildConfig.PUSH_ENABLED) {
            return publish(message = "This build has no push. The device bridge needs push to reach the phone in seconds.")
        }
        return try {
            if (enrollmentId == null) {
                signer.reset()
                val id = ByteArray(16).also { SecureRandom().nextBytes(it) }.joinToString("") { "%02x".format(it) }
                BridgeClient(http, configured.apiBase, configured.apiKey, id, signer)
                    .enroll(PushRegistrar.deviceId(), "${Build.MANUFACTURER} ${Build.MODEL}".trim(), BuildConfig.VERSION_NAME)
                prefs.edit().putString(KEY_ENROLLMENT, id).putInt(KEY_MANIFEST_VERSION, 0).commit()
            }
            val client = client()!!
            syncManifest(client)
            client.setEnabled(true)
            prefs.edit().putBoolean(KEY_ENABLED, true).commit()
            schedule()
            refresh()
        } catch (error: BridgeHttpError) {
            publish(message = error.message)
        } catch (error: Exception) {
            publish(message = "Could not reach the server: ${error.message.orEmpty().take(120)}")
        }
    }

    suspend fun disable(): BridgeStatus = try {
        client()?.setEnabled(false)
        prefs.edit().putBoolean(KEY_ENABLED, false).commit()
        refresh()
    } catch (error: Exception) {
        publish(message = error.message)
    }

    /** Re-read the server's view of this enrollment. */
    suspend fun refresh(): BridgeStatus {
        val client = client() ?: return publish()
        return try {
            val mine = client.enrollments()["enrollments"]!!.jsonArray.map { it.jsonObject }
                .firstOrNull { it["id"]?.jsonPrimitive?.content == enrollmentId }
            if (mine == null || mine["revoked"]?.jsonPrimitive?.content == "true") {
                // Revoked or forgotten server-side: start over at the next enable.
                prefs.edit().remove(KEY_ENROLLMENT).putBoolean(KEY_ENABLED, false).commit()
                return publish(message = "This phone is no longer enrolled. Turn the bridge on to enroll again.")
            }
            val enabled = mine["enabled"]?.jsonPrimitive?.content == "true"
            prefs.edit().putBoolean(KEY_ENABLED, enabled).commit()
            val open = mine["open_commands"]?.jsonArray?.map { it.jsonObject }.orEmpty()
            val unknown = open.filter { it["status"]?.jsonPrimitive?.content == "unknown" }
                .map { it["operation_id"]!!.jsonPrimitive.content }
            publish(openCommands = open.size - unknown.size, unknown = unknown)
        } catch (error: Exception) {
            publish(message = error.message)
        }
    }

    /** The owner has looked at the phone: stop listing the commands with an unknown outcome. */
    suspend fun resolveUnknown(): BridgeStatus = try {
        val client = client()
        status.value.unknown.forEach { client?.resolve(it) }
        refresh()
    } catch (error: Exception) {
        publish(message = error.message)
    }

    /** When agents may call, and how recent calls went. [change] runs first. Null when the server cannot be reached. */
    suspend fun callLog(change: suspend (BridgeClient) -> Unit = {}): CallLog? = try {
        client()?.let { change(it); it.calls() }
    } catch (error: kotlinx.coroutines.CancellationException) {
        throw error
    } catch (error: Exception) {
        Log.w(TAG, "call log failed: ${error.message}")
        null
    }

    /** Tell the server right away that a permission changed, instead of at the next pass. */
    suspend fun permissionsChanged() {
        if (enabledLocally) runCatching { client()?.let { syncManifest(it) } }
    }

    /** The owner's answer to a message an agent wants to send. The effect is local; only the report needs the network. */
    suspend fun decide(operationId: String, approved: Boolean) {
        executor.decide(operationId, approved) ?: return
        report()
    }

    /** Put open questions back on screen after a restart, and settle the expired ones. */
    suspend fun restoreConfirmations() {
        executor.restoreConfirmations()
        report()
    }

    /** Send results now, or leave them to the next pass. Short enough for a broadcast receiver. */
    private suspend fun report() {
        if (journal.outbox().isEmpty()) return
        runCatching { withTimeoutOrNull(REPORT_MS) { client()?.let { executor.flush(it) } } }
        if (journal.outbox().isNotEmpty()) wake()
    }

    /** One pass: what a push wake and the recovery worker run. */
    suspend fun runPass(waitSeconds: Int = 0) {
        if (!enabledLocally) return
        val client = client() ?: return
        syncManifest(client)
        executor.runOnce(client, waitSeconds)
    }

    /**
     * While the app is in the foreground, keep one long-poll open so a command is
     * picked up in about a second without waiting for push. Cancelled on stop.
     */
    suspend fun foregroundLoop() {
        while (coroutineContext.isActive) {
            if (!enabledLocally) return
            try {
                runPass(waitSeconds = LONG_POLL_SECONDS)
            } catch (error: kotlinx.coroutines.CancellationException) {
                throw error
            } catch (error: Exception) {
                Log.w(TAG, "foreground pass failed: ${error.message}")
                delay(5_000)
            }
        }
    }

    /** Publish the manifest when what the phone can do has changed. Versions only grow. */
    private suspend fun syncManifest(client: BridgeClient) = manifestLock.withLock {
        val capabilities = buildJsonObject {
            executor.capabilities().toSortedMap().forEach { (key, granted) ->
                put(key, buildJsonObject { put("granted", JsonPrimitive(granted)) })
            }
        }
        val fingerprint = BridgeProtocol.digest(capabilities)
        if (fingerprint == prefs.getString(KEY_MANIFEST_HASH, null)) return@withLock
        val version = prefs.getInt(KEY_MANIFEST_VERSION, 0) + 1
        client.publishManifest(version, capabilities, BuildConfig.VERSION_NAME)
        prefs.edit().putInt(KEY_MANIFEST_VERSION, version).putString(KEY_MANIFEST_HASH, fingerprint).commit()
    }

    /** Push wake: run a pass now, as expedited work, queued after any pass in flight. */
    fun wake() {
        val request = OneTimeWorkRequestBuilder<DeviceBridgeWorker>()
            .setExpedited(OutOfQuotaPolicy.RUN_AS_NON_EXPEDITED_WORK_REQUEST)
            .setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build())
            .build()
        // APPEND, never REPLACE: replacing would cancel a pass that may be mid-command.
        WorkManager.getInstance(app).enqueueUniqueWork(WAKE_WORK, ExistingWorkPolicy.APPEND_OR_REPLACE, request)
    }

    /** The 15-minute recovery pass: picks up anything a lost push left behind and flushes results. */
    fun schedule() {
        val request = PeriodicWorkRequestBuilder<DeviceBridgeWorker>(15, TimeUnit.MINUTES)
            .setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build())
            .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 1, TimeUnit.MINUTES)
            .build()
        WorkManager.getInstance(app).enqueueUniquePeriodicWork(RECOVERY_WORK, ExistingPeriodicWorkPolicy.KEEP, request)
    }

    private fun publish(openCommands: Int = _status.value.openCommands,
                        unknown: List<String> = _status.value.unknown, message: String? = null): BridgeStatus =
        BridgeStatus(enrolled = enrollmentId != null, enabled = enabledLocally,
            openCommands = openCommands, unknown = unknown, message = message).also { _status.value = it }

    companion object {
        private const val TAG = "DeviceBridge"
        private const val KEY_ENROLLMENT = "enrollment_id"
        private const val KEY_ENABLED = "enabled"
        private const val KEY_MANIFEST_VERSION = "manifest_version"
        private const val KEY_MANIFEST_HASH = "manifest_hash"
        private const val WAKE_WORK = "device-bridge-wake"
        private const val RECOVERY_WORK = "device-bridge-recovery"
        private const val REPORT_MS = 6_000L
        const val LONG_POLL_SECONDS = 25
    }
}

/** fsync'd atomic replacement: a crash leaves either the old journal or the new one. */
class AtomicJournalStore(file: File) : JournalStore {
    private val atomic = AtomicFile(file)

    override fun read(): String? = runCatching { atomic.readFully().toString(Charsets.UTF_8) }.getOrNull()

    override fun write(text: String) {
        val out = atomic.startWrite()
        try {
            out.write(text.toByteArray(Charsets.UTF_8))
            atomic.finishWrite(out)
        } catch (error: Exception) {
            atomic.failWrite(out)
            throw error
        }
    }
}
