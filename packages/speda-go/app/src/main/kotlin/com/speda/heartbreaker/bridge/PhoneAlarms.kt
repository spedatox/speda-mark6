// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.bridge

import android.app.AlarmManager
import android.app.ForegroundServiceStartNotAllowedException
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.util.Log
import com.speda.heartbreaker.MainActivity
import com.speda.heartbreaker.data.SettingsStore
import com.speda.heartbreaker.i18n.AppLocale
import com.speda.heartbreaker.i18n.AppStrings
import com.speda.heartbreaker.i18n.En
import com.speda.heartbreaker.i18n.Tr
import com.speda.heartbreaker.i18n.localeFromWire
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.update
import java.io.File
import java.time.ZonedDateTime

/** The owner's language, for text shown outside the app's own screens. */
internal suspend fun SettingsStore.strings(): AppStrings =
    if (localeFromWire(settings.first().locale) == AppLocale.EN) En else Tr

/**
 * Arms, rings and re-arms the alarms in [AlarmBook]. Ringing itself is
 * [AlarmService], on the alarm audio stream, so it is heard with the ringer silenced.
 */
class PhoneAlarms(context: Context, private val settings: SettingsStore) : AlarmDesk {

    private val app = context.applicationContext
    private val manager = app.getSystemService(AlarmManager::class.java)
    private val notifications = app.getSystemService(NotificationManager::class.java)
    private val book = AlarmBook(AtomicJournalStore(File(app.filesDir, "phone_alarms.json")))

    private val _ringing = MutableStateFlow<Map<String, PhoneAlarm>>(emptyMap())
    /** What is ringing now: drives [AlarmService] and the full-screen page. */
    val ringing: StateFlow<Map<String, PhoneAlarm>> = _ringing

    @Volatile private var text: AppStrings.PhoneTools = Tr.phoneTools

    /** False when an alarm would be armed but the owner could not see or hear it. */
    override fun canRing(): Boolean = manager.canScheduleExactAlarms() && notifications.areNotificationsEnabled() &&
        notifications.getNotificationChannel(RING_CHANNEL)?.importance != NotificationManager.IMPORTANCE_NONE

    override fun list(): List<PhoneAlarm> = book.all()

    /** Saved before it is armed: a crash in between is repaired by the next [rearm]. */
    override fun set(alarm: PhoneAlarm) {
        book.put(alarm)
        arm(alarm)
    }

    override fun cancel(id: String): PhoneAlarm? = book.remove(id)?.also { manager.cancel(fireIntent(id)) }

    private fun arm(alarm: PhoneAlarm) = manager.setAlarmClock(
        AlarmManager.AlarmClockInfo(alarm.at * 1000, PendingIntent.getActivity(app, 0,
            Intent(app, MainActivity::class.java), PendingIntent.FLAG_IMMUTABLE)),
        fireIntent(alarm.id))

    /**
     * Put every saved alarm back into AlarmManager and settle the ones that came due
     * while nothing was armed: ring if it was minutes ago, otherwise say it was missed.
     */
    suspend fun rearm(clockChanged: Boolean = false) {
        if (clockChanged) book.reclock(ZonedDateTime.now())
        val now = ZonedDateTime.now()
        for (alarm in book.all()) {
            if (alarm.at > now.toEpochSecond()) { if (manager.canScheduleExactAlarms()) arm(alarm) }
            else if (now.toEpochSecond() - alarm.at <= LATE_SECONDS) fire(alarm.id)
            else book.takeDue(alarm.id, now)?.let { missed(it) }
        }
        // Repeating alarms settled above moved to their next day.
        if (manager.canScheduleExactAlarms()) book.all().filter { it.repeats && it.at > now.toEpochSecond() }.forEach(::arm)
    }

    /** Ring [id] if it is still due. Safe to call twice for the same ring. */
    suspend fun fire(id: String) {
        val alarm = book.takeDue(id, ZonedDateTime.now()) ?: return
        book.all().firstOrNull { it.id == id }?.let(::arm)
        text = settings.strings().phoneTools
        _ringing.update { it + (id to alarm) }
        try {
            app.startForegroundService(Intent(app, AlarmService::class.java))
        } catch (error: ForegroundServiceStartNotAllowedException) {
            // Only a late alarm settled by background work can land here; an exact alarm is always allowed.
            Log.w("PhoneAlarms", "could not ring in the background", error)
            unanswered(id)
        }
    }

    /** The notification of the longest-ringing alarm. The service makes the sound, so its channel has none. */
    fun ringingNotice(): Notification {
        val t = text
        channel(RING_CHANNEL, t.alarmChannel, sound = false)
        val notice = Notification.Builder(app, RING_CHANNEL)
            .setSmallIcon(android.R.drawable.ic_lock_idle_alarm)
            .setCategory(Notification.CATEGORY_ALARM)
            .setVisibility(Notification.VISIBILITY_PUBLIC)
            .setForegroundServiceBehavior(Notification.FOREGROUND_SERVICE_IMMEDIATE)
            // Its own group, so Android does not fold it in with others and drop the full-screen page.
            .setGroup("ringing")
            .setOngoing(true)
        val alarm = _ringing.value.values.minByOrNull { it.at } ?: return notice.setContentTitle(t.alarm).build()
        val page = PendingIntent.getActivity(app, 0, Intent(app, AlarmActivity::class.java).setData(uri(alarm.id))
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK), PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        return notice.setContentTitle(title(alarm, t))
            .setContentIntent(page)
            .setFullScreenIntent(page, true)
            .addAction(action(t.snooze, ACTION_SNOOZE, alarm))
            .addAction(action(t.dismiss, ACTION_DISMISS, alarm))
            .build()
    }

    /** Stop ringing [id] after nobody answered, and leave word that it rang. */
    suspend fun unanswered(id: String) {
        val alarm = _ringing.value[id] ?: return
        dismiss(id)
        missed(alarm)
    }

    fun dismiss(id: String) = _ringing.update { it - id }

    fun snooze(id: String, label: String) {
        dismiss(id)
        set(PhoneAlarm(id = BridgeJournal.shortId(), kind = "snooze",
            at = System.currentTimeMillis() / 1000 + SNOOZE_SECONDS, label = label))
    }

    private suspend fun missed(alarm: PhoneAlarm) {
        val t = settings.strings().phoneTools
        channel(MISSED_CHANNEL, t.missedChannel, sound = true)
        notifications.notify(alarm.id, MISSED_NOTICE, Notification.Builder(app, MISSED_CHANNEL)
            .setSmallIcon(android.R.drawable.ic_lock_idle_alarm).setContentTitle(t.missed(title(alarm, t)))
            .setWhen(alarm.at * 1000).setShowWhen(true).setAutoCancel(true).build())
    }

    fun title(alarm: PhoneAlarm, t: AppStrings.PhoneTools): String =
        alarm.label.ifEmpty { if (alarm.kind == "timer") t.timer else t.alarm }

    private fun channel(id: String, name: String, sound: Boolean) =
        notifications.createNotificationChannel(NotificationChannel(id, name, NotificationManager.IMPORTANCE_HIGH).apply {
            if (!sound) setSound(null, null)
        })

    private fun action(label: String, action: String, alarm: PhoneAlarm) = Notification.Action.Builder(null, label,
        PendingIntent.getBroadcast(app, 0, receiver(action, alarm.id).putExtra(EXTRA_LABEL, alarm.label),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)).build()

    private fun fireIntent(id: String) =
        PendingIntent.getBroadcast(app, 0, receiver(ACTION_FIRE, id), PendingIntent.FLAG_IMMUTABLE)

    /** The data URI is what keeps each alarm's PendingIntents distinct. */
    private fun receiver(action: String, id: String) = Intent(app, AlarmReceiver::class.java).setAction(action).setData(uri(id))

    companion object {
        const val ACTION_FIRE = "com.speda.heartbreaker.ALARM_FIRE"
        const val ACTION_SNOOZE = "com.speda.heartbreaker.ALARM_SNOOZE"
        const val ACTION_DISMISS = "com.speda.heartbreaker.ALARM_DISMISS"
        const val EXTRA_LABEL = "label"
        private const val RING_CHANNEL = "phone_alarms"
        private const val MISSED_CHANNEL = "phone_alarms_missed"
        const val RING_NOTICE = 1
        private const val MISSED_NOTICE = 2
        private const val LATE_SECONDS = 10 * 60L
        private const val SNOOZE_SECONDS = 9 * 60L
        private fun uri(id: String): Uri = Uri.fromParts("speda-alarm", id, null)
    }
}
