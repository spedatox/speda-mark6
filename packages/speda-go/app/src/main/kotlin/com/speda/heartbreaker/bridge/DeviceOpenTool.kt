// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.bridge

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.SearchManager
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.provider.MediaStore
import com.speda.heartbreaker.data.SettingsStore
import com.speda.heartbreaker.i18n.AppStrings
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.add
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import java.util.concurrent.atomic.AtomicInteger

/** An app with a launcher icon. */
data class InstalledApp(val label: String, val packageName: String)

/** The app meant by [name]: an exact package id or launcher name, ignoring case. More than one means ambiguous. */
fun matchApps(name: String, installed: List<InstalledApp>): List<InstalledApp> =
    installed.filter { it.packageName == name.trim() }.ifEmpty { installed.filter { it.label.trim().equals(name.trim(), ignoreCase = true) } }

/** Every app with a launcher icon, by name. */
fun launcherApps(packages: PackageManager): List<InstalledApp> = packages
    .queryIntentActivities(Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER), 0)
    .map { InstalledApp(it.loadLabel(packages).toString(), it.activityInfo.packageName) }
    .distinctBy { it.packageName }.sortedBy { it.label.lowercase() }

/**
 * `device_open`: directions, apps, links and music search. Android refuses to
 * start a screen from the background, so unless SPEDA Go is in front this posts
 * a notification to tap, and the result says so.
 */
class DeviceOpenTool(
    context: Context,
    private val settings: SettingsStore,
    private val inFront: () -> Boolean,
) : DeviceTool {

    private val app = context.applicationContext
    private val packages = app.packageManager
    private val notifications = app.getSystemService(NotificationManager::class.java)
    private val requests = AtomicInteger((System.currentTimeMillis() / 1000).toInt())

    override val name = "device_open"
    override val capability = "device.open"
    override val effect = true

    /** Without notifications it would only work while the app is open, so it is not offered. */
    override fun granted() = notifications.areNotificationsEnabled() &&
        notifications.getNotificationChannel(CHANNEL)?.importance != NotificationManager.IMPORTANCE_NONE

    override suspend fun run(arguments: JsonObject): JsonObject {
        val t = settings.strings().phoneTools
        return when (arguments.text("action")) {
            "navigate" -> {
                val destination = arguments.text("destination") ?: return refused("bad_arguments", "Navigation needs a destination.")
                val mode = when (arguments.text("mode")) { "walking" -> "w"; "bicycling" -> "b"; else -> "d" }
                val query = Uri.encode(destination)
                deliver(t, t.navigateTo(destination), Intent(Intent.ACTION_VIEW, Uri.parse("google.navigation:q=$query&mode=$mode")),
                    Intent(Intent.ACTION_VIEW, Uri.parse("geo:0,0?q=$query")))
            }
            "url" -> {
                val uri = Uri.parse(arguments.text("url") ?: return refused("bad_arguments", "A url is needed."))
                if (uri.scheme?.lowercase() !in setOf("http", "https") || uri.host.isNullOrEmpty())
                    return refused("bad_arguments", "Only http and https addresses can be opened.")
                deliver(t, t.openLink(uri.host!!), Intent(Intent.ACTION_VIEW, uri).addCategory(Intent.CATEGORY_BROWSABLE))
            }
            "app" -> {
                val wanted = arguments.text("app") ?: return refused("bad_arguments", "An app name is needed.")
                val found = pick(wanted) { return it }
                deliver(t, t.openApp(found.label), packages.getLaunchIntentForPackage(found.packageName)
                    ?: return refused("no_app", "${found.label} cannot be opened."))
            }
            "play" -> {
                val query = arguments.text("query") ?: return refused("bad_arguments", "Say what to play.")
                val player = arguments.text("app")?.let { wanted -> pick(wanted) { return it } }
                deliver(t, t.playMusic(query), Intent(MediaStore.INTENT_ACTION_MEDIA_PLAY_FROM_SEARCH)
                    .putExtra(MediaStore.EXTRA_MEDIA_FOCUS, "vnd.android.cursor.item/*")
                    .putExtra(SearchManager.QUERY, query)
                    .setPackage(player?.packageName))
            }
            else -> refused("bad_arguments", "Unknown action.")
        }
    }

    private inline fun pick(wanted: String, otherwise: (JsonObject) -> Nothing): InstalledApp {
        val installed = launcherApps(packages)
        val found = matchApps(wanted, installed)
        return found.singleOrNull() ?: otherwise(buildJsonObject {
            put("status", "failed")
            put("code", if (found.isEmpty()) "app_not_found" else "app_ambiguous")
            put("message", "Choose one of these by package id. Nothing was opened.")
            put("apps", buildJsonArray { found.ifEmpty { installed }.take(APP_LIMIT).forEach { add("${it.label} (${it.packageName})") } })
        })
    }

    /** Start the first intent something on the phone can handle, or offer it as a notification. */
    private fun deliver(t: AppStrings.PhoneTools, title: String, vararg choices: Intent): JsonObject {
        val intent = choices.firstOrNull { it.resolveActivity(packages) != null }
            ?: return refused("no_app", "No app on this phone can open that.")
        intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        val opened = inFront()
        if (opened) app.startActivity(intent) else offer(t, title, intent)
        return buildJsonObject {
            put("status", "ok")
            put("delivered", if (opened) "opened" else "notification")
            intent.resolveActivity(packages)?.packageName?.let { put("app", it) }
            if (!opened) put("message", "Nothing has opened yet: a notification is waiting for the owner to tap it.")
        }
    }

    private fun offer(t: AppStrings.PhoneTools, title: String, intent: Intent) {
        notifications.createNotificationChannel(NotificationChannel(CHANNEL, t.requestChannel, NotificationManager.IMPORTANCE_HIGH))
        val request = requests.incrementAndGet()
        notifications.notify("open", request, Notification.Builder(app, CHANNEL)
            .setSmallIcon(android.R.drawable.ic_menu_directions)
            .setContentTitle(title).setContentText(t.tapToOpen)
            .setAutoCancel(true).setTimeoutAfter(OFFER_LIMIT_MS)
            .setContentIntent(PendingIntent.getActivity(app, request, intent,
                PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_ONE_SHOT))
            .build())
    }

    private companion object {
        const val CHANNEL = "phone_requests"
        const val APP_LIMIT = 200
        const val OFFER_LIMIT_MS = 60 * 60 * 1000L
    }
}
