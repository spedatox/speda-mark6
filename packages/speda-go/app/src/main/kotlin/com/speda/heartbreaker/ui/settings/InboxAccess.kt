// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.ui.settings

import android.content.Intent
import android.net.Uri
import android.provider.Settings
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.platform.LocalContext
import androidx.lifecycle.compose.LifecycleResumeEffect
import com.speda.heartbreaker.AppGraph
import com.speda.heartbreaker.bridge.InstalledApp
import com.speda.heartbreaker.bridge.launcherApps
import com.speda.heartbreaker.i18n.LocalStrings
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

/** Which apps' notifications agents may read. The list is kept on this phone and enforced here. */
@Composable
internal fun InboxAccess(graph: AppGraph) {
    val t = LocalStrings.current.settingsConnections
    val context = LocalContext.current
    var access by remember { mutableStateOf(graph.inbox.access()) }
    var chosen by remember { mutableStateOf(graph.inbox.chosen()) }
    var choosing by remember { mutableStateOf(false) }
    // Granted in system settings, so re-read on return.
    LifecycleResumeEffect(Unit) {
        access = graph.inbox.access()
        onPauseOrDispose { }
    }
    LaunchedEffect(access, chosen) { graph.bridge.permissionsChanged() }

    if (!access) {
        Hint(t.inboxOff)
        SettingsButton(t.inboxOpenSettings, {
            runCatching {
                context.startActivity(Intent(Settings.ACTION_NOTIFICATION_LISTENER_DETAIL_SETTINGS)
                    .putExtra(Settings.EXTRA_NOTIFICATION_LISTENER_COMPONENT_NAME, graph.inbox.component.flattenToString()))
            }.onFailure { context.startActivity(Intent(Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS)) }
        })
        // Android blocks this switch for apps installed from a file until the owner lifts it.
        Hint(t.inboxRestricted)
        SettingsButton(t.inboxAppInfo, {
            context.startActivity(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.fromParts("package", context.packageName, null)))
        })
        return
    }

    val names by produceState(emptyList<String>(), chosen) {
        value = withContext(Dispatchers.Default) { graph.inbox.apps().map { it.label } }
    }
    if (chosen.isEmpty()) Hint(t.inboxNoneChosen) else if (names.isNotEmpty()) Hint(t.inboxChosen(names))
    SettingsButton(if (choosing) t.inboxDone else t.inboxChoose, { choosing = !choosing })
    if (!choosing) return
    // Chosen apps first, as they were when the list opened, so rows do not jump while tapping.
    val installed by produceState(emptyList<InstalledApp>()) {
        val first = graph.inbox.chosen()
        value = withContext(Dispatchers.Default) {
            launcherApps(context.packageManager).filter { it.packageName != context.packageName }
                .sortedByDescending { it.packageName in first }
        }
    }
    installed.forEach { app ->
        ToggleRow(app.label, "", app.packageName in chosen, true) { on ->
            graph.inbox.choose(app.packageName, on)
            chosen = graph.inbox.chosen()
        }
    }
}
