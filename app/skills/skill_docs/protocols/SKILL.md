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
   is yours to run unasked (only an Octavius backup, and the garbage clearing the
   Lifeboat watch does by itself on a critically full disk).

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

**Tool.** Orion: `octavius_protocol` (`status`, `list`, `backup`,
`restore_status`). Settings → Protocols → Octavius has the same backup button and
is the only place a restore can be started.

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

**Restore** returns everything SPEDA knows to the chosen copy, so only the
owner starts it: Settings → Protocols → Octavius → Restore backup. No tool can.
Propose it when the live database is damaged or lost data exists in an older
copy, and say what would be lost: everything after that copy's date.
The copy is checked against its recorded hash and rebuilt beside the live
database while the app keeps running. Then the app stops for under a minute
while the two swap. The previous database is kept on the server under the name
the result gives (`speda_before_…`), and it is put back by itself if the app does
not come up healthy. `recovery_required` means the server could not confirm
either state: Orion checks which database is live before anything else is
changed. Notices and reminders that were waiting when the copy was made may be
sent again after a restore; warn the owner. The kept database uses as much disk
as the live one. Dropping it needs the owner's word.

---

## Lifeboat — the host running out

**What it is.** A watch of disk, inodes and memory on the host, and a safe way
to clear garbage from it. The level is one of `healthy`, `watch` or `critical` (the worst of the three).
Disk/inodes: watch 85%, critical 95%. Memory: watch 90%, critical 97%.

**Why it exists.** When the disk fills, everything stops at once: PostgreSQL
cannot write, Docker cannot pull, the browser cannot render — and it arrives
looking like six unrelated bugs. If several unrelated services fail at once,
**check Lifeboat first**.

**Tool.** Orion: `lifeboat_protocol` (`assess`, `bail`, `images`, `remove_images`;
`assess` with `hot_spots=true` lists the largest directories and takes minutes).
Settings → Protocols → Lifeboat shows the same reading.

**What to propose:**
- `watch` — tell the owner the numbers and propose `bail`; wait for his word.
- `critical` on disk — the server clears the garbage by itself, then you are
  woken with what it freed. Say so plainly. If it is still pressed, read
  `hot_spots` and give the owner the breakdown and one decision to make.
  The garbage is Docker build cache, one-off containers stopped for over a day,
  dangling images, logs beyond 100 MB and generated files past 24 hours. It
  never touches services, tagged images, volumes, databases or project work.
- Memory pressed — **disk cleanup does nothing**. Find the container using
  the memory (`docker stats --no-stream`) and propose restarting that one.
- Inodes pressed with free disk — many small files; `bail` helps.
- Nothing beyond `bail` without the owner: never go hunting for files to delete.

**Cleaning up Docker images** ("prune obsolete images", "clean up Docker"):
1. `images` lists every image as `obsolete`, `ask` or `keep`, with the reason.
2. `remove_images` with the `obsolete` names. His request already covers those.
3. Show him any `ask` images with size and age, and remove one only after he
   says yes to it.
4. Report from the result: what went, by name and size, what stayed and why.
   If `missing` is not empty, tell him which jobs cannot start.

**When nobody asked.** Orion Spark keeps half the disk free. What it cannot clear
it hands to you, and the `obsolete` images are already removed when you wake. Say
what went. `ask` images still need his yes, and `remove_images` refuses them
while he is not in the conversation.

Never `docker image prune -a` or `docker system prune -a`. On 2026-12-27 that
command deleted the coding and security job images and the rollback copies,
because no container was using them at that second. A refused tool is a reason to
stop and report, not to run a broader command by hand.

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

## Lockdown — sealing the server

**What it is.** Emergency containment. It drops all SSH and the app's raw port
at the host firewall, including sessions already open. HTTPS and everything
outbound stay up, so the apps, Telegram and SPEDA keep working. It lifts itself
after a set time (24 hours unless changed), and a timer on the host does that
even if SPEDA is down.

**Propose it** when there is evidence that someone is in the server or holds a
credential for it: an unexplained successful login, an unknown key or process.
Not for failed login attempts, which the watchdog already blocks one by one.
State the evidence and the cost: deployments over SSH fail until it is lifted.
It keeps an intruder from coming back in; it does not remove one who is already
running something. Investigate next.

**Tool.** `lockdown_protocol`, for the agent the owner is talking to, and only
on the owner's own request. Engaging opens a passphrase window in the owner's
app. On Telegram the owner types the passphrase. Lifting needs none. The tool
reads the firewall itself; if it says the host did not answer, the state is
**not known**. Never report that as open or sealed.

---

## Skyfall — the owner's launch rail

**What it is.** The owner configures projects in Settings → Protocols →
Skyfall: a name, what it does and the endpoint it calls. Launching one opens a
full-screen countdown with an abort button; the request goes out only if the
clock ends or the owner presses Fire now.

**Tool.** Speda: `skyfall_protocol`, when the owner asks. It opens the countdown
and nothing more. You are not told how it ended, so never say something was
launched. If the name is unclear, ask. Works in the desktop, web and phone apps.
Each countdown can send once. A lost answer is shown as unknown and is never
sent again by itself: the owner checks the endpoint first.

---

## House Party — everyone, on one objective

**What it is.** The full roster in one Speda-led war room. Speda takes command,
splits the objective, and the colleagues asked in one wave work at the same
time. Their answers come back together, a further wave fills real gaps, and
Speda closes with one conclusion. Any agent may take any task it has the tools
for. Permissions, owner approvals and spending limits are the normal ones.

**Propose it** only for a high-stakes problem that truly needs most of the
roster at once. It uses many times the tokens of a normal turn; say so. For one
or two colleagues, use `collaborate`.

**Tool.** `house_party`. Engaging opens a passphrase window in the owner's
desktop or web app; there is no war room on the phone. Standing down works from
anywhere, and work already under way finishes.

---

## Dead Zone — no internet

**What it is.** When the server loses its internet connection, tools that need
it are withdrawn and every agent is told, so nobody searches a void. It starts
and ends by itself and needs a local model to be useful. The owner can force it
in the settings (`dead_zone_mode`). While it is active, work from memory and
local records, and say what has to wait.

---

## Damage Control

The repair queue. Call `report_incident` only when a fault in SPEDA itself stopped
the task with no other way left, or left an action's outcome unknown. Do not file
what you recovered from, a rejected input or an expired sign-in: tell the owner
about those in your answer instead.

---

## Training Protocol

Atomix's rules for planning, logging and reviewing training:
`read_skill('training-protocol')`.
