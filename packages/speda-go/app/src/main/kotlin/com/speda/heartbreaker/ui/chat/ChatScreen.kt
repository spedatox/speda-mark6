// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

package com.speda.heartbreaker.ui.chat

import com.speda.heartbreaker.designsystem.theme.DosPanel
import com.speda.heartbreaker.ui.shell.StealthEdge
import com.speda.heartbreaker.designsystem.theme.Look
import androidx.activity.compose.BackHandler
import com.speda.heartbreaker.ui.projects.ProjectsScreen
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.consumeWindowInsets
import androidx.compose.foundation.layout.ime
import androidx.compose.foundation.layout.navigationBars
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.semantics.clearAndSetSemantics
import com.speda.heartbreaker.ui.news.NEWS_AGENT
import com.speda.heartbreaker.ui.news.NewsScreen
import com.speda.heartbreaker.ui.news.rememberNewsDesk
import com.speda.heartbreaker.ui.shell.HomeTab
import com.speda.heartbreaker.ui.shell.HomeTabs
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.derivedStateOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.unit.dp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LifecycleEventEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import androidx.lifecycle.viewmodel.initializer
import androidx.lifecycle.viewmodel.viewModelFactory
import com.speda.heartbreaker.data.CanvasSettings
import com.speda.heartbreaker.data.DocBlock
import com.speda.heartbreaker.data.ImageBlock
import com.speda.heartbreaker.data.VoiceInput
import com.speda.heartbreaker.data.VoiceSpeaker
import com.speda.heartbreaker.domain.MicState
import com.speda.heartbreaker.domain.orbCornerFromWire
import com.speda.heartbreaker.domain.promptBefore
import androidx.compose.runtime.SideEffect
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.ui.platform.LocalContext
import androidx.lifecycle.compose.LifecycleStartEffect
import com.speda.heartbreaker.ui.voice.VoiceModeScreen
import com.speda.heartbreaker.AppGraph
import com.speda.heartbreaker.data.Health
import com.speda.heartbreaker.data.HbSettings
import com.speda.heartbreaker.data.IgorApi
import com.speda.heartbreaker.data.ModelInfo
import com.speda.heartbreaker.data.Uplink
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.ui.layout.Layout
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.platform.LocalDensity
import com.speda.heartbreaker.designsystem.glass.LocalHazeState
import com.speda.heartbreaker.designsystem.glass.hbHazeBlur
import com.speda.heartbreaker.designsystem.glass.hbHazeSource
import com.speda.heartbreaker.designsystem.glass.rememberHbHazeState
import com.speda.heartbreaker.designsystem.brand.Brands
import com.speda.heartbreaker.domain.AppConfig
import com.speda.heartbreaker.domain.withQuotes
import com.speda.heartbreaker.i18n.LocalStrings
import com.speda.heartbreaker.ui.HudStrip
import com.speda.heartbreaker.ui.HbGlassButton
import com.speda.heartbreaker.ui.HbText
import com.speda.heartbreaker.designsystem.type.HbType
import com.speda.heartbreaker.designsystem.theme.LocalHbPalette
import com.speda.heartbreaker.domain.ChatMessage
import com.speda.heartbreaker.ui.comms.AgentCommsScreen
import com.speda.heartbreaker.data.SkyfallArm
import com.speda.heartbreaker.ui.skyfall.SkyfallCountdown
import com.speda.heartbreaker.ui.settings.SettingsScreen
import com.speda.heartbreaker.ui.systems.SystemsBoardScreen
import com.speda.heartbreaker.ui.switcher.AgentSwitcherOverlay
import com.speda.heartbreaker.ui.shell.AppHeader
import com.speda.heartbreaker.ui.shell.SidebarDrawer
import com.speda.heartbreaker.ui.shell.WelcomeView
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonPrimitive

/** Scroll offset far past any real message height, so LazyList clamps to the
 *  very bottom of the target item — "show me the END of this message", not its
 *  first line. Deliberately not Int.MAX_VALUE: the offset is summed with layout
 *  positions internally, and a bounded value can't overflow that arithmetic. */
private const val SCROLL_TO_END = 1_000_000

/** How far off the bottom (px) still counts as "parked at the bottom", so a
 *  pixel of overscroll or a settling layout doesn't stop the stream following. */
private const val STICK_SLACK_PX = 96

/**
 * The shell: HUD strip → header → welcome/transcript → composer, with the
 * off-canvas sidebar drawer overlaid (Layout.tsx's slot arrangement at the
 * mobile breakpoint).
 *
 * The tab bar under the composer swaps in the news desk, projects and the
 * systems board; COMMS opens the agent comms tray.
 *
 * There is no war room here. The House Party Protocol is a desktop surface —
 * see the note on HeartbreakerRoot.
 */
@Composable
fun ChatScreen(
    graph: AppGraph,
    uplink: Uplink,
    agentId: String,
    onAgentChange: (String) -> Unit,
    onResetUplink: () -> Unit,
    modifier: Modifier = Modifier,
) {
    val scope = rememberCoroutineScope()
    val vm: ChatViewModel = viewModel(
        factory = viewModelFactory { initializer { ChatViewModel(graph.api, graph.messageCache, graph.voiceLevels) } },
    )
    // ChatViewModel is plain Kotlin, not @Composable — it can't read LocalStrings
    // itself, so the shell keeps it in sync on every recomposition.
    vm.strings = LocalStrings.current
    val config = remember(uplink, agentId) { AppConfig(uplink.apiBase, uplink.apiKey, agentId) }
    LaunchedEffect(config) { vm.onConfig(config) }
    // Leaving the app never stops a turn — the backend runs it. The view model
    // only needs to know it was away, so a stream Android cut while backgrounded
    // is parked rather than failed, and the answer is fetched on return.
    LifecycleEventEffect(Lifecycle.Event.ON_STOP) { vm.onAppBackground() }
    LifecycleEventEffect(Lifecycle.Event.ON_START) { vm.onAppForeground() }

    val state by vm.state.collectAsStateWithLifecycle()
    val viewScope by vm.viewScope.collectAsStateWithLifecycle()
    val settings by graph.settings.settings.collectAsStateWithLifecycle(initialValue = HbSettings())
    var replyQuotes by remember(config, state.activeSessionId, state.activeProjectId) { mutableStateOf<List<String>>(emptyList()) }
    var replyTarget by remember(config, state.activeSessionId) { mutableStateOf<ChatMessage?>(null) }
    var addressedAgent by remember(config, state.activeSessionId) { mutableStateOf<String?>(null) }
    var roomActions by remember(config, state.activeSessionId) { mutableStateOf(false) }
    val roomError by vm.roomError.collectAsStateWithLifecycle()
    val roomConnection by vm.roomConnection.collectAsStateWithLifecycle()
    val workerStatus by vm.workerStatus.collectAsStateWithLifecycle()
    val membershipBusy by vm.membershipBusy.collectAsStateWithLifecycle()
    val palette = LocalHbPalette.current
    LaunchedEffect(state.room?.members) {
        if (addressedAgent != null && addressedAgent !in state.room?.members.orEmpty()) addressedAgent = null
        if (replyTarget?.speaker != null && replyTarget?.speaker !in state.room?.members.orEmpty()) replyTarget = null
    }
    val health by remember(config) { graph.health.poll(config.apiBase, config.apiKey) }
        .collectAsStateWithLifecycle(initialValue = Health.Offline)

    var models by remember { mutableStateOf<List<ModelInfo>>(emptyList()) }
    LaunchedEffect(config) { models = graph.api.fetchModels(config) }

    // Budget mode is SHARED state, not a client preference: Speda can flip it
    // itself mid-turn, so the client reads it on entry and re-syncs after every
    // turn settles rather than trusting its own last write.
    var budgetMode by remember { mutableStateOf<Boolean?>(null) }
    LaunchedEffect(config, state.isStreaming) {
        if (!state.isStreaming) budgetMode = graph.api.getBudgetMode(config)
    }

    // Ambient client context (platform + opt-in location) resolved fresh per turn.
    val locationPermission = rememberLauncherForActivityResult(
        ActivityResultContracts.RequestPermission(),
    ) { granted ->
        scope.launch {
            graph.settings.setLocationPrompted(true)
            if (granted) graph.settings.setLocationEnabled(true)
        }
    }
    // Stream resilience is the owner's call, not a constant — see HbSettings.
    LaunchedEffect(settings.streamReconnectAttempts, settings.streamDeadSeconds) {
        vm.streamReconnectAttempts = settings.streamReconnectAttempts
        vm.streamDeadMillis = settings.streamDeadSeconds.coerceAtLeast(1) * 1000L
    }
    LaunchedEffect(Unit) {
        vm.clientContextProvider = {
            graph.platform.snapshot(
                includeLocation = graph.settings.settings.first().locationEnabled,
                // Read at SEND time, not captured: voice is toggled mid-
                // conversation, and a turn has to carry whichever way the
                // switch is set at the moment it leaves.
                voice = vm.voiceOn.value,
            )
        }
        // Prompt for location once on first launch (the owner's chosen default).
        val s = graph.settings.settings.first()
        if (!s.locationPrompted) {
            if (graph.platform.hasLocationPermission()) {
                graph.settings.setLocationPrompted(true); graph.settings.setLocationEnabled(true)
            } else {
                locationPermission.launch(android.Manifest.permission.ACCESS_FINE_LOCATION)
            }
        }
    }

    val voiceOn by vm.voiceOn.collectAsStateWithLifecycle()
    // The board's settings live on the backend so the agent's brief and the
    // surface that renders it cannot disagree about the window ceiling.
    var canvas by remember { mutableStateOf(CanvasSettings()) }
    LaunchedEffect(canvas, voiceOn) { vm.canvasEnabled = canvas.enabled; vm.canvasMaxPanels = canvas.maxPanels }
    /** Which answer voice mode is showing; null follows the newest. A different
     *  session is a different set of answers, so a stale index there would land
     *  on someone else's turn. */
    var voicePin by remember { mutableStateOf<Int?>(null) }
    LaunchedEffect(state.activeSessionId, agentId) { voicePin = null }

    // The microphone permission is for reading the amplitude of our OWN
    // playback (Android gates Visualizer behind it) — nothing here records.
    // Asked once, when voice is first switched on, because asking at launch for
    // a feature the owner may never use is how a permission gets refused.
    val micPermission = rememberLauncherForActivityResult(
        ActivityResultContracts.RequestPermission(),
    ) { /* Declined is fine: the orb animates itself instead of reacting. */ }

    // Assumed configured until /voice/status says otherwise, so the red line
    // never flashes on a backend that is fine.
    var voiceConfigured by remember { mutableStateOf(true) }
    LaunchedEffect(voiceOn, config) {
        if (!voiceOn) return@LaunchedEffect
        graph.api.fetchVoiceStatus(config).let {
            canvas = it.canvas
            voiceConfigured = it.configured
        }
        if (!graph.voiceLevels.hasPermission()) {
            micPermission.launch(android.Manifest.permission.RECORD_AUDIO)
        }
    }

    // ── The hands-free mic ──────────────────────────────────────────────────
    // Voice mode's own microphone (data/VoiceInput): an utterance IS the turn,
    // and speaking over the agent cuts it off. Outside voice mode the composer
    // keeps the system dictation dialog, which fills the draft instead.
    val appContext = LocalContext.current.applicationContext
    val voiceInput = remember { VoiceInput(appContext) }
    val micAvailable = remember { voiceInput.available() }
    val micState by voiceInput.state.collectAsStateWithLifecycle()
    val voiceState by vm.voiceState.collectAsStateWithLifecycle()
    val locale by rememberUpdatedState(settings.locale)
    // A mic is never left open behind the owner's back: leaving the app or the
    // screen closes it, and so does leaving voice mode.
    LifecycleStartEffect(voiceInput) { onStopOrDispose { voiceInput.stop() } }
    LaunchedEffect(voiceOn) { if (!voiceOn) voiceInput.stop() }
    LaunchedEffect(voiceState) { voiceInput.setAgentSpeaking(voiceState == VoiceSpeaker.State.SPEAKING) }
    LaunchedEffect(settings.locale) { voiceInput.setLanguage(settings.locale) }
    val handsFreePermission = rememberLauncherForActivityResult(
        ActivityResultContracts.RequestPermission(),
    ) { granted -> if (granted) voiceInput.start(locale) }
    val toggleMic: () -> Unit = {
        when {
            voiceInput.isOpen -> voiceInput.stop()
            graph.voiceLevels.hasPermission() -> voiceInput.start(locale)
            else -> handsFreePermission.launch(android.Manifest.permission.RECORD_AUDIO)
        }
    }
    /** What the owner said that has not been sent yet. Held rather than sent on
     *  arrival because a turn may still be streaming: after a barge-in the
     *  cancel lands a moment later, and an utterance spoken while the agent is
     *  still working waits for it rather than being dropped. */
    var heard by remember { mutableStateOf<String?>(null) }
    val streamingNow by rememberUpdatedState(state.isStreaming)
    SideEffect {
        voiceInput.onTranscript = { said -> heard = heard?.let { "$it $said" } ?: said }
        // Barge-in. Fires on ONSET while the agent is speaking: it stops the
        // voice AND the turn, since silencing playback alone leaves the backend
        // generating an answer nobody is listening to any more.
        voiceInput.onSpeechStart = {
            vm.stopSpeaking()
            if (streamingNow) vm.stop()
        }
    }

    var drawerOpen by remember { mutableStateOf(false) }
    var settingsOpen by remember { mutableStateOf(false) }
    // The Skyfall countdown, from EITHER route: Speda arming it over chat lands
    // on the view model's channel below, and the Protocols pane hands one up
    // through onArmSkyfall. One piece of state, one screen — so neither route
    // can reach a launch without the clock and its abort.
    var skyfallArm by remember { mutableStateOf<SkyfallArm?>(null) }
    val armedBySpeda by vm.skyfallArm.collectAsStateWithLifecycle()
    LaunchedEffect(armedBySpeda) {
        armedBySpeda?.let { skyfallArm = it; vm.clearSkyfall() }
    }
    var commsOpen by remember { mutableStateOf(false) }
    // The main screens under the composer. The chat stays composed beneath the
    // others, so a draft and a running answer are there on the way back.
    var tab by remember { mutableStateOf(HomeTab.Chat) }
    val news = rememberNewsDesk(graph.api, config.apiBase, config.apiKey)
    var newsTopic by remember { mutableStateOf<Int?>(null) }
    var switcherOpen by remember { mutableStateOf(false) }
    var projectsInitialId by remember { mutableStateOf<Int?>(null) }
    val brand = Brands.BRANDS[agentId] ?: Brands.BRANDS.getValue(Brands.DEFAULT_AGENT)
    val activeTitle = state.sessions.firstOrNull { it.id == state.activeSessionId }?.title

    val listState = rememberLazyListState()

    // Is the transcript parked at the bottom? Anything else means the owner
    // scrolled up to read, and the stream must leave the viewport alone.
    val atBottom by remember {
        derivedStateOf {
            val info = listState.layoutInfo
            val last = info.visibleItemsInfo.lastOrNull() ?: return@derivedStateOf true
            last.index >= info.totalItemsCount - 1 &&
                last.offset + last.size <= info.viewportEndOffset + STICK_SLACK_PX
        }
    }

    // A NEW message (the owner's send, or the assistant's bubble appearing) is a
    // deliberate act — always bring the view down to it.
    LaunchedEffect(voiceOn, state.activeSessionId, state.messages.size) {
        if (!voiceOn && state.messages.isNotEmpty()) {
            listState.scrollToItem(state.messages.lastIndex, SCROLL_TO_END)
        }
    }

    // A problem that belongs to no single answer stands as the conversation's last
    // line. A refused send always comes into view; the rest only for a reader at the end.
    val notice = roomError ?: roomConnection ?: workerStatus
    val noticeInView = remember(notice) { atBottom }
    LaunchedEffect(notice) {
        if (notice != null && !voiceOn && state.messages.isNotEmpty() && (noticeInView || roomError != null)) {
            listState.scrollToItem(state.messages.size, SCROLL_TO_END)
        }
    }

    // While text streams in, follow the TAIL — and only while the owner is
    // already at the bottom. Scrolling to the item index alone parks the
    // viewport on the message's FIRST line, so every chunk threw the reader back
    // to the top of the answer while the new text grew off-screen below.
    LaunchedEffect(voiceOn, state.messages.lastOrNull()?.content?.length, state.messages.lastOrNull()?.thinking?.length) {
        if (!voiceOn && atBottom && state.messages.isNotEmpty() && !listState.isScrollInProgress) {
            listState.scrollToItem(state.messages.lastIndex, SCROLL_TO_END)
        }
    }

    /** One turn, from the composer or from the hands-free mic. */
    val sendTurn: (String, List<ImageBlock>, List<DocBlock>, (() -> Unit)?) -> Boolean = { text, images, docs, onUnsent ->
        val contextualText = withQuotes(replyQuotes, text)
        val accepted = vm.send(
            contextualText,
            IgorApi.StreamOpts(
                model = settings.model.ifEmpty { null },
                systemPrompt = settings.systemPrompt.ifBlank { null },
                images = images,
                documents = docs,
                addressedAgentId = addressedAgent ?: replyTarget?.speaker,
                replyTo = replyTarget?.roomSequence,
            ),
            onUnsent = onUnsent?.let { restore ->
                // The reply context goes back with the draft it belonged to.
                val quotes = replyQuotes; val target = replyTarget
                ({ replyQuotes = quotes; replyTarget = target; restore() })
            },
        )
        if (accepted) { replyQuotes = emptyList(); replyTarget = null }
        accepted
    }
    /** The master language switch — the composer's "+" menu and voice mode's
     *  chips throw the same one. */
    val changeLanguage: (String) -> Unit = { next ->
        scope.launch {
            // Local half first, so the interface has already changed
            // language before the request lands.
            graph.settings.setLocale(next)
            // Stage the backend preference; Configuration provides the
            // explicit restart action. Local speech uses its own locale.
            graph.api.saveConfigPreferences(config, mapOf("agent_language" to JsonPrimitive(next)))
        }
    }
    // A question about a story opens a new chat with Friday, once that chat is up.
    var pendingAsk by remember { mutableStateOf<String?>(null) }
    LaunchedEffect(pendingAsk, state.config, state.activeSessionId, state.messages.isEmpty(), state.isStreaming) {
        val ask = pendingAsk ?: return@LaunchedEffect
        val ready = agentId == NEWS_AGENT && state.config == config && state.activeSessionId == null && state.messages.isEmpty()
        if (ready && !state.isStreaming) { pendingAsk = null; sendTurn(ask, emptyList(), emptyList(), null) }
    }
    val focus = LocalFocusManager.current
    val openTab: (HomeTab) -> Unit = { next -> focus.clearFocus(); newsTopic = null; projectsInitialId = null; tab = next }
    // The keyboard needs the room more than the tabs do, and voice mode is a place of its own.
    val typing = WindowInsets.ime.getBottom(LocalDensity.current) > 0
    val tabs = !typing && !(voiceOn && tab == HomeTab.Chat)
    // A heard utterance goes out as soon as no turn is in the way. Leaving
    // voice mode drops it: it was spoken to a mode that is no longer listening.
    LaunchedEffect(heard, state.isStreaming, voiceOn) {
        val said = heard ?: return@LaunchedEffect
        if (!voiceOn) { heard = null; return@LaunchedEffect }
        if (state.isStreaming) return@LaunchedEffect
        heard = null
        sendTurn(said, emptyList(), emptyList(), null)
    }

    // Real backdrop blur, off unless the owner turns Reduce effects off. One
    // source (the transcript) and two blurred surfaces over it — the composer
    // band and the drawer; nothing nested blurs, which is the frame budget.
    val glass = !settings.reduceEffects
    val transcriptHaze = rememberHbHazeState()
    var bottomStackPx by remember { mutableIntStateOf(0) }
    val bottomStackHeight = with(LocalDensity.current) { bottomStackPx.toDp() }
    // Only the scrolling transcript runs under the composer; voice mode and the
    // welcome view lay out above it as they always have.
    val listUnderComposer = glass && !voiceOn && state.messages.isNotEmpty()

    Box(modifier.fillMaxSize()) {
        if (Look.stealth && tab == HomeTab.Chat) StealthEdge(brand.agentId, lit = state.messages.isEmpty() && !voiceOn)
        Column(Modifier.fillMaxSize().then(if (tab == HomeTab.Chat) Modifier else Modifier.alpha(0f).clearAndSetSemantics {}).imePadding()) {
            HudStrip(
                health = health,
                agentName = brand.name,
                model = settings.model,
                sessionCount = state.sessions.size,
                apiBase = config.apiBase,
                onAgentClick = { switcherOpen = true },
            )
            AppHeader(
                sessionTitle = activeTitle,
                onToggleSidebar = { drawerOpen = true },
                onRoomActions = if (state.activeSessionId != null) ({ roomActions = true }) else null,
                roomActionsLabel = if (settings.locale == "tr") "Sohbet katılımcıları" else "Conversation participants",
            )
            state.room?.takeIf { it.members.size > 1 }?.let { room ->
                RoomMembers(room, addressedAgent, { addressedAgent = it }, { roomActions = true }, settings.locale == "tr")
            }

            // The transcript, and under it the composer stack. With glass on
            // (Reduce effects off) the stack floats over the transcript's foot
            // and frosts what scrolls beneath it — the desktop's mobile
            // `.hb-composer`. With it off the two sit one above the other and
            // every glass surface keeps its inexpensive fill.
            ComposerOverTranscript(
                overlap = listUnderComposer,
                modifier = Modifier.weight(1f).fillMaxWidth(),
                transcript = {
                    Box(Modifier.fillMaxSize().then(if (glass) Modifier.hbHazeSource(transcriptHaze) else Modifier)) {
                                // Voice mode REPLACES the transcript rather than sitting
                                // beside it. The point of the mode is that the owner is
                                // listening, not reading a scrollback — so what shows is the
                                // current answer's evidence and the words as they are said.
                                if (voiceOn) {
                                    val answers = remember(state.messages) {
                                        state.messages.filter { it.role == com.speda.heartbreaker.domain.Role.Assistant && it.roomNotice == null && !it.isWorkerAnchor }
                                    }
                                    // null pins to the NEWEST, and that is the default rather
                                    // than a stored index: a live turn has to keep arriving on
                                    // screen, and an index would have to be chased forward
                                    // every time a message landed. Only a deliberate step
                                    // backwards sets a number.
                                    val idx = voicePin ?: (answers.size - 1).coerceAtLeast(0)
                                    val live = answers.getOrNull(idx)
                                    Column(Modifier.fillMaxSize()) {
                                        VoiceModeScreen(
                                            reply = live?.content.orEmpty(),
                                            tools = live?.tools ?: emptyList(),
                                            streaming = live?.isStreaming == true,
                                            state = voiceState,
                                            level = vm.voiceLevel,
                                            captionLines = canvas.captionLines,
                                            maxPanels = canvas.maxPanels,
                                            activityAfterMs = canvas.activityAfterMs,
                                            canvasEnabled = canvas.enabled,
                                            revealStaggerMs = canvas.revealStaggerMs,
                                            answerIndex = idx,
                                            answerCount = answers.size,
                                            onAnswer = { i ->
                                                vm.stopSpeaking()
                                                // Landing on the newest re-pins, so the board
                                                // resumes following the conversation.
                                                voicePin = if (i >= answers.size - 1) null else i.coerceAtLeast(0)
                                            },
                                            canReplay = live != null && !live.isError && live.content.isNotBlank() && !state.isStreaming,
                                            onReplay = { live?.let { vm.replayVoice(it.id) } },
                                            onStopSpeaking = vm::stopSpeaking,
                                            onExit = { vm.setVoice(false) },
                                            prompt = remember(state.messages, live?.id) {
                                                promptBefore(
                                                    state.messages.map { (it.role == com.speda.heartbreaker.domain.Role.User) to it.content },
                                                    state.messages.indexOfFirst { it.id == live?.id },
                                                )
                                            },
                                            agentName = brand.name,
                                            language = settings.locale,
                                            onLanguage = changeLanguage,
                                            configured = voiceConfigured,
                                            micState = micState,
                                            micLevel = voiceInput.level,
                                            micAvailable = micAvailable,
                                            onMic = toggleMic,
                                            orbCorner = orbCornerFromWire(settings.voiceOrbCorner),
                                            onOrbCorner = { corner -> scope.launch { graph.settings.setVoiceOrbCorner(corner.wire) } },
                                            modifier = Modifier.weight(1f),
                                        )
                                        if (live?.isError == true) {
                                            TurnError(
                                                error = live.errorNote?.takeIf { it.isNotBlank() }
                                                    ?: LocalStrings.current.message.somethingWentWrong,
                                                modifier = Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 6.dp),
                                                onRetry = if (!state.isStreaming && idx == answers.lastIndex) {
                                                    { vm.regenerate(live.id, turnOpts(settings)) }
                                                } else null,
                                            )
                                        }
                                        notice?.let { TurnError(it, Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 6.dp)) }
                                    }
                                } else if (state.messages.isEmpty()) {
                                    Column(Modifier.fillMaxSize()) {
                                        WelcomeView(
                                            brand = brand,
                                            config = config,
                                            api = graph.api,
                                            userName = settings.userName,
                                            modifier = Modifier.weight(1f),
                                        )
                                        notice?.let { TurnError(it, Modifier.fillMaxWidth().padding(horizontal = 20.dp, vertical = 8.dp)) }
                                    }
                                } else {
                                    LazyColumn(
                                        state = listState,
                                        modifier = Modifier.fillMaxSize().padding(horizontal = if (Look.stealth) 20.dp else 14.dp),
                                        contentPadding = PaddingValues(top = 12.dp, bottom = 12.dp + if (listUnderComposer) bottomStackHeight else 0.dp),
                                    ) {
                                        items(state.messages, key = { it.id }, contentType = { it.role }) { message ->
                                            ReplySelection(onSelect = { quote -> if (quote !in replyQuotes) replyQuotes = replyQuotes + quote }, turkish = settings.locale == "tr") {
                                                MessageItem(
                                                    message,
                                                    config = config,
                                                    downloader = graph.downloader,
                                                    api = graph.api,
                                                    showThinking = settings.showThinking,
                                                    turkish = settings.locale == "tr",
                                                    onReply = if (message.roomSequence != null && message.roomNotice == null && !message.isWorkerAnchor) ({ replyTarget = message }) else null,
                                                    onDelete = { vm.deleteMessage(message.id) },
                                                    onRegenerate = if (message.role == com.speda.heartbreaker.domain.Role.Assistant) {
                                                        { vm.regenerate(message.id, turnOpts(settings)) }
                                                    } else null,
                                                    onEditAndResend = if (message.role == com.speda.heartbreaker.domain.Role.User) {
                                                        { newText -> vm.editAndResend(message.id, newText, turnOpts(settings)) }
                                                    } else null,
                                                )
                                            }
                                        }
                                        notice?.let { item(key = "notice") { TurnError(it, Modifier.fillMaxWidth().padding(vertical = 8.dp)) } }
                                    }
                                }
                    }
                },
                bottom = {
                    Column(
                        Modifier
                            .fillMaxWidth()
                            .onSizeChanged { bottomStackPx = it.height }
                            .then(if (listUnderComposer) if (Look.dos) Modifier.background(palette.void) else Modifier.hbHazeBlur(transcriptHaze, palette, fill = COMPOSER_FROST) else Modifier),
                    ) {
                        // A peer's safety gate is waiting on an irreversible operation.
                        // Above the composer, never inside the transcript — the same reason
                        // Skyfall gets its own screen: the decision is answered by a button,
                        // not by scrolling to find it.
                        val fastArrivalAsk by vm.pendingAsk.collectAsStateWithLifecycle()
                        replyTarget?.let { target ->
                            HbGlassButton((if (settings.locale == "tr") "Yanıt: " else "Replying to: ") + roomName(target.speaker ?: state.room?.lead ?: agentId) + " ×", onClick = { replyTarget = null })
                        }
                        PendingAsksTray(
                            config = config,
                            api = graph.api,
                            fastArrival = fastArrivalAsk,
                            onFastArrivalConsumed = { vm.clearPendingAsk() },
                        )

                        Composer(
                            draftScope = listOf(config, viewScope),
                            onSteer = { vm.steer(it) },
                            replyQuotes = replyQuotes,
                            onRemoveQuote = { index -> replyQuotes = replyQuotes.filterIndexed { i, _ -> i != index } },
                            isStreaming = state.isStreaming,
                            agentName = brand.name,
                            models = models,
                            model = settings.model,
                            budgetMode = budgetMode,
                            onBudgetToggle = {
                                val next = !(budgetMode ?: false)
                                budgetMode = next                       // optimistic…
                                scope.launch { budgetMode = graph.api.setBudgetMode(config, next) }  // …then the truth
                            },
                            voiceOn = voiceOn,
                            onVoiceToggle = { vm.setVoice(!voiceOn) },
                            onModelChange = { scope.launch { graph.settings.setModel(it) } },
                            // Optimistic: the stop must land under the thumb immediately.
                            // The write is a persisted server-side setting whose truth
                            // arrives with the next /models fetch, so a failed call leaves
                            // the optimistic value showing rather than springing back with
                            // no explanation.
                            onModelThinking = { modelId, level ->
                                models = models.map {
                                    if (it.id == modelId) it.copy(thinking = level, thinkingPinned = true) else it
                                }
                                scope.launch {
                                    graph.api.setModelThinking(config, modelId, level)
                                    models = graph.api.fetchModels(config)
                                }
                            },
                            onModelDaybreak = { modelId, enabled ->
                                val saved = graph.api.setModelDaybreak(config, modelId, enabled)
                                models = graph.api.fetchModels(config)
                                saved
                            },
                            language = settings.locale,
                            onLanguageChange = changeLanguage,
                            onHandsFree = if (voiceOn && micAvailable && voiceConfigured) toggleMic else null,
                            handsFreeOn = micState != MicState.OFF,
                            mentionMembers = state.room?.members,
                            onSend = sendTurn,
                            onStop = { vm.stop() },
                            modifier = if (tabs) Modifier else Modifier.navigationBarsPadding(),
                        )
                        if (tabs) HomeTabs(HomeTab.Chat, openTab)
                    }
                },
            )
        }

        if (tab != HomeTab.Chat) {
            BackHandler { openTab(HomeTab.Chat) }
            Column(
                Modifier.fillMaxSize()
                    .then(if (tab == HomeTab.News) Modifier else Modifier.background(palette.base))
                    // The hidden chat must not take taps that land between controls.
                    .pointerInput(Unit) { detectTapGestures { } },
            ) {
                // The tabs already stand clear of the system bar, so the screen above must not.
                Box(Modifier.weight(1f).then(if (tabs) Modifier.consumeWindowInsets(WindowInsets.navigationBars) else Modifier)) {
                    when (tab) {
                        HomeTab.News -> NewsScreen(
                            news = news,
                            api = graph.api,
                            audioSessionId = graph.voiceLevels.sessionId,
                            turkish = settings.locale == "tr",
                            topicId = newsTopic,
                            onTopic = { newsTopic = it },
                            onMenu = { drawerOpen = true },
                            onAsk = { ask ->
                                openTab(HomeTab.Chat)
                                vm.setVoice(false)
                                pendingAsk = ask
                                if (agentId == NEWS_AGENT) vm.newChat() else onAgentChange(NEWS_AGENT)
                            },
                            modifier = Modifier.imePadding().navigationBarsPadding(),
                        )
                        HomeTab.Projects -> ProjectsScreen(
                            config = config,
                            api = graph.api,
                            initialProjectId = projectsInitialId,
                            onClose = { openTab(HomeTab.Chat) },
                            onOpenChat = { sessionId, projectId ->
                                openTab(HomeTab.Chat)
                                vm.selectSession(sessionId, projectId)
                            },
                            onNewChat = { projectId ->
                                openTab(HomeTab.Chat)
                                vm.newChat(projectId)
                            },
                        )
                        else -> SystemsBoardScreen(
                            config = config,
                            graph = graph,
                            settings = settings,
                            sessionCount = state.sessions.size,
                            onClose = { openTab(HomeTab.Chat) },
                        )
                    }
                }
                if (tabs) HomeTabs(tab, openTab)
            }
        }

        // The drawer slides over the transcript, so with glass on it refracts it.
        CompositionLocalProvider(LocalHazeState provides if (glass) transcriptHaze else null) { DosPanel {
        SidebarDrawer(
            open = drawerOpen,
            brand = brand,
            config = config,
            api = graph.api,
            sessions = state.sessions,
            activeSessionId = state.activeSessionId,
            userName = settings.userName,
            onSelectSession = { openTab(HomeTab.Chat); pendingAsk = null; vm.selectSession(it) },
            onNewChat = { openTab(HomeTab.Chat); pendingAsk = null; vm.newChat() },
            onOpenProjects = { projectId ->
                openTab(HomeTab.Projects)
                projectsInitialId = projectId
            },
            topics = news.desk?.topics.orEmpty(),
            onOpenTopic = { id -> openTab(HomeTab.News); newsTopic = id },
            onRenameSession = { id, title -> vm.renameSession(id, title) },
            onDeleteSession = { vm.deleteSession(it) },
            onClose = { drawerOpen = false },
            onAgentChange = onAgentChange,
            onResetUplink = onResetUplink,
            onOpenSettings = { drawerOpen = false; settingsOpen = true },
            // Moved off the header (note #3) — these live in the profile menu now.
            onToggleComms = { drawerOpen = false; commsOpen = true },
        )
        } }
        if (roomActions) RoomActions(state.room, state.isStreaming || membershipBusy, roomError, settings.locale == "tr",
            { action, id -> vm.changeMember(action, id) }, { roomActions = false })

        // Full-screen settings sheet over everything; back closes it.
        if (settingsOpen) {
            BackHandler { settingsOpen = false }
            SettingsScreen(
                config = config,
                graph = graph,
                settings = settings,
                models = models,
                brand = brand,
                onArmSkyfall = { armed ->
                    // Close settings first: the countdown is the only thing that
                    // should be on screen while it runs.
                    settingsOpen = false
                    skyfallArm = armed
                },
                onResetUplink = { settingsOpen = false; onResetUplink() },
                onClose = { settingsOpen = false },
            )
        }

        // AGENT_COMMS — the inter-agent traffic tray, a full-width bottom slab.
        if (commsOpen) {
            AgentCommsScreen(config = config, api = graph.api, onClose = { commsOpen = false })
        }

        // SKYFALL — the launch countdown. Last in the stack so it covers every
        // other overlay: while a clock is running, nothing else is the thing on
        // screen. Back is not wired to it; the two outcomes are named on two
        // buttons, and a launch screen you can leave by accident lies about what
        // leaving did.
        skyfallArm?.let { armed ->
            SkyfallCountdown(
                config = config,
                api = graph.api,
                arm = armed,
                onClose = { skyfallArm = null },
            )
        }

        val lockdownReason by vm.lockdownAuth.collectAsStateWithLifecycle()
        lockdownReason?.let { reason ->
            BackHandler { vm.clearLockdownAuth() }
            com.speda.heartbreaker.ui.settings.LockdownAuthorization(
                config = config, api = graph.api, reason = reason, onClose = { vm.clearLockdownAuth() },
            )
        }

        // The armoury — cinematic agent switcher, opened from the HUD agent name.
        if (switcherOpen) {
            BackHandler { switcherOpen = false }
            AgentSwitcherOverlay(
                currentAgentId = agentId,
                onSelect = { switcherOpen = false; onAgentChange(it) },
                onClose = { switcherOpen = false },
            )
        }

    }
}

/**
 * The model/prompt options a fresh turn carries — mirrors the composer's onSend,
 * minus attachments (regenerate/edit-and-resend re-run the text turn only).
 */
private fun turnOpts(settings: HbSettings) = IgorApi.StreamOpts(
    model = settings.model.ifEmpty { null },
    systemPrompt = settings.systemPrompt.ifBlank { null },
)

/** The composer's frosted band — `.hb-composer` in the desktop's mobile CSS,
 *  rgba(6, 12, 16, 0.55) over blur(28px). */
private val COMPOSER_FROST = Color(red = 6, green = 12, blue = 16, alpha = 140)

/**
 * The transcript with the composer stack at its foot. [overlap] lets the
 * transcript run the full height under the stack (glass); otherwise it ends
 * where the stack begins. Measured in one pass so the stacked layout never
 * shows a frame of overlap while the composer grows.
 */
@Composable
private fun ComposerOverTranscript(
    overlap: Boolean,
    transcript: @Composable () -> Unit,
    bottom: @Composable () -> Unit,
    modifier: Modifier = Modifier,
) {
    Layout(contents = listOf(transcript, bottom), modifier = modifier) { (transcriptMeasurables, bottomMeasurables), constraints ->
        val loose = constraints.copy(minHeight = 0)
        val stack = bottomMeasurables.map { it.measure(loose) }
        val stackHeight = stack.maxOfOrNull { it.height } ?: 0
        val height = constraints.maxHeight
        val listHeight = if (overlap) height else (height - stackHeight).coerceAtLeast(0)
        val list = transcriptMeasurables.map { it.measure(constraints.copy(minHeight = listHeight, maxHeight = listHeight)) }
        layout(constraints.maxWidth, height) {
            list.forEach { it.place(0, 0) }
            stack.forEach { it.place(0, height - it.height) }
        }
    }
}
