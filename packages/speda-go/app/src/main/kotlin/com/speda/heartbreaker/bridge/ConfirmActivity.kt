// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.bridge

import android.content.Intent
import android.graphics.Color
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.SystemBarStyle
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.speda.heartbreaker.HeartbreakerApp
import com.speda.heartbreaker.data.HbSettings
import com.speda.heartbreaker.designsystem.brand.Brands
import com.speda.heartbreaker.designsystem.theme.HbTheme
import com.speda.heartbreaker.designsystem.theme.LocalHbPalette
import com.speda.heartbreaker.designsystem.type.HbType
import com.speda.heartbreaker.i18n.AppLocale
import com.speda.heartbreaker.i18n.En
import com.speda.heartbreaker.i18n.Tr
import com.speda.heartbreaker.i18n.localeFromWire
import com.speda.heartbreaker.ui.HbText
import kotlinx.coroutines.launch

/** The whole message an agent wants to send as the owner, with Send and Don't send. */
class ConfirmActivity : ComponentActivity() {

    private var id by mutableStateOf("")

    override fun onCreate(savedInstanceState: Bundle?) {
        enableEdgeToEdge(SystemBarStyle.dark(Color.TRANSPARENT), SystemBarStyle.dark(Color.TRANSPARENT))
        super.onCreate(savedInstanceState)
        // A press only counts when no other app is drawn on top of it.
        window.decorView.filterTouchesWhenObscured = true
        id = intent.data?.schemeSpecificPart.orEmpty()
        val graph = (application as HeartbreakerApp).graph
        setContent {
            val settings by graph.settings.settings.collectAsState(HbSettings())
            val open by graph.confirmations.open.collectAsState()
            var restored by remember { mutableStateOf(false) }
            val scope = rememberCoroutineScope()
            // The app may have been restarted since the notification was shown.
            LaunchedEffect(Unit) { runCatching { graph.bridge.restoreConfirmations() }; restored = true }
            val request = open[id]
            LaunchedEffect(request, restored) {
                if (!restored || request != null) return@LaunchedEffect
                // Opened from the summary: settle on one. After an answer the page closes instead of
                // moving to the next question, so a second tap cannot approve something unseen.
                val first = open.values.minByOrNull { it.deadline }
                if (id.isEmpty() && first != null) id = first.operationId else finish()
            }
            val t = (if (localeFromWire(settings.locale) == AppLocale.EN) En else Tr).phoneTools
            HbTheme(accentHex = Brands.BRANDS.getValue(Brands.DEFAULT_AGENT).accent, partyEngaged = false) {
                val palette = LocalHbPalette.current
                Column(Modifier.fillMaxSize().background(palette.void).safeDrawingPadding().padding(24.dp),
                    verticalArrangement = Arrangement.spacedBy(24.dp)) {
                    if (request != null) {
                        HbText(t.replyTo(request.to, request.app), style = HbType.read.copy(fontSize = 22.sp))
                        HbText(request.message, style = HbType.read.copy(fontSize = 18.sp),
                            modifier = Modifier.weight(1f).verticalScroll(rememberScrollState()))
                        Row(Modifier.align(Alignment.CenterHorizontally), horizontalArrangement = Arrangement.spacedBy(16.dp)) {
                            Answer(t.dontSend, palette.text) { scope.launch { graph.bridge.decide(request.operationId, approved = false) } }
                            Answer(t.send, palette.accent) { scope.launch { graph.bridge.decide(request.operationId, approved = true) } }
                        }
                    }
                }
            }
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        id = intent.data?.schemeSpecificPart.orEmpty()
    }
}
