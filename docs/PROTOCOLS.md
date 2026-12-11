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
| **Doormat** | Four-phase domain move (stage, cutover, retire, abort) through Caddy, with OAuth/Telegram repointing. | A domain move is planned for mid-December 2026. Current domain `speda.spedatox.systems` comes from Caddy's `$DOMAIN`. The Google and Notion redirects live in managed configuration, and there are 8 Telegram bot webhooks. | **Re-implemented.** |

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
  `doormat_protocol`; it is Orion-only and needs the owner present. `GET /host/doormat` serves the
  Settings panel.
- **stage**: refuses unless the new hostname resolves to the same address as the current
  domain (`force` only for a proxy). Returns host steps for Orion: write
  `/opt/speda/caddy-sites/doormat.caddy` (same routes as the main site) and
  `caddy reload`. Also returns the owner's checklist: DNS, and the redirect URI of every OAuth provider on the current domain
  (ADD, do not replace), with the clients' server address after cutover.
- **cutover**: requires the new hostname to serve `https://<new>/health/live`. Saves
  every `<provider>_oauth_redirect` (Google, Notion, Microsoft) whose host is the old domain to managed configuration, which needs an
  app restart. Repoints every bot's webhook through `setWebhook`, keeping `allowed_updates`
  and the secret.
- **retire**: requires cutover loaded by a restart and the new domain serving. Host steps:
  validate the Caddyfile with `DOMAIN=<new>` in a throwaway container, update `DOMAIN` in
  `/opt/speda/packages/igor/.env`, move `doormat.caddy` aside and recreate Caddy with
  `--no-deps`. It includes rollback commands.
- **abort**: removes the staged site. After cutover it also restores the old redirects and
  webhooks.
- Verified against production on 2026-12-11: both Caddy configs validate, the retire recreate dry-runs
  clean, and the DNS and serving probes work from inside the app container. n8n calls the app on
  `http://app:8000`, so it is unaffected.
- Not covered: peer subdomains (`hisar.`, `n8n.`, `onyx.`, `yanki.` on the old base domain)
  and the security watchdog's access log on the new hostname, which takes effect at retire.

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
