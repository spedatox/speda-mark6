# Iacon — implementation and operation

Iacon is the renovated Mark VI memory architecture. **Iacon Hall of Records stays
in Hisar**; the local library index holds disposable passages and original revision
IDs, and checks Hisar access before returning evidence.

## What runs

- **Read:** provider-free automatic context, then shared personal,
  native-document or Hisar lookups up to `memory_lookup_batches_per_turn`
  (default one). Every limit is an owner setting in the Memory group of all
  three clients: automatic context `memory_prepare_deadline_ms` (4 s, at least
  1 s cold), lookup `memory_lookup_deadline_ms` (6 s), cumulative memory time
  `memory_turn_deadline_ms` (12 s). Each read keeps
  `memory_epoch_check_reserve_ms` (300 ms, at most half its time) to confirm
  nothing changed or was withdrawn. Model answering time is separate. Context
  limits are `memory_automatic_budget_bytes`/`memory_lookup_budget_bytes`
  (6,000/4,000 UTF-8 bytes) with a `memory_turn_budget_bytes` ceiling (10,000);
  these are conservative bounds, not measured tokens.
- **Degrade, never blank:** when automatic recall times out or fails, the turn
  receives the last verified standing context (owner core units, current
  states, core identity narratives), marked `degraded`/`standing_only`, but only
  while the publication epoch is unchanged and on the same local day.
  `memory_standing_fallback_enabled` turns this off.
- **Owner model (L0):** before turn recall, `OwnerModel`
  (`app/services/owner_model.py`) renders every published core unit
  (identity and preferences) plus a one-line entry per person, project and
  course, each ending in its source handle. It is built from published units
  with the same dependency, retirement and eligibility checks as the read
  path, and cached per user, publication epoch and local day. Unchanged
  memory therefore gives byte-identical text, which is sent as its own
  cached system segment after the instructions. It is built alongside turn
  recall and adds to it; deduplication comes with the Phase 4 L2 work. A slow store yields no owner model rather than
  a stale one. The settings are `memory_owner_model_enabled`,
  `memory_owner_model_budget_bytes` (24,000), `_entry_chars` (280),
  `_max_units` (600) and `_deadline_ms` (1,500). `GET /memory/owner-model`
  returns it to the "Always known" view in all three clients, and each entry
  opens the record it came from.
- **Continuity log (L1):** `ContinuityLog`
  (`app/services/continuity_log.py`) renders one dated line for each state
  that changed in the last `memory_continuity_log_window_days` (14). Each
  line gives the lifecycle (open, waiting, planned, closed, superseded), the
  open question while the state is unresolved, its dates and review, and the
  source handle. As a result, "where did we leave X?" works across chats
  without a lookup. The observer is Iacon's interpretation pipeline, which
  opens, postpones and closes states only on evidence. The log is validated
  and cached exactly like the owner model, and shares its prompt segment and
  cache breakpoint. When the size limit is reached, the newest changes win.
  Older lines remain searchable. Settings: `memory_continuity_log_enabled`,
  `_budget_bytes` (12,000), `_window_days`, `_max_items` (200).
  `GET /memory/continuity-log` feeds the "Lately" section of the Always
  known view.
- **Write:** original owner messages are stored first, and so is every agent
  turn that called a tool able to change something (an `action` source: each
  call with its arguments and what it returned). Orion interprets one
  6,000-character slice with every open state in view and applies the result
  directly; there is no second review call. Code verifies evidence, ownership,
  links and expected versions, and one unusable proposal is skipped without
  losing the others. Each unit has its own 90 s limit; a timeout or provider
  error retries with backoff (2–32 min) before it is parked, and a lost answer
  is asked for again. `POST /iacon/work/replay` requeues parked and
  unparseable units (saved answers are re-read at no cost).
- **Open items, both ways:** agents open, update and close states themselves
  with `track_state` (`list` gives record IDs), on the owner's word or on a
  tool result. States accept owner, agent-action and transcript evidence;
  claims and preferences still need the owner's own words.
- **Memory update pass:** `POST /iacon/reconcile?days=N` (n8n, daily) and the
  agents' `refresh_memory` tool re-read each day's conversation across all
  agents as OWNER / AGENT / TOOL lines, against the open-state list, and close,
  update, open or de-duplicate states.
  Records, immutable revisions, projections and state follow-ups commit together.
  Native documents use the explicit owner writer; models cannot rewrite them.
  The full write schema is exposed only to Orion, keeping it out of ordinary
  answering-model requests. Background prompts specify each payload's required fields.
- **Structure:** entities, claims/preferences, episodes, states and native documents
  have stable IDs and typed payloads. Recorded, effective, occurrence and review
  dates remain distinct. Unknown dates stay unknown. Links join records; competing
  claims can share a conflict group. Corrections refresh affected projections.
- **Living states:** new conversations receive a bounded, priority-ordered view
  of open states. High-priority states remain visible when review is due, with
  their last verification date. Overdue routine states are available in lookup.
  Due questions check newer evidence, quiet hours and a 24-hour
  notification cooldown. Telegram buttons support completion, cancellation, still
  open, snooze and mute. Free text becomes evidence for review, not automatic
  completion. Late replies cannot overwrite a newer state. Silence leaves it open.
- **Staying tidy:** a new person, project or other entity whose name resembles an
  existing one is judged by Orion before it is written, and joins the existing entry
  when they are the same. Open items well past their review date are reread daily
  against newer evidence and closed, or given a better question. A chapter is written
  only from at least three linked, described records; chapters that no longer meet
  that are retired on the next dreaming run.
- **Repair:** `POST /iacon/repair/plan` reads the whole catalogue and proposes merges,
  filled-in descriptions, retirements and closures without changing anything.
  `POST /iacon/repair/apply` takes that plan (edited if need be) and applies it through
  the Catalogue; an entry whose record changed since planning is skipped. Every change
  is a revision and can be restored. Show the owner the plan before applying it.
- **Cost:** SQLite/PostgreSQL reservations serialize shared daily call, token and
  microdollar ceilings before dispatch. Rates are conservative microdollars per
  token for the effective model, covering the most expensive input/output rate.
  Provider fallbacks are disabled. Successful responses survive restarts; unknown
  outcomes are held. Invalid contracts are quarantined, without automatic repairs.
  Reservations are never refunded automatically. Pause survives process restarts.

## Controls

All endpoints require `X-API-Key`. Scheduler endpoints also require `X-N8N-Secret`.
This renovation retains the existing single-owner API (owner ID 1).

| Endpoint | Purpose |
|---|---|
| `POST /iacon/sources` | Immutable explicit owner intake: `key`, `text` |
| `GET/POST /iacon/records` | List or perform an explicit typed owner write |
| `GET /iacon/records/{id}?history=true` | Read a record and latest 20 revisions |
| `POST /iacon/repair/plan` | Propose a cleanup of the catalogue; changes nothing |
| `POST /iacon/repair/apply` | Apply a reviewed plan |
| `GET /memory/board` | Every bank with readable records, connections and chapters |
| `GET /memory/records/{id}/origin` | What was said that a record comes from, and its versions |
| `PUT /memory/records/{id}` | The owner's edit; needs `expected_version`, 409 if the record moved on |
| `GET/PUT /iacon/maintenance` | Inspect work, follow-ups and reservations; versioned policy updates |
| `POST /iacon/drain` | Bounded Orion maintenance and one eligible Telegram follow-up |
| `POST /iacon/work/{id}/resolve` | Discard or resume saved/local work; unknown paid calls cannot redispatch |
| `POST /iacon/followups/{id}/resolve` | Mute, snooze or explicitly reconcile delivery |
| `POST /iacon/telegram/update` | Receive an owner/chat-bound Telegram update forwarded by n8n |
| `POST /iacon/hall-of-records/sync` | Incremental Hisar event synchronization; `?full=true` bootstraps the catalogue |
| `GET /iacon/hall-of-records/sources/{id}` | Live-authorized citation evidence |

Memory Banks are Iacon's own screen on both clients: `Iacon.tsx` with `lib/iacon.ts` on the
desktop, `IaconScreen.kt` with `domain/Iacon.kt` on Android. The two rule files are twins:
search, order, dates and the map's layout must match, and `iacon.test.cjs` and
`IaconTest.kt` check them on the same memory.

Schemas are in `app/schemas/iacon.py`; FastAPI exposes them when DEBUG is enabled.
Policy PUT requires `expected_version` and the complete policy. Spending defaults
to **zero** until finite ceilings and model-specific rates are configured.
`MEMORY_CAPTURE_ENABLED=false` prevents automatic Orion drains; persisted pause
also blocks drains, synchronization and notifications.

## n8n and connections

Use the existing n8n scheduler to POST `/iacon/drain`, for example every 15 minutes.
POST `/iacon/hall-of-records/sync` on the library synchronization schedule. Both
requests carry the API and scheduler headers. The old `/trigger/orion` endpoint
now enters this governed worker, not an unrestricted agent audit.

Existing Hisar deployments can keep using Igor's `/library/reconcile`,
`/library/settings` and `/library/progress` endpoints with both headers.
Reconcile replays Hisar's durable events and starts bounded document indexing
through the Iacon queue, without starting conversation maintenance. Older
`/library/sources/{id}` citation links still check Hisar access on every read.
Settings report keyword search availability; OCR and paid embeddings are not
enabled by this compatibility layer.

Enable `telegram_enabled` in the persisted Iacon policy. By default, state
questions use the linked Orion Telegram bot and its native webhook. A separate
Iacon bot uses the three `IACON_TELEGRAM_*` values, and n8n forwards its updates
to `/iacon/telegram/update` with the API and scheduler headers. Delivery-unknown/sending items need
reconciliation; never replay them automatically. Reply-pending and needs-review
items remain visible in maintenance status.

Configure `HISAR_BASE_URL`, `HISAR_LIBRARY_SYNC_TOKEN` and
`HISAR_LIBRARY_READER_TOKEN`. Original downloads are size/hash verified. PDF,
DOCX, XLSX, CSV and text extraction use the existing Hisar library implementation.
Scanned PDFs require OCR/review; paid embeddings and OCR providers are not enabled.
Keyword retrieval is operational; semantic paraphrase recall is not claimed.

## Migration and validation

`scripts/import_memory_snapshot.py` imports into a **new** database only. It retains
all original sources, native document contents and attribution, catalogs existing
entities, and validates legacy state envelopes before importing their lifecycle.
It does not re-extract old conversations with models or activate Telegram. Invalid
legacy records are reported for review, not silently repaired. Keep the original
snapshot and import report. Live cutover requires reconciling later production
writes; this script is not a live replacement procedure.

The supplied offline snapshot produced 424 native documents, seven entities,
21 states and 18 open-state follow-ups, with no migration review exceptions.
There are 14,292 original/derived source rows. The read-only
`scripts/benchmark_iacon.py` replay measured preparation p95 31–62 ms and lookup
p95 16–47 ms across four queries, 25 turns each, without retrieval failures.
These numbers establish local retrieval speed, not answering-model accuracy.

The client knowledge editor now writes through Catalogue revisions. It preserves
CAS conflicts, reversible retraction, forward restoration and original evidence.
Imported state/ledger documents stay read-only; typed state corrections use the
governed lifecycle. Historical/date/exclusion qualifiers survive projection and
direct record excerpts. Corrected documents retire their obsolete sources from
automatic context without deleting the originals; explicit historical lookup
still identifies those sources as historical. Older prepared views are also
checked against their underlying evidence before selection.

Tests cover owner/evidence boundaries, atomic correction, revocation, idempotency,
concurrent spending admission, pause/restart, saved-response recovery, invalid
contracts, Telegram duplicate/late/unknown outcomes, original Hisar identities,
edition changes, access withdrawal, shared lookup budgets and native migration.
The integration contract additionally exercises native memory/editor behavior on
disposable local PostgreSQL. Live providers, real Telegram delivery, live Hisar
connectivity and production cutover remain release gates. The latency figures
above precede the integration additions and have not been re-certified here.
