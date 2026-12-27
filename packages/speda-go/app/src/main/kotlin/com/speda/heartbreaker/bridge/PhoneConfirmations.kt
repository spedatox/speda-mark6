// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.bridge

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.util.Log
import com.speda.heartbreaker.HeartbreakerApp
import com.speda.heartbreaker.data.SettingsStore
import com.speda.heartbreaker.i18n.AppStrings
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

/** A message waiting for the owner's approval, exactly as it would be sent. */
data class Confirmation(val operationId: String, val to: String, val app: String, val message: String, val deadline: Double)

/** Where the owner is asked. */
interface ConfirmDesk {
    fun ready(): Boolean
    suspend fun show(request: Confirmation)
    suspend fun close(operationId: String, failedAfterApproval: Boolean)
}

/**
 * The approval notification (BRIDGE_DESIGN §7). Send needs the phone unlocked.
 * Tapping it opens [ConfirmActivity] with the whole message, because a
 * notification cuts long text off and the owner must see all of what they approve.
 */
class PhoneConfirmations(context: Context, private val settings: SettingsStore) : ConfirmDesk {

    private val app = context.applicationContext
    private val notifications = app.getSystemService(NotificationManager::class.java)
    private val _open = MutableStateFlow<Map<String, Confirmation>>(emptyMap())
    val open: StateFlow<Map<String, Confirmation>> = _open

    override fun ready() = notifications.areNotificationsEnabled() &&
        notifications.getNotificationChannel(CHANNEL)?.importance != NotificationManager.IMPORTANCE_NONE

    override suspend fun show(request: Confirmation) {
        val t = settings.strings().phoneTools
        _open.update { it + (request.operationId to request) }
        val left = (request.deadline * 1000).toLong() - System.currentTimeMillis()
        summarize(t)
        notifications.notify(request.operationId, NOTICE, builder(t).setGroup(GROUP)
            .setContentTitle(t.replyTo(request.to, request.app))
            .setContentText(request.message)
            .setStyle(Notification.BigTextStyle().bigText(request.message))
            .setCategory(Notification.CATEGORY_MESSAGE)
            .setOnlyAlertOnce(true)
            // Just past the deadline, so the timeout is never mistaken for a swipe.
            .setTimeoutAfter(left.coerceAtLeast(0) + 500)
            .setContentIntent(page(request.operationId))
            .setDeleteIntent(press(ACTION_CANCEL, request.operationId))
            .addAction(Notification.Action.Builder(null, t.send, press(ACTION_SEND, request.operationId))
                .setAuthenticationRequired(true).build())
            .addAction(Notification.Action.Builder(null, t.dontSend, press(ACTION_CANCEL, request.operationId)).build())
            .build())
    }

    override suspend fun close(operationId: String, failedAfterApproval: Boolean) {
        val request = _open.value[operationId]
        _open.update { it - operationId }
        notifications.cancel(operationId, NOTICE)
        val t = settings.strings().phoneTools
        summarize(t)
        if (!failedAfterApproval) return
        // The owner pressed Send, so silence would read as sent.
        notifications.notify(operationId, FAILED_NOTICE, builder(t)
            .setContentTitle(if (request == null) t.notSentTitle else t.notSentTo(request.to))
            .setContentText(t.notSentHint).setAutoCancel(true).build())
    }

    /**
     * A group with its own summary. Without one, Android 16 bundles these with other
     * SPEDA Go notifications, which hides the buttons and mutes them. Android shows
     * the summary only when several questions wait.
     */
    private fun summarize(t: AppStrings.PhoneTools) {
        if (_open.value.isEmpty()) notifications.cancel(SUMMARY)
        else notifications.notify(SUMMARY, builder(t).setGroup(GROUP).setGroupSummary(true)
            .setGroupAlertBehavior(Notification.GROUP_ALERT_CHILDREN).setOnlyAlertOnce(true)
            .setContentTitle(t.confirmChannel).setContentIntent(page("")).build())
    }

    /** The full-message page. An empty id means whichever question ends first. */
    private fun page(operationId: String) = PendingIntent.getActivity(app, 0, Intent(app, ConfirmActivity::class.java)
        .setData(uri(operationId)).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK), PendingIntent.FLAG_IMMUTABLE)

    private fun builder(t: AppStrings.PhoneTools): Notification.Builder {
        notifications.createNotificationChannel(NotificationChannel(CHANNEL, t.confirmChannel, NotificationManager.IMPORTANCE_HIGH))
        return Notification.Builder(app, CHANNEL).setSmallIcon(android.R.drawable.ic_menu_send)
    }

    private fun press(action: String, operationId: String) = PendingIntent.getBroadcast(app, 0,
        Intent(app, ConfirmReceiver::class.java).setAction(action).setData(uri(operationId)), PendingIntent.FLAG_IMMUTABLE)

    companion object {
        const val ACTION_SEND = "com.speda.heartbreaker.CONFIRM_SEND"
        const val ACTION_CANCEL = "com.speda.heartbreaker.CONFIRM_CANCEL"
        private const val CHANNEL = "phone_confirm"
        private const val NOTICE = 1
        private const val FAILED_NOTICE = 2
        private const val SUMMARY = 0x5e9d
        private const val GROUP = "confirm"
        private fun uri(id: String): Uri = Uri.fromParts("speda-confirm", id, null)
    }
}

/** The approval's buttons, its dismissal or expiry, and a reboot that cleared it. Not exported. */
class ConfirmReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val bridge = (context.applicationContext as? HeartbreakerApp)?.graph?.bridge ?: return
        val id = intent.data?.schemeSpecificPart
        val pending = goAsync()
        CoroutineScope(Dispatchers.IO).launch {
            try {
                when (intent.action) {
                    PhoneConfirmations.ACTION_SEND -> id?.let { bridge.decide(it, approved = true) }
                    PhoneConfirmations.ACTION_CANCEL -> id?.let { bridge.decide(it, approved = false) }
                    Intent.ACTION_BOOT_COMPLETED -> bridge.restoreConfirmations()
                }
            } catch (error: Exception) {
                Log.e("PhoneConfirmations", "${intent.action} failed", error)
            } finally {
                pending.finish()
            }
        }
    }
}
