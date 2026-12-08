# SPEDA Go fidelity audit — canvas mode and design components

Audit date: 8 December 2026. Reference client: Heartbreaker (`packages/heartbreaker`).
Subject: SPEDA Go (`packages/speda-go`). Goal: make SPEDA Go a faithful *mobile*
version of Heartbreaker. That means the same content, behaviour and visual language,
with layouts and gestures adapted for a phone. It does not mean a desktop board
shrunk onto a small screen.

The transport and room contracts are already at parity (see
[SPEDA_GO_PARITY.md](../SPEDA_GO_PARITY.md)): history, reconnects, rooms, workers,
steering and projects all match. The gaps are in **presentation**: canvas/voice mode
first, then several shared design components.

Severity: **P0** loses or corrupts content · **P1** visibly wrong or missing core
behaviour · **P2** fidelity/polish · **P3** optional.

---

## 1. Canvas mode — defects

Reference: `heartbreaker/src/renderer/src/lib/voicePanels.ts`, `components/VoiceMode.tsx`,
`components/VoiceCanvas.tsx`, `components/VoicePanelBody.tsx`.
Mobile: `speda-go/.../domain/BoardPanels.kt`, `ui/voice/VoiceModeScreen.kt`,
`ui/voice/VoiceOrb.kt`, `ui/prose/Prose.kt`.

| # | Sev | Defect | Where | Desktop behaviour |
|---|---|---|---|---|
| C1 | P0 | Display math (`$$…$$`, `\[…\]`) and bare pipe tables written outside a fence **disappear entirely**. `splitBoardPanels` only lifts fenced blocks, while `captionOf` strips math and table rows from the narration, so the content shows up in neither place. | `BoardPanels.kt:169` vs `:216` | `splitPanels` turns both into `math`/`table` windows |
| C2 | P0 | ` ```math ` fences render as a raw code block, in chat and on the board. `FenceBlock` has no `math` branch. | `Prose.kt:251-285` | Re-wrapped as `$$…$$` and rendered by KaTeX |
| C3 | P1 | ` ```widget ` and ` ```htm ` fall through to the code block. | `Prose.kt:276` | `html`/`htm`/`widget`/`svg` → widget window |
| C4 | P1 | The activity card ignores `canvas.enabled`. With the canvas switched off, a tool call still opens a board and docks the orb. | `VoiceModeScreen.kt:139` | `showActivity = canvas.enabled && (…)` |
| C5 | P1 | The board jumps to the bottom every time a window arrives, pulling the owner away from whatever they were reading. It also scrolls the activity card, which sits at the head of the column, out of view, so the "is it working?" signal disappears. | `VoiceModeScreen.kt:147` | The board never auto-scrolls; a "Scroll to explore" hint is shown instead |
| C6 | P1 | Orb geometry uses width only (`fillMaxWidth(fraction).aspectRatio(1f)`, 0.82 centred / 0.30 docked). In landscape, on a foldable or on a tablet, the centred orb is taller than the pane. The docked orb (about 275dp on a 915dp-wide landscape) covers windows, because the board reserves a fixed `bottom = 132.dp`. | `VoiceOrb.kt:168`, `VoiceModeScreen.kt:157,207` | Size = `min(w,h)`-based; the packer reserves the orb's keep-out area (`reserveX/reserveY`) |
| C7 | P1 | The authored window title is lost for 8 of the 14 staged kinds. `FenceBlock` passes `info.title` only to board kinds and `artifact`, so `chart \| REVENUE / MONTHLY` shows the chart's generic header. | `Prose.kt:264-284` | Every window's grip shows the authored `MAIN_SUB` title, or `KIND_NN` as a fallback |
| C8 | P1 | No **Expand** (EXTEND_). A map, chart or table can't be enlarged, and on a 6″ screen that matters more than it does on a desktop. | — | Expand/Restore per window, scroll position restored |
| C9 | P1 | Voice-mode chrome is missing: the status line (Listening / Transcribing / Speaking / Thinking / Mic open / Standing by), the "not configured" state (no TTS key means it silently never speaks), the owner's prompt line, the EN/TR master-language chips, the exit control and the "type or talk to X" hint. | `VoiceModeScreen.kt` | All present in `VoiceMode.tsx` top bar and bottom stack |
| C10 | P1 | No hands-free loop. Dictation uses the `RecognizerIntent` system dialog, which covers the board, does not auto-send in voice mode, and has no barge-in. | `Composer.kt:516` | In voice mode a finished utterance sends itself; speech onset while the agent is speaking stops playback |
| C11 | P2 | Streaming jank: `splitBoardPanels` and `captionOf` build new `Regex` objects **per line, per recomposition**, on the main thread, for every delta (`remember(reply)`). A long research reply recompiles thousands of patterns while the orb is animating. | `BoardPanels.kt:173`, `:216-238`, `VoiceModeScreen.kt:125` | Regex literals compiled once |
| C12 | P2 | `revealStaggerMs` (Settings → Canvas) is ignored, so windows pop in with no entrance animation. | — | `widgetEntrance` with stagger `min(batch,4) × min(stagger,100)` ms |
| C13 | P2 | Renderers have no canvas context. Blocks render at chat size (fixed map height, auto-height HTML) and never fill a window or an expanded view. | — | `RenderSurface {canvas, expanded}` context |
| C14 | P2 | The silence timer keys on *narration* being blank, while the desktop keys on any visible text. A turn that stages a window before saying anything still triggers the activity card. | `VoiceModeScreen.kt:138` | `hasText = visible.trim().length > 0` |
| C15 | P3 | The orb is fixed in place. On desktop it can be dragged and scaled, the position persists (`voiceOrbDock`), and REFLOW resets it. | — | `MovableVoiceOrb` |

Intentionally *not* a defect: free drag and resize of windows. Those are mouse
gestures, and the phone substitutes Expand plus a responsive layout (§3B).

---

## 2. General design components — gaps

| # | Sev | Gap | Desktop | Mobile today |
|---|---|---|---|---|
| D1 | P1 | **Frosted glass** is effectively off. The liquid-glass slabs (`--hb-holo-blur`) on the header, composer, panels and modals are flat fills. `HbHaze` is used only in the sidebar drawer and the token gallery. | `theme/frosted-glass.css`, `heartbreaker.css` | `ChatScreen.kt:270` "every glass surface uses the inexpensive fill" |
| D2 | P1 | **@mentions**: no inline autocomplete or chips in the composer, and mentions in messages are not rendered as brand-coloured chips. Addressing works only through the `RoomMembers` strip. | `AgentMentionInput`, `AgentMentionText`, `lib/agentMentions.ts` | Absent |
| D3 | P1 | **File preview**: files open in a PDF or image viewer in a side-pane tab. On mobile a file card can only be downloaded. | `SidePane`, `FilePreview`, `PdfPreview` | `FileCard.kt`: download only |
| D4 | P2 | **Screen lock**: lock on launch, idle and manual trigger, an SHA-256 passcode, and the roster screensaver (`AgentCard` reveal parade). | `LockScreen`, `LockScreensaver`, `ScreenLockSettings`, `lib/useScreenLock.ts` | Absent |
| D5 | P2 | **Side pane as a place**: worker detail and file tabs live side by side in one pane. On mobile these are separate surfaces. | `SidePane` | `SubagentPanel` only |
| D6 | — | Needs a side-by-side *visual* review, not only a code review: Memory explorer/editor (2,970 desktop lines) vs `KnowledgeBank`, `SubagentDetailView` vs `SubagentPanel`, `TelemetryColumn`/`HudFrame` vs `HudStrip`. The feature coverage exists; whether the design matches has not been verified. | | |

**Checked and at parity (no work needed):** projects (local and cloud workspaces,
environments, changes), worker interrupt/steer/attach, the pending-asks tray, the
model picker and thinking-level slider, all 11 settings tabs (plus Health on mobile),
the type scale and bundled fonts, live steering, reconnect, and room membership.

**Desktop-only by design (do not port):** House Party (passphrase/desktop gate —
mobile already shows `DesktopOnlyNotice`), `HisarBrowser` (desktop filesystem),
`canvasharness`/`renderharness`/`mapharness`, teaser build.

---

## 3. Implementation design

Four phases, in dependency order. Each phase ships independently and keeps the
existing parity tests green.

### Phase A — Canvas correctness (P0/P1 defects C1–C4, C11, C14) · size S

> **Status (9 Dec 2026): implemented.** `domain/CanvasPanels.kt` (`splitCanvasPanels`,
> `renderableReply`, `captionOf`, `fenceKindOf`); the `math`/`htm`/`widget` branches in
> `FenceBlock`; activity gated on `canvasEnabled`; regexes hoisted; board windows keyed
> by id. Desktop `renderable()` moved into `lib/voicePanels.ts` unchanged. The shared
> `fixtures/canvas_v1.json` (generated by `heartbreaker/scripts/gen-canvas-fixture.cjs`)
> passes on both sides. The Gradle suite still needs a JDK 21 run: this machine has
> only Java 25, so the Kotlin splitter was checked against the fixture with the cached
> Kotlin 2.1 compiler, and the Compose files were not compiled.

1. **Port the splitter exactly.** Replace `splitBoardPanels` with
   `splitCanvasPanels(text): List<CanvasPanel>`, a line-for-line port of `splitPanels`:
   - `enum class PanelKind { MATH, CHART, MAP, CALENDAR, CODE, WIDGET, ARTIFACT, TABLE, STAT, IMAGE, ARTICLE, CARD, TIMELINE, QUOTE, ACTIVITY, NARRATION }`
   - `FENCE_KIND`, including `htm`, `widget`, `svg → WIDGET`, `math`, `table` and `artifact`.
   - `data class CanvasPanel(val id: String, val kind: PanelKind, val title: String, val source: String, val lang: String)`, with ids `kind-n` (stable keys for Phase B).
   - Display-math (`$$`, `\[`) and bare pipe-table detection outside fences (fixes C1).
   - The `screenTitle` numbered fallback (`CHART_01`), replacing today's bare `FIGURE_`.
   - The same source hand-off rules: raw body for presentation kinds, bare rows for `table`, `$$`-wrapped for `math`, re-fenced for widget kinds.
   - `STREAMS_LIVE` plus a port of `renderable()`: during streaming, hold the text at an open non-live fence, so narration and the silence timer see exactly what the desktop sees (fixes C14).
2. **Hoist every `Regex`** in `BoardPanels.kt` and `captionOf` to top-level `private val`s (C11). Move the split off the composition hot path:
   `val split by remember { derivedStateOf { splitCanvasPanels(renderable(reply, streaming)) } }`.
3. **`FenceBlock` coverage** (C2, C3): add a `math` branch that hands `$$body$$` to the existing `MathProse` display path, and route `htm`/`widget` to `HtmlBlock`.
4. **Gate activity** on `canvasEnabled` (C4).
5. **Shared fixture.** Add `canvas_v1.json` beside `room_v1.json`: a set of replies (each with its expected panels and caption), consumed by a new Kotlin `CanvasSplitTest` *and* a new `heartbreaker/tests/canvas.test.cjs`. This makes the two splitters provably identical, using the same mechanism as `RoomParityTest`.

### Phase B — The mobile board (C5, C7, C8, C12, C13) · size M

The desktop packs floating windows. The phone version is a **responsive flow of
windows** with the same order, titles and framing rules, plus Expand.

> **Status (9 Dec 2026): implemented, with these departures from the plan below.**
> `ui/prose/RenderSurface.kt` carries the window title and Expand into `ChartPanel`'s
> header, which every panel-framed kind (chart, stat, card, timeline, quote, image,
> article, activity, narration) already wears. Self-chromed blocks (map, calendar,
> widget, code) get a title strip above them instead of a second border, and math and
> table are framed by the window: `domain/CanvasLayout.kt` `windowFrame`. The board is
> `ui/voice/CanvasBoard.kt`, a `LazyVerticalStaggeredGrid`. A staggered grid has no
> `stickyHeader`, so the activity card stays in the flow, and a pinned
> "ACTIVITY · N steps" strip takes its place once it scrolls away. Expand is a
> full-screen dialog with a pager; swiping is off for map and widget, so a pan never
> turns the page. Only chart and map grow when expanded; HTML and tables keep their
> inline size inside a scrolling page. The entrance is a per-key fade and rise rather
> than `animateItem()`. Rules are covered by `CanvasLayoutTest`; the Compose code is
> verified by the CI build.

1. **`LocalRenderSurface`** (new `ui/prose/RenderSurface.kt`):
   `data class RenderSurface(val canvas: Boolean = false, val expanded: Boolean = false, val title: String? = null)`.
   `ChartBlock`, `MapBlock`, `CalendarBlock`, `HtmlBlock`, `SvgBlock`, `CodeBlockView` and the table renderer read it, so that they:
   - show `title` in their own header instead of the generic one (C7). This avoids wrapping a second panel around them, for the same reason the desktop has the `FRAMED` set.
   - fill the available height when `expanded` (map, chart and HTML use `fillMaxSize`; the table scrolls in both directions) (C13).
2. **`CanvasWindow`** (new `ui/voice/CanvasWindow.kt`): for `FRAMED` kinds (math, stat, image, article, card, quote, activity, narration) it draws the glass panel with the `MAIN_SUB` header plate. For self-chromed kinds it only provides `LocalRenderSurface`. Every header carries an **Expand** affordance.
3. **Layout**: `LazyVerticalStaggeredGrid` (or `LazyColumn` with `FlowRow` rows), keyed by `panel.id`:
   - Portrait phone: one column. **Stat tiles flow two per row** (minimum width 150dp). A full-width single number wastes the screen, and the desktop deliberately keeps stats at 280px.
   - Width ≥ 600dp (landscape, foldable, tablet): two columns. Base widths ≥ 500px on the desktop (chart, calendar, widget, artifact, table, map, code) span both columns.
   - The activity card is a `stickyHeader`, so it stays visible while the owner scrolls (C5).
4. **Scrolling** (C5): follow the tail only while the owner is already at the bottom, using the same `atBottom` rule as the transcript. Otherwise show a "N new ↓" pill. Never auto-scroll on a window the owner did not ask for.
5. **Expand** (C8): a full-screen overlay (`Dialog(usePlatformDefaultWidth = false)`) that hosts the same `CanvasWindow` with `expanded = true`. A horizontal pager walks the board's windows in staged order, which is the mobile counterpart to arranging them. System back restores, and the scroll position is kept (desktop `restoreScroll`).
6. **Entrance** (C12): `Modifier.animateItem()` plus a fade/scale-in delayed by `min(batch, 4) * min(revealStaggerMs, 100)`, where `batch` counts windows arriving in the same recomposition, matching `VoiceCanvas.arrival`.

### Phase C — Voice-mode chrome, orb and hands-free (C6, C9, C10, C15) · size M–L

> **Status (9 Dec 2026): implemented as designed, including the movable orb.** The
> rules (status precedence, orb sizes, corners, prompt line) live in
> `domain/VoiceChrome.kt` and are covered by `VoiceChromeTest`. The mic is
> `data/VoiceInput.kt`, and the manifest now declares the `RecognitionService`
> query. Two behaviours go beyond the desktop:
> - An utterance heard while a turn is still streaming is held and sent when the
>   turn ends. The desktop drops it.
> - The mic closes whenever the app leaves the foreground.
>
> Not verified: the hands-free loop and barge-in need a device. Some phones play
> a tone each time the recognizer re-arms. Phones without echo cancellation on
> the recognizer may hear the agent's own voice through the speaker and barge
> in on it.

1. **Orb geometry** (C6): wrap the screen in `BoxWithConstraints`. `room = min(maxWidth, maxHeight)`. Centred: `clamp(room × 0.92, 220.dp, 520.dp)`. Docked: `clamp(room × 0.34, 96.dp, 200.dp)` with the same corner bleed. The board's `contentPadding.bottom` comes from the docked orb's visible height, so the padding stops being a constant. At width ≥ 600dp the orb gets a right-hand strip and the board's width excludes it (desktop `reserveX ≥ 600` rule).
2. **Top bar** (C9): EN/TR chips bound to the existing master-language switch the composer uses, the answer stepper (already present), and an **Exit** control. Below it sits a one-line, ellipsized **prompt line**: the user message that precedes the selected answer, so it follows the stepper exactly as on desktop.
3. **Status line and configured state** (C9): port the `label` precedence (`hearing > recognizing > speaking > thinking > micOpen > standingBy`, `!configured` first). Read `configured` from `/voice/status`, which `ChatScreen` already fetches for canvas settings. When `!configured`, show the red "voice not enabled" line instead of silently never speaking.
4. **Hands-free mic** (C10): new `data/VoiceInput.kt` wrapping `android.speech.SpeechRecognizer` (in-app, no dialog; `RECORD_AUDIO` is already declared). It exposes `StateFlow<MicState>` (`OFF/LISTENING/HEARING/RECOGNIZING`) and the RMS level for the orb (`onRmsChanged`, which also gives the orb an *input* level, like the desktop's `inputLevel`). In voice mode, a final result calls `vm.send()`. `onBeginningOfSpeech` while `VoiceSpeaker` is `SPEAKING` calls `vm.stopSpeaking()` (barge-in). Outside voice mode, keep `RecognizerIntent` dictation into the draft.
5. **Movable orb** (C15, optional): drag snaps to one of four corners, persisted as `voiceOrbCorner` in `SettingsStore`; Reflow resets it.

### Phase D — Design components (D1–D5) · size S–M each

1. **Glass (D1).** minSdk 31 guarantees `RenderEffect`, so enable `HbHaze` on the header plate, composer slab, `HudStrip`, bottom sheets and `CanvasWindow` plates. Add an **Interface → Reduce effects** toggle that falls back to today's fill. Measure frame time on a mid-range device before making it the default.
2. **@mentions (D2).** Port `lib/agentMentions.ts` to `domain/AgentMentions.kt`, sharing its test cases through a fixture as in A5.
   - Composer: typing `@` opens a roster popup (`AgentMark` + name, filtered as you type). Selecting an agent inserts a chip, held as an `AnnotatedString` span whose transport text is `@agent`.
   - Messages: `AgentMentionText` renders mentions as brand-accent chips.
   - Recipients go into the same intake fields the `RoomMembers` addressee already fills.
3. **Preview sheet (D3, D5).** `ui/preview/PreviewSheet.kt` is a `ModalBottomSheet` with tabs (file, image, worker): the mobile form of `SidePane`.
   - PDF pages render through `android.graphics.pdf.PdfRenderer`.
   - Images get pinch-zoom on top of the existing `DataUrlImage`/`BoardImage` resolvers, so the media proxy stays mandatory.
   - Text and code use `CodeBlockView`.
   - `FileCard` tap opens the preview; long-press or the overflow menu downloads.
   - Worker cards can open in the same sheet as a tab.
4. **Screen lock (D4).** `ui/lock/LockScreen.kt` and `LockScreensaver.kt`, plus a `ScreenLockController` that ports the `useScreenLock` state machine (launch / idle `lockIdleMinutes` / manual). `BiometricPrompt` is the primary unlock. The passcode fallback stores a SHA-256 in the Keystore-encrypted prefs, with the same semantics as `lib/lock.ts`. The screensaver reuses `AgentMark` for the roster reveal parade, with the same `fill-mode: backwards` caveat expressed as "don't leave a `graphicsLayer` scale applied after the entrance". Settings go in **Interface → Screen lock**.
5. **Visual review pass (D6).** Run the desktop `renderharness` and SPEDA Go side by side for the memory explorer, worker detail and HUD. Log each design difference as its own item rather than guessing at it here.

### Verification

- Unit tests: `CanvasSplitTest` and `canvas.test.cjs` against `canvas_v1.json`; `AgentMentionsTest` against a shared mention fixture; `VoiceStatusLabelTest` for the label precedence.
- Screenshot tests (no device needed): add Roborazzi to `:app` and capture `VoiceModeScreen` at 412×915 portrait, 915×412 landscape and 840×900 foldable, each in four states: orb only, activity only, a mixed board, and an expanded window. This is the regression net for C5, C6 and C8, which no current test covers.
- Existing gate stays: `:app:testDebugUnitTest :designsystem:testDebugUnitTest :app:assembleDebug`, `node --test packages/heartbreaker/tests/*.test.cjs`.
- Device acceptance (manual, release check): a hands-free loop with barge-in, Expand with back gesture, rotation mid-turn, and a TalkBack pass over the window headers.

### Suggested order

A (fixes content loss, smallest) → B (the board) → C1–C3 (chrome) → D1 (glass, visible everywhere) → C4 (hands-free) → D3 → D2 → D4 → C5.
