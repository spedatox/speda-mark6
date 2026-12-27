// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.ui.settings

import android.Manifest
import android.app.NotificationManager
import android.content.Intent
import android.os.Build
import android.provider.Settings
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.platform.LocalContext
import androidx.lifecycle.compose.LifecycleResumeEffect
import com.speda.heartbreaker.AppGraph
import com.speda.heartbreaker.bridge.AgentContacts
import com.speda.heartbreaker.i18n.En
import com.speda.heartbreaker.i18n.LocalStrings
import kotlinx.coroutines.launch

/**
 * Settings ▸ Connections ▸ This phone: the owner's switch for the device bridge.
 * Turning it on enrolls this phone's Keystore key and asks the server to enable
 * it; the server's refusal (for example no push registration) is shown as is.
 */
@Composable
internal fun DeviceBridgeSection(graph: AppGraph) {
    val strings = LocalStrings.current
    val t = strings.settingsConnections
    val scope = rememberCoroutineScope()
    val status by graph.bridge.status.collectAsState()
    var busy by remember { mutableStateOf(false) }

    LaunchedEffect(Unit) { graph.bridge.refresh() }

    val context = LocalContext.current
    val notifications = remember { context.getSystemService(NotificationManager::class.java) }
    var canNotify by remember { mutableStateOf(notifications.areNotificationsEnabled()) }
    var callsReady by remember { mutableStateOf(graph.calls.ready()) }
    var named by remember { mutableStateOf(graph.calls.contacts.permitted()) }
    var calling by remember { mutableStateOf(false) }
    var callFailed by remember { mutableStateOf(false) }
    // Re-read on return, because the owner may have granted it in system settings.
    LifecycleResumeEffect(Unit) {
        canNotify = notifications.areNotificationsEnabled()
        callsReady = graph.calls.ready()
        named = graph.calls.contacts.permitted()
        scope.launch { graph.bridge.permissionsChanged() }
        onPauseOrDispose { }
    }
    // Android stops showing the dialog after a refusal, so then its own settings page is the way.
    val openSystemSettings = {
        context.startActivity(Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS).putExtra(Settings.EXTRA_APP_PACKAGE, context.packageName))
    }
    val askNotifications = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        canNotify = notifications.areNotificationsEnabled()
        if (granted) scope.launch { graph.bridge.permissionsChanged() } else openSystemSettings()
    }

    val callPermissions = (AgentContacts.PERMISSIONS + Manifest.permission.READ_PHONE_NUMBERS).toTypedArray()
    val openCallingAccounts = {
        runCatching { context.startActivity(graph.calls.accountSettings()) }.onFailure {
            context.startActivity(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, android.net.Uri.fromParts("package", context.packageName, null)))
        }
        Unit
    }
    // Without the permission Android hides whether the account is on, so the switch alone is not enough.
    val askCalls = rememberLauncherForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) {
        named = graph.calls.contacts.permitted()
        callsReady = graph.calls.ready()
        if (!callsReady) openCallingAccounts()
    }

    SectionHeader(t.deviceBridge)
    Panel {
        ToggleRow(
            label = t.deviceBridgeToggle,
            subtitle = when {
                !status.push -> t.deviceBridgeNoPush
                status.enabled -> t.deviceBridgeOn
                else -> t.deviceBridgeOff
            },
            checked = status.enabled,
            enabled = !busy && status.push,
        ) { on ->
            busy = true
            scope.launch {
                if (on) graph.bridge.enable() else graph.bridge.disable()
                busy = false
            }
        }
        if (status.enabled && status.openCommands > 0) Hint(t.deviceBridgeWaiting(status.openCommands))
        if (status.unknown.isNotEmpty()) {
            Hint(t.deviceBridgeUnknown(status.unknown.size))
            SettingsButton(t.deviceBridgeChecked, { scope.launch { graph.bridge.resolveUnknown() } })
        }
        if (status.enabled && !canNotify) {
            Hint(t.deviceBridgeNeedsNotifications)
            SettingsButton(t.deviceBridgeAllowNotifications, {
                if (Build.VERSION.SDK_INT >= 33) askNotifications.launch(Manifest.permission.POST_NOTIFICATIONS) else openSystemSettings()
            })
        }
        if (status.enabled) {
            Hint(if (callsReady) t.agentCallsOn else t.agentCallsOff)
            if (callsReady) SettingsButton(t.agentCallsTest, {
                if (!calling) {
                    calling = true
                    callFailed = false
                    scope.launch {
                        callFailed = !graph.testCall(t.agentCallsTestMessage, if (strings === En) "en-US" else "tr-TR")
                        calling = false
                    }
                }
            }) else SettingsButton(if (graph.calls.permitted()) t.agentCallsOpenSettings else t.agentCallsAllow, {
                if (graph.calls.permitted()) openCallingAccounts() else askCalls.launch(callPermissions)
            })
            if (callsReady && !named) {
                Hint(t.agentCallsNeedContacts)
                SettingsButton(t.agentCallsAllowContacts, { askCalls.launch(callPermissions) })
            }
            if (callFailed) Hint(t.agentCallsTestFailed)
            if (callsReady) CallLogSection(graph.bridge::callLog)
            InboxAccess(graph)
        }
        status.message?.let { Hint(it) }
    }
}
