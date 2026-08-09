# Tomato 2026 App Review

_August 2026. A full review of the codebase — server, desktop client, controller firmware,
CI/CD, and docs — focused on speed, stability, and enhancement ahead of this year's event.
The app is in good shape overall; what follows is everything found, split into what has a
**pull request behind it** and what is **recommended for later**._

This document is the review itself and carries no code. Each finding below was split into
its own focused pull request so they can be taken, deferred or dropped independently.

## TL;DR

- The client's top 2026 TODO bug ("disconnected for long periods, required restart") has a
  clear root cause in the reconnect logic, fixed along with a proper heartbeat.
- Bulk uploads now process in parallel with real retries — previously a transient ffmpeg
  failure **deleted** the asset.
- The api process was busy-looping on an idle redis pubsub; admin changelists ran up to
  1,500 COUNT queries per render; every `config.X` read was a database query. All fixed.
- The repo gains its first tests and CI, compose healthchecks, and daily postgres backups.
- The upgrades (Electron, Svelte, Tailwind/daisyUI) are proposed separately and are the
  ones to weigh against the event calendar — see [Upgrades](#upgrades).

## Where each finding lives

| Area | PR |
| --- | --- |
| Websocket reconnect + heartbeat (the 2026 TODO bug) | Fix client stuck disconnected |
| API pubsub busy-loop + db-change coalescing | Stop api pubsub busy-loop |
| Bulk upload parallelism, retries, md5 indexes | Parallelize bulk asset processing |
| Constance caching, `CONN_MAX_AGE`, admin N+1 | Cache constance reads |
| Five small correctness bugs | Fix small correctness bugs |
| First tests, CI, workflow branch-filter fix | Add a test suite and CI |
| Compose healthchecks, postgres backups | Add compose healthchecks |
| polyfill.io removal, stale versions | Remove polyfill.io from docs |
| Electron 38 → 43 | Upgrade Electron |
| Svelte 4 → 5 | Upgrade Svelte |
| Tailwind 3 → 4, daisyUI 4 → 5 | Upgrade Tailwind and daisyUI |
| Mobile admin dashboard (PWA) | Add a mobile admin dashboard |

## What the pull requests change

### Stability — the disconnect bug (client + server)

`TODO.md` 2026: _"Client user disconnected for long periods of time, and required client to
be restarted to connect. Check websocket."_ Four compounding causes were found:

1. **`connection.js` armed a 15s auth-response timer that called `ws.close()`** — and in
   `reconnecting-websocket`, `close()` permanently disables reconnection
   (`_shouldReconnect = false`; the retrying teardown is `reconnect()`). One slow
   handshake — easy during a long outage — and the client never tried again.
2. **The timer was only cleared on auth success**, never on close/error, so timers from
   failed cycles stacked up and could fire into a later, healthy connection.
3. **No application-level heartbeat.** Browser JS can't see uvicorn's protocol-level pings,
   so a silently dead TCP path (network drop with no RST) left the client looking
   "connected" forever.
4. **nginx's websocket route had no `proxy_read_timeout`**, inheriting the 60s default
   (the recent 180s bump only covered the gunicorn route), so nginx itself severed quiet
   connections.

Fixes: the timer now calls `ws.reconnect()` and is cleared in `onclose`/`onopen`; the server
broadcasts a `ping` every 30s and the client force-reconnects after 95s of silence (gated on
having seen a ping on the current connection, so deploy order is safe in both directions —
no `protocol_version` bump needed); nginx `/api` got explicit 180s timeouts. Also fixed
while in there: a missing `return` after a `login()` early-reject built a second websocket
over a live one, and `onmessage` now catches malformed frames / throwing handlers instead
of leaking unhandled rejections.

### Stability — upload pipeline (server)

`bulk_process_assets` ran every asset **serially on one huey worker thread** via
`process_asset.call_local()`. Worse, `call_local` bypasses the queue, so `task` was `None`
inside `process_asset` — its `retries=3` never applied, and the error handler **deleted the
asset on the first transient failure**. Now the batch enqueues one task per asset: work
spreads across all workers (`cpu*3+1`), each asset gets its 3 retries before deletion, and
the api consumer coalesces the resulting burst of db-change notifications (200ms quiet-gap
drain) into a single re-serialization + broadcast instead of one per asset.

Also: `pre_process_md5sum`/`md5sum` are now indexed (the duplicate-upload check filters on
them — previously sequential scans).

### Speed (server)

- **Redis pubsub busy-loop**: the api consumer called `pubsub.get_message()` with no
  timeout inside `while True` — a non-blocking poll spinning the event loop at 100% duty
  cycle while idle. Now blocks up to 1s per read (messages still deliver immediately).
- **Constance config reads**: every `config.X` access was its own database query — 3–4 per
  admin page for branding alone, and ~25 inside `serialize_for_api()`, which runs on every
  db-change broadcast. `CONSTANCE_DATABASE_CACHE_BACKEND` now routes reads through the
  existing redis cache with write-through invalidation across all three processes.
- **DB connections**: `CONN_MAX_AGE=300` + health checks; previously every request opened a
  fresh postgres connection (and psycopg is installed as the pure-Python binding, which
  makes connection setup comparatively expensive — see recommendations).
- **Admin changelists**: `NumAssetsMixin` ran 3 COUNT queries per row × `list_per_page=500`
  → up to 1,500 queries per rotator/stopset list render. Replaced with three filtered
  `Count()` annotations (equivalence is covered by tests). The `StopsetRotator.__str__`
  per-row COUNT (the in-code TODO) is now a window-function annotation on the inline.
  `list_per_page` dropped to 100.

### Small correctness fixes

- `asyncio.sleep(0.5, 1.5)` in the api's auth-failure path passed `1.5` as the coroutine's
  *result* — the intended random jitter was always exactly 0.5s. Now `random.uniform`.
- Sync modal showed "file undefined of N" (`index` vs `current` key mismatch).
- Asset download: the tmp-file rename wasn't awaited; failures were unhandled rejections.
- `audio.onpause` guard read `doNotPauseStopset`, a property that is never set (real name:
  `doNotPauseStopsetOnPause`) — external pauses (media keys, device removal) never marked
  the stopset paused.
- `setSinkId()` promise dropped; "Tried 5 times" message on a 3-try loop.
- The pgtrigger-removal migration ran postgres-only SQL unconditionally (breaks migrate on
  any other backend, including the test suite's sqlite). Now vendor-guarded; no-op on
  postgres where it's already applied.
- Docs: removed the **polyfill.io** script from mkdocs (that service was compromised and
  shut down in 2024 — worth redeploying docs promptly); README's Django 4.1 / Python 3.9
  references updated to 5.2 / 3.12+.

### New: tests, CI, healthchecks, backups

- **First tests in the repo** (`server/tests/`): websocket auth (success, bad password,
  inactive user, protocol mismatch), `serialize_for_api` payload shape (archived/pending
  exclusion, server-only config keys never sent to clients), and admin count-annotation
  equivalence. They run on sqlite/locmem/MemoryHuey — no postgres, redis, or docker needed:
  `cd server && poetry install --with dev && poetry run pytest`.
- **CI** (`.github/workflows/ci.yml`): eslint (client), flake8 (server), pytest, and
  `makemigrations --check` on every push.
- **A workflow bug worth knowing about independently of any of this**: the push filters
  used `branches: ['*']`, and in GitHub Actions `*` does not match a branch name containing
  a slash. Any branch named `fix/whatever` therefore got **no CI at all**, silently — which
  is exactly what happened to every branch in this review until it was found. Now `'**'`.
- **Compose healthchecks** for db/redis/app/api (observability only — `depends_on` is
  deliberately left in short form to avoid startup-order deadlocks).
- **Daily postgres backups**: `db-backup` service (`prodrigestivill/postgres-backup-local`)
  dumping to `./backups` with 7-day/4-week/3-month retention. There were previously **no
  database backups at all** — see recommendations for taking these offsite and covering
  media.

## Pre-event test checklist

Things that deserve a manual pass on staging before the event, since this environment can't
run the full stack:

1. `docker compose config -q`, then a staging `docker compose up` (new: healthchecks,
   `db-backup` service, nginx template change — nginx re-renders its config on restart).
2. Kill the server for >20s mid-session: client should show disconnected, then reconnect
   and resync when the server returns (previously it could hang forever).
3. Silent-drop test: cut the client's network without closing sockets (pull wifi/ethernet,
   or a firewall rule). Within ~2 minutes the client should log the watchdog reconnect.
4. Bulk upload 50+ files: all should reach READY, spread across workers; the client should
   see one or a few playlist reloads, not 50.
5. OS media-key pause during a stopset: stopset should now show paused.
6. Confirm `./backups/` fills in daily and a dump restores
   (`pg_restore`/`psql < dump`) somewhere disposable.
7. The mobile dashboard on an actual iPhone — layout at 375pt and the home-screen install.

## Upgrades

Proposed as three separate PRs rather than folded into the above, because they're the ones
whose timing is a judgement call rather than a foregone conclusion.

**Electron 38 → 43** is the one that isn't really optional. Electron supports the latest
three majors; at 38 the client ships a Chromium that no longer receives security patches.
The upgrade itself is small — version bumps plus `setPreloads()` → `registerPreloadScript()`
— but Electron majors are where platform-specific breakage hides, so it wants a real smoke
test on all three platforms before it goes near the event.

**Svelte 4 → 5** is a compatibility upgrade only, no runes conversion; Svelte 5 runs Svelte 4
syntax as-is. Blockers were few: `svelte/internal` no longer exists, `new App()` becomes
`mount()`, and — less obviously — Svelte 5's new `$host` rune collides with the `host` store
in `Login.svelte`, and `Sync.svelte`'s `progress` import shadowed the `<progress>` element.
`eslint-plugin-svelte` has to stay on 2.x until ESLint 9 flat config is done separately.

**Tailwind 3 → 4 with daisyUI 4 → 5** is one migration, not two, and it's the risky one —
not because it's large but because its failure mode is silent. daisyUI 5 renamed every CSS
variable *and* changed their value format, so existing rules like
`oklch(var(--pulse-color) / 0.85)` produce invalid colors with no build error. Four such
breakages were found and fixed (the pulse/flash animations, `no-animation`, `tabs-boxed` →
`tabs-box`, `input-bordered`). Verification was done against the compiled CSS — every
daisyUI class in use still resolves, both theme selectors are emitted — but **nobody has
looked at the UI**, and daisyUI 5 restyled spacing, radii and shadows in ways no automated
check catches. Worth holding until there's time to eyeball it properly.

## Post-event recommendations

No pull request behind these — either too risky three weeks before the event or too large
for one PR. Roughly in priority order:

### Client platform (the big one)

- **Security posture**, best done right after the Electron upgrade lands: `contextIsolation:
  true` with a preload + `contextBridge` (the renderer currently imports `fs`/`electron`
  directly — `nodeIntegration: true`, `webSecurity: false`, no CSP, no sandbox). For a
  trusted-content playout app this is tolerable, but it's the standard hardening path and
  each step is mechanical once a preload exists. Move the stored password (currently
  plaintext in localStorage, replayed on reconnect) to Electron's `safeStorage`.
- **eslint 8 (EOL) → 9 flat config.** Needed before `eslint-plugin-svelte` can go to 3.x,
  which is why the Svelte PR pins it at 2.x.
- **Runes conversion** for Svelte, once the compatibility upgrade has settled. `sv migrate
  svelte-5` automates most of it. No deadline; legacy mode is supported.
- Replace two dead dependencies: `download` (deprecated since 2019; used for all asset
  downloads) with a small fetch/got streaming helper — doing so unlocks **parallel asset
  downloads with a concurrency limit** (sync is currently one-file-at-a-time with per-file
  md5 hashing; the dominant cost of first sync) — and `reconnecting-websocket`
  (unmaintained since 2020) with a maintained fork or ~100 vendored lines.
- **Auto-update** (electron-updater + the existing GitHub Releases) would eliminate the
  manual update dance at the station. Requires code signing for macOS, which is its own
  errand (Apple Developer account + notarization) but transforms the update story.

### Server

- **Sentry** (or similar) on server and client. Right now errors live in dozzle and the
  client's log files; `EMAIL_EXCEPTIONS_ENABLED` ships off. The client already has an
  `internal_error` log type that could feed it.
- **psycopg C extension**: install `psycopg[c]` in the Docker image for a meaningful
  serialization speedup on the pure-Python binding currently in use.
- **Transactions**: there are zero `transaction.atomic` blocks in the codebase. The one
  that matters: `import_data_from_zip` interleaves file moves with row creation — a
  mid-import failure leaves moved files + partial rows. Wrap in a transaction and move
  files only after commit.
- `serialize_for_api()` re-serializes the entire dataset and diffs it on every db-change.
  Fine at current scale (hundreds of assets); if the library grows 10x, consider
  versioning or per-entity dirty tracking instead.
- Sequential websocket broadcast: one slow client's `send` delays the rest. Wrap per-
  connection sends in `asyncio.gather` (send errors are already isolated per-connection).
- `refresh_user()` exists but is never called — permission changes don't reach live
  connections until logout. Wire it to user-save notifications.
- `SavedAssetFile.cleanup_unreferenced_files()` walks all of MEDIA_ROOT and unlinks the set
  difference with no locking — racy against in-flight uploads. Consider a grace period
  (skip files younger than an hour).
- `shutdown()` in `api/app.py` awaits cancelled tasks without catching `CancelledError`,
  so clean shutdown raises. Cosmetic, three-line fix.
- Client-log CSV export loads the entire table into memory (`StreamingHttpResponse` +
  `.iterator()` is the fix), and its filename uses `%Y%M%S%H%M%S` — minute/second where
  month/day should be.
- **Redis hardening**: one unconfigured redis now backs cache, sessions, huey's queue and
  pubsub. Set `maxmemory` + `noeviction` (an eviction policy that silently drops huey queue
  keys would be bad), and decide on AOF persistence. Losing it logs out every session and
  drops queued processing tasks.
- **Offsite backups**: the new `./backups` dumps and `./serve/assets` media should leave
  the machine (restic/rclone to object storage is the least-effort path).

### Repo / CI

- **Dependabot or Renovate** (npm, poetry, docker, actions) to replace the manual
  "Bump deps" ritual — 8 of the last 40 commits.
- The preview-release job deletes the release, sleeps 15s, and recreates it — a push
  during that window loses the release. A single-step update action would be atomic.
- Runner labels (`ubuntu-22.04`, `macos-13`, `windows-2022`) are aging; bump when
  convenient. Third-party actions are floating-tag — consider SHA-pinning.
- The client build fetches `electronjs.org/headers/index.json` at build time to derive the
  esbuild target (with a silent fallback) — pin the target instead for reproducibility.

### Controller

Firmware is in good shape (the choppy-fade fix via JLed checks out). One thing to verify
on hardware before touching: the NVM override slices look asymmetric
(`controller/config.py` writes overrides at bytes `[0:6]` but the code-side read slices
`[3:12]`) — if boot- and code-side offsets are intentional, a comment would save the next
reader; if not, it's a latent bug that happens to work today.

### Docs

- `docs/pyproject.toml` still says `python = "^3.9"` while CI builds docs on 3.13; the
  installation guide's example tag is `v0.0.4`; Poetry is installed via `curl | python`
  ignoring the pinned `POETRY_VERSION`. All quick tidies.
- The standing "documentation may not reflect the latest changes" banner could finally
  come down once the above lands.
