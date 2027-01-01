# Renovated delivery

The `Renovated CI/CD` workflow in `.github/workflows/validate.yml` owns validation,
production deployment and Heartbreaker Windows releases. Pull requests validate
and package the client; production credentials are used only for pushes to `main`
or a manual run selected on `main`.

## Release sequence

1. Build the pinned production runtime and verification image. Run the backend
   contracts against SQLite and disposable PostgreSQL, then real Docker isolation
   and teardown checks.
2. Typecheck both desktop clients, exercise shared worker behavior, and build
   their Electron and web bundles.
3. Build a Windows x64 NSIS installer for Heartbreaker and retain its checksum
   and source commit. Packaging must pass before production deployment starts.
4. Push the exact tested production image to GHCR as
   `ghcr.io/spedatox/speda-mark6:<commit>` and the moving tag `:main`. Only
   `release.json` travels over verified SSH; the host pulls the image by its
   registry digest, so a code-only release downloads just the changed layers.
   The installed host command checks every root filesystem layer, runtime
   configuration and source-commit label against what CI tested, then records
   the host's immutable image ID. If the pull fails (the driver exits 75 and has
   changed nothing) or the installed driver predates registry releases, CI
   copies the gzipped `docker save` archive instead and the host verifies its
   digest as before. Production data and credentials never come from CI.
5. Rehearse while the application keeps serving: back up the database at one
   consistent moment, restore the backup into an isolated copy, check every row,
   apply the additive schema there and start the new and previous images on it.
   Then wait for active work, close the write gate, and stop the n8n scheduler
   and application. Retain a private config snapshot. If the rehearsal changed
   any table, column, index, constraint, trigger or function, or the live
   structure moved since the backup, take a second backup of the stopped database,
   apply the schema and verify original rows are unchanged. Otherwise the database
   is left alone and the retained backup is the one from the rehearsal.
6. Recreate only the application, verify authenticated access and readiness,
   restore n8n's previous running state, and reopen traffic. Retain both images,
   backups and the host deployment report.
7. Publish the Heartbreaker installer once backend validation, client checks and
   Windows packaging pass. Publication runs independently of the production
   restart, so an installer is available as soon as its validation completes.

Main-branch runs are serialized without cancelling an active deployment. A host
file lock also prevents overlapping manual and CI deployments. Active work is
allowed to finish; a busy backend defers the release instead of cancelling it.

## Private host configuration

The existing repository secrets `SSH_HOST`, `SSH_USER`, `SSH_KEY` and optional
`SSH_PORT` supply the dedicated Actions deploy identity. The owner's local SSH
private key is not copied into GitHub. `.github/production-host-key.pub` is the
verified **public host key**; strict verification remains enabled.

CI calls `sudo -n /usr/local/sbin/speda-renovated-deploy`. Its root-owned driver
and SQLite helper are installed under `/opt/speda-operations/cicd/scripts/`.
The private `/opt/speda-operations/cicd/config.json` selects the current compose
files, env file, database, state directory, network-facing application and proxy.
The driver changes only the selected image in the private deployment env file.
It retains the existing mounts, OAuth credentials, model/voice policies, Telegram
webhooks, source history, native memory, worker toolchain pins and sidecar stack.

### Registry pull access

The workflow pushes with its own `GITHUB_TOKEN` (`packages: write`); no
repository secret is added. The host pulls as root, because the deploy driver
runs through `sudo`. Choose one:

- Keep the package private and give the host a read-only credential. Create a
  classic personal access token with only the `read:packages` scope, then on the
  host run `sudo docker login ghcr.io -u <github-user> --password-stdin` and paste
  the token on standard input. Docker stores it in `/root/.docker/config.json`.
  Renew it before it expires; an expired token only triggers the archive fallback.
- Or make the package public under the repository's Packages, Package settings,
  Change visibility. The image holds no owner data or credentials, and the
  source repository is already public.

After changing the driver, copy `scripts/deploy_production.py` and
`scripts/deploy_postgres.py` to `/opt/speda-operations/cicd/scripts/`. Until then deployments keep working
through the archive fallback, without the speed-up.

Deployment pauses Orion Spark (stop plus `orion-spark.inhibit`) and resumes it
after a healthy release. A healthy release also removes its own upload from
`/tmp` and untagged release images other than the running and previous one;
Orion Spark sweeps whatever a failed deploy leaves.

## Failed deployments and rollback

A schema rehearsal failure leaves the running application untouched. A later
failure restarts the previous application. If the new application fails its checks after an additive schema
upgrade, the previous image is restarted against the current database. Its
compatibility was checked during rehearsal. The driver never copies an old backup
over current data or private settings, including newly rotated credentials.

Unexpected changes to original rows leave writers stopped and the public gate
closed for reconciliation. If neither application image becomes healthy, the
gate stays closed. Private command logs and database/config backups remain in
the host's deployment evidence directory; CI reports the deployment failure.
Installer publication has its own successful-build gate. Destructive schema
migrations require a separate reviewed cutover.

## Heartbreaker builds

Installers are attached to [GitHub Releases](https://github.com/spedatox/speda-mark6/releases)
as `SPEDA-Mark-VI-<version>-setup.exe`, together with `SHA256SUMS` and
`heartbreaker-release.json`. The Renovated release series starts at `3.0.0`.
Later runs increment the highest exact semantic tag. Rerunning an already tagged
commit reuses that version. Manual dispatch supports patch, minor or major bumps.

The optional repository variable `SPEDA_API_BASE` supplies the public server
address; otherwise the installer uses the current production URL. No API key is
embedded. On first launch, enter the server address and owner key in the connection
screen. Heartbreaker saves this private connection under Electron's user-data
directory. The installed application can edit it through its connection settings.

Windows installers are currently unsigned. Code signing requires a separate
certificate configuration. The NSIS package preserves the normal per-user
installation and offers a destination-directory choice.

What the owner sees is `packages/heartbreaker/setup`: a native window that embeds
the NSIS package and runs it silently. `setup/build.cjs` compiles it after
packaging with the C# compiler included in Windows. `/S` installs still work.
To review the design without installing anything, run
`node setup/build.cjs --preview` in `packages/heartbreaker` and open
`dist/setup-preview.exe`; `--snapshots <folder>` saves every screen as a PNG.

To release a chosen version, tag the commit and push both together:
`git push --atomic origin main v3.1.0`. CI reuses the tag on the commit it builds.

Backend image archives are retained as Actions artifacts for three days.
Verification reports and Windows installers are also retained as workflow
artifacts; published releases are independent of artifact retention.

## SPEDA Go Android delivery

`.github/workflows/speda-go.yml` builds Android changes on main and supports
manual dispatch. It uses JDK 21, Gradle 8.11.1 and the existing
`SPEDA_GO_KEYSTORE_BASE64`, `SPEDA_GO_KEYSTORE_PASSWORD`, `SPEDA_GO_KEY_ALIAS` and
`SPEDA_GO_KEY_PASSWORD` repository secrets. The signing identity is retained;
no new keystore is generated. An APK must pass `apksigner verify` before upload.

The workflow runs the app/design-system unit tests and assembles a signed,
optimized release APK. Android version names begin at 3.0.0 and advance from
the standalone repository's exact semantic tags. The version code is the
workflow run number plus 300,000, preserving upgrades over the previous series.

Tracked Android source is mirrored to `spedatox/speda-go` using the existing
scoped `SPEDA_GO_TOKEN`. Its standalone README is preserved. Build directories
and signing material are excluded by exporting tracked source with `git archive`.
The APK is published to the standalone repository's Releases; Heartbreaker
installers remain on `speda-mark6` Releases.

The shipped Android 3.0.0 APK retains the existing polling fallback because the
app's Firebase `google-services.json` is absent. The signing secret and Firebase
client configuration are separate requirements; a signed build alone does not
activate FCM wake notifications.
