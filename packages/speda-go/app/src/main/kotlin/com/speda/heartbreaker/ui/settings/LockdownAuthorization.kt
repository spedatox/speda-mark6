// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.ui.settings

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.speda.heartbreaker.data.IgorApi
import com.speda.heartbreaker.designsystem.theme.LocalHbPalette
import com.speda.heartbreaker.designsystem.theme.Tone
import com.speda.heartbreaker.designsystem.type.HbType
import com.speda.heartbreaker.domain.AppConfig
import com.speda.heartbreaker.i18n.LocalStrings
import com.speda.heartbreaker.ui.HbText
import java.text.DateFormat
import java.util.Date
import kotlinx.coroutines.launch

/** When a lockdown lifts itself, in the phone's own date style. */
internal fun liftTime(until: Long): String =
    DateFormat.getDateTimeInstance(DateFormat.MEDIUM, DateFormat.SHORT).format(Date(until * 1000))

/** The passphrase form. It goes straight to the server: never the transcript, never a log line. */
@Composable
internal fun LockdownPassphrase(config: AppConfig, api: IgorApi, onCancel: () -> Unit, onEngaged: () -> Unit) {
    val palette = LocalHbPalette.current
    val t = LocalStrings.current
    val p = t.protocols
    val scope = rememberCoroutineScope()
    var passphrase by remember { mutableStateOf("") }
    var busy by remember { mutableStateOf(false) }
    var failed by remember { mutableStateOf(false) }

    HbText(p.engagePassphraseHint, style = HbType.readout.copy(fontSize = 11.5.sp), color = palette.textFaint)
    Spacer(Modifier.height(10.dp))
    GlassField(
        passphrase,
        { passphrase = it; failed = false },
        placeholder = p.passphrasePlaceholder,
        singleLine = true,
        visualTransformation = PasswordVisualTransformation(),
    )
    if (failed) {
        Spacer(Modifier.height(8.dp))
        HbText(p.authorizationFailed, style = HbType.readout.copy(fontSize = 11.sp), color = palette.red)
    }
    Spacer(Modifier.height(10.dp))
    Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
        SettingsButton(
            if (busy) p.authorizing else p.authorize,
            enabled = !busy && passphrase.isNotBlank(),
            tint = palette.red,
            onClick = {
                busy = true
                failed = false
                scope.launch {
                    val ok = api.engageLockdown(config, passphrase.trim())
                    busy = false
                    passphrase = ""
                    if (ok) onEngaged() else failed = true
                }
            },
        )
        SettingsButton(t.common.cancel, onClick = onCancel, enabled = !busy, tint = palette.textDim)
    }
}

/** The window an agent opens when the owner asks for a lockdown in chat. */
@Composable
internal fun LockdownAuthorization(config: AppConfig, api: IgorApi, reason: String, onClose: () -> Unit) {
    val palette = LocalHbPalette.current
    val p = LocalStrings.current.protocols
    Box(
        Modifier
            .fillMaxSize()
            .background(Tone.inkNight.copy(alpha = 0.949f))
            // Swallows touches so nothing behind the window can be pressed through it.
            .clickable(remember { MutableInteractionSource() }, indication = null, onClick = {})
            .imePadding()
            .padding(20.dp),
        contentAlignment = Alignment.Center,
    ) {
        Column(Modifier.widthIn(max = 460.dp)) {
            HbText(p.lockdownTitle, style = HbType.headerBar.copy(fontSize = 20.sp), color = palette.red)
            if (reason.isNotBlank()) {
                Spacer(Modifier.height(8.dp))
                HbText("${p.lockdownThreat}: $reason", style = HbType.read.copy(fontSize = 14.sp), color = palette.textDim)
            }
            Spacer(Modifier.height(14.dp))
            Panel { LockdownPassphrase(config, api, onCancel = onClose, onEngaged = onClose) }
        }
    }
}
