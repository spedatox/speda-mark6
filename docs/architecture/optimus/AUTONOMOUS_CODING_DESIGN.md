# Optimus: an autonomous coding workflow

Status: design, 2026-12-08. Replaces the cloud-environment publish/review flow
([cloud_projects.py](../../../app/services/cloud_projects.py),
[cloud_github.py](../../../app/services/cloud_github.py)) as Optimus's way of working
on repositories. Reuses the FORGE Cell, the hardened host-side git code in
[forge/tools/gitpush.py](../../../forge/tools/gitpush.py), the `forge_reviewer` worker and
room events.

## The contract

The owner says *"fix the failed deploy in speda-mark6"* or *"add X to repo Y"*, once.
Optimus then does what a senior engineer with commit access would do. No other persona
is involved, and the owner does not paste context or click through review screens between steps:

1. sync the latest default branch,
2. read the CI run and its job logs,
3. reproduce locally, fix, run the repo's own checks,
4. push a branch, open or update **one** PR,
5. watch CI, read failures, fix and push again until it is green or a stated attempt budget runs out,
6. report the result in chat with the PR link, what changed and what was verified.

It keeps working after the chat reply ends and after a backend restart. It stops only
when it is done, the owner stops it, or it is **blocked**. Blocked means a specific question, shown in chat
with the evidence. "Unknown outcome" is not a resting state.

## 1. Why it does not work today (evidence: chat 2433, 2026-12-07)

The owner asked: *"Optimus Mark VI repo has a failed deploy in github investigate."*
What happened:

| Time | Event |
|---|---|
| 12:28:36 | Optimus decides GitHub access belongs to Orion and invites him |
| 12:29:05 | Orion's `gh` on the server: **HTTP 401, token in `/root/.config/gh/hosts.yml` invalid** |
| 12:29:23 | Orion falls back to anonymous `curl`. Finds the failing step (`backend` → *SQLite and disposable PostgreSQL contracts*). Log download returns **403** (logs need auth) |
| 12:29:35 | Owner: *"optimus has his own gh credential orion is nonneeded"* |
| 12:29:46 | Optimus uses `run_command` (no-secrets sandbox): anonymous `curl`, logs **403** again |
| 12:30:17 | Optimus clones the repo anonymously in the sandbox and runs one test file (passes) |
| 12:31:10 | Optimus runs the full suite with `timeout: 120` |
| 12:33:10 | Sandbox timeout → `remote_effect_unknown` → **the whole run dies**. Status `reconciling` 31 hours later. The owner's second message never got an answer |

Root causes, each verified in code:

| # | Problem | Where |
|---|---|---|
| R1 | **Optimus is told he has no GitHub access.** His character file says `run_command` has "no GitHub credentials" and to hand host/credential work to Orion. Every persona prompt says "for evidence from the live server, ask Orion". The `run_command` description says "Other personas ask Orion" | [optimus.md:35-36](../../../app/profiles/characters/optimus.md), [registry.py:116](../../../app/profiles/registry.py), [sandbox.py:20](../../../app/skills/sandbox.py) |
| R2 | **Four unrelated GitHub credentials, none reachable where Optimus works.** `OPTIMUS_GITHUB_*` (only `start_github_project` and checkpoints), `FORGE_GIT_TOKEN[_OPTIMUS]` (only `git_push`/`open_pr`, which are denied to Autobots), `GITHUB_TOKEN` (fallback), server `gh` (expired). The sandbox has none | [cloud_github.py:14](../../../app/services/cloud_github.py), [gitpush.py:85](../../../forge/tools/gitpush.py), [forge/runtime/\_\_init\_\_.py:126](../../../forge/runtime/__init__.py) |
| R3 | **No pull.** A project is pinned to a published snapshot. "Mark VI" is pinned to `e00c35de` (2026-11-10), **72 commits behind main**. To refresh it you prepare a new environment, review its hash and publish it, by hand | [cloud_projects.py:347](../../../app/services/cloud_projects.py) |
| R4 | **No push to your repos.** The managed flow forks into the Optimus account. Every task becomes a separate branch `speda/<task_id>` with a single commit `Optimus checkpoint …`, and a separate **draft** PR after an owner review of the exact files. The PR cannot be iterated on | [cloud_github.py:69](../../../app/services/cloud_github.py), [cloud_projects.py:393-602](../../../app/services/cloud_projects.py) |
| R5 | **He cannot fix CI.** Any change under `.github/workflows/` is refused at commit time | [cloud_projects.py:559](../../../app/services/cloud_projects.py) |
| R6 | **Autobots get 5 minutes, no network.** The worker runs inside `asyncio.timeout(run_timeout(run))`, and the run deadline is the chat's `limits.run.seconds = 300`. The Cell is `--network none` (no `pip`/`npm`/`uv sync`), each command is capped at 120 s, and there are 30 iterations | [projects.py:629-633](../../../app/services/projects.py), [coordination.py:336](../../../app/services/coordination.py) |
| R7 | **One slow command kills the conversation.** Any `ProviderError`/`TimeoutError` from a tool is re-raised and ends the run. A sandbox timeout without confirmed process cleanup becomes `remote_effect_unknown`. `resume` then refuses while a receipt is unresolved | [orchestrator.py:867](../../../app/core/orchestrator.py), [sandbox.py:61](../../../app/skills/sandbox.py), [coordination.py:1326](../../../app/services/coordination.py) |
| R8 | **`start_github_project` hides itself.** It is offered only if the room contains exactly `['optimus']`, the chat is not bound to a project, credentials are set and budget mode is off. The owner's text must also contain the literal `owner/repo`. "Mark VI repo" never qualifies | [collaboration.py:83-97](../../../app/skills/collaboration.py), [cloud_projects.py:127](../../../app/services/cloud_projects.py) |
| R9 | **Wrong mission context.** `project_status` for "Mark VI" returns the *Operation ULTRON REFORGED* checkpoint as the current objective | workshop checkpoint for project 2 |
| R10 | **Tool noise.** Optimus is offered 67 tools, including `darkweb_search`, `crypto_trace`, `bus_arrivals`, `health_data`, `track_aircraft` and `on_duty_pharmacies`. Domain skills with `restricted_to=None` go to every persona | [integration.py:43](../../../app/integration.py) |
| R11 | **Not a coding model configuration.** The supervisor runs on GLM-5.3 at effort `low`, and the Autobot on GLM-5.3 | run policy in the export |

### 1.1 Live server findings (production, 2026-12-08, read-only inspection)

| # | Finding | Evidence | Effect |
|---|---|---|---|
| L1 | **The Mark VI environment pins a deleted image.** The published `cloud_environment` stores `image: sha256:2099efe2…`, which the weekly `docker-image-prune.timer` (`docker image prune -f`) removed as dangling, and pentester `sha256:c04c969f…` went the same way. The effective role map (config store revision 28) already uses the tagged `forge-cell-optimus:renovated` (`76d8aa73…`, git/python/uv/node/npm/pytest; no gh, no docker) and `forge-cell-scourge:renovated-offline` (`ac0852a2…`), which prune cannot remove. The container's `PROJECT_CELL_IMAGES` env var still shows the dead IDs but is overridden | `docker image inspect`; task error `No such image: sha256:c04c…` | **Autobot tasks in the Mark VI project fail at Cell start** (they use the environment's image). Standalone tasks work. A new environment revision is needed; in the redesign, images are per-repo by tag (§3.1) and never copied into a published record |
| L2 | **The GitHub configuration is rejected by its own validator.** `optimus_github_commit_email` was a personal Gmail address. `CloudGitHub.credentials()` requires `…@users.noreply.github.com` | effective settings in `speda-renovated-app-1` | `credentials()` always raised, so `start_github_project` was never offered and checkpoint/PR publishing could not run. **Fixed 2026-12-08 (A0):** set to `320873695+optimus-mk3@users.noreply.github.com`, config revision 29; `credentials()` and `identity()` verified after restart |
| L3 | **The token works and already has push access.** `optimus-mk3` authenticates and is a collaborator with `push` on `spedatox/speda-mark6`, `spedatox/forge` and `spedatox/onyx`. It can read Actions logs (302 to the log archive). The code still forks instead of pushing (R4), and no tool exposes the token for reading CI (R2) | GitHub API with the configured token | The access the owner believes Optimus has is real; only the software is missing |
| L4 | **The token expires 2026-12-10 14:38 UTC** and is a classic PAT with nearly every scope (`delete_repo`, `admin:org`, `admin:enterprise`, `admin:repo_hook`, `codespace`, …) | `github-authentication-token-expiration`, `X-OAuth-Scopes` | Optimus loses GitHub in two days. The scope is far beyond need, which strengthens the case for a GitHub App (§3.3) |
| L5 | **The sandbox contract guarantees R7.** `/srv/server.py` uses `subprocess.run(shell=True, timeout=…)`. On timeout it kills only the shell, never the process group, and never returns `process_tree_stopped`. The backend treats every timeout as `remote_effect_unknown`, which ends the run. PID 1 is the server (no init), so zombies (`git`, `python3`, `bash`) pile up. `/workspace` is one shared folder holding every persona's files and Optimus's clones | `docker exec speda-sandbox-1` | **Any** `run_command` timeout kills the conversation, for every persona |
| L6 | **16% of all chat runs end in `reconciling`**: 157 of 973 since 2026-11-03 (Optimus 10/39). Top stop codes: `outcome_unknown` capacity 20, provider `http_401` 18, `global_concurrency` 13, worker `not_found` 9, `http_429` 9 | `coord_runs`, `coord_events` | A system-wide reliability problem beyond Optimus. Rooms are not left blocked (`active_run` is clear) |
| L7 | **The designed workflow has never worked end to end.** One `cloud_environment` ever (Mark VI, 2026-11-10), zero checkpoints, zero PRs. Autobot tasks: 2 succeeded, 4 failed (run budget exhausted ×2, SQLite `database is locked`, empty error). Optimus's own tool use: `run_command` 73, `project_read` 36, `project_delegate` 6 | `coord_project_operations`, `coord_project_tasks`, receipts | Optimus has been working around the system through the no-secrets sandbox |
| L8 | **Host capacity is small:** 4 vCPU, 7.8 GiB RAM (≈2.9 GiB free), 72 GB disk free. The app container mounts `/var/run/docker.sock` read-write | `nproc`, `free`, `docker inspect` | The runner gets 1 concurrent job by default (2 at most), with Cell limits around 2 GiB. Reproducing speda-mark6's Docker-based CI contracts locally needs a lighter path or a larger host |
| L9 | **World-readable secret backups.** `/opt/speda/.env.bak-scourge-2026-09-09` and `/opt/speda/.env.pre-typofix.20260727T090840` are mode 644 and contain provider API keys and Telegram bot tokens (key names checked only) | `ls -la`, key names | Not an Optimus issue. **Fixed 2026-12-08 (A0):** both, plus `/opt/speda/spark.env` (also 644), set to `600`; Orion Spark runs as root and is unaffected |

R1–R8 are structural. The existing safety work is sound (tokens out of the Cell,
hardened host-side git, receipts for side effects). The problem is that it was built
around **"every change is a reviewed artifact publication"**, which leaves no room for
the actual engineering loop.

## 2. Design principles

1. **Git is the source of truth and the checkpoint.** Work lives on a real branch in a real
   clone. A WIP commit pushed to the work branch is the crash-safe checkpoint. No parallel
   artifact/snapshot/revision-hash system.
2. **The job is not the chat.** A coding job is a durable record with its own budget, lease and
   lifetime. The chat starts, steers, watches and stops it. A chat deadline never kills a job.
3. **One identity, host-side.** Optimus has one GitHub identity. Its token is minted and used only
   by host-side tools. Code the model writes or runs never sees it.
4. **Policy per repository, not per action.** What Optimus may do (push to main, merge, edit
   workflows) is set once per repo by trust tier. It is not re-approved through UI hashes on every task.
5. **Errors are observations.** A timeout, a non-zero exit or a failed push goes back to the model as a
   tool result. Only infrastructure loss pauses a job, and the pause has a stated reason and a resume path.
6. **Verify with the repo's own checks, then with CI.** Done means green CI on the pushed commit plus an
   independent review of the final diff, not a worker report.

## 3. Architecture

```
 Owner (Heartbreaker / Striker / SPEDA GO / Telegram)
        │  "fix the failing deploy in speda-mark6"
        ▼
 Optimus (chat persona, supervisor)          GitHub webhooks ─► n8n ─► POST /trigger/optimus
   tools: coding_job_start/status/steer/stop,                              │
          repo_read, gh_read, repo_list                                    │
        │                                                                  │
        ▼                                                                  ▼
 ┌────────────────────────── CodingJob (Postgres) ───────────────────────────┐
 │ id · repo · goal · acceptance · branch · state · budget · lease · attempts │
 └───────────────────────────────┬───────────────────────────────────────────┘
                                 │ claimed by (SKIP LOCKED + heartbeat lease)
                                 ▼
 optimus-runner (separate service, N workers)
   ├─ RepoCache: bare mirror per repo  ──► git worktree per job (host-side)
   ├─ Credential broker (GitHub App installation token, per repo, ~1 h)
   ├─ Host-side tools: repo_sync, repo_push, gh_read (runs/logs/checks/PRs), pr_upsert, ci_wait
   ├─ Agent loop (Autobot coder, profile-allocated model, high effort)
   └─ FORGE Cell (docker) ── worktree mounted rw, package caches mounted,
                             egress through allowlist proxy, no secrets
                             tools: read/edit/grep/glob, shell (long + background), local git
```

### 3.1 Repository registry: `coding_repos`

| Field | Meaning |
|---|---|
| `full_name`, `github_id` | Identity, verified against the API on registration |
| `tier` | `external` · `owned` · `trusted` (§4) |
| `default_branch` | Read from GitHub; refreshed on sync |
| `setup`, `check` | Argv lists the job runs before and after changes (`uv sync`, `pytest -q`, `npm test`…). Detected on first job and proposed to the owner; editable |
| `image` | Cell image (per-repo override of `project_cell_images`) |
| `egress` | Extra allowed hosts beyond the default package registries |
| `docker` | Whether the Cell may get a sibling Docker daemon (needed for speda-mark6's own CI contracts), `trusted` tier only |

Registration happens in chat ("Optimus, you work on spedatox/speda-mark6"). The owner confirms
once. The registry replaces `cloud_environment` operations and project pinning.

### 3.2 Workspace: mirror + worktree, always current

- `RepoCache` keeps one bare mirror per repo under the state root. Every job starts with an
  authenticated `git fetch --prune` (host-side, broker token, `_HARDEN` flags from `gitpush.py`).
- The job gets `git worktree add <jobdir> -b optimus/<slug> origin/<default>`. If it resumes an
  existing PR branch, it checks that branch out instead.
- The worktree is mounted into the Cell. Local git (status, diff, add, commit, rebase) runs **inside**
  the Cell with no credential. Push and fetch go through host-side tools that re-validate the remote
  URL and refuse `insteadOf`, credential helpers and hooks, exactly as `gitpush.py` does today.
- Package caches (`uv`, `pip`, `npm`, `gradle`) are per-repo named volumes, so a second job installs in
  seconds.

This removes snapshots, `source_revision` checks, `baseline/` copies and the
"prepare → review hash → publish" cycle (R3).

### 3.3 Credentials: one broker

- **GitHub App "Optimus"** installed on the owner's account, with access only to selected repos.
  Permissions: contents rw, pull requests rw, actions read, checks read, issues rw, workflows rw (for
  `owned`/`trusted` repos). The app private key lives in `.env`. The broker mints an installation token
  per call (cached ≤ 50 min). Commits are attributed to `optimus[bot]`, which gives a clean audit trail and
  no personal PAT to rotate.
- A fine-grained PAT stays a supported fallback (`OPTIMUS_GITHUB_TOKEN`), for accounts that do not want an App.
- `OPTIMUS_GITHUB_ACCOUNT`, `OPTIMUS_GITHUB_WORKSPACE_TOKEN`, `FORGE_GIT_TOKEN[_OPTIMUS]` and the
  `GITHUB_TOKEN` fallback are folded into this broker and deprecated (R2).
- The server's `gh` login belongs to Orion's host maintenance. Optimus never depends on it.

### 3.4 The job: `coding_jobs`

```
queued ─► preparing ─► working ─► verifying ─► publishing ─► awaiting_ci ─┬─► done
   ▲          │            ▲          │             │              │       ├─► failed (budget/attempts exhausted, with report)
   │          └────────────┴──────────┴─────────────┴──────────────┘       └─► blocked (needs owner: question + evidence)
   └──────────────────────────── steer / resume ◄─────────────────────────────── stopped (owner)
```

- **Budget per job**, not per chat: wall-clock (default 2 h), tokens, money, CI attempts (default 3).
  Each has its own config key in `config.py` and a documented default (no literals in code).
- **Lease + heartbeat** (30 s). If a runner dies, another runner reclaims the job after lease expiry. It
  resumes from the last pushed WIP commit and the job's event log. Nothing that was confirmed is replayed. A push
  is idempotent by commit SHA. A PR is found again by head branch before creating a new one.
- **Steering**: chat messages to a running job are appended to its inbox (the existing `TaskInbox`
  pattern) and read at the next loop boundary.
- **Progress**: every phase change, command summary, push, PR and CI result is emitted as a room event,
  so the chat shows a live timeline without polling. When the job ends, Optimus posts the final report in
  the chat that started it (`output_mode` `respond` if the owner is there, `push` otherwise).

### 3.5 The agent loop inside a job

One Autobot coder runs the loop. It is the existing FORGE agent loop with these changes:

| Tool | Side | Change from today |
|---|---|---|
| `read_file`, `edit_file`, `write_file`, `grep`, `glob`, graph tools | Cell | unchanged |
| `shell` | Cell | Timeout up to 30 min. `background: true` returns a handle, and `shell_output(handle)` polls it. A timeout kills the process group and **returns** `{timed_out: true, output}` |
| `git` (local) | Cell | status, diff, log, add, commit, rebase, stash. No remote subcommands |
| `repo_sync` | host | fetch + report how far behind; optional rebase onto default |
| `repo_push` | host | push the job branch (`--force-with-lease` on the job's own branch only) |
| `gh_read` | host | workflow runs, jobs, **job logs (tail/grep)**, check runs, PR state, review comments, issues |
| `pr_upsert` | host | create the PR for the job branch, or update its title and body. One PR per job, marked ready when checks pass |
| `ci_wait` | host | wait for check suites on a SHA (bounded, inside the job budget), return conclusions and failing-job log tails |
| `ask_owner` | host | moves the job to `blocked` with a question. The chat shows it and the answer resumes the job |

The default loop the coder prompt encodes:
`repo_sync → read goal/CI evidence → setup → reproduce → change → check → commit → repo_push → pr_upsert → ci_wait → (fail: read logs, fix, repeat) → forge_reviewer on final diff → done`.

The reviewer is the existing read-only `forge_reviewer` on the PR diff, on a different model from the
coder. Blocking review findings send the job back to `working`. This replaces the per-artifact owner
review hash.

### 3.6 Cell policy

- `--network` through an **egress proxy** with an allowlist: package registries (PyPI, npm, Maven,
  Gradle, crates), `github.com`/`codeload` for **unauthenticated** reads, plus per-repo `egress`.
  Everything else is denied and logged. The threat the current `--network none` addresses is token
  theft. With no token in the Cell, the proxy covers the remaining exfiltration surface without
  blocking `uv sync` (R6).
- Resource limits per job (CPU, memory, disk, PIDs). Worktree and caches are the only writable mounts.
- `docker: true` (trusted repos only) gives the Cell a sibling daemon through a rootless Docker or Sysbox
  runtime, never the host socket. speda-mark6's CI runs its contracts in Docker, so reproducing that
  failure needs it.

## 4. Publish policy by tier

| Action | `external` | `owned` (default for your repos) | `trusted` |
|---|---|---|---|
| Work branch | fork `optimus/<slug>` | `optimus/<slug>` in the repo | same |
| Push to work branch | ✓ (fork) | ✓ | ✓ |
| Open/update PR | ✓ | ✓ | ✓ |
| Edit `.github/workflows/` | ✗ | ✓ on branch (the PR is the gate) | ✓ |
| Merge own PR | ✗ | ✗, owner merges | ✓ when CI green + reviewer passes |
| Push directly to default branch | ✗ | ✗ | only for jobs the owner marked `direct` |
| Force-push default, delete others' branches, change repo settings/secrets | ✗ | ✗ | ✗ |

Each tier transition is an explicit owner act in chat, recorded with `record_decision`. The rules
are enforced in the host-side tools, not in prompts.

## 5. Chat surface and persona

- **Optimus's tools** shrink to engineering: `coding_job_start`, `coding_job_status`,
  `coding_job_steer`, `coding_job_stop`, `repo_list`, `repo_register`, `repo_read`
  (read-only, from the mirror at any ref, no job needed), `gh_read`, plus memory, collaborate,
  `record_decision` and `tool_search`. Domain skills get explicit `restricted_to` sets (R10).
  Each new tool description follows Rule 11.
- **Character file** loses the "no credentials / ask Orion" guidance (R1). New guidance: *you own
  GitHub access for registered repos; for anything that changes a repo, start a coding job; answer
  read-only questions directly with `repo_read` and `gh_read`; Orion is for the live server only.*
  `server_evidence` in `registry.py` gets a scope: live-server state, not GitHub.
- **`start_github_project`** is replaced by `coding_job_start`. It works in any Optimus chat, with
  or without others in the room, accepts a repo name the registry can resolve ("speda-mark6",
  "Mark VI repo"), and asks only if the name is ambiguous (R8).
- **Project chats** bind to a `coding_repos` row instead of a pinned environment. Their stale
  workshop checkpoint is ignored; job state comes from `coding_jobs` (R9).
- **Model policy** (in `app/profiles/`, nowhere else): supervisor and coder on the strongest
  available coding model at `high` effort; reviewer on a different strong model; low-effort or flash
  models only for classification (R11).

## 6. Triggers without a scheduler

The backend still never schedules (CLAUDE.md). Repo events reach Optimus through n8n:

- GitHub webhook `workflow_run.completed` with `conclusion=failure` on a default branch → n8n →
  `POST /trigger/optimus` `{"type":"ci_failure","repo":…,"run_id":…,"output_mode":"push"}` →
  a `coding_job` with goal "make CI green", gated by a per-repo `auto_fix_ci` flag.
- Issue labelled `optimus` → job with the issue as goal.
- PR review comment on an Optimus PR → steer message to that PR's job, or a new job if it ended.

`ci_wait` inside a running job is bounded waiting within that job's budget, not scheduling.

## 7. Failure semantics (also fixes R7 for every persona)

- Tool timeouts and non-zero exits are **results**. `run_command` returns `{timed_out, output}`
  after the sandbox kills the process group. The sandbox `/exec` must kill the group and report
  `process_tree_stopped: true`. Only a sandbox that cannot confirm cleanup produces an unknown
  receipt.
- An unknown outcome of an **idempotent or scratch** tool (sandbox command, read API) becomes an
  `is_error` tool result, and the turn continues. Ending the run is reserved for tools with external
  side effects whose outcome is unknown (payments, messages, pushes without a SHA check).
- A run in `reconciling` with only scratch receipts is resolved automatically, so the next owner
  message is never swallowed.
- Jobs: an infrastructure failure → `blocked` with reason and a one-click resume. A crash → lease
  expiry → another runner resumes.

## 8. Observability

- Job timeline: phases, each command (argv, exit, duration, output tail), each push SHA, PR URL,
  CI run IDs and conclusions, tokens and cost. All tagged with the job's `request_id`.
- Heartbreaker/Striker "Jobs" panel: running and recent jobs per repo, live log, steer/stop/resume.
- Metrics: jobs by outcome, time to green, CI attempts per job, cost per job, blocked reasons.

## 9. What is removed or retired

| Retire | Replaced by |
|---|---|
| `cloud_environment` prepare/review/publish, `source_revision`, `baseline/` | `coding_repos` + mirror/worktree |
| `cloud_checkpoint` per task, `speda/<task_id>` branches, one-commit-per-task | WIP commits on the job branch |
| `cloud_pr` draft-per-task with owner file-hash review | `pr_upsert`, one PR per job, CI + reviewer gate |
| `start_github_project` and its room/regex gates | `coding_job_start` |
| Autobot bound to chat `run.deadline` | job budget + lease |
| `run_command` as Optimus's engineering surface | Cell `shell` inside jobs; `run_command` stays for scratch computation |

Migration keeps old operations readable. Existing open `cloud_pr`/`cloud_checkpoint` rows are
shown as history; no new ones are created.

## 10. Delivery phases

| Phase | Scope | Unblocks |
|---|---|---|
| **A0, today (ops, no code)** | ✅ Commit email set to the noreply address, app restarted, credential checks verified (L2). ✅ `.env` backups `chmod 600` (L9). Role images were already valid; no change (L1). **Open, owner:** rotate the `optimus-mk3` token before 2026-12-10 14:38 UTC as a fine-grained token limited to the three repos (contents, pull requests, actions read, workflows) (L4). **Open:** prepare a new Mark VI environment revision so its tasks stop using the deleted image (L1), or skip it in favour of Phase C | GitHub config passes validation; `start_github_project` can be offered again |
| **A status (2026-12-08)** | ✅ `run_command`: timeouts, unconfirmed cleanup and lost responses are results; the receipt completes and the turn continues (R7) — [sandbox.py](../../../app/skills/sandbox.py). ✅ optimus.md + `server_evidence` + `run_command` description: GitHub is Optimus's; Orion is the live host only (R1). ✅ Optimus drops 12 unrelated domain areas (R10). ✅ The process-group fix in [packages/sandbox/server.py](../../../packages/sandbox/server.py) is live: `speda-sandbox:process-group-20261209` (the previous image + this `server.py`) with `init: true`, verified to kill a timed-out command's whole tree (L5). Backend deployed with CI run 48170955238. ⏸ Model/effort is the owner's policy setting, not code (R11). ⏸ Auto-settling old `reconciling` runs dropped: they no longer block rooms, and the sandbox change stops new ones from this cause | |
| **A, now (≈1–2 days)** | Sandbox: `start_new_session=True`, `os.killpg` on timeout, return `process_tree_stopped`, run under `tini`, per-run working directory (L5). Rewrite optimus.md and the `server_evidence` scope (R1). Make tool timeouts and scratch unknowns non-fatal, with a sandbox process-group kill (R7). Auto-settle scratch-only `reconciling` runs. `restricted_to` for domain skills (R10). Model/effort in profile (R11). Re-authenticate server `gh` (Orion, owner action). Clear the stale Mark VI checkpoint (R9) | Optimus stops routing to Orion and stops dying mid-investigation |
| **B** | Credential broker (GitHub App + PAT fallback); `gh_read` and `repo_read` tools from a mirror | Read access to CI logs, PRs, any ref, from chat |
| **B status (2026-12-09)** | ✅ [github_access.py](../../../app/services/github_access.py): `GitHubBroker` mints a repository-scoped App installation token (cached until 5 min before expiry) when `OPTIMUS_GITHUB_APP_ID` + `OPTIMUS_GITHUB_APP_PRIVATE_KEY` are set, else uses `OPTIMUS_GITHUB_WORKSPACE_TOKEN`, else reads public repos anonymously; every error is redacted. `RepoMirrors` keeps bare mirrors (heads, tags, `refs/pull/*/head`) under `<project_state_root>/github-mirrors`, fetched at most once a minute per repo, with a minimal env, hooks off and the token only in a credential helper's env. ✅ [github.py](../../../app/skills/github.py): `gh_read` (repos, runs, run, job_log with tail/grep, checks, prs, pr, issues, issue) and `repo_read` (tree, file, grep, log, diff, refs at any ref or `pull/N`), read-only, Optimus only; failures are results. ✅ optimus.md points him at them first. ⏸ The GitHub App itself is an owner action (create it, install on the three repos, set the two keys); until then the PAT is used. `cloud_github`/Forge push still read their own token keys (folded in Phase C) | |
| **C** | `coding_repos`, `coding_jobs`, `optimus-runner` service, mirror/worktree, Cell egress proxy + caches, host tools `repo_sync`/`repo_push`/`pr_upsert` | The edit → test → push → PR loop, detached from chat |
| **C1 status (2026-12-11)** | ✅ `coding_job` tool ([github.py](../../../app/skills/github.py)) works in **any** Optimus chat, project selected or not: `start` resolves owner/name or a bare name the credential reaches, refuses repos without push access, exports the latest commit from the mirror into `<state>/repositories/<owner>/<name>/<sha>` (regular files only) and assigns an Autobot through the existing task machinery (Cell, budget, receipts, steering). ✅ When a round ends, [coding_jobs.py](../../../app/services/coding_jobs.py) commits the worker's folder on top of the job branch **inside the trusted mirror** (hash-object + update-index + commit-tree; git never runs in the worker's folder; links, submodules, `.env*` and excluded dirs carried over unchanged), fast-forwards `optimus/<slug>-<id>` (never forced, never the default branch), and opens or finds one PR (reconciled by head branch). `continue` adds a round on the same branch and PR from any chat; `status` reports rounds, branch and PR. A moved remote branch → `blocked`, not overwritten. Restart recovery republishes a recorded commit, never re-creates it. ✅ `coding_jobs` table, optimus.md and the unbound-room prompt point to it. **C2, open:** detach rounds from the chat run's deadline (lease runner), Cell egress proxy + package caches (Cells are still `--network none`), `coding_repos` per-repo setup/check commands | |
| **C2 status (2026-12-11): the office** | ✅ Every repository gets a **desk** (`office_projects`): one persistent folder `<state>/office/<owner>/<name>`. Rounds work in it in place, so dependencies, build caches and unfinished work stay. A new job rebuilds the tracked files from its base commit and carries everything local-only across (`node_modules`, `.venv`, `.env*`). Unpublished work from the previous line is kept as a commit under `refs/optimus/parked/<job>`. ✅ The desk index (summary, Optimus's own notes, latest job) is in his prompt in every chat, so a project never has to be selected; `coding_job note` keeps it. ✅ **Detached rounds** (`office_rounds`): each round gets a `CoordinationRun` of its own (lease heartbeat, up to 60 min / 80 steps / 600 s commands, metered by the same budget), so it outlives the chat. Its report comes back to the originating room as an automated turn, where Optimus decides to `continue` (at most 20 chained rounds before he asks the owner) or report. Restart recovery confirms the Cell is gone, releases the folder, publishes what finished and reports. ✅ **His own repositories:** `coding_job new` creates a private repository in `OPTIMUS_GITHUB_ORG` through the App, and rounds on his own repositories fast-forward the default branch directly. The owner's repositories keep the branch + PR flow. Commits now honour the folder's `.gitignore`. ⚠️ Office Cells have **open** outbound network (`OPTIMUS_OFFICE_CELL_NETWORK`); no credential is ever in a Cell. **Open:** an allowlisting egress proxy instead of open network; a `ci_wait` loop; a `forge_reviewer` pass before publishing to the owner's repositories. | |
| **D status (2026-12-24): Optimus codes, leads, checks and commits** | Owner decision: small jobs Optimus does himself; bigger ones go to an Autobot he steers and whose work he checks; **only he commits and pushes**. This replaces C1/C2's automatic publishing. ✅ [workbench.py](../../../app/services/workbench.py) + `repo_work` ([workbench.py](../../../app/skills/workbench.py)): read, edit, write, run (a throwaway Cell on the desk folder), diff and commit. A commit is refused until its exact tree has been shown to him. ✅ `coding_job` takes `by: self or autobot`; a finished round leaves the job `open` with the work in the folder; unpublished work follows its job when the folder changes hands. ✅ `coding_job review`: a read-only `forge_reviewer` second opinion on request; advice, not a gate. ✅ `coding_gates`: CI on each pushed commit is watched (restart-safe) and comes back as an automated turn with the failing jobs' logs; at most `OPTIMUS_CI_FIX_ATTEMPTS` failures in a row before the owner is asked. ✅ Fixed on the way: an office round claimed its folder twice and could never start through the real engine; Cells had 1 CPU / 1 GB; `PROJECT_CELL_IMAGES` pinned deleted images; host git ran in a worker's folder for the journal; hands-on turns outlast the chat deadline. ✅ [packages/autobot](../../../packages/autobot/Dockerfile): the coding image (Python, Node, Go, Rust, Java, Postgres, Redis, Chromium). **Open:** an egress proxy instead of open network; starting jobs from a failed run by webhook. |
| **D follow-up (2026-12-30): lessons of his first own fix** | Chat 2651 needed three pull requests for one bug. Now: the desk folder's `.git` is built from the mirror and stands on the job's published commit, rebuilt before a command whenever it moved, so `git status` there agrees with `repo_work diff`. A commit that puts files this job already published back to their base state is refused unless `undo_published` is set. More work on a published job asks for `same_change`, and a merged or closed pull request takes no more commits. `repo_work run` with `background` holds the folder for up to an hour (`coding_gates` kind `command`, restart-safe) and reports to the chat; `output` and `stop` act on it. The step allowance of a coding turn survives a wait. A green CI report names skipped checks, workflows that did not run, the changed files and whether the pull request is merged. `speda-go-check.yml` compiles and tests Android on pull requests. Still open: the Android SDK in the worker image, which needs the owner to accept Google's licences. |
| **D** | `ci_wait` loop, `forge_reviewer` gate, tier policy (§4), webhook triggers via n8n | Autonomous CI-green iteration; auto-fix on CI failure |
| **E** | Jobs panel in clients; retire §9 code paths | One workflow |

## 11. Acceptance test (the done signal)

On a fresh deployment with the Optimus App installed on `spedatox/speda-mark6` (tier `owned`):

1. The owner sends one message in a new Optimus chat: *"the deploy on main failed, fix it"*.
2. Within one minute the chat shows a job started on the current `main` SHA, without Orion.
3. The job reads the failing run's job logs (authenticated), reproduces the failure in the Cell,
   commits a fix, pushes `optimus/<slug>`, opens one PR and waits for CI.
4. If CI fails, the job reads the new logs and pushes another commit to the **same** PR, at most 3 attempts.
5. Restarting the backend and the runner mid-job does not lose the job or duplicate a push or a PR.
6. A 10-minute test command neither times out the conversation nor leaves a run in `reconciling`.
7. The final chat message links the green PR and lists the changes, the local checks and the CI run.
8. The token never appears in a Cell environment, process list, mounted file or log (asserted by test).

All eight. Not seven.
