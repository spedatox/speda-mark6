// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.data

import android.content.Context
import androidx.datastore.core.DataStore
import androidx.datastore.preferences.core.Preferences
import androidx.datastore.preferences.core.booleanPreferencesKey
import androidx.datastore.preferences.core.edit
import androidx.datastore.preferences.core.intPreferencesKey
import androidx.datastore.preferences.core.longPreferencesKey
import androidx.datastore.preferences.core.stringPreferencesKey
import androidx.datastore.preferences.core.stringSetPreferencesKey
import androidx.datastore.preferences.preferencesDataStore
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.map

/** The slice of store/settings.ts the shell needs (M3). Defaults mirror its DEFAULT. */
data class HbSettings(
    val model: String = DEFAULT_MODEL,
    val userName: String = "",
    val systemPrompt: String = "",
    val temperature: Float = 0.7f,
    /** Android-exclusive: share device location with Speda each turn (opt-in). */
    val locationEnabled: Boolean = false,
    /** Whether the first-launch location permission prompt has already fired. */
    val locationPrompted: Boolean = false,
    /** Atomix health sync — master switch (docs/ATOMIX_HEALTH_SYNC.md §1.1). */
    val healthEnabled: Boolean = false,
    /** Enabled record types, by HealthType.key. Empty set = the defaults. */
    val healthTypes: Set<String> = emptySet(),
    /** Health Connect differential token; blank forces a backfill. */
    val healthChangesToken: String = "",
    /** Epoch millis of the last successful ingest; 0 = never. */
    val healthLastSync: Long = 0L,
    val healthBackfillDone: Boolean = false,
    /** One-time "Atomix can read your health data" banner, per §1.1. */
    val healthNudgeSeen: Boolean = false,
    /** The interface language — Turkish ("tr") by default, mirroring
     *  store/settings.ts's `locale`. Wire value for [com.speda.heartbreaker.i18n.AppLocale]. */
    val locale: String = "tr",
    /** How many times a dropped chat stream re-attaches to its still-running turn
     *  before giving up and showing an error. A detached turn survives on the
     *  backend, so a dropped socket — leaving the app, switching chats, a network
     *  handoff — should be a reconnect, never a failed answer. 0 disables
     *  reconnection. Mirrors store/settings.ts `streamReconnectAttempts`. */
    val streamReconnectAttempts: Int = 5,
    /** Seconds of backend silence before the client gives up on a turn entirely.
     *  Only reached when the backend also reports no live run. Mirrors
     *  store/settings.ts `streamDeadSeconds`. */
    val streamDeadSeconds: Int = 300,
    /** Show the thinking panel and its "Thought for Ns" pill. A purely local
     *  display toggle — off just collapses/hides what already arrived, it does
     *  not ask the backend to stop capturing or sending reasoning (that is
     *  `thinking_visible_enabled`, a backend setting, since it also gates what
     *  gets persisted and shared with every other surface — Telegram included).
     *  Mirrors store/settings.ts `showThinking`. */
    val showThinking: Boolean = true,
    /** Which corner the docked voice orb sits in — the owner drags it there.
     *  Wire value of [com.speda.heartbreaker.domain.OrbCorner]; the phone's
     *  version of store/settings.ts `voiceOrbDock`. */
    val voiceOrbCorner: String = "bottom_end",
    /** Draw glass as a flat fill instead of real backdrop blur. On by default
     *  until the blur's frame cost is measured on a mid-range phone; turning it
     *  off makes the composer float over the transcript and frost it, as the
     *  desktop's mobile layout does. */
    val reduceEffects: Boolean = true,
    /** The deck's look, an id from the generated theme table. Mirrors store/settings.ts `theme`. */
    val theme: String = "stark",
)

/** store/settings.ts DEFAULT.model — the routing default until the owner picks. */
const val DEFAULT_MODEL = "claude-sonnet-4-6"

private val Context.settingsDataStore: DataStore<Preferences> by preferencesDataStore(name = "settings")

class SettingsStore(private val context: Context) {

    private object Keys {
        val MODEL = stringPreferencesKey("model")
        val USER_NAME = stringPreferencesKey("user_name")
        val SYSTEM_PROMPT = stringPreferencesKey("system_prompt")
        val TEMPERATURE = stringPreferencesKey("temperature")
        val LOCATION_ENABLED = booleanPreferencesKey("location_enabled")
        val LOCATION_PROMPTED = booleanPreferencesKey("location_prompted")
        val HEALTH_ENABLED = booleanPreferencesKey("health_enabled")
        val HEALTH_TYPES = stringSetPreferencesKey("health_types")
        val HEALTH_CHANGES_TOKEN = stringPreferencesKey("health_changes_token")
        val HEALTH_LAST_SYNC = longPreferencesKey("health_last_sync")
        val HEALTH_BACKFILL_DONE = booleanPreferencesKey("health_backfill_done")
        val HEALTH_NUDGE_SEEN = booleanPreferencesKey("health_nudge_seen")
        val LOCALE = stringPreferencesKey("locale")
        val STREAM_RECONNECT_ATTEMPTS = intPreferencesKey("stream_reconnect_attempts")
        val STREAM_DEAD_SECONDS = intPreferencesKey("stream_dead_seconds")
        val SHOW_THINKING = booleanPreferencesKey("show_thinking")
        val VOICE_ORB_CORNER = stringPreferencesKey("voice_orb_corner")
        val THEME = stringPreferencesKey("theme")
        val REDUCE_EFFECTS = booleanPreferencesKey("reduce_effects")
    }

    val settings: Flow<HbSettings> = context.settingsDataStore.data.map { p ->
        HbSettings(
            model = p[Keys.MODEL]?.ifEmpty { null } ?: DEFAULT_MODEL,
            userName = p[Keys.USER_NAME].orEmpty(),
            systemPrompt = p[Keys.SYSTEM_PROMPT].orEmpty(),
            temperature = p[Keys.TEMPERATURE]?.toFloatOrNull() ?: 0.7f,
            locationEnabled = p[Keys.LOCATION_ENABLED] ?: false,
            locationPrompted = p[Keys.LOCATION_PROMPTED] ?: false,
            healthEnabled = p[Keys.HEALTH_ENABLED] ?: false,
            healthTypes = p[Keys.HEALTH_TYPES] ?: emptySet(),
            healthChangesToken = p[Keys.HEALTH_CHANGES_TOKEN].orEmpty(),
            healthLastSync = p[Keys.HEALTH_LAST_SYNC] ?: 0L,
            healthBackfillDone = p[Keys.HEALTH_BACKFILL_DONE] ?: false,
            healthNudgeSeen = p[Keys.HEALTH_NUDGE_SEEN] ?: false,
            locale = p[Keys.LOCALE]?.ifEmpty { null } ?: "tr",
            streamReconnectAttempts = p[Keys.STREAM_RECONNECT_ATTEMPTS] ?: 5,
            streamDeadSeconds = p[Keys.STREAM_DEAD_SECONDS] ?: 300,
            showThinking = p[Keys.SHOW_THINKING] ?: true,
            voiceOrbCorner = p[Keys.VOICE_ORB_CORNER]?.ifEmpty { null } ?: "bottom_end",
            reduceEffects = p[Keys.REDUCE_EFFECTS] ?: true,
            theme = p[Keys.THEME] ?: "stark",
        )
    }

    suspend fun setModel(model: String) = context.settingsDataStore.edit { it[Keys.MODEL] = model }.let { }
    suspend fun setUserName(name: String) = context.settingsDataStore.edit { it[Keys.USER_NAME] = name }.let { }
    suspend fun setSystemPrompt(prompt: String) = context.settingsDataStore.edit { it[Keys.SYSTEM_PROMPT] = prompt }.let { }
    suspend fun setTemperature(temp: Float) = context.settingsDataStore.edit { it[Keys.TEMPERATURE] = temp.toString() }.let { }
    suspend fun setLocationEnabled(on: Boolean) = context.settingsDataStore.edit { it[Keys.LOCATION_ENABLED] = on }.let { }
    suspend fun setLocationPrompted(done: Boolean) = context.settingsDataStore.edit { it[Keys.LOCATION_PROMPTED] = done }.let { }
    suspend fun setLocale(locale: String) = context.settingsDataStore.edit { it[Keys.LOCALE] = locale }.let { }
    suspend fun setStreamReconnectAttempts(n: Int) = context.settingsDataStore.edit { it[Keys.STREAM_RECONNECT_ATTEMPTS] = n }.let { }
    suspend fun setStreamDeadSeconds(sec: Int) = context.settingsDataStore.edit { it[Keys.STREAM_DEAD_SECONDS] = sec }.let { }
    suspend fun setShowThinking(on: Boolean) = context.settingsDataStore.edit { it[Keys.SHOW_THINKING] = on }.let { }
    suspend fun setVoiceOrbCorner(wire: String) = context.settingsDataStore.edit { it[Keys.VOICE_ORB_CORNER] = wire }.let { }
    suspend fun setTheme(id: String) = context.settingsDataStore.edit { it[Keys.THEME] = id }.let { }
    suspend fun setReduceEffects(on: Boolean) = context.settingsDataStore.edit { it[Keys.REDUCE_EFFECTS] = on }.let { }

    // ── Atomix health sync ────────────────────────────────────────────────────

    suspend fun setHealthEnabled(on: Boolean) = context.settingsDataStore.edit { it[Keys.HEALTH_ENABLED] = on }.let { }
    suspend fun setHealthTypes(types: Set<String>) = context.settingsDataStore.edit { it[Keys.HEALTH_TYPES] = types }.let { }
    suspend fun setHealthChangesToken(token: String) = context.settingsDataStore.edit { it[Keys.HEALTH_CHANGES_TOKEN] = token }.let { }
    suspend fun setHealthLastSync(epochMillis: Long) = context.settingsDataStore.edit { it[Keys.HEALTH_LAST_SYNC] = epochMillis }.let { }
    suspend fun setHealthBackfillDone(done: Boolean) = context.settingsDataStore.edit { it[Keys.HEALTH_BACKFILL_DONE] = done }.let { }
    suspend fun setHealthNudgeSeen(seen: Boolean) = context.settingsDataStore.edit { it[Keys.HEALTH_NUDGE_SEEN] = seen }.let { }

    /** DISCONNECT + WIPE: forget the token and the backfill flag so a future
     *  re-enable starts clean, and drop the master switch. */
    suspend fun clearHealthSyncState() = context.settingsDataStore.edit {
        it[Keys.HEALTH_ENABLED] = false
        it[Keys.HEALTH_CHANGES_TOKEN] = ""
        it[Keys.HEALTH_LAST_SYNC] = 0L
        it[Keys.HEALTH_BACKFILL_DONE] = false
    }.let { }
}
