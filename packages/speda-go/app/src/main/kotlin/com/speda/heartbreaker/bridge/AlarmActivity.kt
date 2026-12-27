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
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.speda.heartbreaker.HeartbreakerApp
import com.speda.heartbreaker.data.HbSettings
import com.speda.heartbreaker.designsystem.theme.HbTheme
import com.speda.heartbreaker.designsystem.type.HbType
import com.speda.heartbreaker.designsystem.brand.Brands
import com.speda.heartbreaker.designsystem.theme.LocalHbPalette
import com.speda.heartbreaker.i18n.AppLocale
import com.speda.heartbreaker.i18n.En
import com.speda.heartbreaker.i18n.Tr
import com.speda.heartbreaker.i18n.localeFromWire
import com.speda.heartbreaker.ui.HbText
import java.time.LocalTime
import java.time.format.DateTimeFormatter

/** The full-screen page of a ringing alarm, shown over the lock screen. Closes when the ringing stops. */
class AlarmActivity : ComponentActivity() {

    private var id by mutableStateOf("")

    override fun onCreate(savedInstanceState: Bundle?) {
        enableEdgeToEdge(SystemBarStyle.dark(Color.TRANSPARENT), SystemBarStyle.dark(Color.TRANSPARENT))
        super.onCreate(savedInstanceState)
        setShowWhenLocked(true)
        setTurnScreenOn(true)
        id = intent.data?.schemeSpecificPart.orEmpty()
        val graph = (application as HeartbreakerApp).graph
        setContent {
            val settings by graph.settings.settings.collectAsState(HbSettings())
            val ringing by graph.alarms.ringing.collectAsState()
            val alarm = ringing[id]
            LaunchedEffect(alarm) { if (alarm == null) finish() }
            val t = (if (localeFromWire(settings.locale) == AppLocale.EN) En else Tr).phoneTools
            HbTheme(accentHex = Brands.BRANDS.getValue(Brands.DEFAULT_AGENT).accent, partyEngaged = false) {
                val palette = LocalHbPalette.current
                Column(Modifier.fillMaxSize().background(palette.void).safeDrawingPadding().padding(32.dp),
                    verticalArrangement = Arrangement.spacedBy(28.dp, Alignment.CenterVertically),
                    horizontalAlignment = Alignment.CenterHorizontally) {
                    if (alarm != null) {
                        HbText(LocalTime.now().format(DateTimeFormatter.ofPattern("HH:mm")), style = HbType.read.copy(fontSize = 72.sp))
                        HbText(graph.alarms.title(alarm, t), style = HbType.read.copy(fontSize = 22.sp, textAlign = TextAlign.Center))
                        Row(horizontalArrangement = Arrangement.spacedBy(16.dp)) {
                            Answer(t.snooze, palette.text) { graph.alarms.snooze(alarm.id, alarm.label) }
                            Answer(t.dismiss, palette.accent) { graph.alarms.dismiss(alarm.id) }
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

/** Sized for someone who has just been woken up. */
@Composable
internal fun Answer(label: String, tint: androidx.compose.ui.graphics.Color, onClick: () -> Unit) {
    Box(Modifier.clip(CircleShape).background(tint.copy(alpha = 0.16f)).clickable(onClick = onClick)
        .widthIn(min = 140.dp).heightIn(min = 72.dp).padding(horizontal = 24.dp), contentAlignment = Alignment.Center) {
        HbText(label, style = HbType.read.copy(fontSize = 19.sp), color = tint)
    }
}
