// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.ui.settings

import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import com.speda.heartbreaker.AppGraph
import com.speda.heartbreaker.i18n.LocalStrings
import kotlinx.coroutines.launch

/**
 * Settings ▸ Connections ▸ This phone: the owner's switch for the device bridge.
 * Turning it on enrolls this phone's Keystore key and asks the server to enable
 * it; the server's refusal (for example no push registration) is shown as is.
 */
@Composable
internal fun DeviceBridgeSection(graph: AppGraph) {
    val t = LocalStrings.current.settingsConnections
    val scope = rememberCoroutineScope()
    val status by graph.bridge.status.collectAsState()
    var busy by remember { mutableStateOf(false) }

    LaunchedEffect(Unit) { graph.bridge.refresh() }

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
        status.message?.let { Hint(it) }
    }
}
