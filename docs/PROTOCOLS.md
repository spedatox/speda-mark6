# Igor protocols after the rewrite: inventory and disposition

This is the protocol inventory that ADR-004 requires before OPT-11. The Igor
rewrite is commit `c1353a52` ("Deploy Renovated", 2026-11-03). It moved
`packages/igor` to `app/` and dropped five protocols. The source is in
`c1353a52^:packages/igor/app/{services,skills,routers,prompts}`.

Protocols that survived or were rebuilt natively, and are out of scope here:
House Party, Damage Control, System Ops, Dead Zone (client-side offline
composer) and the Atomix Training Protocol.

Live state was checked read-only on production on 2026-12-09.

| Protocol | Original purpose | Live evidence | Disposition |
|---|---|---|---|
| **Octavius** | Nightly verified database copy in the owner's Google Drive. Restore ran as a host job. | Production runs PostgreSQL 16 (573 MB). It has had **no backup of any kind** since the 2026-11-08 cutover. The newest file in `/opt/speda/backups` is a 2026-09 SQLite copy. The Google refresh token with Drive scope is present. | **Re-implemented: backup, status, list.** Restore is deferred. |
| **Lifeboat** | Disk/inode/memory watch on an n8n clock, plus tiered reclamation (Tier 1 garbage, Tier 2 the 25 GB Kali image). | Disk 55% (66 GB free), inodes 5%, memory 62% used. The Kali arsenal image is gone, so Tier 2 has nothing to remove. Nothing watches disk today: Orion Spark watches availability only. | **Re-implemented: the read-only watch.** Reclamation is left to Orion's `system_ops` with owner approval. The unattended critical-only Tier 1 is deferred. |
| **Lockdown** | Owner kill switch that drops inbound SSH and port 8000 through a `SPEDA_LOCKDOWN` iptables chain. Stands down from inside the app. | The flag in `runtime_state.json` is `false` and has never been used since the rewrite. The security watchdog and `security_response` already apply narrow automatic UFW containment. The original design depended on an SSH host bridge, which the Unix-socket broker replaced. | **Deferred.** It needs a new broker action and a server-side dead-man stand-down. Lockout risk makes it a separate, owner-reviewed change. |
| **Skyfall** | Owner-defined HTTP "projects" fired after a full-screen countdown with an abort. | No Skyfall project was ever stored: the pre-rewrite `runtime_state.json` has no Skyfall key. | **Not re-implemented.** It has never been used. Rebuild it when a project exists to fire. |
| **Doormat** | Four-phase domain move (stage, cutover, retire, abort) through Caddy, with OAuth/Telegram repointing. | A domain move is planned for mid-December 2026. Current domain `speda.spedatox.systems` comes from Caddy's `$DOMAIN`. The Google and Notion redirects live in managed configuration, and there are 8 Telegram bot webhooks. On 2026-12-13 the registrar parked `spedatox.systems` after it lapsed; the server stayed healthy but every client and bot lost it, and nothing had warned. | **Re-implemented and extended** (2026-12-13): identity-proven serving, the Spare Key, peer sites, exact webhook restore and a registration watch. |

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
  `GET /admin/octavius/backups`. `POST /admin/octavius/restore` returns an
  explicit "not available" failure instead of a 404.
- Orion's tool: `octavius_protocol` with `status | list | backup | host_resources`.
  It is owner-only and Orion-only.
- Scheduling: per CLAUDE.md, n8n owns it. A nightly n8n workflow calls
  `POST /admin/octavius/backup` with `X-API-Key`.
- The image installs `postgresql-client-16` from PGDG to match the server.

Manual restore until the host job exists. Run it on the host, with the app stopped:

```sh
gunzip -c octavius-postgres-<stamp>.dump.gz > restore.dump
docker exec -i speda-postgres pg_restore --clean --if-exists --no-owner -U speda -d speda < restore.dump
```

## Doormat (as implemented)

- `app/services/doormat.py` stores its state in `$SPEDA_DATA_DIR/doormat.json`. The tool is
  `doormat_protocol`; it is Orion-only and every action except `status` needs the owner
  present. `GET /host/doormat` serves the Settings panel on both clients (Heartbreaker and
  SPEDA Go). `GET /host/doormat/scan` serves the n8n watch.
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
  Spare Key open, a restart outstanding, a move stalled over seven days. `scan` records the
  last level and returns `changed`, so an n8n workflow can poll it daily and wake Orion only
  on a change. The workflow itself lives in n8n and is not in this repository.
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
- `GET /host/lifeboat` serves the Settings panel. `GET /host/lifeboat/scan` serves
  an n8n watch that wakes Orion only when the level changes.
- Docker's reclaimable footprint is not reported: it needs the Docker daemon.

## Still open under OPT-11

1. Octavius restore as an independent host job: stop the app, keep the
   original, `pg_restore`, start, and roll back on a failed start.
2. Lifeboat unattended Tier 1 bail at `critical`, as a broker action.
3. Lockdown, if the owner wants the kill switch back: a broker action plus
   a dead-man stand-down.
4. The n8n workflows: nightly Octavius and a Lifeboat edge watch.
