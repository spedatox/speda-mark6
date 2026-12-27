// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.bridge

import android.app.Notification
import android.app.PendingIntent
import android.app.NotificationManager
import android.app.RemoteInput
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.os.Bundle
import android.os.Process
import android.service.notification.NotificationListenerService
import android.service.notification.StatusBarNotification
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.filterNotNull
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import java.util.concurrent.ConcurrentHashMap

/** Android binds this while the owner has notification access switched on. It stores nothing. */
class NotificationReader : NotificationListenerService() {
    override fun onListenerConnected() { connected.value = this }
    override fun onListenerDisconnected() { connected.compareAndSet(this, null) }
    override fun onDestroy() { connected.compareAndSet(this, null); super.onDestroy() }

    companion object { val connected = MutableStateFlow<NotificationReader?>(null) }
}

/**
 * The notification shade, limited to the apps the owner chose. The choice lives
 * only on this phone and is applied before anything else looks at a notification.
 */
class PhoneInbox(context: Context) : Inbox {

    private val app = context.applicationContext
    private val packages = app.packageManager
    private val prefs = app.getSharedPreferences("device_notifications", Context.MODE_PRIVATE)
    private val held = ConcurrentHashMap<String, Held>()

    val component = ComponentName(app, NotificationReader::class.java)

    private class Held(val packageName: String, val action: Notification.Action)

    /** Whether Android lets SPEDA Go read notifications at all. */
    fun access(): Boolean = app.getSystemService(NotificationManager::class.java).isNotificationListenerAccessGranted(component)

    fun chosen(): Set<String> = prefs.getStringSet(KEY_APPS, emptySet()).orEmpty().toSet()

    fun choose(packageName: String, on: Boolean) {
        prefs.edit().putStringSet(KEY_APPS, if (on) chosen() + packageName else chosen() - packageName).apply()
    }

    override fun ready() = access() && chosen().isNotEmpty()

    override fun apps(): List<InstalledApp> = chosen().map(::describe).sortedBy { it.label.lowercase() }

    private fun describe(packageName: String) = InstalledApp(runCatching {
        packages.getApplicationLabel(packages.getApplicationInfo(packageName, 0)).toString()
    }.getOrDefault(packageName), packageName)

    override suspend fun read(): List<PhoneNotice>? =
        active()?.map { notice(it) }?.sortedByDescending { it.at }

    override suspend fun hold(id: String): PhoneNotice? {
        val found = active()?.firstOrNull { idOf(it) == id } ?: return null
        replyAction(found.notification)?.let { held[id] = Held(found.packageName, it) }
        return notice(found)
    }

    override fun release(id: String) { held.remove(id) }

    override suspend fun reply(id: String, message: String): Boolean {
        // The live action first: the app may have replaced the one held since the question was asked.
        val live = active()?.firstOrNull { idOf(it) == id }
        val action = live?.let { replyAction(it.notification) }
            ?: held[id]?.takeIf { it.packageName in chosen() }?.action ?: return false
        val inputs = action.remoteInputs
        val field = inputs.first { it.allowFreeFormInput }
        val intent = Intent()
        RemoteInput.addResultsToIntent(inputs, intent, Bundle().apply { putCharSequence(field.resultKey, message) })
        RemoteInput.setResultsSource(intent, RemoteInput.SOURCE_FREE_FORM_INPUT)
        return try {
            action.actionIntent.send(app, 0, intent)
            true
        } catch (error: PendingIntent.CanceledException) {
            false   // The app withdrew the action, so Android delivered nothing.
        }
    }

    /** The chosen apps' notifications, or null when the reader does not connect. */
    private suspend fun active(): List<StatusBarNotification>? = withContext(Dispatchers.Default) {
        if (!access()) return@withContext null
        val reader = NotificationReader.connected.value ?: run {
            NotificationListenerService.requestRebind(component)
            withTimeoutOrNull(CONNECT_MS) { NotificationReader.connected.filterNotNull().first() }
        } ?: return@withContext null
        val chosen = chosen()
        val mine = reader.activeNotifications.orEmpty().filter {
            it.packageName in chosen && it.packageName != app.packageName && it.user == Process.myUserHandle()
                && it.notification.flags and (Notification.FLAG_ONGOING_EVENT or Notification.FLAG_FOREGROUND_SERVICE) == 0
        }
        fun summary(sbn: StatusBarNotification) = sbn.notification.flags and Notification.FLAG_GROUP_SUMMARY != 0
        val groups = mine.filterNot(::summary).map { it.groupKey }.toSet()
        // "3 new messages" adds nothing when the messages themselves are listed.
        mine.filterNot { summary(it) && it.groupKey in groups }
    }

    private fun title(n: Notification): String =
        (n.extras.getCharSequence(Notification.EXTRA_CONVERSATION_TITLE) ?: n.extras.getCharSequence(Notification.EXTRA_TITLE))
            ?.toString().orEmpty()

    private fun idOf(sbn: StatusBarNotification) =
        noticeId(sbn.key, sbn.notification.shortcutId ?: title(sbn.notification))

    private fun notice(sbn: StatusBarNotification): PhoneNotice {
        val n = sbn.notification
        val text = n.extras.getCharSequence(Notification.EXTRA_BIG_TEXT)
            ?: n.extras.getCharSequenceArray(Notification.EXTRA_TEXT_LINES)?.takeIf { it.isNotEmpty() }?.joinToString("\n")
            ?: n.extras.getCharSequence(Notification.EXTRA_TEXT)
        @Suppress("DEPRECATION")
        val messages = Notification.MessagingStyle.Message.getMessagesFromBundleArray(
            n.extras.getParcelableArray(Notification.EXTRA_MESSAGES))
        return PhoneNotice(idOf(sbn), describe(sbn.packageName), title(n), text?.toString().orEmpty(), sbn.postTime,
            messages.map { NoticeMessage(it.senderPerson?.name?.toString(), it.text?.toString().orEmpty(), it.timestamp) },
            replyAction(n) != null)
    }

    /** A text reply that needs no screen. One that opens the app could not run from here. */
    private fun replyAction(n: Notification): Notification.Action? = n.actions.orEmpty().filter { action ->
        action.remoteInputs.orEmpty().any { it.allowFreeFormInput } && action.actionIntent?.isActivity == false
    }.let { all -> all.firstOrNull { it.semanticAction == Notification.Action.SEMANTIC_ACTION_REPLY } ?: all.firstOrNull() }

    private companion object {
        const val KEY_APPS = "apps"
        const val CONNECT_MS = 5_000L
    }
}
