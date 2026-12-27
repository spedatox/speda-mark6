# Igor protocols after the rewrite: inventory and disposition

This is the protocol inventory that ADR-004 requires before OPT-11. The Igor
rewrite is commit `c1353a52` ("Deploy Renovated", 2026-11-03). It moved
`packages/igor` to `app/` and dropped five protocols. The source is in
`c1353a52^:packages/igor/app/{services,skills,routers,prompts}`.

**Correction, 2026-12-24.** This document first said that House Party, Dead Zone and the
Atomix Training Protocol had survived. A full comparison with the original showed that they had
not. House Party kept its passphrase window and screens, but engaging it only set a display flag.
Dead Zone's offline tool withdrawal had no caller. The Training Protocol prompt was gone. All
three are restored below. Damage Control and System Ops did survive.

**What is live.** The code for every protocol below is in this repository. Lockdown, Octavius
restore and Lifeboat's garbage clearing also need the updated host broker, and the two watches need
their n8n workflows. See "Release steps". Live state in the table was checked read-only on
production on 2026-12-09.

| Protocol | Original purpose | Live evidence | Disposition |
|---|---|---|---|
| **Octavius** | Nightly verified database copy in the owner's Google Drive. Restore ran as a host job. | Production runs PostgreSQL 16 (573 MB). It has had **no backup of any kind** since the 2026-11-08 cutover. The newest file in `/opt/speda/backups` is a 2026-09 SQLite copy. The Google refresh token with Drive scope is present. | **Re-implemented: backup, status, list.** **Restore: implemented 2026-12-24.** |
| **Lifeboat** | Disk/inode/memory watch on an n8n clock, plus tiered reclamation (Tier 1 garbage, Tier 2 the 25 GB Kali image). | Disk 55% (66 GB free), inodes 5%, memory 62% used. The Kali arsenal image is gone, so Tier 2 has nothing to remove. Nothing watches disk today: Orion Spark watches availability only. | **Re-implemented**, with Tier 1 reclamation as a broker action (2026-12-24). Tier 2 is retired: its only target, the arsenal image, no longer exists. |
| **Lockdown** | Owner kill switch that drops inbound SSH and port 8000 through a `SPEDA_LOCKDOWN` iptables chain. Stands down from inside the app. | The flag in `runtime_state.json` is `false` and has never been used since the rewrite. The security watchdog and `security_response` already apply narrow automatic UFW containment. The original design depended on an SSH host bridge, which the Unix-socket broker replaced. | **Re-implemented 2026-12-24** as a broker action that lifts itself. |
| **Skyfall** | Owner-defined HTTP "projects" fired after a full-screen countdown with an abort. | No Skyfall project was ever stored: the pre-rewrite `runtime_state.json` has no Skyfall key. | **Re-implemented 2026-12-24**, with single-use launches enforced by the server. |
| **Doormat** | Four-phase domain move (stage, cutover, retire, abort) through Caddy, with OAuth/Telegram repointing. | A domain move is planned for mid-December 2026. Current domain `speda.spedatox.systems` comes from Caddy's `$DOMAIN`. The Google and Notion redirects live in managed configuration, and there are 8 Telegram bot webhooks. On 2026-12-13 the registrar parked `spedatox.systems` after it lapsed; the server stayed healthy but every client and bot lost it, and nothing had warned. | **Re-implemented and extended** (2026-12-13): identity-proven serving, the Spare Key, peer sites, exact webhook restore and a registration watch. |
| **House Party** | The whole roster dispatched in parallel under Speda, behind a passphrase. | The flag and screens remained; the parallel dispatch behind them was gone. | **Redesigned 2026-12-24** on Coordinator rooms. |
| **Dead Zone** | Withdraw network tools and tell the agents when the server is offline. | `offline_only` was still honoured by the tool registry, but nothing set it. | **Re-implemented 2026-12-24.** |
| **Training Protocol** | Atomix's rules for planning, logging and reviewing training. | The prompt was dropped with the old file-based memory. | **Restored 2026-12-24** as the `training-protocol` guide, on the current memory tools. |

## Octavius (as implemented)

- `app/services/octavius.py`: `pg_dump --format=custom`, then `pg_restore
  --list`, which must show table data. Next: gzip, SHA-256, a resumable Drive
  upload into the `SPEDA Octavius` folder, and a confirmation of Drive's stored
  size and hash. Copies beyond `OCTAVIUS_KEEP` (default 14) go to Drive trash.
  SQLite (local development) uses the backup API with `PRAGMA integrity_check`.
- A failed run names its stage: `busy`, `snapshot`, `integrity`, `google`,
  `upload` or `confirm`. An `integrity` failure is about the live database.
- Status is read from Drive. It is stale when the newest copy is older than
  `OCTAVIUS_STALE_HOURS` (default 36) or no copy exists.
- `runtime_state.json` and the managed configuration hold credentials and are
  never uploaded. When the server moves, they travel by hand.
- Endpoints, matching the existing Settings > Protocols clients:
  `GET /admin/octavius`, `POST /admin/octavius/backup`,
  `GET /admin/octavius/backups`, `POST` and `GET /admin/octavius/restore`.
- Orion's tool: `octavius_protocol` with `status | list | backup | restore_status`.
  It is owner-only and Orion-only.
- Scheduling: per CLAUDE.md, n8n owns it. A nightly n8n workflow calls
  `POST /admin/octavius/backup` with `X-API-Key`.
- The image installs `postgresql-client-16` from PGDG to match the server.

### Restore

Only the owner starts one, in Settings > Protocols; there is no tool for it.

1. `app/services/octavius_restore.py` downloads the copy, checks it against the SHA-256 recorded
   in Drive when it was made, unpacks it under `$SPEDA_DATA_DIR/restore/<job>` and hands the file to
   the broker. A copy without a recorded hash is refused.
2. The broker (`octavius_restore` in `scripts/orion_host_ops.py`) checks the file again and rebuilds
   it as a separate database while the app keeps running. It upgrades it with
   `scripts/migrate_native_rest.py` and checks that it has an owner and messages.
3. It stops the app, swaps the two database names in one transaction and starts the app.
4. The previous database is kept as `<database>_before_<job>`. If the app does not become healthy,
   the names are swapped back and the restored copy is kept as `<database>_failed_<job>`.

The job is a file, so its progress survives the restart it causes. A lost outcome is
`recovery_required`; it is never retried. A restore also brings back what was queued when the copy
was made, so a notice or reminder may be sent twice. Kept databases are never deleted automatically.

Rehearsed on PostgreSQL 16.15 in containers: a wrong hash changed nothing, an unhealthy restore
rolled back with the live rows intact, and a good one finished in 23 seconds. Not yet run on
production.

## Doormat (as implemented)

- `app/services/doormat.py` stores its state in `$SPEDA_DATA_DIR/doormat.json`. The tool is
  `doormat_protocol`; it is Orion-only and every action except `status` needs the owner
  present. `GET /host/doormat` serves the Settings panel on both clients (Heartbreaker and
  SPEDA Go). `GET /host/doormat/scan` is a plain read.
- **Serving is proven, not assumed.** `/health/live` returns the process's instance id
  (`app/instance.py`). A hostname serves only when it returns that id over HTTPS, so a
  registrar's parking page or a proxy pointing elsewhere is reported as
  `another server answers`.
- **stage** (`domain`, optional `peers`, `peer_base`, `force`): refuses unless the new name
  resolves to an address of a hostname proven to reach this process (the current domain or
  the Spare Key). With no such hostname it asks for the Spare Key first. Host steps write
  `caddy-sites/doormat.caddy` (same routes as the main site) and `doormat-peers.caddy`
  (every peer site on the old base, renamed onto the new base by an awk filter that leaves
  unrelated sites alone), validate the whole Caddy config, remove both files if it is
  rejected, and reload. The owner's checklist covers DNS (wildcard for peers), every OAuth
  redirect on the current domain, Hisar's own Google redirect, and the clients.
- **cutover**: requires the target to serve this process. Records each bot's current
  webhook, saves every `<provider>_oauth_redirect` on the old domain to managed
  configuration (needs an app restart), repoints every webhook with its `allowed_updates`
  and secret, and reads each one back.
- **retire**: requires cutover loaded by a restart and the target serving. Host steps: validate
  the finished set (`DOMAIN=<new>`, peer sites renamed, Doormat files removed) in a throwaway
  container; copy `caddy-sites`, `packages/igor/.env` and Hisar's `.env` to
  `/root/doormat-retired`; set `DOMAIN`; rename peer sites in place; move `N8N_DOMAIN` and
  Hisar's `HISAR_PUBLIC_DOMAIN`/redirect to the new base; remove Doormat's files (and an open
  Spare Key); recreate Caddy with `--no-deps`. `peer_steps` recreate n8n and Hisar so they
  publish their new names. It includes rollback commands.
- **abort**: removes the staged sites. After cutover it restores the old redirects and puts
  each webhook back exactly where it was recorded (the Spare Key included).
- **Spare Key** (`spare_key_open` with the server's public IP, `spare_key_use`,
  `spare_key_return`): serves the app and every peer on `<label>.<ip>.sslip.io` from
  `caddy-sites/doormat-spare.caddy`, moves the webhooks there once it serves, and brings
  them home only when the real domain serves again (bots moved elsewhere are left alone).
  OAuth redirects stay on the real domain: existing connections keep refreshing, new
  sign-ins wait.
- **Watch**: `status` and `scan` report a level. Critical: the current domain does not reach
  this process, the registry (RDAP via rdap.org, cached six hours) marks the domain
  redemption, pending delete or hold, or it has expired. Watch: expiry within 30 days, the
  Spare Key open, a restart outstanding, a move stalled over seven days. `scan` only
  reads. The n8n watch calls `POST /host/doormat/watch`; see "Watches".
- Verified by `tests/test_doormat.py`, including the awk and sed filters run against a real
  peer file. Not yet exercised against production: the retire peer steps and the Spare Key
  host steps. The 2026-12-13 stand-in (`caddy-sites/temp-sslip.caddy`, Telegram on
  `speda.169-58-9-86.sslip.io`) was set up by hand before this existed.

## Lifeboat (as implemented)

- `app/services/lifeboat.py` reads `statvfs` on the data directory and
  `/proc/meminfo`. The container shares the host's root filesystem and kernel.
  Levels: disk/inode watch 85%, critical 95%; memory watch 90%, critical 97%.
  The level is the worst of the three. An unreadable host reports
  `level: unknown`, never `healthy`.
- `GET /host/lifeboat` serves the Settings panel and adds what Docker could give back, or nothing
  when Docker cannot be asked. `GET /host/lifeboat/scan` is a plain read.
- Orion's tool is `lifeboat_protocol`: `assess` (with `hot_spots` for the largest directories) and
  `bail`. `bail` is the broker's `reclaim` action: Docker build cache, non-Compose containers
  stopped for over 24 hours, dangling images, journald beyond 100 MB and generated files past 24
  hours. It never touches services, tagged images, volumes, databases or project work.
- Docker images are cleaned by name, not by `prune -a`: `images` gives each one a verdict and reason and
  `remove_images` deletes the named ones (`app/services/server_images.py`). Images in use, configured in
  `PROJECT_CELL_IMAGES`, under 7 days old or a service's previous version are refused. This path talks to
  Docker from the app and does not need the host broker.
- Orion Spark reports to `POST /host/spark/storage` when its own cleanup leaves the disk under its
  free-space target (50%). `HostWatch.storage` removes the `obsolete` images at once and wakes Orion, who
  tells the owner what went, or once a day what decision is left. `ask` images always wait for the owner.
  Images that published project environments pin by ID count as needed. `lifeboat_auto_reclaim` turns
  this off too.
- For `reclaim` without the owner present the **host** decides: the broker refuses unless it reads its own disk or
  inodes at 95% or more. `lifeboat_auto_reclaim` turns the unattended path off.

## Watches

`app/services/host_watch.py`. n8n calls `POST /host/lifeboat/watch` (suggested every 15 minutes) and
`POST /host/doormat/watch` (suggested daily) with `X-API-Key` and `X-N8N-Secret`. Orion is woken when
the level gets worse, better or recovers, or has stayed bad for 24 hours. A bad reading is taken
twice before anyone is woken. The new level counts as reported only after Orion's turn was admitted;
otherwise the same message is retried under the same identity. On a critical disk the garbage is
cleared first and the result is part of the message.

## Lockdown (as implemented)

- The host is the only record. `GET /agents/lockdown` reads the firewall through the broker each
  time and answers 503 when it cannot, which the clients show as unreachable, never as open.
- Engaging needs the owner's passphrase (`house_party_passphrase`). Lifting needs nothing.
- One `SPEDA-LOCKDOWN` chain per address family is loaded in a single `iptables-restore`
  transaction and hooked into `INPUT` and `DOCKER-USER`. It drops the real sshd port, 22 and 8000,
  existing sessions included, and exempts loopback and the container networks. An incomplete seal
  is taken down again.
- It always ends: a systemd timer is created before the first rule (`lockdown_hours`, 24 by default,
  15 minutes to 7 days). After a reboot the broker restores an unexpired lockdown or clears an
  expired one.
- `lockdown_protocol` is available to every agent, in the owner's own turns only. It opens the passphrase window in
  the desktop, web or Android app. On Telegram the owner types the passphrase.
- Rehearsed on real iptables in a container: new and open SSH sessions and port 8000 were cut, 443
  stayed up, the seal survived a simulated reboot, and lifting left no rule behind. Not yet run on
  production.

## Skyfall (as implemented)

- `app/services/skyfall.py`; projects live in `runtime_state.json` under the original
  `skyfall_projects` key. Header values are masked everywhere outside the server.
- Only the owner writes projects (Settings > Protocols > Skyfall). `skyfall_protocol` (Speda) opens a
  countdown on the desktop, web, Android or iOS app and refuses an ambiguous name.
- **Improved:** the server now enforces the launch. Firing needs a live countdown that is single use,
  expires, is withdrawn by an abort and is void if the project was edited after it started. Before,
  any repeated request fired again.
- The launch is recorded before it is sent. A lost answer is "Outcome unknown" and is not sent again.
  Redirects are followed only on the same host, so a credential never reaches another one.

## House Party (as implemented)

- `app/services/house_party.py`. Engaging (desktop or web, with the passphrase) stores the
  objective. Each owner message in the war room then pins the mode to its run.
- The first round summons the full roster. Colleagues asked in one wave work side by side, up to half
  of the owner's concurrent call slots (4 of 8 by default, never above 6), and their answers return
  to Speda together. A round allows 32 contributions and six times the normal run time.
- If one colleague fails, the others finish and are delivered before the run reports the failure.
- Permissions, approvals, the pause switch and money limits are unchanged. Models are the ones each
  agent is configured with; the original's forced top-tier model is intentionally not restored.
- Standing down works from anywhere and does not interrupt a round already under way.

## Dead Zone (as implemented)

- `app/services/dead_zone.py`, setting `dead_zone_mode` (`auto`, `on`, `off`; applies on save).
- `auto` declares the server offline only when two independent hosts both fail twice in a row. The
  check runs behind the turn and never delays it. While offline, network tools and background workers
  are withdrawn and the agent is told. It needs a local model configured to be useful.

## Release steps

1. Install `scripts/orion_host_ops.py` on the host and restart `orion-host-ops`
   ([ORION_HOST_MAINTENANCE.md](ORION_HOST_MAINTENANCE.md)). Until then Lockdown shows as
   unsupported and restore and `bail` are refused.
2. Deploy the app, then the desktop and Android clients.
3. Create the two n8n watches.
4. With the owner present: a 15-minute lockdown from the app, then one restore of a fresh backup.
