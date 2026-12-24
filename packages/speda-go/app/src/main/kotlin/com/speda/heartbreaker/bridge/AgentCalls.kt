// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.bridge

import android.Manifest
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Bundle
import android.telecom.Connection
import android.telecom.PhoneAccount
import android.telecom.PhoneAccountHandle
import android.telecom.TelecomManager
import android.util.Log
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import java.io.File
import java.util.concurrent.ConcurrentHashMap

data class AgentCall(val id: String, val agent: String, val caller: String, val number: String, val recording: File)

/** [outcome] is answered, declined, missed, busy, or not_shown when Android never presented the call. */
data class CallEnd(val outcome: String, val seconds: Int = 0, val heardAll: Boolean = false, val keys: String = "")

/** What the call tool needs from the phone; [AgentCalls] in the app, a double in tests. */
interface CallDesk {
    fun ready(): Boolean
    /** Rings once and returns when the call is over. */
    suspend fun ring(call: AgentCall): CallEnd
}

/**
 * Agent calls through Android's own phone app, the way Phony does it: SPEDA Go is a
 * calling account, so the owner's dialer, headset, car and Do Not Disturb treat an
 * agent as any other caller. Android requires the owner to switch the account on.
 */
class AgentCalls(context: Context) : CallDesk {

    private class Session(val call: AgentCall) {
        val shown = CompletableDeferred<Unit>()
        val end = CompletableDeferred<CallEnd>()
        @Volatile var connection: AgentConnection? = null
        fun finish(result: CallEnd) { end.complete(result); shown.complete(Unit) }
    }

    private val app = context.applicationContext
    private val telecom = app.getSystemService(TelecomManager::class.java)
    private val account = PhoneAccountHandle(ComponentName(app, AgentConnectionService::class.java), "agents")
    private val sessions = ConcurrentHashMap<String, Session>()
    private val line = Mutex()
    val contacts = AgentContacts(app)

    /** Put SPEDA Go on the phone's list of calling accounts. Registering again keeps the owner's choice. */
    fun register() {
        runCatching {
            telecom.registerPhoneAccount(PhoneAccount.builder(account, "SPEDA")
                .setCapabilities(PhoneAccount.CAPABILITY_CALL_PROVIDER)
                .addSupportedUriScheme(PhoneAccount.SCHEME_TEL)
                .build())
        }.onFailure { Log.w(TAG, "calling account could not be registered", it) }
    }

    /** Android 12 and later only tell an app about its own account with this permission. */
    fun permitted() = app.checkSelfPermission(Manifest.permission.READ_PHONE_NUMBERS) == PackageManager.PERMISSION_GRANTED

    override fun ready(): Boolean = runCatching { telecom.getPhoneAccount(account)?.isEnabled == true }.getOrDefault(false)

    fun accountSettings() = Intent(TelecomManager.ACTION_CHANGE_PHONE_ACCOUNTS).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)

    /** One line: a second agent waits until the first has hung up. */
    override suspend fun ring(call: AgentCall): CallEnd = line.withLock {
        val session = Session(call)
        sessions[call.id] = session
        try {
            withContext(Dispatchers.IO) { contacts.ensure(call.agent, call.caller, call.number) }
            telecom.addNewIncomingCall(account, Bundle().apply {
                putParcelable(TelecomManager.EXTRA_INCOMING_CALL_ADDRESS, Uri.fromParts(PhoneAccount.SCHEME_TEL, call.number, null))
                putBundle(TelecomManager.EXTRA_INCOMING_CALL_EXTRAS, Bundle().apply { putString(EXTRA_CALL_ID, call.id) })
            })
            if (withTimeoutOrNull(SHOW_MS) { session.shown.await() } == null) return@withLock CallEnd("not_shown")
            session.end.await()
        } finally {
            sessions.remove(call.id)
            // Reached early only when the caller gave up: stop the ringing with it.
            if (!session.end.isCompleted) withContext(NonCancellable + Dispatchers.Main) { session.connection?.cancel() }
        }
    }

    internal fun connect(context: Context, id: String?): Connection? {
        val session = id?.let(sessions::get) ?: return null
        return AgentConnection(context, session.call, session::finish).also {
            session.connection = it
            session.shown.complete(Unit)
        }
    }

    internal fun connectionOf(id: String): AgentConnection? = sessions[id]?.connection

    internal fun refused(id: String?) { id?.let(sessions::get)?.finish(CallEnd("busy")) }

    companion object {
        internal const val EXTRA_CALL_ID = "com.speda.heartbreaker.CALL_ID"
        private const val TAG = "AgentCall"
        private const val SHOW_MS = 10_000L
    }
}
