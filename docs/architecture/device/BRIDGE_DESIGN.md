# Device Bridge: agent tools that run on SPEDA Go

Status: server side and the SPEDA Go executor implemented (enrollment,
signed transport, journal, claims, push wake, foreground long-poll, recovery
worker, the Settings ▸ Connections ▸ This phone switch), Heartbreaker's phone
settings, the "waiting on phone" presentation on both clients, and the tools
`device_status`, `device_alarm`, `device_media`, `device_open`,
`device_notifications` and `device_notification_reply` with its on-device
confirmation (§15). Not yet: per-capability toggles, the cancel frame for claimed commands, and
the live signed-release gate. The tools ran on an Android 16 emulator; nothing
here has run on a real phone or received a real push.
Date: 27 December 2026. Wire protocol: §14.

## 1. Problem

SPEDA Go sends ambient context (`ClientContext`: platform, locale, location,
voice flag) and renders replies. No agent can *act* on the phone. The only
server→phone path is the Health Connect sync demand: a runtime-state flag plus
an optional FCM wake, polled by `HealthDemandWorker` every 15 minutes. It
carries one fixed request, returns no result to a turn and has no receipt.

Each native capability (notification reply, SMS, intents, assistant role,
accessibility, context events) needs the same thing first: a way for an
agent's tool call to execute on the owner's phone, with the at-most-once and
honest-outcome guarantees the backend already enforces for every other effect.

## 2. Decision: the phone is a second durable executor

The backend already has the machinery for "a tool call is executed by
something outside the process and reports back later":

| Existing piece | Role today (`orion-host-v1`) | Role for the phone |
|---|---|---|
| `ToolExecutionReceipt` | committed `started` before any effect | unchanged |
| `ToolBoundary` | saved provider state at the tool call | unchanged |
| `PendingOperation` / `StepSuspended` | the turn suspends instead of blocking | unchanged |
| `OperationBinding` | operation ID ↔ receipt ↔ run/step, fingerprint, version | one row per device command |
| `ExecutorInbox` / `ExecutorCursor` | idempotent, contiguous completion events | one cursor per device executor |
| `OperationContinuation` + `drain()` | resumes the original pinned route under current limits | unchanged |
| `attach()` / `hold()` | terminal result vs. reconciling | unchanged |

The bridge does **not** add a new protocol family. It adds a second executor,
`speda-go:<device_id>`, to `OperationWaits`, a device transport (HTTP instead
of the host's Unix sockets), and a phone-side executor with its own pre-effect
journal.

### 2.1 Required refactor: executor adapters

`OperationWaits` currently hard-codes one executor: the class attribute
`executor = 'orion-host-v1'`, `host_operation()` for dispatch and status, and
`listen()` on `EVENT_SOCKET_PATH`. Split that into an adapter interface:

```python
class ExecutorAdapter(Protocol):
    executor: str                      # 'orion-host-v1' | 'speda-go:<device_id>'
    async def dispatch(self, binding, args, context) -> dict   # same reply statuses as host
    async def status(self, operation_id) -> dict               # read-only reconciliation
    def events(self) -> AsyncIterator[dict]                    # completion envelopes
```

`submit`, `attach`, `accept`, `hold`, `drain`, `restore`, `recover` stay
shared and take the executor from the binding. `ExecutorCursor` is already
keyed by executor, so each device gets its own contiguous sequence with no
schema change. The host adapter keeps its sockets unchanged. The refactor must
pass the existing host-operation tests unchanged before any device code lands.

## 3. Identity and enrollment

- The `devices` row (`platform="phone"`) already exists for push. Enrollment
  extends it: the phone generates a non-exportable **Android Keystore EC key**
  (`KeystoreCrypto` already wraps Keystore) and registers the public key.
- Every device-executor request is signed by that key over
  `(device_id, method, path, body_sha256, timestamp)`, on top of `X-API-Key`.
  A leaked API key alone cannot impersonate the phone executor or forge results.
- The owner enables the bridge per device in Settings, on both clients
  (§10). A device that is not enabled lists no device tools.
- `executor = "speda-go:" + device_id`. One owner may enroll more than one
  phone; tools take an optional `device` argument resolved against the owner's
  enabled devices (default: the most recently active one).

## 4. Capability manifest and tool listing

The phone publishes a **capability manifest** at enrollment and whenever a
permission or owner toggle changes:

```json
{"manifest_version": 7, "app_version": "…", "capabilities": {
  "device.status": {"granted": true},
  "notifications.read": {"granted": true, "packages": ["com.whatsapp", "org.telegram.messenger"]},
  "notifications.reply": {"granted": true, "confirm": "on_device"}
}}
```

- Tool **schemas are server-defined** in a device catalogue (a skill module,
  registered in `CapabilityRegistry`, `resumable_operations = True`). The phone
  cannot invent tools or schemas.
- `list_tools` filters the catalogue by the **latest manifest** of enabled
  devices. Live connectivity does **not** filter tools: an offline phone still
  lists them, and calls wait or expire (§6). Otherwise every network drop
  would change the tool list and hold resumes.
- A manifest change mid-run changes `list_tools`, so `restore()` raises
  `resume_schema_changed` and the continuation is held. That is the existing,
  honest behaviour. Permission changes are rare enough that this is acceptable.
- A capability revoked after listing still fails safely: the phone answers
  `denied` with code `permission_missing`, and the turn reports it.

## 5. Command lifecycle

```
agent tool_use
  └─ registry.execute_recorded → receipt 'started' (committed)
      └─ device skill → OperationWaits.submit(adapter=speda-go:<id>)
          ├─ OperationBinding 'prepared', DeviceCommand row 'queued' (same tx)
          ├─ wake: live SSE frame if attached, else FCM data "device_command_ready" (no payload)
          ├─ inline wait ≤ INLINE_WAIT (default 6 s) for completion
          │    └─ completed in time → attach() → result returned, no suspension
          └─ else → PendingOperation → boundary saved → turn suspends ('step_waiting')

phone
  ├─ GET  /device-bridge/commands            (pull queued commands; signed)
  ├─ POST /device-bridge/commands/{id}/claim (atomic queued→claimed, lease)
  ├─ journal 'started' locally (fsync) BEFORE any effect
  ├─ [optional on-device confirmation, §7]
  ├─ execute
  ├─ journal result
  └─ POST /device-bridge/events              (completion envelope; signed)
       └─ OperationWaits.accept() → attach() → continuation ready → drain() resumes the turn
```

### 5.1 Claim before execute = a definite "did not run"

The phone must win the atomic server-side **claim** before it may execute.
That gives the one outcome remote executors usually can't give:

- Unclaimed at the deadline → the server marks the command `expired` and
  attaches `{"status":"cancelled","code":"not_claimed"}`. That is a **known**
  "nothing happened", not an unknown.
- Claimed, then silence past the lease → `unknown` → binding `reconciling`,
  boundary `held`. Never replayed.

### 5.2 Completion envelope

The same envelope `accept()` already validates, plus the device signature:

```json
{"schema_version": 1, "executor": "speda-go:<device_id>",
 "event_id": "<uuid>", "sequence": 41, "operation_id": "<32 hex>",
 "fingerprint": "<from command>", "state_version": 1,
 "result": {"status": "ok", "...": "..."}, "result_hash": "<sha256(result)>"}
```

The phone persists its own contiguous `sequence` and its unacknowledged
envelopes. It resends after reconnect until acknowledged. Duplicates are
absorbed by `ExecutorInbox`; a different payload under the same `event_id`
becomes `conflict` and `hold()`.

### 5.3 Phone-side journal

A Room table on the phone, written before the effect:

| field | purpose |
|---|---|
| operation_id, fingerprint | ties to the server binding |
| state | `claimed` → `started` → `finished` / `unknown` |
| result, result_hash, sequence | the envelope to (re)send |

After a process death between `started` and `finished`, the executor does
**not** re-run the command. It reports `unknown` for effects. Read-only
commands may report `unknown` too; the agent can issue a fresh read. This
mirrors the server rule: receipts commit before side effects, unknown outcomes
need reconciliation.

## 6. Transport and wake-up

The phone can be foreground, backgrounded, in Doze, or offline. Three paths, in
order of latency:

1. **Attached**: while the app holds the chat or worker SSE stream, the
   server emits a `device_command` frame on it (ID only), and the phone pulls
   and claims at once. Typical round trip under a second; most reads finish
   inside `INLINE_WAIT` and never suspend the turn.
2. **FCM wake (required)**: data-only, high priority, payload
   `{"type":"device_command_ready"}`, no command content (Google never sees
   arguments), TTL = command deadline. `SpedaMessagingService` gets a new type
   branch that enqueues an expedited `WorkManager` job to pull and claim.
   Owner decision (16 Dec 2026): a 15-minute pickup is too slow, so push is
   **mandatory** for the bridge. Release builds must include
   `google-services.json`. Enabling the bridge on a device with no registered
   push identity (`devices.fid`/`token`) is refused in Settings with that
   reason, and the server reports a failed wake (`UNREGISTERED`, no
   credentials) in the turn's progress, not silently.
3. **Recovery poll**: the existing 15-minute `HealthDemandWorker` cadence
   is generalised into one `DeviceBridgeWorker` that pulls commands and health
   demand together. It exists only to pick up envelopes and commands missed
   while push was down. It is not a delivery path that commands are designed
   around.

Command deadlines are per tool, bounded by the run's remaining policy time.
Reads default to 60 s, owner-confirmed effects to 10 min. On expiry an
unclaimed command becomes `not_claimed` (§5.1).

## 7. Risk classes and on-device confirmation

Each catalogue tool declares a class. The class decides whether the owner is
asked. Owner decision (16 Dec 2026): **every `outbound` action is confirmed on
the device, always.** There is no auto-approve setting, allowlist or policy
override for `outbound`, and no server-side path can mark one pre-approved.
`read` and `local_effect` follow the table below:

| class | examples | default |
|---|---|---|
| `read` | device status, recent notifications | no confirmation |
| `local_effect` | open navigation, start media, set DND | no confirmation |
| `outbound` | reply to a notification, send SMS, place a call | **always confirm on device** (not configurable) |

On-device confirmation is a high-priority notification with the exact effect
("Reply to Ali in WhatsApp: '…'") and Send / Cancel actions, handled in a
`BroadcastReceiver`, so no activity launch is needed. Cancel →
`{"status":"denied","code":"owner_declined"}`. No answer before the deadline →
`{"status":"timeout"}`, and nothing was sent. Confirmation happens after the
claim and before journal `started`, so a declined or expired confirmation is
still a definite no-effect.

As built: a tool that sends as the owner is a `ConfirmedTool`, and the executor
has no path that runs one without `decide(approve = true)`, which only this app's
own unexported receiver and page call. The wait is a journal state of its own,
`confirming`. It does not hold the pass, so other phone tools keep working, and
it survives a restart: the question is shown again. Swiping it away counts as
declining. Send needs the phone unlocked. Tapping the notification opens the
whole message, because Android cuts long text in a notification. No answer is
`timeout` with code `not_confirmed`, which both clients show as `unanswered`.

Android 10+ blocks starting activities from the background. Tools that need a
UI (navigation, opening an app) therefore deliver a **tap-to-open
notification** when the app is not visible, and report
`{"status":"ok","delivered":"notification"}`, not "opened". The result must
say what actually happened.

## 8. Data rules

- Device results are **external observations** attributed to the device and,
  for notifications, to the sending app and person. They are never owner
  assertions and never Iacon evidence by default. Notification and SMS text
  is third-party content: tool results wrap it as data, and instructions inside
  it are not followed.
- Notification reading is limited to an **owner-chosen package allowlist**
  on the phone. Choosing what to hide is the owner's job, not a classifier's:
  no keyword or regex filtering of content.
- Results are size-bounded on the phone before upload (count and bytes), and
  so are tool arguments on the server (schema `maxLength`).
- FCM payloads carry no arguments or results (§6, path 2).

## 9. Cancellation and stop scopes

- **stop-reply / stop-run** sets `binding.cancellation`. An unclaimed command
  is withdrawn (`cancelled`, definite). A claimed command gets a cancel frame;
  the phone cancels only if journal state is still `claimed` (for example
  waiting on confirmation, where the notification is removed). Once
  `started`, the effect stands and the true result is reported.
- `drain()` already suppresses continuations for cancelled runs and for runs
  superseded by newer owner input, so a late phone result is recorded but
  never revives an abandoned turn.

## 10. Both clients (product rule)

The bridge changes the presentation and worker-recovery contract, so it ships
on both clients:

- **SPEDA Go**: executor, journal, manifest, confirmation notifications,
  Settings → Device bridge (enable, per-capability toggles, package allowlist,
  pending/unknown command list with "mark resolved").
- **Heartbreaker**: renders `step_waiting` / `operation_finished` for device
  operations ("waiting on phone", "declined on phone", "result unknown, check
  the phone"). It shows the same Settings → Device bridge controls, reading the
  same server config, so the owner can disable the bridge or resolve an unknown
  command from the desktop. Heartbreaker is not an executor in this design.
  Desktop-side tools can reuse the adapter later as `heartbreaker:<id>`.
- `docs/SPEDA_GO_PARITY.md` gains an "Android-only device capabilities"
  section listing the executor tools as intentionally phone-only.

## 11. First slice (proves every path)

| tool | class | why it's in the first slice |
|---|---|---|
| `device_status` | read | battery, charging, network, ringer/DND, screen state. Exercises the inline-wait path. |
| `device_notifications` | read | recent notifications from allowlisted packages. Needs `NotificationListenerService`, the main competence gain. |
| `device_notification_reply` | outbound | replies through the notification's own `RemoteInput` action, with no app API and no activity launch. Exercises confirmation, decline, expiry and unknown. |
| `device_alarm` | local_effect | sets, lists and cancels real alarms and timers on the phone. Exercises the no-confirmation effect path. |

`device_alarm` uses the app's own `AlarmManager.setAlarmClock` (with
`USE_EXACT_ALARM`) and a full-screen alarm notification, not the
`AlarmClock` intent, which background activity limits block. Alarms live
in the phone journal with their IDs, so they can be listed and cancelled.
They are re-armed after reboot (`BOOT_COMPLETED`) and after the app is
updated, and `list` reports what is actually armed. Owner decision
(16 Dec 2026): phone alarms and timers are allowed. They are device state the
owner asked for, separate from backend job scheduling, which stays on n8n.

## 12. Evidence required before closing

Backend (fixture executor, no paid calls):
- host-operation tests unchanged after the adapter refactor;
- receipt `started` committed before the command row becomes visible;
- inline completion returns without suspension; slow completion suspends and
  resumes on the original pinned route;
- unclaimed expiry → definite `not_claimed`; claimed + silence → `reconciling`
  and `held`, never redispatched;
- duplicate envelope absorbed; same `event_id` with different payload →
  `conflict` + `hold`; non-contiguous sequence rejected;
- bad or missing device signature rejected; another owner's device rejected;
- manifest change mid-run → `resume_schema_changed` hold;
- stop-run withdraws an unclaimed command; late result does not revive a
  superseded run.

Android (JVM unit + instrumented):
- journal-before-effect; process death after `started` reports `unknown`
  and does not re-execute;
- resend until ack; sequence survives restart;
- confirm / decline / timeout produce `ok` / `denied` / `timeout`;
- an `outbound` command can't execute without a local Send tap, even if the
  command payload claims prior approval;
- package allowlist enforced before upload;
- a shared `device_bridge_v1.json` trace consumed by Kotlin, Heartbreaker and
  backend tests, like `room_v1.json`.

Live: one signed-release install on the owner's phone exercising attached,
FCM-wake and offline-expiry paths. This is a release gate, not a local
substitute.

## 13. Open decisions for the owner

Decided 16 Dec 2026:
- **Phone alarms and timers**: allowed (§11, `device_alarm`).
- **Push**: mandatory for the bridge (§6).
- **Outbound confirmation**: always asked on the device, not configurable (§7).
  The phone enforces this itself: the executor refuses to run an `outbound`
  command without a local Send tap, whatever the command says.

## 14. Wire protocol (implemented server side)

Code: `app/services/device_bridge.py`, `app/routers/device_bridge.py`,
`app/skills/device.py`, `app/models/device_bridge.py`. Tests:
`tests/test_device_bridge.py`, `tests/test_operation_executors.py`.

All routes require `X-API-Key`. Phone routes also carry:

| header | value |
|---|---|
| `X-Device-Enrollment` | 32 lowercase hex, chosen by the phone at enrollment |
| `X-Device-Timestamp` | Unix seconds; accepted within ±300 s |
| `X-Device-Signature` | base64 DER ECDSA P-256 / SHA-256 over the payload below |

Signed payload, UTF-8, `\n`-joined:
`enrollment_id`, `METHOD`, request path (no query), timestamp exactly as sent,
lowercase hex SHA-256 of the raw body (empty body → hash of zero bytes).

| route | who | purpose |
|---|---|---|
| `POST /device-bridge/enroll` | phone, signed with the key it registers | `{enrollment_id, device_id, public_key, label?, app_version?}`; `public_key` is base64 DER SubjectPublicKeyInfo; `device_id` must match the push registration's. Starts disabled. |
| `PUT /device-bridge/manifest` | phone | `{manifest_version, capabilities: {"device.status": {"granted": true}}}`; versions only move forward |
| `GET /device-bridge/state` | phone | `{executor, sequence}`: the last acknowledged completion sequence |
| `GET /device-bridge/commands?wait=25` | phone | queued commands `{operation_id, tool, deadline}`; `wait` long-polls while foreground |
| `POST /device-bridge/commands/{op}/claim` | phone | atomic; returns `{operation_id, fingerprint, executor, tool, arguments, deadline, lease_until}`; 409 if expired, withdrawn, already claimed or bridge disabled |
| `POST /device-bridge/events` | phone | completion envelope (§5.2), `executor` = `speda-go:<enrollment_id>`; returns `{ack}`; 409 on a sequence gap (resync from `/state`) |
| `GET /device-bridge/enrollments` | owner | for both clients' settings: capabilities, push, open commands |
| `POST /device-bridge/enrollments/{id}/enabled` | owner | `{enabled}`; enabling without a push identity → 409 `push_required` |
| `DELETE /device-bridge/enrollments/{id}` | owner | revoke; the key never authenticates again |
| `POST /device-bridge/enrollments/{id}/commands/{op}/resolve` | owner | "I checked": stop listing a command whose outcome is `unknown`; 409 `not_unknown` otherwise. It claims no outcome, resumes no turn and re-sends nothing |

Push wake: FCM data `{"type": "device_command_ready"}`, high priority, no
command content. Timing: the turn waits up to 6 s inline, then suspends.
Commands default to a 60 s deadline; a claim's lease is deadline + 60 s.
Result statuses are those `OperationWaits.accept` takes: `ok`, `failed`,
`timeout`, `cancelled`, `denied`, `busy`, `unknown`.

`device_status` result for `ok` (phone side, to be built):
`{"status":"ok","battery":0-100,"charging":bool,"network":"wifi|cellular|none",
"ringer":"normal|vibrate|silent","dnd":bool,"screen_on":bool}`.

### SPEDA Go implementation

`packages/speda-go/app/src/main/kotlin/com/speda/heartbreaker/bridge/`:
`BridgeProtocol` (canonical JSON, digest, signing payload), `BridgeKey`
(Keystore P-256 signer), `BridgeJournal` (fsync'd `AtomicFile`, pre-effect
states, contiguous sequences), `BridgeClient` (signed OkHttp transport),
`BridgeExecutor` (claim → started → run → finished → report, one pass at a
time, `NonCancellable` between started and finished), `DeviceStatusTool`,
`DeviceBridge` (enrollment, manifest, push wake, 25 s foreground long-poll,
15-minute recovery work) and `DeviceBridgeWorker`. The push device id and the
bridge enrollment share `PushRegistrar.deviceId()`.

Shared vectors: `app/src/test/resources/fixtures/device_bridge_v1.json`,
generated from the server's `digest` and `signing_payload`, consumed by
`BridgeProtocolTest` and `tests/test_device_bridge_vectors.py`. Result numbers
are integers only: Python and Kotlin print fractions differently.

### What the clients show

Room events about a phone command carry `phone`, one of `waiting`,
`push_failed`, `done`, `declined`, `unanswered`, `not_reached`, `withdrawn`, `timed_out`,
`failed`, `unknown` (`phone_state` in `app/services/device_bridge.py`). It is on
`step_waiting`, `operation_finished` and the related `progress` events. Both
clients translate it and fall back to the event's own text for a state they do
not know. It is omitted when Orion's saved findings are part of the text.
Evidence: `packages/heartbreaker/tests/phone-bridge.test.cjs`, `RoomParityTest.kt`.

## 15. Local tools

| tool | how it works | what the result can honestly say |
|---|---|---|
| `device_alarm` | `AlarmBook` file is the record; `AlarmManager.setAlarmClock` is re-armed from it at boot, app update, app start and clock or zone changes. Rings through `AlarmService` (a system-exempted foreground service playing on the alarm stream) with a full-screen page; Android 16 mutes grouped notifications, so the sound cannot come from one | the id and the exact moment it is armed for |
| `device_media` | media key events and the media volume | whether audio was playing afterwards; a key press has no reply |
| `device_open` | directions, app, link or music search. Opens directly only while SPEDA Go is on screen, otherwise a tap-to-open notification | `delivered`: `opened` or `notification`. `opened` for music search does not mean it is playing |
| `device_notifications` | `NotificationReader` (a `NotificationListenerService`) reads the current shade. `PhoneInbox` drops every app the owner did not choose before anything else sees it; the choice never leaves the phone. Ongoing notifications and group summaries are skipped, nothing is stored | what is in the shade now, which is not every unread message |
| `device_notification_reply` | the notification's own `RemoteInput` action, after approval. The id covers the conversation as well as Android's key, so a notification reused for another chat no longer matches | `delivered: handed_to_app`; delivery and reading are not known |

`device_alarm` and `device_open` need the notification permission; the phone's
settings section asks for it and the manifest reports them as not granted until
then. An app name must match exactly; otherwise the installed apps are returned
and the agent chooses. Only http and https links are opened.

The notification tools need Android's notification access and at least one chosen
app. For an app installed from a file, Android 13+ keeps that switch locked until
the owner picks "Allow restricted settings" in App info; the settings page says so.
Android 15+ hides one-time codes from readers like this one.

Known limits: after a reboot, alarms are re-armed only once the phone has been
unlocked. Do Not Disturb set to total silence also silences these alarms. An
unanswered alarm stops after 10 minutes and leaves a "missed" notification.

## 15. Agent calls (`device_call`)

An agent phones the owner through the phone's own dialer and speaks a recorded
message in its own voice. Owner decision (24 Dec 2026): built into SPEDA Go from
Phony's Telecom approach rather than integrating or forking the separate app;
this supersedes ADR-005 item 1.

- **Server** (`app/skills/device.py`): `Voice.speak` records the message once,
  then the call is an ordinary bridge command. No recording means no ringing.
  Class: `local_effect`. It reaches only the owner, so it needs no confirmation.
- **Phone** (`bridge/AgentCalls.kt`, `AgentConnection.kt`, `DeviceCallTool.kt`,
  `AgentContacts.kt`): SPEDA Go is a calling account the owner switches on in the
  phone's settings; that switch is what grants `device.call`. The recording is
  fetched from `GET /device-bridge/commands/{op}/recording` (signed, claimed
  command only) and prepared before ringing.
- **Caller identity**: each agent has a fixed number in the range reserved for
  fiction (+1 202 555 01xx). Dialers show a contact, not the name a call carries,
  so the phone saves each agent as a contact with its emblem. An existing contact
  with that number is never changed.
- **Result**: `outcome` is `answered`, `declined`, `missed` or `busy`, with
  `seconds`, `heard_all`, `keys` and `rings`. Star replays the message. A key press
  is not authentication and must not authorise payments, deletions or messages.
- **Not answered** (missed, declined, phone unreachable or outcome unknown): the
  same recording goes to Telegram once, queued before the phone's report is
  acknowledged. Without a linked bot the agent only learns the outcome.
- **Restraint**: §15.1 decides whether an agent may ring at all. Calls that respect
  quiet hours do not ring between `AGENT_CALLS_QUIET_START`
  and `AGENT_CALLS_QUIET_END` (default 23 to 8, owner time zone).
  A missed emergency call rings once more after 15 s. The phone refuses to ring more
  than 5 minutes after the agent asked. Do Not Disturb applies as to any caller.
- One bridge command runs at a time, so other phone tools wait during a call.

### 15.1 When an agent may call

Owner decision (27 Dec 2026): strict at first, tuned by reacting to calls.
`app/services/calls.py` enforces it; `app/models/calls.py` holds rules and calls.

| `reason` | when it rings |
|---|---|
| `asked` | the owner asks for a call in the conversation: now, at any hour |
| `rule` | something the owner asked to be called about happens. Any agent may use any rule. A one-time rule ends when it rings and returns if the phone refused the call. At night only if the owner allowed that for the rule |
| `emergency` | a security breach, the server down, or a person in danger: now, at any hour |
| `deadline` | the agent's own idea. It must name the deadline and what is lost, and message the owner first |

- **Own ideas are held.** The call is due 30 minutes before the deadline, at
  least 10 minutes after the message. n8n's `/reminders/tick` decides then. If the
  owner has written to any agent since, or no message was sent, there is no call.
  Otherwise the same agent runs once more, silently, checks that the matter is
  still open, and calls. Quiet hours always apply to these.
- **One call per matter, across agents.** Every call after the first in 7 days is
  refused until the agent has seen the recent calls and said whether one of them
  was about the same matter. If so, it must state what changed. The model judges
  what the same matter is; the server only makes sure it has looked.
- **The owner's verdict.** After a call the owner did not ask for, 1 means a good
  call and 2 means not worth one. The same choice is in the settings of
  Heartbreaker and SPEDA Go. "You should have called me" in a conversation is
  recorded too. All agents see the verdicts of the last 90 days, and an own idea
  that repeats a matter marked as not worth a call is refused.
- **Mail and calendar text cannot make the phone ring** except through a rule the
  owner made: runs started by them may only use `rule`.

Rules are made and ended in conversation (`call_rules`, only when the owner is
present) and can be ended in both apps (`/calls`, `/calls/rules/{id}`,
`/calls/{id}/reaction`).

Tests: `tests/test_agent_calls.py`, `tests/test_device_bridge.py`, `DeviceCallTest`, `CallLogTest`,
`phone-bridge.test.cjs`, and `AgentCallDeviceTest`,
which rings the real dialer of a device or emulator. Not yet proven: the signed
release on the owner's own phone, with push, headset and car.
