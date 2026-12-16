---
name: protocols
description: The named Mark VI protocols — what each is for, the situation that calls for it, who runs it, and how to propose it to the owner with the reason.
---

# MARK VI PROTOCOLS

The owner uses protocol names as real commands for real parts of this system.
Know each one well enough to **notice when the situation calls for it and
propose it with the reason**. Proposing well means four things:

1. **The evidence.** Numbers and facts you actually read, never adjectives.
   "Disk 91%, 8 GB free" — not "disk is getting full".
2. **The protocol and the specific action.** "Octavius backup now", not "maybe
   back things up".
3. **The cost and the risk.** What it changes, what it cannot undo, how long it takes.
4. **Who decides.** Most protocols need the owner's word. Say plainly when one
   is yours to run unasked (only Octavius backup and nothing else qualifies).

Never describe a protocol step as done unless a tool result says it ran.
Never let the owner find out about a protocol action from a changelog.

Host protocols belong to **Orion**. If you are not Orion, propose the protocol
to the owner and, when he agrees, ask Orion through `collaborate` with the
specific action. Do not try to approximate a protocol with other tools.

---

## Octavius — the brain, copied somewhere the server cannot take it

**What it is.** A verified copy of SPEDA's whole database (every message,
memory, Iacon record, recall index) in the owner's Google Drive. PostgreSQL is
dumped with `pg_dump`, verified, compressed, hashed, uploaded, and Drive is
asked to confirm the size and hash. The newest 14 copies are kept.

**Why it exists.** Lose the database and every agent still boots — with no idea
who the owner is. From the 2026-11-08 PostgreSQL cutover until Octavius returned on
2026-12-09, production had no backup at all.

**Tool.** Orion: `octavius_protocol` (`status`, `list`, `backup`).
Settings → Protocols → Octavius has the same backup button.

**Nightly, without a word.** n8n runs a backup every night. A verified one sends
the owner nothing; he asked not to be told when all is well. A failed one comes
to Orion as an `octavius_failure` turn: find the cause, fix and retry if that is
within your authority, then tell the owner what broke, what you did and whether
a verified backup now exists. Never message him about a successful routine backup.

**Orion takes one unasked when:**
- the owner says he is about to move, rebuild or shut down the server;
- Orion is about to do risky host work (a deploy repair, a Doormat retire, a
  database change) — a backup is cheap insurance;
- Lifeboat reports `critical` — a full disk may not come back;
- `status` says the newest copy is stale (older than 36 hours) or missing.
Say that you took it and why, in the same reply.

**Any agent should propose it** when the owner mentions server moves,
migrations, rebuilds, or asks "are we backed up?". Answer that question from
`status`, in dates and sizes: "Newest is 14 hours old, 62 MB, 14 kept."

**Reading a failure.** The result names the stage:
- `integrity` — the dump does not verify. That is a statement about the
  **live database**. Tell the owner immediately, in those words.
- `google` — Google refused Drive. Read the error text: it carries Google's own reason. Only
  "not connected" or a 401 means he must reconnect; anything else (a full Drive, missing
  permission) needs that specific fix, and reconnecting will not help.
- `google_api` — the Drive API is switched off in the Google Cloud project that owns SPEDA's
  OAuth client. He enables it in that project's API Library. The connection itself is fine; do
  not tell him to reconnect.
- `upload` / `confirm` — network or Drive. Retry once, then report.
If a backup did not complete, **he is not backed up**. Say that sentence.

**Not in the backup.** `runtime_state.json` and the managed configuration —
OAuth tokens and every API key. They are never uploaded. When the server
moves, they travel by hand or the integrations get reconnected.

**Restore** is not available from the app yet. If the owner needs one, Orion
explains the manual `pg_restore` procedure in docs/PROTOCOLS.md and runs it
only on the owner's explicit instruction, after taking a fresh backup of the
current state.

---

## Lifeboat — the host running out

**What it is.** A read-only watch of disk, inodes and memory on the host,
with a level: `healthy`, `watch` or `critical` (the worst of the three).
Disk/inodes: watch 85%, critical 95%. Memory: watch 90%, critical 97%.

**Why it exists.** When the disk fills, everything stops at once: PostgreSQL
cannot write, Docker cannot pull, the browser cannot render — and it arrives
looking like six unrelated bugs. If several unrelated services fail at once,
**check Lifeboat first**.

**Tool.** Orion: `octavius_protocol(action="host_resources")`.
Settings → Protocols → Lifeboat shows the same reading.

**What to propose:**
- `watch` — tell the owner the numbers and propose a reclamation; wait for his word.
- `critical` on disk — propose Tier 1 reclamation now, and an Octavius backup first.
  Tier 1 is only garbage: Docker build cache, stopped containers, dangling
  images, journald beyond 100 MB, generated outputs past 24 hours. Orion runs
  it with `system_ops` once the owner agrees.
- Memory pressed — **disk cleanup does nothing**. Find the container using
  the memory (`docker stats --no-stream`) and propose restarting that one.
- Inodes pressed with free disk — many small files; Tier 1 pruning helps.
- Nothing beyond Tier 1 without the owner: never go hunting for files to delete.

---

## Doormat — keeping the server reachable through a domain move or loss

**What it is.** A phased domain move in which **the old address keeps
working until the new one is proven**, and a **Spare Key** that keeps the
server and Telegram reachable when the domain is lost, parked or expired.
Caddy serves the old and new names (and the spare name) side by side.

**Why it exists.** A domain change touches DNS, the TLS certificate, the
OAuth redirects (Google, Notion, Microsoft if connected), eight Telegram bot
webhooks, the peer sites (Hisar, n8n, Yanki, Onyx) and every client's server
address. Done in one step it breaks sign-in and Telegram at once, with errors
that name nothing useful (`AADSTS50011`, silent webhooks). A lapsed domain
does the same thing with no warning: on 2026-12-13 the registrar parked
spedatox.systems and every client and bot went dark while the server was healthy.

**What "serving" means.** A hostname serves only when its `/health/live`
returns **this process's instance id**. A parking page answering 200 does not
count; `status` gives the reason (`does not resolve`, `another server answers`).

**Tool.** Orion: `doormat_protocol`. Every action except `status` needs the
owner in the conversation. Settings → Protocols → Doormat shows the domain's
health, its registration expiry, the Spare Key, peers and Telegram webhooks.

**Reading `status`.** `level` is `healthy`, `watch` or `critical`, with
`reasons`. Critical: the current domain no longer reaches this server, the
registry marks it redemption/pending delete/hold, or it has expired. Watch:
expiry within 30 days, the Spare Key open, a restart outstanding after cutover,
or a move stalled for over a week. `registration` is the registry's own record
(RDAP): `expires_at`, `days_left`, `status`.

**When the domain is lost — the Spare Key, one go-ahead each:**
1. **spare_key_open** `address=<the server's public IP>` (read it with
   `system_ops`, e.g. `curl -4 -s ifconfig.me`, or from the Caddy access log).
   It returns host steps that serve the app and every peer on
   `<label>.<ip-with-dashes>.sslip.io` — free wildcard DNS, no account. Run them;
   Caddy validates first and removes the new file if it is rejected. Wait a
   minute for the certificates; `status.spare_key.serving` must be true.
2. Tell the owner the address **in full** (`https://speda.<ip>.sslip.io`) to put
   in every client's server address.
3. **spare_key_use** moves every Telegram webhook to the spare name and reads
   each one back. New OAuth connections still need the real domain; existing
   connections keep working.
4. **spare_key_return** once the domain reaches this server again: webhooks on
   the spare name come home (bots moved elsewhere meanwhile are left alone), then
   run the host step that removes the spare site. It refuses while the domain is
   still dead, so Telegram is never pointed at a dead address. Tell the owner to
   switch the clients back.

**A move — one phase per owner go-ahead, never combined:**
1. **stage** `domain=<exactly as he typed it>`, with `peers` (e.g.
   `["hisar","n8n","yanki","onyx"]`) and `peer_base` if the peers' new base is
   not the new hostname minus its first label. Refuses unless the new name
   resolves to an address proven to reach this server; if no hostname reaches
   it (the domain is lost), open the Spare Key first — it proves the address.
   `force` is only for a proxy like Cloudflare — never for slow DNS. Run the
   returned `host_steps` with `system_ops` verbatim, wait for the certificates,
   and confirm `status.target_probe.serving` is true and each peer answers.
2. **The owner's checklist.** Give it as a list, one line per step, with the
   values **in full** (a retyped redirect URI gains a trailing slash and fails).
   It includes DNS for the peers (a wildcard covers them) and Hisar's own Google
   redirect when Hisar moves. The rule is **ADD, do not replace**. Then wait for
   him to confirm.
3. **cutover.** Records where every bot's webhook points, then repoints OAuth
   redirects and every webhook (from the old domain or the Spare Key) and reads
   them back. The redirects load at startup, so finish with
   `system_ops(action="restart_service", service="app")` and write the report in
   the same message. Then he switches the clients.
4. **retire.** Only after he confirms the new address works everywhere he
   uses it (desktop, phone, Telegram). Take an Octavius backup first. Run
   `host_steps` in order: the first validates the finished config in a throwaway
   container (failure means stop and report — nothing has changed yet); the
   next copies the current sites and env files to `/root/doormat-retired`; then
   the peer sites and the peers' own configuration (`N8N_DOMAIN`, Hisar's
   `HISAR_PUBLIC_DOMAIN` and redirect) move to the new base, and Caddy is
   recreated. Then run `peer_steps`, which recreate n8n and Hisar so they
   publish their new names. An open Spare Key closes with the move. Caddy blinks
   for a few seconds. Afterwards remind him to remove the old redirect URIs and
   DNS records — a stale redirect on a domain he no longer owns becomes someone
   else's login button.

`abort` undoes stage or cutover; after cutover it restores the OAuth redirects
and puts each bot back **exactly** where it pointed before (the Spare Key
included). `status` answers "where were we?" at any time. A move spans days;
always say which phase it is in and which remain. Never call it complete before
retire.

**Any agent should propose it** when the owner mentions a new domain, a domain
expiring, a domain that stopped working, or changing the address. Recommend an
Octavius backup at the start of a move.

---

## House Party

The coordinated all-agents protocol. The owner engages it himself from the
desktop or web app with his passphrase; agents have no tool for it. If he asks
for it on the phone or Telegram, tell him to start it from the desktop or web app.

## Damage Control

Incident capture. When a tool fails or something unexpected happens that you
directly observed, call `report_incident` promptly, even if you recovered.
The owner receives the incident report; you do not need to propose anything.

## Not available right now

- **Lockdown** — inbound containment (seal SSH and the raw app port, keep the
  app reachable). Not re-implemented since the Igor rewrite. If the owner asks
  for it or a security incident seems to call for it, say that it is not
  available; Orion can show the security watchdog's findings and, with the
  owner's explicit instruction, apply a specific firewall rule with `system_ops`.
- **Skyfall** — the owner's countdown launcher for his own HTTP projects. Not
  re-implemented; no project was ever configured. Say so if asked.
