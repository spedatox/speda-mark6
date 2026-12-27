// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.ui.settings

import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.height
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import com.speda.heartbreaker.bridge.BridgeClient
import com.speda.heartbreaker.bridge.CallLog
import com.speda.heartbreaker.i18n.LocalStrings
import kotlinx.coroutines.launch

/** The owner's call rules and recent agent calls. A verdict here teaches every agent, like the keys during a call. */
@Composable
internal fun CallLogSection(load: suspend (suspend (BridgeClient) -> Unit) -> CallLog?) {
    val t = LocalStrings.current.settingsConnections
    val scope = rememberCoroutineScope()
    var log by remember { mutableStateOf<CallLog?>(null) }
    var failed by remember { mutableStateOf(false) }
    var showCalls by remember { mutableStateOf(false) }
    var busy by remember { mutableStateOf(false) }
    fun run(change: suspend (BridgeClient) -> Unit) {
        if (busy) return
        busy = true
        scope.launch {
            val fresh = load(change)
            failed = fresh == null
            if (fresh != null) log = fresh
            busy = false
        }
    }
    LaunchedEffect(Unit) { run {} }

    FieldLabel(t.callRulesTitle)
    Hint(t.callRulesIntro)
    if (failed) Hint(t.callRulesFailed)
    val current = log ?: return
    if (current.rules.isEmpty()) Hint(t.callRulesNone)
    current.rules.forEach { rule ->
        Spacer(Modifier.height(10.dp))
        FieldLabel(rule.words)
        Hint(t.callRuleWhen(rule.once, rule.atNight))
        SettingsButton(t.callRuleEnd, { run { it.endCallRule(rule.id) } })
    }
    if (current.calls.isEmpty()) return
    Spacer(Modifier.height(10.dp))
    SettingsButton(if (showCalls) t.callsHide else t.callsShow, { showCalls = !showCalls })
    if (!showCalls) return
    current.calls.forEach { call ->
        Spacer(Modifier.height(10.dp))
        FieldLabel(call.matter)
        Hint(listOfNotNull(call.agent.uppercase(), call.at, t.callStatuses[call.status] ?: call.status,
            t.callReactions[call.reaction]).joinToString(" · "))
        if (call.canReact) t.callReactions.filterKeys { it != call.reaction }.forEach { (reaction, label) ->
            SettingsButton(label, { run { it.reactToCall(call.id, reaction) } })
        }
    }
}
