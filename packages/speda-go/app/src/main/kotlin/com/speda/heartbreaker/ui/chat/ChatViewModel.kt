// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.ui.chat

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.speda.heartbreaker.data.ActiveRun
import com.speda.heartbreaker.data.IgorApi
import com.speda.heartbreaker.data.ImageBlock
import com.speda.heartbreaker.data.MessageCache
import com.speda.heartbreaker.data.MessageJson
import com.speda.heartbreaker.data.SseEvent
import com.speda.heartbreaker.domain.AppConfig
import com.speda.heartbreaker.domain.ChatAction
import com.speda.heartbreaker.domain.ChatMessage
import com.speda.heartbreaker.domain.ChatState
import com.speda.heartbreaker.domain.Role
import com.speda.heartbreaker.domain.UploadedFile
import com.speda.heartbreaker.domain.Watchdog
import com.speda.heartbreaker.domain.reduce
import com.speda.heartbreaker.domain.*
import com.speda.heartbreaker.data.watchSessionWorkers
import com.speda.heartbreaker.data.WorkerCard
import com.speda.heartbreaker.data.ApiFailure
import com.speda.heartbreaker.data.ClientContext
import com.speda.heartbreaker.designsystem.brand.Brands
import com.speda.heartbreaker.i18n.AppStrings
import com.speda.heartbreaker.i18n.Tr
import kotlinx.collections.immutable.toPersistentList
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Job
import kotlinx.coroutines.cancel
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.firstOrNull
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import com.speda.heartbreaker.data.PendingAsk
import com.speda.heartbreaker.data.SkyfallArm
import com.speda.heartbreaker.data.VoiceLevels
import com.speda.heartbreaker.data.VoiceSpeaker
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.decodeFromJsonElement
import java.util.UUID

/**
 * The chat engine — a Kotlin port of ChatMain.tsx's send/stop/reattach pipeline
 * over the [reduce] store. Holds one [ChatState]; the UI observes [state] and
 * calls the intent methods.
 *
 * Faithful to the web mechanism-for-mechanism: chunk coalescing (one flush per
 * ~frame), the phase-specific watchdog, abort-on-switch, reattach to detached
 * runs, title polling, and the offline transcript mirror.
 */
class ChatViewModel(
    private val api: IgorApi,
    private val cache: MessageCache,
    /** The spoken-output meter. Owned by the graph because it needs a Context
     *  and a session id that outlives any one turn; this only drives it. */
    private val levels: VoiceLevels,
) : ViewModel() {

    private val _state = MutableStateFlow(ChatState())
    val state: StateFlow<ChatState> = _state.asStateFlow()
    private val protocolJson = Json { ignoreUnknownKeys = true }
    private var viewEpoch = 0L
    private val _viewScope = MutableStateFlow(0L)
    val viewScope = _viewScope.asStateFlow()
    private var sessionLoadJob: Job? = null
    private var liveListJob: Job? = null
    /** The open chat and the activity its transcript was last checked against. */
    private var seenActivity: Pair<Int, String>? = null
    /** Bubbles deleted from this view; a reload must not bring them back. */
    private val dropped = mutableSetOf<String>()
    private var roomJob: Job? = null
    private var workerFeedJob: Job? = null
    private var feedSession: Int? = null
    private val _roomError = MutableStateFlow<String?>(null)
    val roomError = _roomError.asStateFlow()
    private val _roomConnection = MutableStateFlow<String?>(null)
    val roomConnection = _roomConnection.asStateFlow()
    private val _workerStatus = MutableStateFlow<String?>(null)
    val workerStatus = _workerStatus.asStateFlow()
    private val _membershipBusy = MutableStateFlow(false)
    val membershipBusy = _membershipBusy.asStateFlow()
    var canvasEnabled = true
    var canvasMaxPanels = 10
    private val steering by lazy {
        LiveSteering(viewModelScope,
            target = {
                val cfg = state.value.config
                val rid = runId
                if (cfg == null || rid == null || !state.value.isStreaming) null else SteeringTarget(cfg, rid,
                    state.value.activeSessionId, state.value.messages.lastOrNull { it.isStreaming && it.coordinationStepId != null }?.coordinationStepId, viewEpoch)
            },
            sameView = { it.view == viewEpoch && it.config == state.value.config && it.sessionId == state.value.activeSessionId },
            send = { source, text, id -> api.steerRun(source.config, source.requestId, text, id, source.stepId) },
            accepted = { source, text, id -> dispatch(ChatAction.AddUserMessage(ChatMessage("steering:$id", Role.User, text, sessionId = source.sessionId))) },
            notice = { _roomError.value = it })
    }

    /* ── Voice ───────────────────────────────────────────────────────────────
     * Whether replies are SPOKEN. It rides here rather than in [ChatState]
     * because it is not part of the transcript and must not be reduced into one:
     * it is a property of how the owner is using the app right now, and it
     * survives switching session the way the screen brightness does.
     *
     * It changes the turn as well as the playback. A turn sent with this on
     * carries `voice: true` in its client context, which swaps the backend's
     * whole brief: plain spoken prose, and anything that can be SHOWN staged as
     * a window instead of said (igor core/surface.py). */
    private val _voiceOn = MutableStateFlow(false)
    val voiceOn: StateFlow<Boolean> = _voiceOn.asStateFlow()

    /** What the voice is doing — for whatever is drawing the orb. */
    private val _voiceState = MutableStateFlow(VoiceSpeaker.State.IDLE)
    val voiceState: StateFlow<VoiceSpeaker.State> = _voiceState.asStateFlow()

    /** How loud the agent is right now, 0..1 — what the orb reacts to. Zero
     *  throughout when the microphone permission was never granted, which the
     *  orb treats as "animate yourself" rather than as an error. */
    val voiceLevel: StateFlow<Float> get() = levels.level

    /** The speaker for the turn in flight. One per turn: it holds the fence
     *  state of the reply it is filtering, so it can never be reused. */
    private var speaker: VoiceSpeaker? = null
    private val speechChain = mutableSetOf<VoiceSpeaker>()
    private var spokenStep: String? = null
    private data class VoiceRecording(val text: String, val clips: List<ByteArray>)
    private val voiceRecordings = linkedMapOf<String, VoiceRecording>()

    private fun rememberVoice(id: String, text: String, clips: List<ByteArray>) {
        voiceRecordings.remove(id)
        voiceRecordings[id] = VoiceRecording(text, clips)
        var bytes = voiceRecordings.values.sumOf { recording -> recording.clips.sumOf { it.size } }
        while (bytes > 32 * 1024 * 1024 && voiceRecordings.isNotEmpty()) {
            val oldest = voiceRecordings.keys.first()
            bytes -= voiceRecordings.remove(oldest)!!.clips.sumOf { it.size }
        }
    }

    /** Replay retained audio, or synthesize a historical answer once and retain it. */
    fun replayVoice(messageId: String) {
        val current = state.value
        val cfg = current.config ?: return
        val message = current.messages.firstOrNull { it.id == messageId } ?: return
        if (!_voiceOn.value || current.isStreaming || message.isStreaming ||
            message.role != Role.Assistant || message.content.isBlank()
        ) return
        stopSpeaking()
        val recording = voiceRecordings[messageId]?.takeIf { it.text == message.content }
        speaker = VoiceSpeaker(
            api, cfg, message.speaker ?: cfg.agentId, viewModelScope, levels.sessionId,
            replayAudio = recording?.clips,
            onRecording = { text, clips -> rememberVoice(messageId, text, clips) },
        ) { st ->
            _voiceState.value = st
            if (st == VoiceSpeaker.State.IDLE) levels.stop()
        }
        speaker?.let { speechChain.add(it) }
        levels.start()
        _voiceState.value = if (recording == null) VoiceSpeaker.State.THINKING else VoiceSpeaker.State.SPEAKING
        if (recording == null) {
            speaker?.feed(message.content)
            speaker?.finish()
        }
    }

    fun setVoice(on: Boolean) {
        if (_voiceOn.value == on) return
        _voiceOn.value = on
        if (!on) stopSpeaking()
    }

    /** Cut playback without leaving voice mode — the owner has heard enough. */
    fun stopSpeaking() {
        (speechChain.toList() + listOfNotNull(speaker)).distinct().forEach { it.stop() }
        speechChain.clear()
        speaker = null
        spokenStep = null
        levels.stop()
        _voiceState.value = VoiceSpeaker.State.IDLE
    }

    private fun roomSpeaker(step: String?, agentId: String, cfg: AppConfig) {
        if (!_voiceOn.value || spokenStep == step && speaker != null) return
        val previous = speaker
        previous?.finish()
        var slot: VoiceSpeaker? = null
        slot = VoiceSpeaker(api, cfg, agentId, viewModelScope, levels.sessionId,
            onRecording = { text, clips -> rememberVoice("coord:$step", text, clips) },
            waitForPlayback = { previous?.awaitPlayback() }) { st ->
            if (st == VoiceSpeaker.State.IDLE) speechChain.remove(slot)
            if (st != VoiceSpeaker.State.IDLE || speaker === slot) {
                _voiceState.value = st
                if (st == VoiceSpeaker.State.IDLE) levels.stop() else levels.start()
            }
        }
        speaker = slot
        speechChain.add(slot)
        spokenStep = step
    }

    /**
     * A Skyfall countdown Speda has armed, waiting for the shell to draw it.
     *
     * It sits beside [state] rather than inside it because it is not part of the
     * transcript and must never be reduced into one: the countdown is a screen
     * the owner acts on, and a launch you can only stop by scrolling to the
     * right message is not a launch you can stop. The shell collects this, shows
     * the full-screen clock, and calls [clearSkyfall] when it closes.
     *
     * Arming carries no decision. Nothing has been sent when this becomes
     * non-null, and nothing will be unless the clock runs out on screen.
     */
    private val _skyfallArm = MutableStateFlow<SkyfallArm?>(null)
    val skyfallArm: StateFlow<SkyfallArm?> = _skyfallArm.asStateFlow()

    fun clearSkyfall() { _skyfallArm.value = null }

    /** An agent asked for the Lockdown authorization window; holds the reason it gave.
     *  The passphrase goes from that window to the server, never into the transcript. */
    private val _lockdownAuth = MutableStateFlow<String?>(null)
    val lockdownAuth: StateFlow<String?> = _lockdownAuth.asStateFlow()

    fun clearLockdownAuth() { _lockdownAuth.value = null }

    /**
     * A peer's safety gate stopped an irreversible operation and is waiting on
     * the owner — the SSE-fast path. It sits beside [state] for the same reason
     * [skyfallArm] does: the card is answered by a button, not by scrolling to a
     * message, and it must survive the reduce cycle rather than live inside it.
     *
     * This is the FAST path only. The guaranteed path is
     * [IgorApi.fetchPendingAsks], polled by the global tray mounted at the shell
     * root — a peer raises this event only when the ask carries a chat_id, and a
     * dispatched or background job's ask never carries one.
     */
    private val _pendingAsk = MutableStateFlow<PendingAsk?>(null)
    val pendingAsk: StateFlow<PendingAsk?> = _pendingAsk.asStateFlow()

    fun clearPendingAsk() { _pendingAsk.value = null }

    /** Send the owner's decision down to the peer, then drop the card either way
     *  — a failed answer means the ask is already gone (see [IgorApi.answerAsk]),
     *  not a state worth holding onto and retrying. */
    fun resolveAsk(config: AppConfig, askId: String, approved: Boolean, remember: Boolean) {
        viewModelScope.launch {
            api.answerAsk(config, askId, approved, remember)
            if (_pendingAsk.value?.askId == askId) _pendingAsk.value = null
        }
    }

    /**
     * Supplies the ambient client/platform/location context for a turn, resolved
     * fresh at send time (so location is current and the toggle is honoured). Set
     * by the shell; applied to every send, including regenerate/edit-and-resend.
     */
    var clientContextProvider: (suspend () -> com.speda.heartbreaker.data.ClientContext?)? = null

    /** How hard a dropped stream tries to reconnect, and how long a silent
     *  backend is waited on. Owner-settable (Settings ▸ Connection); kept in sync
     *  by the shell the same way [strings] is. Not constants, because "how long
     *  do I wait for an answer" is a judgement about a network and a model, not
     *  a fact about this app. */
    var streamReconnectAttempts: Int = 5
    var streamDeadMillis: Long = 300_000L

    /** The owner's chosen interface language — Turkish by default, kept in sync
     *  with the shell's `LocalStrings.current` on every recomposition. Plain
     *  `var`, not a CompositionLocal read: this class isn't @Composable. */
    var strings: AppStrings = Tr

    fun dispatch(action: ChatAction) = _state.update { reduce(it, action) }

    // Singleton handles mirroring the ChatMain refs.
    private var sendJob: Job? = null
    private var reattachJob: Job? = null
    private var activeRunsWatcherJob: Job? = null
    private var userStopped = false
    private var runId: String? = null          // request_id of the visible streaming turn (Stop cancels this)
    private var turnSessionId: Int? = null      // which session the in-flight local send belongs to
    /** The session the in-flight turn was SENT from, recorded at send time. In a
     *  new chat that is null until the backend assigns an id, which is exactly
     *  the case [turnSessionId] alone could not describe — and the gap
     *  abort-on-switch used to fall straight through. Paired with
     *  [turnInFlight], which says whether it means anything right now. */
    private var turnOriginSessionId: Int? = null
    /** Is there a turn in flight at all? Separate from [turnOriginSessionId],
     *  which is legitimately null for a turn sent from a brand-new chat. */
    private var turnInFlight = false
    private val attached = mutableSetOf<String>() // request_ids already attached to

    // ── Detached generation ─────────────────────────────────────────────────────
    // The turn runs on the backend; this phone only watches it. Leaving the chat,
    // backgrounding the app or the process being killed must never end the work
    // or bury the answer: only [stop] sends the abort. Three pieces do that:
    //  • [parked]      a turn whose stream died while the app was away keeps its
    //                  bubble ("working in the background") instead of an error;
    //  • [resumeParked] on return asks the backend and either re-attaches to the
    //                  still-running turn or loads the finished answer;
    //  • [pendingTurn] the same identity on disk, so a cold start after the
    //                  process was killed still finds and opens the answer.

    /** Is the activity started? Set by the shell from its lifecycle. */
    private var appForeground = true
    /** Bumped every time the app leaves the foreground, so a stream can tell it
     *  was away even if the failure only surfaces after it came back. */
    private var backgroundEpoch = 0L
    private data class ParkedTurn(val requestId: String, val assistantId: String, val sessionId: Int?, val config: AppConfig)
    private var parked: ParkedTurn? = null
    private var resumeJob: Job? = null
    private var recoverJob: Job? = null
    private var pendingTurn: PendingTurn? = null
    /** Serialises disk writes of [pendingTurn] so a stale write never lands last. */
    private val pendingWrites = Mutex()

    /** The app left the foreground. Nothing is cancelled — the stream keeps
     *  running for as long as Android lets it, and the turn keeps running on
     *  the backend regardless. */
    fun onAppBackground() {
        appForeground = false
        backgroundEpoch++
        liveListJob?.cancel()
    }

    /** The owner is back: deliver whatever happened to a parked turn while away. */
    fun onAppForeground() {
        appForeground = true
        resumeParked()
        // Chats move on the desktop too: keep the list current while the app is on screen.
        liveListJob?.cancel()
        liveListJob = viewModelScope.launch {
            while (isActive) {
                syncSessions()
                delay(SESSION_REFRESH_MS)
            }
        }
    }

    private fun rememberPending(turn: PendingTurn?, agentId: String) {
        pendingTurn = turn
        viewModelScope.launch { pendingWrites.withLock { cache.writePendingTurn(agentId, turn) } }
    }

    /** The backend reported [requestId] over (or the owner stopped it). */
    private fun settlePending(requestId: String?) {
        val p = pendingTurn ?: return
        if (requestId == null || p.requestId != requestId) return
        rememberPending(null, p.agentId)
    }

    /** Ask the backend where a turn stands. Unreachable is its own answer: no
     *  response is never read as "finished". */
    private suspend fun backendStatus(cfg: AppConfig, requestId: String, knownSessionId: Int?): TurnDetach.Status {
        val active = api.fetchActiveRunsOrNull(cfg) ?: return TurnDetach.Status.Unreachable
        val running = active.firstOrNull { it.requestId == requestId }
        var sessionId = knownSessionId
        if (running == null && sessionId == null) {
            // Sent from a new chat and lost before the first `start` frame: the
            // attach replay opens with that frame, which names the session.
            sessionId = try {
                api.attachStream(cfg, requestId).firstOrNull { it.type == "start" }?.sessionId?.takeIf { it > 0 }
            } catch (cancelled: CancellationException) { throw cancelled }
            catch (_: IgorApi.AttachGone) { null }
            catch (failure: ApiFailure) { if (failure.retryable) return TurnDetach.Status.Unreachable else null }
            catch (_: Exception) { return TurnDetach.Status.Unreachable }
        }
        return TurnDetach.classify(false, running?.sessionId, sessionId)
    }

    /** Reopen a parked turn: re-attach if it is still running, otherwise load
     *  the transcript that now holds its answer. Retries for as long as the
     *  owner stays and the backend cannot be reached. */
    private fun resumeParked() {
        val p = parked ?: return
        if (!appForeground || resumeJob?.isActive == true) return
        resumeJob = viewModelScope.launch {
            while (true) {
                if (parked !== p || state.value.config != p.config || !appForeground) return@launch
                val status = backendStatus(p.config, p.requestId, p.sessionId)
                val sessionId = when (status) {
                    is TurnDetach.Status.Running -> status.sessionId
                    is TurnDetach.Status.Finished -> status.sessionId
                    TurnDetach.Status.Unknown -> {
                        // The backend never admitted it: nothing ran, so offer the resend.
                        parked = null
                        attached.remove(p.requestId)
                        dispatch(ChatAction.ErrorMessage(p.assistantId, strings.chatMain.networkError, unsent = true))
                        settlePending(p.requestId)
                        return@launch
                    }
                    TurnDetach.Status.Unreachable -> { delay(RESUME_RETRY_MS); continue }
                }
                val rows = try { api.fetchMessages(p.config, sessionId) }
                    catch (cancelled: CancellationException) { throw cancelled }
                    catch (_: Exception) { delay(RESUME_RETRY_MS); continue }
                if (parked !== p || state.value.config != p.config) return@launch
                parked = null
                attached.remove(p.requestId)
                // The view may have moved while we asked; only redraw it if the
                // owner is still looking at this turn.
                val active = state.value.activeSessionId
                if (active != sessionId && !(active == null && p.sessionId == null)) {
                    dispatch(ChatAction.DeleteMessage(p.assistantId))
                    return@launch
                }
                // Stop any tail first so it cannot leave a second live bubble,
                // then swap the parked bubble for the backend's transcript.
                activeRunsWatcherJob?.cancel()
                dispatch(ChatAction.DeleteMessage(p.assistantId))
                dispatch(ChatAction.SelectSession(sessionId, rows, state.value.activeProjectId))
                cache.save(p.config.agentId, sessionId, state.value.messages)
                startSessionFeeds(sessionId, p.config)
                // Still running → the watcher re-attaches at once and streams the
                // rest; finished → the answer is already on screen.
                startActiveRunsWatcher(sessionId, p.config)
                if (status is TurnDetach.Status.Finished) {
                    settlePending(p.requestId)
                    refreshSessions()
                    pollTitle(sessionId, p.config)
                }
                return@launch
            }
        }
    }

    /** Cold start: find a turn sent before the
     *  process died and open the session that holds it. */
    private fun recoverPending(cfg: AppConfig) {
        recoverJob?.cancel()
        recoverJob = viewModelScope.launch {
            val p = cache.loadPendingTurn(cfg.agentId)?.takeIf { it.belongsTo(cfg) } ?: return@launch
            // A turn sent since launch is newer than anything on disk.
            if (state.value.config != cfg || pendingTurn != null) return@launch
            pendingTurn = p
            while (true) {
                if (state.value.config != cfg || pendingTurn != p) return@launch
                if (!appForeground) { delay(RESUME_RETRY_MS); continue }
                when (val status = backendStatus(cfg, p.requestId, p.sessionId)) {
                    is TurnDetach.Status.Running -> { openRecovered(status.sessionId); return@launch }
                    is TurnDetach.Status.Finished -> {
                        openRecovered(status.sessionId)
                        settlePending(p.requestId)
                        return@launch
                    }
                    TurnDetach.Status.Unknown -> { settlePending(p.requestId); return@launch }
                    TurnDetach.Status.Unreachable -> delay(RESUME_RETRY_MS)
                }
            }
        }
    }

    /** Open the recovered turn's session unless the owner already went elsewhere. */
    private fun openRecovered(sessionId: Int) {
        val st = state.value
        if (st.activeSessionId == null && st.messages.isEmpty()) selectSession(sessionId)
    }

    // ── Config / sessions ─────────────────────────────────────────────────────

    /** Point the engine at an agent. Cancels any in-flight turn and reloads. */
    fun onConfig(config: AppConfig) {
        if (state.value.config == config) return
        leaveView()
        steering.reset()
        stopSpeaking()
        val previous = state.value.config
        if (previous?.apiBase != config.apiBase || previous?.apiKey != config.apiKey) voiceRecordings.clear()
        val rid = runId
        if (rid != null) attached.remove(rid)
        activeRunsWatcherJob?.cancel()
        sendJob?.cancel(); reattachJob?.cancel()
        runId = null; turnSessionId = null; turnOriginSessionId = null; turnInFlight = false; attached.clear()
        // The previous agent's turn stays on disk in case the app dies while away.
        resumeJob?.cancel(); recoverJob?.cancel(); pendingTurn = null
        dispatch(ChatAction.SetConfig(config))
        dispatch(ChatAction.NewChat())
        refreshSessions()
        // Only a launch reopens an interrupted turn. Choosing an agent opens their
        // welcome screen, and the answer waits in the chat list.
        if (previous == null || previous.agentId == config.agentId) recoverPending(config)
        else rememberPending(null, config.agentId)
    }

    /** [projectId] binds the new chat to a project; null starts a loose one. */
    fun newChat(projectId: Int? = null) {
        leaveView()
        stopSpeaking()
        activeRunsWatcherJob?.cancel()
        reattachJob?.cancel()
        if (sendJob?.isActive == true && turnInFlight) {
            val rid = runId
            if (rid != null) attached.remove(rid)
            sendJob?.cancel(); runId = null; turnSessionId = null; turnOriginSessionId = null; turnInFlight = false
        }
        dispatch(ChatAction.NewChat(projectId))
    }

    /**
     * Server wins; the cache covers an offline launch. Without this the drawer
     * reads "// NO SESSIONS" with no network and the transcripts already on disk
     * become unreachable.
     */
    fun refreshSessions() {
        viewModelScope.launch { syncSessions() }
    }

    private suspend fun syncSessions() {
        val cfg = state.value.config ?: return
        if (state.value.sessions.isEmpty()) {
            val cached = cache.loadSessions(cfg.agentId)
            if (state.value.config != cfg) return
            if (cached.isNotEmpty() && state.value.sessions.isEmpty()) dispatch(ChatAction.SetSessions(cached))
        }
        val server = api.fetchSessions(cfg)
        // The owner may have switched agents while we asked.
        if (server.isEmpty() || state.value.config != cfg) return
        if (server != state.value.sessions.toList()) {
            dispatch(ChatAction.SetSessions(server))
            cache.saveSessions(cfg.agentId, server)
        }
        syncOpenChat(cfg)
    }

    /**
     * Reload the open chat when it changed on another device. The active-run
     * watcher only sees a turn while it runs; one that began and ended between
     * two checks, or an edit made on the desktop, shows up here as new activity.
     */
    private suspend fun syncOpenChat(cfg: AppConfig) {
        val sid = state.value.activeSessionId ?: return
        val activity = state.value.sessions.firstOrNull { it.id == sid }?.lastActivityAt ?: return
        if (seenActivity == sid to activity) return
        val epoch = viewEpoch
        fun idle() = viewEpoch == epoch && state.value.config == cfg && state.value.activeSessionId == sid &&
            !state.value.isStreaming && !turnInFlight && parked == null && sessionLoadJob?.isActive != true
        if (!idle()) return
        val rows = try { api.fetchMessages(cfg, sid) }
            catch (cancelled: CancellationException) { throw cancelled }
            catch (_: Exception) { return }   // offline: the next refresh tries again
        // Asked after the rows: a turn still running belongs to the watcher.
        val runs = api.fetchActiveRunsOrNull(cfg) ?: return
        if (rows.isEmpty() || runs.any { it.sessionId == sid } || !idle()) return
        seenActivity = sid to activity
        val saved = rows.filter { it.id !in dropped }
        if (!transcriptChanged(state.value.messages, saved)) return
        dispatch(ChatAction.SelectSession(sid, saved, state.value.activeProjectId))
        cache.save(cfg.agentId, sid, saved)
    }

    fun selectSession(sessionId: Int, projectId: Int? = null) {
        val cfg = state.value.config ?: return
        if (sessionId == state.value.activeSessionId) return
        stopSpeaking()
        leaveView()
        val epoch = viewEpoch
        seenActivity = state.value.sessions.firstOrNull { it.id == sessionId }?.lastActivityAt?.let { sessionId to it }
        dispatch(ChatAction.SelectSession(sessionId, emptyList(), projectId))
        activeRunsWatcherJob?.cancel()
        reattachJob?.cancel()
        // Abort-on-switch: if a local send is streaming for ANOTHER session, drop
        // the local fetch (the run keeps going server-side; reattach owns it).
        //
        // Two ids, because a turn has two identities before the backend answers:
        // the view it was sent from (null in a brand-new chat) and the session it
        // turns out to belong to. Matching EITHER means we are still looking at
        // this turn. The old guard required turnSessionId to be set, so between
        // Send and the first `start` event it did nothing at all.
        if (sendJob?.isActive == true &&
            turnInFlight &&
            sessionId != turnOriginSessionId &&
            sessionId != turnSessionId
        ) {
            val rid = runId
            if (rid != null) attached.remove(rid)
            sendJob?.cancel(); runId = null; turnSessionId = null; turnOriginSessionId = null; turnInFlight = false
        }
        sessionLoadJob = viewModelScope.launch {
            val messages = try {
                val server = api.fetchMessages(cfg, sessionId)
                if (viewEpoch != epoch || state.value.config != cfg) return@launch
                cache.save(cfg.agentId, sessionId, server)
                server
            } catch (cancelled: CancellationException) { throw cancelled }
            catch (error: Exception) {
                if (viewEpoch != epoch || state.value.config != cfg) return@launch
                _roomConnection.value = error.message
                if (error is ApiFailure && !error.retryable) emptyList() else cache.load(cfg.agentId, sessionId) ?: emptyList()
            }
            if (viewEpoch != epoch || state.value.config != cfg) return@launch
            dispatch(ChatAction.SelectSession(sessionId, messages, projectId))
            startActiveRunsWatcher(sessionId, cfg)
            startSessionFeeds(sessionId, cfg)
        }
    }

    /** Rename a session — optimistic: the title updates locally, then persists.
     * Blank titles are ignored. On failure the next refreshSessions reconciles. */
    fun renameSession(sessionId: Int, title: String) {
        val cfg = state.value.config ?: return
        val trimmed = title.trim()
        if (trimmed.isBlank()) return
        dispatch(ChatAction.UpdateSessionTitle(sessionId, trimmed))
        viewModelScope.launch {
            api.renameSession(cfg, sessionId, trimmed)
            cache.saveSessions(cfg.agentId, state.value.sessions)
        }
    }

    /** Delete a session — optimistic: removed locally (and from the active view if
     * it was open), then deleted server-side and evicted from the cache. */
    fun deleteSession(sessionId: Int) {
        val cfg = state.value.config ?: return
        dispatch(ChatAction.DeleteSession(sessionId))
        viewModelScope.launch {
            api.deleteSession(cfg, sessionId)
            cache.saveSessions(cfg.agentId, state.value.sessions)
        }
    }

    // ── Send / stop ────────────────────────────────────────────────────────────

    /**
     * [onUnsent] is for composer sends: when the backend refuses the turn
     * before accepting it (no `start`), nothing was stored, so the local pair is
     * dropped, the reason shown at the end of the conversation, and the draft handed back.
     */
    fun send(text: String, opts: IgorApi.StreamOpts = IgorApi.StreamOpts(), onUnsent: (() -> Unit)? = null): Boolean {
        val cfg = state.value.config ?: return false
        if (state.value.isStreaming) return false
        val targets = Regex("(?<![\\p{L}\\p{N}_])@([\\p{L}]+)").findAll(text).map { canonicalRoomAgent(it.groupValues[1].lowercase()) }
            .filter { id -> Brands.ROSTER.map(::canonicalRoomAgent).contains(id) }.distinct().toList()
        if (targets.size > 1) { _roomError.value = "Address one participant per message."; return false }
        val target = opts.addressedAgentId ?: targets.firstOrNull()
        if (target != null && target !in (state.value.room?.members ?: listOf(canonicalRoomAgent(cfg.agentId)))) {
            _roomError.value = "Summon this participant before addressing them."; return false
        }
        _roomError.value = null
        val projectAtSend = state.value.activeProjectId
        userStopped = false

        val userMessageId = makeId()
        if (!opts.regenerate) {
            // The bubble carries what the owner attached: images as data: URLs for
            // display, non-images as chips (the web does exactly this).
            val displayImages = opts.images.map { it.asDataUrl() }.toPersistentList()
            val uploads = opts.documents.map { UploadedFile(it.name, it.size) }.toPersistentList()
            dispatch(
                ChatAction.AddUserMessage(
                    ChatMessage(
                        id = userMessageId,
                        role = Role.User,
                        content = text,
                        images = displayImages.takeIf { it.isNotEmpty() },
                        uploads = uploads.takeIf { it.isNotEmpty() },
                    ),
                ),
            )
        }
        val assistantId = makeId()
        dispatch(
            ChatAction.AddAssistantMessage(
                ChatMessage(id = assistantId, role = Role.Assistant, content = "", isStreaming = true, status = strings.chatMain.statusConnecting),
            ),
        )
        val sessionAtSend = state.value.activeSessionId
        // The turn's id, minted HERE rather than read off the first `start`
        // event. Everything that can rescue a dropped stream is keyed on it, and
        // waiting for the backend to hand it over left a window (send → first
        // event) in which a dropped socket was unrecoverable: `reattach` below
        // returned null because runId was still null, so the drop was painted as
        // "couldn't reach the backend" over a turn that was running fine on the
        // server. On a phone that window is most of the failures — leaving the
        // app kills the socket immediately.
        val requestId = java.util.UUID.randomUUID().toString()
        runId = requestId
        attached.add(requestId)   // the session watcher must not double-paint it
        turnOriginSessionId = sessionAtSend
        turnInFlight = true
        turnSessionId = null
        rememberPending(PendingTurn(requestId, cfg.agentId, cfg.apiBase, sessionAtSend), cfg.agentId)

        var myJob: Job? = null
        myJob = viewModelScope.launch {
            try {
                // Resolve ambient context (platform + opt-in location) for THIS turn.
                val cc = try { clientContextProvider?.invoke() } catch (cancelled: CancellationException) { throw cancelled }
                    catch (_: Exception) { null } ?: opts.clientContext ?: ClientContext("android", "Android", "", "", "", voice = _voiceOn.value)
                val sendOpts = opts.copy(clientContext = cc, addressedAgentId = target,
                    canvas = _voiceOn.value && canvasEnabled, canvasMaxPanels = canvasMaxPanels)
                    // The workspace this chat belongs to. Only read by the backend
                    // on the turn that CREATES the session — a chat's project is
                    // fixed at birth — so sending it every turn is harmless, and
                    // means a chat started from a project is bound the moment it
                    // exists. Read from the STORE, never from the caller, so one
                    // path decides which workspace a turn is written into.
                    .copy(requestId = requestId, projectId = projectAtSend)
                collectStream(
                    flow = api.streamChat(if (opts.regenerate) "" else text, sessionAtSend, cfg, sendOpts),
                    assistantId = assistantId,
                    fallbackSessionId = sessionAtSend ?: 0,
                    watchdogModel = opts.model ?: "",
                    // Always available now, from the first millisecond of the turn.
                    reattach = { api.attachStream(cfg, requestId) },
                    onUnsent = if (onUnsent == null || opts.regenerate) null else ({ reason: String ->
                        dispatch(ChatAction.TruncateFrom(userMessageId))
                        _roomError.value = reason
                        onUnsent.invoke()
                    }),
                ) { doneSessionId ->
                    refreshSessions()
                    pollTitle(doneSessionId, cfg)
                    if (state.value.activeSessionId == doneSessionId) {
                        cache.save(cfg.agentId, doneSessionId, state.value.messages)
                    }
                }
            } finally {
                // Only clear the refs if this turn still owns them (a newer send or
                // the switch-abort may have taken over — never null a live turn).
                if (sendJob === myJob) {
                    runId = null; turnSessionId = null; turnOriginSessionId = null; turnInFlight = false
                }
            }
        }
        sendJob = myJob
        return true
    }

    private fun leaveView() {
        viewEpoch++
        // A parked bubble belongs to the view it was drawn in. Forget it (the
        // turn itself is untouched) so returning to its session re-attaches.
        parked?.let { attached.remove(it.requestId) }
        parked = null
        _viewScope.value = viewEpoch
        sessionLoadJob?.cancel(); roomJob?.cancel(); workerFeedJob?.cancel()
        feedSession = null
        _roomError.value = null; _workerStatus.value = null
        _roomConnection.value = null
        _membershipBusy.value = false
    }

    private fun startSessionFeeds(sessionId: Int, cfg: AppConfig) {
        if (feedSession == sessionId && workerFeedJob?.isActive == true) return
        roomJob?.cancel(); workerFeedJob?.cancel()
        feedSession = sessionId
        val epoch = viewEpoch
        fun current() = viewEpoch == epoch && state.value.config == cfg && state.value.activeSessionId == sessionId
        roomJob = viewModelScope.launch {
            var cursor = 0L
            val feed = RoomFeed()
            var room: RoomInfo? = null
            while (isActive && current()) {
                try {
                    room = room ?: api.fetchSessionRoom(cfg, sessionId)
                    val bound = room
                    if (bound != null) {
                        val page = api.fetchRoomEvents(cfg, bound.id, cursor)
                        if (!current()) return@launch
                        dispatch(ChatAction.SetRoom(page.room, sessionId))
                        page.events.forEach { event ->
                            if (feed.replays(event)) dispatch(ChatAction.RoomFrame(event, "", sessionId))
                        }
                        cursor = page.nextCursor
                        _roomConnection.value = null
                        if (page.events.size == 200) continue
                    }
                } catch (cancelled: CancellationException) { throw cancelled }
                catch (error: Exception) { if (current()) _roomConnection.value = error.message }
                delay(2500)
            }
        }
        workerFeedJob = viewModelScope.launch {
            val pending = linkedMapOf<String, WorkerCard>()
            fun flush() {
                if (!current()) return
                pending.entries.toList().forEach { (id, card) ->
                    val found = state.value.messages.any { it.id == card.parentMessage || it.coordinationStepId == card.parentStep }
                    if (found || card.parentMessage == null) {
                        dispatch(ChatAction.WorkerSnapshot(sessionId, card.parentStep, card.parentMessage, card.run, card.parentMessage == null))
                        pending.remove(id)
                    }
                }
            }
            val flusher = launch { while (isActive) { delay(16); flush() } }
            try {
                watchSessionWorkers({ api.snapshotSessionWorkers(cfg, sessionId) }, { api.attachSessionWorkers(cfg, sessionId, it) }, ::current,
                    { card ->
                        val id = card.run.executionId ?: card.run.id
                        pending[id] = card
                        if (pending.size > 128) throw ApiFailure("Reload history to recover more worker activity.", false)
                    }, { if (current()) _workerStatus.value = it })
            } finally { flusher.cancel(); flush() }
        }
    }

    fun changeMember(action: String, agentId: String) {
        if (_membershipBusy.value || state.value.isStreaming) return
        val cfg = state.value.config ?: return
        val room = state.value.room ?: return
        val sid = state.value.activeSessionId ?: return
        val epoch = viewEpoch
        _membershipBusy.value = true
        viewModelScope.launch {
            try {
                val next = api.changeRoomMember(cfg, room, action, agentId)
                if (epoch == viewEpoch) { dispatch(ChatAction.SetRoom(next, sid)); _roomError.value = null }
            } catch (cancelled: CancellationException) { throw cancelled }
            catch (error: Exception) {
                if (epoch == viewEpoch) _roomError.value = error.message
                // Refresh a stale version; never automatically replay a membership write.
                try {
                    val next = api.fetchSessionRoom(cfg, sid)
                    if (next != null && epoch == viewEpoch) dispatch(ChatAction.SetRoom(next, sid))
                } catch (cancelled: CancellationException) { throw cancelled }
                catch (_: Exception) { /* Retain the original write failure. */ }
            } finally { if (epoch == viewEpoch) _membershipBusy.value = false }
        }
    }

    suspend fun steer(text: String): Boolean = steering.submit(text)

    // ── Message actions (delete / regenerate / edit-and-resend) ─────────────────

    /** Drop a single message from the transcript (DELETE_MESSAGE). */
    fun deleteMessage(id: String) {
        dropped.add(state.value.messages.firstOrNull { it.id == id }?.serverMessageId?.toString() ?: id)
        dispatch(ChatAction.DeleteMessage(id))
    }

    /**
     * Regenerate: keep everything up to and including the user turn, drop the old
     * answer, and re-run on that clean history (keepMessages = the answer's index).
     * The backend truncates its DB rows to match so the model sees the prompt
     * fresh. (ChatMain.handleRegenerate.)
     */
    fun regenerate(assistantId: String, defaultOpts: IgorApi.StreamOpts) {
        val st = state.value
        if (st.isStreaming) return
        val idx = st.messages.indexOfFirst { it.id == assistantId }
        if (idx <= 0) return
        val userIdx = st.messages.take(idx).indexOfLast { it.roomNotice == null && !it.isWorkerAnchor }
        val user = st.messages.getOrNull(userIdx)?.takeIf { it.role == Role.User } ?: return
        if (st.messages[idx].unsent) {
            val dataUrl = Regex("^data:([^;]+);base64,(.+)$")
            val images = user.images.orEmpty().mapNotNull { url ->
                dataUrl.matchEntire(url)?.destructured?.let { (mediaType, data) -> ImageBlock(mediaType, data) }
            }
            dispatch(ChatAction.TruncateFrom(user.id))
            send(user.content, defaultOpts.copy(keepMessages = historyMessageCount(st.messages.take(userIdx)), images = images))
            return
        }
        dispatch(ChatAction.TruncateFrom(assistantId))
        send("", defaultOpts.copy(keepMessages = historyMessageCount(st.messages.take(idx)), regenerate = true))
    }

    /**
     * Edit & resend: drop the old user turn + its answer (keepMessages = the user
     * turn's index), then send the edited prompt as a brand-new turn.
     * (ChatMain.handleEditAndResend.)
     */
    fun editAndResend(userId: String, newContent: String, defaultOpts: IgorApi.StreamOpts) {
        val st = state.value
        if (st.isStreaming) return
        val idx = st.messages.indexOfFirst { it.id == userId }
        if (idx < 0) return
        dispatch(ChatAction.TruncateFrom(userId))
        send(newContent, defaultOpts.copy(keepMessages = historyMessageCount(st.messages.take(idx))))
    }

    /** Cancel the detached run on the backend, then abort the local fetch. */
    fun stop() {
        userStopped = true
        val held = parked
        val rid = runId ?: held?.requestId
        val cfg = state.value.config
        if (rid != null && cfg != null) viewModelScope.launch { api.cancelRun(cfg, rid) }
        if (held != null) {
            parked = null
            resumeJob?.cancel()
            dispatch(ChatAction.FinishMessage(held.assistantId, held.sessionId ?: 0))
        }
        settlePending(rid)
        sendJob?.cancel()
        activeRunsWatcherJob?.cancel()
        reattachJob?.cancel()
        // Stop means stop. The speaker is on viewModelScope precisely so it
        // survives the stream ending, which also means cancelling the stream
        // does not silence it — this has to.
        stopSpeaking()
    }

    override fun onCleared() {
        leaveView()
        // Nothing keeps talking into a torn-down screen.
        stopSpeaking()
        activeRunsWatcherJob?.cancel()
        reattachJob?.cancel()
        super.onCleared()
    }

    // ── Reattach & active runs watcher ──────────────────────────────────────────

    private fun startActiveRunsWatcher(sessionId: Int, cfg: AppConfig) {
        activeRunsWatcherJob?.cancel()
        activeRunsWatcherJob = viewModelScope.launch {
            var entering = true
            while (isActive) {
                // Don't poll over our own send if it belongs to this session
                val isOwnSendActive = sendJob?.isActive == true &&
                    (turnSessionId == sessionId || (turnSessionId == null && turnOriginSessionId == sessionId))
                if (!isOwnSendActive) {
                    val runs = runCatching { api.fetchActiveRuns(cfg, sessionId) }.getOrNull() ?: emptyList()
                    val run = runs.firstOrNull { !attached.contains(it.requestId) && it.requestId != runId && it.requestId != parked?.requestId }
                    if (run != null) {
                        tailActiveRun(
                            run,
                            sessionId,
                            cfg,
                            strings.chatMain.statusReconnecting,
                        )
                        entering = false
                        continue
                    }
                }
                entering = false
                delay(3_000L)
            }
        }
    }

    private suspend fun tailActiveRun(
        run: ActiveRun,
        sessionId: Int,
        cfg: AppConfig,
        status: String,
    ) {
        if (!attached.add(run.requestId)) return
        val assistantId = makeId()
        dispatch(
            ChatAction.AddAssistantMessage(
                ChatMessage(
                    id = assistantId,
                    role = Role.Assistant,
                    content = "",
                    isStreaming = true,
                    status = status,
                    sessionId = sessionId,
                ),
            ),
        )
        runId = run.requestId
        var settled = false
        try {
            collectStream(
                flow = api.attachStream(cfg, run.requestId),
                assistantId = assistantId,
                fallbackSessionId = sessionId,
                watchdogModel = null, // attach has no watchdog
                reattach = {
                    val rid = runId
                    if (rid != null) api.attachStream(cfg, rid) else null
                },
                softLanding = true,   // a dropped reattach leaves partial text, no error
            ) { doneSessionId ->
                refreshSessions()
                pollTitle(doneSessionId, cfg)
                if (state.value.activeSessionId == doneSessionId) {
                    cache.save(cfg.agentId, doneSessionId, state.value.messages)
                }
            }
            settled = true
        } catch (e: CancellationException) {
            throw e
        } finally {
            if (runId == run.requestId) runId = null
            // No terminal seen → we left mid-run; forget the id so returning re-attaches.
            if (!settled) attached.remove(run.requestId)
        }
    }

    private fun pollTitle(sessionId: Int, cfg: AppConfig) {
        viewModelScope.launch {
            repeat(12) {
                delay(1_500)
                val found = api.fetchSessions(cfg).firstOrNull { it.id == sessionId }
                if (found?.title != null) {
                    dispatch(ChatAction.UpdateSessionTitle(sessionId, found.title))
                    return@launch
                }
            }
        }
    }

    // ── Shared stream consumer (send + attach) ───────────────────────────────────

    /**
     * Consumes an SSE flow into the store with chunk coalescing (~one flush per
     * frame) and, when [watchdogModel] is non-null, the phase-specific watchdog.
     * Dispatches the terminal (done/error) and finalizes a stream that closes
     * without one. Rethrows cancellation after finalizing (keeps streamed text).
     *
     * When [reattach] is non-null and a transient network error drops the stream,
     * the consumer automatically reconnects via the factory (up to
     * [streamReconnectAttempts] times) instead of surfacing an error — the turn keeps
     * running server-side and [attachStream] picks up where it left off.
     *
     * [softLanding] suppresses the error dispatch when all reattach attempts are
     * exhausted (the attach itself uses this: a dropped reattach just leaves the
     * partial text rather than showing an error).
     */
    private suspend fun collectStream(
        flow: Flow<SseEvent>,
        assistantId: String,
        fallbackSessionId: Int,
        watchdogModel: String?,
        reattach: (suspend () -> Flow<SseEvent>?)? = null,
        softLanding: Boolean = false,
        onUnsent: ((String) -> Unit)? = null,
        onDone: suspend (Int) -> Unit,
    ) = coroutineScope {
        val scope = this
        val epoch = viewEpoch
        val sourceConfig = state.value.config
        var roomFormat = false
        fun visible() = epoch == viewEpoch && state.value.config == sourceConfig
        val pending = StringBuilder()
        var charsSoFar = 0
        var settled = false
        var gotStart = false
        var gotContent = false
        var gotTool = false
        var timedOut = false
        var timeoutReason = ""
        val startedAt = System.currentTimeMillis()
        var lastActivity = startedAt // all touched on the collector thread (Main)

        // When the turn's first 'thinking' event landed — cleared (and
        // ThinkingDone dispatched) the moment real work resumes, so the panel's
        // "Thought for Ns" pill reads actual wall-clock time, not a guess.
        var thinkingStartedAt: Long? = null
        val backgroundEpochAtStart = backgroundEpoch
        var streamSessionId: Int? = fallbackSessionId.takeIf { it != 0 }

        fun failTurn(message: String) {
            if (!visible()) return
            stopSpeaking()
            val unsent = !gotStart && !softLanding
            if (unsent && onUnsent != null) {
                // The turn never landed: hand it back instead of a dead bubble.
                if (roomFormat) dispatch(ChatAction.FinishRoomTurn(turnSessionId ?: fallbackSessionId, message))
                onUnsent(message)
                return
            }
            dispatch(ChatAction.ErrorMessage(assistantId, message, unsent = unsent))
            if (roomFormat) dispatch(ChatAction.FinishRoomTurn(turnSessionId ?: fallbackSessionId, message))
        }

        fun markThinkingDone() {
            thinkingStartedAt?.let {
                dispatch(ChatAction.ThinkingDone(assistantId, System.currentTimeMillis() - it))
                thinkingStartedAt = null
            }
        }

        fun flush() {
            if (pending.isEmpty()) return
            val c = pending.toString()
            pending.setLength(0)
            charsSoFar += c.length
            if (visible()) dispatch(ChatAction.AppendChunk(assistantId, c))
        }

        /** The stream died while the app was (or had been) away. The turn is not
         *  failed — it is still running on the backend — so keep its bubble and
         *  fetch the outcome when the owner is back. False: report as before. */
        fun parkIfAway(): Boolean {
            val rid = runId
            if (!TurnDetach.shouldPark(rid != null, userStopped, appForeground, backgroundEpoch != backgroundEpochAtStart)) return false
            flush(); settled = true
            markThinkingDone()
            if (!visible() || rid == null) return true
            // Left in [attached] on purpose: the session watcher must not tail it
            // behind the parked bubble's back. [resumeParked] releases it.
            attached.add(rid)
            dispatch(ChatAction.SetStatus(assistantId, strings.chatMain.statusBackground))
            sourceConfig?.let { parked = ParkedTurn(rid, assistantId, streamSessionId, it) }
            if (appForeground) resumeParked()
            return true
        }

        val flusher = launch { while (isActive) { delay(16); flush() } }

        val watchdog = launch {
            val model = Watchdog.modelLabel(watchdogModel.orEmpty(), strings)
            while (isActive) {
                delay(Watchdog.TICK_MS)
                val idle = System.currentTimeMillis() - lastActivity
                if (idle >= streamDeadMillis) {
                    timedOut = true
                    timeoutReason = Watchdog.timeoutReason(gotStart, gotTool, model, Watchdog.elapsedSeconds(startedAt, System.currentTimeMillis()), strings)
                    scope.cancel()
                } else if (idle >= Watchdog.STALL_MS && !gotTool) {
                    dispatch(ChatAction.SetStatus(assistantId, Watchdog.stallStatus(model, Watchdog.elapsedSeconds(startedAt, System.currentTimeMillis()), strings)))
                }
            }
        }

        var currentFlow = flow
        var reattachAttempts = 0

        try { while (true) {
            try {
                currentFlow.collect { event ->
                    if (!visible()) return@collect
                    lastActivity = System.currentTimeMillis()
                    when (event.type) {
                        "start" -> {
                            gotStart = true
                            roomFormat = (event.data as? JsonObject)?.get("room")?.let { it !is JsonNull } == true
                            stopSpeaking()
                            // A fresh speaker per turn: it carries the fence
                            // state of the reply it filters, so reusing one
                            // would have it judging turn N+1 against whether
                            // turn N ended inside a code block.
                            if (_voiceOn.value && !roomFormat) {
                                val cfg = state.value.config
                                if (cfg != null) {
                                    // viewModelScope, NOT this turn's stream
                                    // scope: speech outlives the stream by
                                    // design — the last sentence is still
                                    // playing when the reply finishes arriving.
                                    // Parented to the stream, `coroutineScope`
                                    // would wait for playback before the turn
                                    // could return.
                                    speaker = VoiceSpeaker(
                                        api, cfg, cfg.agentId, viewModelScope,
                                        levels.sessionId,
                                        onRecording = { text, clips -> rememberVoice(assistantId, text, clips) },
                                    ) { st ->
                                        _voiceState.value = st
                                        // Speech ending on its own releases the
                                        // meter too — stopSpeaking is not the
                                        // only way a turn goes quiet.
                                        if (st == VoiceSpeaker.State.IDLE) levels.stop()
                                    }
                                    // Metering runs only while there is
                                    // something to meter — a Visualizer left
                                    // enabled is a hardware effect held open
                                    // across an idle conversation.
                                    levels.start()
                                    speaker?.let { speechChain.add(it) }
                                }
                            }
                            runId = event.requestId
                            if (event.sessionId != 0) {
                                streamSessionId = event.sessionId
                                pendingTurn?.takeIf { it.requestId == event.requestId && it.sessionId != event.sessionId }
                                    ?.let { rememberPending(it.copy(sessionId = event.sessionId), it.agentId) }
                                turnSessionId = event.sessionId
                                dispatch(ChatAction.TagMessageSession(assistantId, event.sessionId))
                                (event.data as? JsonObject)?.get("room")?.takeUnless { it is JsonNull }?.let {
                                    roomFormat = true
                                    dispatch(ChatAction.SetRoom(protocolJson.decodeFromJsonElement<RoomInfo>(it), event.sessionId))
                                }
                                sourceConfig?.let {
                                    startSessionFeeds(event.sessionId, it)
                                    if (activeRunsWatcherJob?.isActive != true) startActiveRunsWatcher(event.sessionId, it)
                                }
                            }
                            dispatch(ChatAction.SetStatus(assistantId, strings.chatMain.statusThinking))
                        }
                        "room_event" -> {
                            roomFormat = true
                            val roomEvent = protocolJson.decodeFromJsonElement<RoomEvent>(event.data)
                            val sid = event.sessionId.takeIf { it != 0 } ?: turnSessionId ?: fallbackSessionId
                            val prior = state.value.messages.firstOrNull { it.coordinationStepId == roomEvent.stepId && !it.isWorkerAnchor }
                            val fresh = roomEvent.sequence > maxOf(prior?.roomEventSequence ?: 0, prior?.roomSequence ?: 0)
                            if (roomEvent.kind == "speaker_started" && roomEvent.payload.roomText("mode") != "consult" && fresh) {
                                sourceConfig?.let { roomSpeaker(roomEvent.stepId, roomEvent.speaker, it) }
                            }
                            dispatch(ChatAction.RoomFrame(roomEvent, assistantId, sid))
                            if (fresh && roomEvent.kind == "delta") {
                                gotContent = true
                                sourceConfig?.let { roomSpeaker(roomEvent.stepId, roomEvent.speaker, it) }
                                roomEvent.payload.roomText("text")?.let { speaker?.feed(it) }
                            }
                            if (roomEvent.kind == "tool") gotTool = true
                            if (fresh && roomEvent.kind == "message") speaker?.finish()
                        }
                        // A model's reasoning, streamed as it's produced and
                        // never part of the answer. Display-only — see
                        // ChatMessage.thinking's doc.
                        "thinking" -> {
                            (event.data as? JsonObject)?.let { o ->
                                if ((o["redacted"] as? JsonPrimitive)?.booleanOrNull == true) {
                                    dispatch(ChatAction.ThinkingRedacted(assistantId))
                                } else {
                                    strOf(o["text"])?.let {
                                        if (thinkingStartedAt == null) thinkingStartedAt = System.currentTimeMillis()
                                        dispatch(ChatAction.AppendThinking(assistantId, it))
                                    }
                                }
                            }
                        }
                        "chunk" -> {
                            markThinkingDone()
                            gotContent = true
                            strOf(event.data)?.let {
                                pending.append(it)
                                // Fed raw. The speaker does its own line-holding
                                // and fence tracking — it has to, because a
                                // chunk boundary lands mid-word far more often
                                // than it lands on a sentence.
                                speaker?.feed(it)
                            }
                        }
                        "tool" -> {
                            markThinkingDone()
                            gotTool = true
                            flush() // charsSoFar must reflect everything seen before this tool
                            MessageJson.toolFrom(event.data)?.let {
                                dispatch(ChatAction.AddTool(assistantId, it.copy(afterChars = charsSoFar)))
                            }
                        }
                        "tool_result" -> {
                            (event.data as? JsonObject)?.let { o ->
                                val id = strOf(o["id"])
                                if (id != null) dispatch(ChatAction.SetToolResult(assistantId, id, strOf(o["result"]).orEmpty()))
                            }
                        }
                        "file" -> MessageJson.fileFrom(event.data)?.let { dispatch(ChatAction.AddFile(assistantId, it)) }
                        // A coding peer (Optimus, Scourge) delegated part of
                        // this turn. Goes to its own panel, never into `content`
                        // — see ChatAction.Subagent's doc for why.
                        "subagent" ->
                            (event.data as? JsonObject)?.let { data ->
                                val parent = state.value.messages.lastOrNull { it.isStreaming && it.coordinationStepId != null }?.id ?: assistantId
                                dispatch(ChatAction.Subagent(parent, data))
                            }
                        // Speda armed a launch project. Unlike `house_party_auth`
                        // below, this one IS handled here: the phone draws the
                        // countdown, so the backend permits arming from it
                        // (app/core/surface.py). The event carries no decision —
                        // nothing has been sent, and the clock on screen is what
                        // decides whether anything is.
                        "skyfall_arm" ->
                            MessageJson.skyfallArmFrom(event.data)?.let { _skyfallArm.value = it }
                        "lockdown_auth" ->
                            _lockdownAuth.value = strOf((event.data as? JsonObject)?.get("reason")).orEmpty()
                        // A peer's gate stopped an irreversible operation and is
                        // waiting. This is the fast path only — see [pendingAsk]'s
                        // doc for why the global tray's poll is the guaranteed one.
                        "permission_request" ->
                            MessageJson.permissionAskFrom(event.data)?.let { _pendingAsk.value = it }
                        // `house_party_auth` is deliberately unhandled: the
                        // protocol is a desktop surface, and the backend refuses
                        // to engage it from here before any authorization window
                        // would ever be raised. Falling through to the else is
                        // the correct behaviour, not an omission.
                        "done" -> {
                            if (settled) return@collect
                            markThinkingDone() // safety net — a turn that only ever thought out loud
                            flush(); settled = true
                            // Flush the last part-sentence, then let playback
                            // drain on its own: the turn is over, the SPEECH is
                            // not, and cutting it here would clip the last
                            // sentence of every reply.
                            speaker?.finish()
                            if (roomFormat && state.value.messages.firstOrNull { it.id == assistantId }?.content.isNullOrEmpty())
                                dispatch(ChatAction.DeleteMessage(assistantId))
                            dispatch(ChatAction.FinishMessage(assistantId, event.sessionId))
                            if (roomFormat) dispatch(ChatAction.FinishRoomTurn(event.sessionId.takeIf { it != 0 } ?: turnSessionId ?: fallbackSessionId))
                            settlePending(runId)
                            onDone(event.sessionId)
                        }
                        "error" -> {
                            flush(); settled = true
                            settlePending(runId)
                            val message = strOf((event.data as? JsonObject)?.get("message"))
                                ?: strOf(event.data) ?: strings.chatMain.turnFailed
                            failTurn(message)
                        }
                    }
                }
                // Stream closed without a terminal — finalize so the bubble never sticks.
                if (!settled) throw java.io.IOException("Connection closed before the turn was confirmed")
                break
            } catch (e: CancellationException) {
                flush()
                if (timedOut) {
                    // A process frozen in the background wakes to a watchdog that
                    // has been "silent" for the whole absence — that is not a
                    // dead backend.
                    if (!parkIfAway()) {
                        runId?.let { attached.remove(it) }
                        failTurn(timeoutReason.ifEmpty { strings.chatMain.timedOutFallback })
                    }
                } else if (userStopped) {
                    if (!settled) {
                        dispatch(ChatAction.FinishMessage(assistantId, fallbackSessionId))
                        if (visible() && roomFormat) dispatch(ChatAction.FinishRoomTurn(turnSessionId ?: fallbackSessionId))
                    }
                } else {
                    // View switch, agent switch, or background abort: backend turn is STILL running!
                    // Remove from attached set so watcher can reattach when returning.
                    val activeRid = runId
                    if (activeRid != null) attached.remove(activeRid)
                    // Do NOT dispatch FinishMessage — the turn is STILL running on the backend.
                }
                throw e
            } catch (e: IgorApi.AttachGone) {
                flush(); settled = true
                settlePending(runId)
                if (!gotStart && !softLanding) {
                    failTurn(strings.chatMain.networkError)
                    break
                }
                // The backend has no record of this turn: it finished while we
                // were reconnecting and aged out of the replay window. The answer
                // is in the DB — finalise rather than accusing the backend of
                // being unreachable, and let the transcript reload show it.
                dispatch(ChatAction.FinishMessage(assistantId, fallbackSessionId))
                if (visible() && roomFormat) {
                    val sid = turnSessionId ?: fallbackSessionId
                    dispatch(ChatAction.FinishRoomTurn(sid))
                    sourceConfig?.let { cfg ->
                        try {
                            val rows = api.fetchMessages(cfg, sid)
                            if (visible() && state.value.activeSessionId == sid) dispatch(ChatAction.SelectSession(sid, rows))
                        } catch (cancelled: CancellationException) { throw cancelled }
                        catch (error: Exception) { if (visible()) _roomConnection.value = error.message }
                    }
                }
                break
            } catch (e: java.net.SocketException) {
                // Away: reconnecting now only burns the attempts on a network
                // Android is withholding. Park and ask again on return.
                if (!appForeground && parkIfAway()) break
                if (reattach != null && reattachAttempts < streamReconnectAttempts) {
                    reattachAttempts++
                    gotContent = false; gotTool = false; thinkingStartedAt = null
                    lastActivity = System.currentTimeMillis()
                    dispatch(ChatAction.SetStatus(assistantId, "${strings.chatMain.statusReconnecting}…"))
                    val newFlow = reattach()
                    if (newFlow != null) { currentFlow = newFlow; continue }
                }
                if (parkIfAway()) break
                flush(); settled = true
                val liveId = runId
                val stillRunning = liveId != null && cfgOrNull()?.let { c ->
                    runCatching { api.fetchActiveRuns(c) }.getOrDefault(emptyList())
                        .any { it.requestId == liveId }
                } == true
                if (stillRunning) {
                    if (liveId != null) attached.remove(liveId)
                    dispatch(ChatAction.DeleteMessage(assistantId))
                    if (roomFormat) dispatch(ChatAction.FinishRoomTurn(turnSessionId ?: fallbackSessionId))
                } else if (softLanding) {
                    dispatch(ChatAction.FinishMessage(assistantId, fallbackSessionId))
                    if (roomFormat) dispatch(ChatAction.FinishRoomTurn(turnSessionId ?: fallbackSessionId))
                } else {
                    failTurn(strings.chatMain.networkError)
                }
                break
            } catch (e: Exception) {
                val msg = e.message.orEmpty()
                val net = NET_ERROR.containsMatchIn(msg) || e is java.io.IOException && (e !is ApiFailure || e.retryable)
                if (net && !appForeground && parkIfAway()) break
                if (net && reattach != null && reattachAttempts < streamReconnectAttempts) {
                    reattachAttempts++
                    gotContent = false; gotTool = false; thinkingStartedAt = null
                    lastActivity = System.currentTimeMillis()
                    dispatch(ChatAction.SetStatus(assistantId, "${strings.chatMain.statusReconnecting}…"))
                    val newFlow = reattach()
                    if (newFlow != null) { currentFlow = newFlow; continue }
                }
                if (net && parkIfAway()) break
                flush(); settled = true
                // Last check before accusing the backend of being unreachable:
                // ask it. Reconnection is exhausted, but if the turn is STILL
                // listed as running then the answer is coming and this is a local
                // transport problem, not a failed turn — leave the tail to the
                // reattach path rather than painting an error over a live run.
                val liveId = runId
                val stillRunning = liveId != null && cfgOrNull()?.let { c ->
                    runCatching { api.fetchActiveRuns(c) }.getOrDefault(emptyList())
                        .any { it.requestId == liveId }
                } == true
                if (net && stillRunning) {
                    if (liveId != null) attached.remove(liveId)
                    dispatch(ChatAction.DeleteMessage(assistantId))
                    if (roomFormat) dispatch(ChatAction.FinishRoomTurn(turnSessionId ?: fallbackSessionId))
                } else if (net && softLanding) {
                    dispatch(ChatAction.FinishMessage(assistantId, fallbackSessionId))
                    if (roomFormat) dispatch(ChatAction.FinishRoomTurn(turnSessionId ?: fallbackSessionId))
                } else {
                    failTurn(if (net) strings.chatMain.networkError else msg.ifEmpty { strings.chatMain.requestFailed })
                }
                break
            }
        } } finally {
            watchdog.cancel(); flusher.cancel(); flush()
            if (visible() && roomFormat && !settled && !turnInFlight && state.value.isStreaming)
                dispatch(ChatAction.FinishRoomTurn(turnSessionId ?: fallbackSessionId, strings.chatMain.networkError))
        }
    }

    private fun strOf(e: JsonElement?): String? {
        val p = e as? JsonPrimitive ?: return null
        if (p is JsonNull) return null
        return p.content // chunk/error/tool_result fields are strings
    }

    /** The letter keeps an all-digit id from being read as a server message id. */
    private fun makeId(): String = "m" + UUID.randomUUID().toString().replace("-", "").take(8)

    /** The live config, or null — [collectStream] needs it to ask the backend
     *  whether a turn is still running before it calls the backend unreachable. */
    private fun cfgOrNull(): AppConfig? = state.value.config

    private companion object {
        /** How often a parked turn asks again while the backend is unreachable. */
        const val RESUME_RETRY_MS = 3_000L
        /** How often the chat list is refreshed on screen — the desktop's pace. */
        const val SESSION_REFRESH_MS = 10_000L
        val NET_ERROR = Regex(
            "failed to fetch|networkerror|load failed|err_connection|unable to resolve|connection refused|timeout|timed out|connection abort|software caused|socketexception|econnreset|broken pipe",
            RegexOption.IGNORE_CASE,
        )
    }
}
