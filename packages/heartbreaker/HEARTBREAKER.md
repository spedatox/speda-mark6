# Heartbreaker

The full-roster desktop client. Electron, React, TypeScript. Every agent persona, the whole systems/protocols UI, House Party — the complete surface of the backend, in one app.

---

## Contents

- [Directory structure](#directory-structure)
- [Dev workflow](#dev-workflow)
- [Profile and branding system](#profile-and-branding-system)
- [Key components](#key-components)
- [Projects](#projects)
- [Voice mode is a presentation, not a talking chat window](#voice-mode-is-a-presentation-not-a-talking-chat-window)
- [Thinking](#thinking)
- [Screen lock](#screen-lock)
- [Surviving a dropped connection](#surviving-a-dropped-connection)
- [Steering a running response](#steering-a-running-response)
- [Configuration](#configuration)

---

## Directory structure

Standard `electron-vite` split:

| Path | Contents |
|---|---|
| `src/main/index.ts` | Electron main process — window creation, a custom `app://bundle` protocol (needed so MapLibre GL's workers don't hit `file://` origin restrictions), config IPC persisted to `connection.json`, the Forge workspace directory picker |
| `src/preload/index.ts` | Exposes `window.api`: `getConfig`, `setConfig`, `selectDirectory`, `openExternal` |
| `src/renderer/src/components/` | 40+ UI components — see below |
| `src/renderer/src/profile/` | The branding system — see below |
| `src/renderer/src/store/` | Chat reducer/context, local transcript cache, settings context |
| `src/renderer/src/theme/` | `heartbreaker.css` — the actual stylesheet in use |
| `src/renderer/src/lib/` | All backend calls (`api.ts`), the agent roster/colors, connection resolution, mic/TTS, i18n (en/tr) |
| `src/teaser/` | A separate marketing/landing build with its own Vite config — not part of the app |

---

## Dev workflow

```bash
# from packages/heartbreaker
npm run dev          # electron-vite dev
npm run build         # electron-vite build
npm run typecheck     # tsc across both the node and web tsconfig projects
npm run web:dev        # browser-only build, no Electron main/preload
npm run dist            # electron-vite build + electron-builder --win
```

From the repo root, the same commands are exposed workspace-scoped: `npm run heartbreaker:dev`, `:build`, `:typecheck`, `:web:dev`, `:web:build`. `heartbreaker:dist` is not exposed at the root — run it from inside the package, or use `build-app.ps1` at the repo root, which installs dependencies and builds a Windows installer with a server URL, API key, and default agent brand baked in via `-Agent`.

---

## Profile and branding system

`src/renderer/src/profile/`:

- **`brands.ts`** — `BRANDS`, a map of eight personas (`speda`, `ultron`, `scourge`, `sentinel`, `atomix`, `nightcrawler`, `optimus`, `orion`), each with a name, tagline, avatar initial, and accent color.
- **`theme.ts`** — derives the entire CSS custom-property palette from one accent color, preserving each token's saturation and lightness. Also owns House Party's palette-cycling animation across the roster.
- **`warroom.ts`** — a ninth profile, deliberately excluded from `BRANDS` so it never appears in the agent switcher. Swapped in only when House Party engages.
- **`index.ts`** — picks the active brand from `BRANDS` via a build-time environment variable, defaulting to Speda.

---

## Key components

| Group | Components |
|---|---|
| Chat core | `ChatMain`, `MessageList`, `Message` (also `ThinkingPanel`, `ThinkingOrb` — see below), `InputBar`, `VoiceMode` |
| Voice canvas | `VoiceCanvas` (the board), `VoicePanelBody` (what a window looks like), `VoiceOrb`, `lib/voicePanels` (splitting + layout) |
| Rich content | `MapBlock`, `ChartBlock`, `CalendarBlock` — inline widgets rendered from fenced code blocks in a message |
| Roster & coordination | `RoomConversation` (confirmed membership and on-demand Summon), `MessageList` (public speaker transcript), `AgentSwitcherOverlay`, `CommsTray`, `HousePartyModal`, `HousePartyWarning`, `PartyActivation`, `PartyRosterStrip` |
| Safety protocols | `LockdownModal`, `LockdownActivation`, `SkyfallCountdown`, `SkyfallProjects` |
| Screen lock | `LockScreen`, `LockScreensaver`, `ScreenLockSettings` (Interface tab), `lib/useScreenLock`, `lib/lock` |
| Status & telemetry | `HudFrame`, `SystemsBoard`, `TokenLedger`, `TelemetryColumn` |
| Settings | `SettingsModal` (tabbed shell), `AutomationBuilder`, `McpServersPanel`, `PortalsPanel`, `PendingAsksTray`, `RosterModelWindow` |
| Projects | `ProjectsView` — the workspace grid and one project's detail pane |
| Delegation | `SubagentPanel`, `SubagentDetailView` |
| Ecosystem | `HisarBrowser` — the Hisar vault directory picker used for the Forge workspace |

---

## Projects

The Coordinator-backed room UX and validation contract are documented in
[`HEARTBREAKER_ROOMS_UX.md`](../../docs/design/HEARTBREAKER_ROOMS_UX.md). Normal
one-to-one chat has no permanent collaboration toolbar. A second participant
reveals the membership strip; Summon opens from the header's ellipsis action.
House Party keeps its separate, authorized full-roster session.

A project is a named workspace owning its own chats, standing instructions and
knowledge base. `ProjectsView` is both halves — the card grid and the detail pane
— and it REPLACES the chat column rather than floating over it (`Layout` holds
`projectsAt`), because it is a place you go, not a dialog you dismiss; the sidebar
stays put so the conversation list is still one click away.

Isolation is inherited, not implemented in the component. Every call goes through
`lib/api`'s project functions, which stamp `config.agentId` on the request, and
the backend refuses a cross-agent read — so switching agents switches the whole
project set exactly the way it already switches chat history.

Three things worth knowing before touching this:

- **New chat from the sidebar is always a LOOSE chat**, even while a project is
  open. `NEW_CHAT` takes an explicit `projectId` and treats its absence as "no
  project", never as "keep the current one" — inheriting it there is how a
  workspace's standing instructions end up on an unrelated conversation.
- **A chat's project is fixed at birth.** `streamChat` sends `projectId` on every
  turn and the backend reads it only on the one that creates the session, so
  there is no client-side "move this chat" path and there should not be one.
- **Project chats stay in the main history list**, badged with a folder glyph
  rather than hidden. Hiding them is how you lose a conversation.

The sidebar's pinned shelf keeps its own copy of the project list, so anything
that changes the shelf raises `speda:projects-changed` — one event from the four
places that can change it, rather than polling for a list that changes a handful
of times a week.

---

## Voice mode is a presentation, not a talking chat window

Voice mode does not read a reply aloud. The agent **presents**: it narrates while
the screen carries the evidence it is narrating about — a figure as a stat tile,
a source as a cutting with its photo and its excerpt, a person as a file, a
sequence as a timeline — each in its own window on the board.

**The agent stages the board itself.** It authors each window, titles it, and
places it in its reply at the point its narration reaches it. Because the reply
already streams token by token, a window written between two spoken sentences
appears between those two sentences being heard — *writing order is the cue
track*, so the board assembles in step with the voice with no audio timestamps
to sync and nothing to drift. The brief that asks for this lives in Igor
(`core/surface.py` `_VOICE_BRIEF`), on the per-turn context line rather than in
the system prompt, because voice mode is toggled mid-conversation and a system
prefix that changes mid-session invalidates the prompt cache. Each agent adds
its own note on top (`Profile.canvas_brief`) — Sentinel turns every figure into
a tile or a chart, NightCrawler gives every source its own window.

This is the inverse of what it used to be. The canvas was once a *parser* of
chat output: the model wrote its usual markdown answer and `voicePanels` scraped
out whatever fenced blocks happened to be in it. If the model did not reach for
a chart unprompted, there was no chart — nothing had ever asked it to present.

**A window** is a fenced block whose info line is `kind | SCREEN TITLE`. Beyond
the renderer kinds already shared with chat (`chart`, `map`, `calendar`, `svg`,
`html`, `code`, `table`, `math`) there is a presentation vocabulary that exists
so a fact can be *shown* rather than said: `stat`, `image`, `article`, `card`,
`timeline`, `quote`. Their bodies are small forgiving formats parsed in
`VoicePanelBody` — written by a model mid-sentence under a word budget, so a
missing field degrades to a plainer window, never an empty one.

**The presentation kinds work in chat too.** They exist for the board, but
nothing stops an agent writing one in an ordinary reply — and before this they
fell through to the code-block renderer, so a dossier arrived as raw text with
colons in it. `BoardChatBlock` renders them in flow layout, where a window has
no height to fill and sets its own. The chat markdown pipeline only surfaces
`language-card`, dropping the title after the bar, so a block in chat carries
the generic label rather than an authored one.

**Pictures never load from their origin.** A photo on a card or an article's
lead image is fetched by Igor (`GET /media/proxy`) with the client's normal
X-API-Key and handed to the tag as a `blob:` URL. Two reasons, both structural:
the renderer ships `img-src 'self' data: blob:`, so a remote `<img src>` is
refused before a request leaves — and on a research board, loading a picture
straight from its host would tell that host the owner is looking, which is the
one thing an OSINT board must not do. Anything that fails renders no picture at
all; a broken-image icon on a dossier is worse than a dossier without one.

**The board says what the machine is doing.** Voice mode used to show a glowing
"thinking" line and nothing else, so a turn that was browsing six pages and a
turn that had hung looked identical for two minutes. `VoiceActivity` is the
board's own window — not something the agent stages — and it is deliberately
louder than the transcript's collapsed step list, because here there is no answer
on screen and the owner is listening rather than reading. It never collapses,
shows each call's arguments inline rather than behind a click, and **times every
step live**, which the transcript does not do at all. The timer is the part that
actually answers "is this broken?": a counter ticking past twelve seconds on a
page fetch is a slow website, and the same screen without one is
indistinguishable from a crash.

It opens on evidence of *work*, not on the mere fact of a turn — any tool firing,
or the turn staying silent past `canvas_activity_after_ms`. Opening always would
dock the orb for "what time is it", which is the one case the mode is careful to
leave alone.

**Narration is a window, not a subtitle.** It was a caption first, on the theory
that words tracking a voice are glanced at rather than read. They do not track
it — text arrives at generation speed while the speech trails behind — so three
cramped lines were unreadable *and* out of step. It is now a `NARRATION` window
on the board, read at leisure like everything else. The bottom strip survives
only for the no-board case, where the answer is one sentence and the orb has the
screen to itself.

**The board assembles live.** Windows used to wait for their closing fence, so a
dossier card the model spent eight seconds writing was eight seconds of nothing
followed by a card. The presentation parsers were built forgiving precisely so a
half-written window can be shown and simply grow — `STREAMS_LIVE` is the set that
may, and everything outside it still waits, because a chart spec or an HTML
widget cut in half is a syntax error rather than a partial render.

**Nothing staged, nothing shown.** A yes, a no, a thank-you, the time — the orb
keeps the screen and the words run underneath. The board opens on the first
staged window.

**The owner owns the board.** Windows glide as the layout packs them, and can be
dragged by the grip or resized from the bottom-right corner; either gesture pins
a window until `REFLOW` hands the board back. `EXTEND_` blows one up to fill the
board.

**One answer at a time, but not only the last one.** The mode shows a single
answer — it is a presentation, not a scrollback — which used to mean every
earlier board in the conversation was unreachable without leaving. A stepper in
the top bar walks them. Position is held as *null = follow the newest* rather
than as an index, so a live turn keeps arriving; only a deliberate step back
pins it, and stepping onto the newest re-pins. The prompt line follows the
selected answer rather than the latest question, which would otherwise
misattribute both.

Everything tunable lives in **Settings → Canvas** (backend `canvas_*` settings):
the spoken word budgets that shape what the agent *writes*, and the window
ceiling, entrance stagger and caption depth that shape what the board *draws*.
Both halves come from one place so they cannot disagree — the client reads them
off `/voice/status` rather than holding constants of its own.

`canvasharness/` is a throwaway dev server (`canvas-harness` in
`.claude/launch.json`) that renders a staged presentation against the real
splitter, so the board can be worked on without a backend or a spoken turn.

---

## Thinking

A model's reasoning streams as its own SSE event (`thinking`), separate from
the answer, and `Message.tsx` renders it as a collapsible panel above the
content — auto-expanded while it's arriving, collapsed to a "Thought for Ns"
pill the moment real work resumes (a visible answer, a tool call, or the turn
finishing). A tap always overrides whichever the live state would otherwise
pick. Backed by three new `ChatMessage` fields (`thinking`, `thinkingRedacted`,
`thinkingDone`/`thinkingMs`) and three new reducer actions
(`APPEND_THINKING`/`THINKING_REDACTED`/`THINKING_DONE`) in `store/chat.ts`,
mirrored exactly in Striker and Speda GO.

The pre-answer "Thinking…" status line — previously a shimmering label next to
a rotating spinner — now shows the actual `VoiceOrb` in its `'thinking'` state
instead: the same component voice mode uses, not a lookalike, at icon scale
(`amplitude` pinned to a stable zero-returning reference, `zoom` pushed past 1
to crop the outer dust shell that just reads as noise that small). This is
deliberately scoped to the single active/streaming message in normal chat —
at most one WebGL context added — and does NOT extend to House Party's
`PartyStream` (up to 8 concurrent agent streams), which keeps its existing
indicator rather than risk exhausting the browser's WebGL context pool.

A client-local `showThinking` setting (Settings → Interface) hides the panel
without touching the backend — independent of `thinking_visible_enabled`
(Igor's master switch, which also controls what gets persisted and shared with
every other surface, Telegram included).

---

## Screen lock

`Ctrl+L` covers the deck with `LockScreen` at any moment — the active agent's card over the passcode line; it also comes up on launch when *Interface → Screen lock → Ask when the app opens* is on, and after `lockIdleMinutes` of no input. The passcode is stored only as a SHA-256 (`lib/lock.ts`) in the same `localStorage` blob as the rest of the settings — a privacy lock against whoever walks past the desk, not a vault against someone holding the machine. With no passcode set the screen still raises, and any key lifts it.

After `lockScreensaverSeconds` idle on the lock screen, `LockScreensaver` takes over and parades the roster: per agent, the same `AgentCard` the keypad shows at rest, played with its reveal — the real wordmark (`AgentMark`) arrives, the name types itself out, the model number and tagline land, it holds for `lockSaverDwellMs`, and the card dissolves into the next — each beat lit in that agent's own brand accent. The card stays centred and still — an earlier pass drifted it against panel burn-in, but a wandering wordmark reads as sloppiness rather than care, and each beat repaints the whole area anyway. Any input brings the keypad straight back.

One trap worth knowing: the mark's entrance fills `backwards`, never `both`. An animation left holding a transform + filter keeps the SVG on a composited layer rasterised at the entrance scale, and the mark stays visibly soft for the rest of the beat.

All five values are settings, and the state machine (what raises the lock, what lowers it) lives in `lib/useScreenLock.ts` so both desktop clients mount it identically.

---

## Surviving a dropped connection

A turn runs **detached** on the backend (`app/core/turn_runner.py`): it has its
own asyncio task, its own DB session, and its own replay buffer, and it persists
its answer whether or not anyone is listening. The HTTP response is only a
*subscriber*. Dropping it — switching chats, closing the laptop, killing the app,
a phone changing network — never cancels the run. `POST /chat/cancel/{id}` is the
only thing that does.

So a dropped socket is a **reconnect**, not a failed answer. The client:

1. **Names the turn itself.** `request_id` is a client-minted UUID sent in the
   `POST /chat/{agent}` body, not something read off the first `start` event.
   Every recovery path is keyed on that id, so minting it locally makes the turn
   recoverable from the instant Send is pressed — including in a brand-new chat
   that has no `session_id` yet. The backend validates it and mints its own if it
   is malformed or already names a live turn.
2. **Re-attaches instead of erroring.** A transport failure mid-stream re-opens
   the turn on `GET /chat/attach/{request_id}` and carries on, up to
   `streamReconnectAttempts` times with exponential backoff. Attach replays the
   turn's whole event buffer, so each reconnect rewinds the bubble
   (`REWIND_MESSAGE`) and lets the replay rebuild it rather than appending a
   second copy of the answer's opening.
3. **Asks before blaming the backend.** When reconnection is exhausted, the
   client checks `GET /chat/active`. If the turn is still listed as running, the
   answer is still coming — the bubble is left to the re-attach poll instead of
   being painted with "couldn't reach the backend". `/chat/attach` 404s on an id
   the backend has never heard of (or that finished and aged out of the grace
   window), which is what lets the client tell "it's over, reload the session"
   apart from "it's still going, keep listening".

Abort-on-switch compares the visible session against **two** ids — the session
the turn was sent from (null in a new chat) and the session the `start` event
says it belongs to. Matching either means the turn is still on screen; that is
what makes the id assignment of a brand-new chat not read as a switch away.

How hard it tries is the owner's, not a constant: Settings ▸ Interface carries
the reconnect count and the give-up timeout.

---

## Steering a running response

While a response is streaming, typing into the composer swaps the Stop button for Send. Submitting sends the text to `POST /chat/steer/{requestId}` instead of starting a competing turn — it lands as a follow-up inside the same run rather than a new message. If the run isn't steerable (already finished, or running out-of-process), the composer keeps the typed text instead of discarding it.

---

## Configuration

Server URL and API key resolve in order: environment variables → values baked in at build time by `build-app.ps1` → `connection.json` in the app's user-data directory, written by the in-app connection setup dialog → a hardcoded local default. Every request carries the resolved key as `X-API-Key`, matching the backend's `SPEDA_API_KEY`.

The browser-only build (`web:dev`/`web:build`) instead reads `VITE_API_BASE`/`VITE_API_KEY` plus `localStorage`.

## Replying to selected text

Select text within a chat message, then choose **Add selection context** above the composer. The composer previews each selected excerpt and lets you remove it before sending. Write your reply and send; the excerpts travel as quoted text with the reply and remain in chat history. Quotes clear after sending or switching conversations, projects, or agents. English and Turkish labels are supported.
