# Tomato triage & upgrade summary (`ai-triage` branch)

*Prepared 2026-08-20 on behalf of @antiautomation (David Auerbach) for @dtcooper. This branch was
requested as `ai-triage` on `dtcooper/tomato`; see "Where this work lives" for why it currently
sits on the fork.*

## TL;DR

- **`ai-triage`** = `dtcooper/tomato` main (`dbbc72e`) + all **13 open improvement PRs** from the
  fork, merged in dependency order with conflicts resolved, fully validated (lint, tests,
  migrations, client build).
- **`user-submissions-new` is finished**: PR **antiautomation/tomato#16**
  (`user-submissions-finish` → `ai-triage`) preserves all 17 of dtcooper's WIP commits and adds a
  conflict-resolving merge plus 7 commits that complete the feature (real moderation workflow,
  working uploads, admin approve/reject, bug fixes, 14 new tests).
- dtcooper's **9 old feature branches are triaged** below — 7 are safely deletable, 1 is worth
  archiving (`webhid`), 1 was the active WIP now finished.

## Where this work lives (and the one blocker)

This session has **read but not write access to `dtcooper/tomato`** (pushes and API writes both
return 403 "Resource not accessible by integration"), so everything was built on the fork
`antiautomation/tomato` with identical branch names, based on dtcooper's latest main:

| What | Where |
|---|---|
| Integration branch | `antiautomation/tomato` branch **`ai-triage`** (base: dtcooper main `dbbc72e`) |
| Finished submissions feature | PR **antiautomation/tomato#16**, branch `user-submissions-finish` |
| This document | `claude-summary.md` at the root of `ai-triage` |

To transfer once write access to `dtcooper/tomato` exists (grant it to the Claude GitHub App via
claude.ai Settings → Connectors, or push manually):

```sh
git remote add fork https://github.com/antiautomation/tomato.git  # from a dtcooper/tomato clone
git fetch fork ai-triage user-submissions-finish
git push origin fork/ai-triage:refs/heads/ai-triage fork/user-submissions-finish:refs/heads/user-submissions-finish
# then re-open PR #16 on dtcooper/tomato: user-submissions-finish -> ai-triage
```

## 1. The 13 fork PRs, merged into `ai-triage`

All were written against main@`faffd76` (one commit behind dtcooper's main). Merge order was
chosen so fixes land before the big client upgrades. GitHub refuses to retarget the original PRs
to `ai-triage` ("no new commits between base and head" once the base contains them), so they
remain open against the fork's main — **they can all be closed as merged-via-ai-triage** using
this mapping:

| Fork PR | Branch | Merge commit | What it does |
|---|---|---|---|
| #9 | `docs/remove-polyfill-io` | `de77543` | Drop dead polyfill.io from docs, fix stale versions |
| #14 | `docs/2026-review` | `8dbe60a` | REVIEW.md — the 2026 app review |
| #8 | `chore/compose-healthchecks-backups` | `0d4e63e` | Compose healthchecks + daily pg_dump backups |
| #2 | `fix/websocket-reconnect` | `e152179` | Client stuck-disconnected fix + app-level heartbeat + nginx ws timeouts |
| #3 | `fix/api-pubsub-consumer` | `afd0bd4` | Stop redis pubsub busy-loop, coalesce db-change bursts |
| #4 | `perf/bulk-upload-processing` | `0601cbf` | Parallelize bulk asset processing, restore retries, index md5sums |
| #5 | `perf/admin-and-config-queries` | `a187cc0` | Cache constance reads, reuse DB connections, kill per-row admin COUNTs |
| #6 | `fix/small-correctness-bugs` | `7c5df28` | Auth-failure jitter, sync progress, dead pause guard |
| #7 | `chore/tests-and-ci` | `26e9464` | pytest scaffold + CI (client lint, server lint/tests/migration check); fixes workflows not running on `/`-branches |
| #10 | `chore/electron-43` | `adeaba5` | Electron 38 → 43 (security support), forge 7.9 → 7.11 |
| #11 | `chore/svelte-5` | `b84d16c` | Svelte 4 → 5 |
| #12 | `chore/tailwind-4-daisyui-5` | `bebe275` | Tailwind 3 → 4, daisyUI 4 → 5 |
| #13 | `feature/admin-pwa` | `ec4bc74` | Mobile admin dashboard, installable as a PWA |

**Conflicts resolved during integration**: `client/src/Login.svelte` (svelte-5's `$hostUrl` rename
vs tailwind-4's daisyUI-5 class change — kept both) and `client/package-lock.json` (regenerated
with npm for the union of Electron 43 + Svelte 5 + Tailwind 4).

**Validation on `ai-triage`**: `npm run lint` ✅, production esbuild build ✅, `flake8` ✅,
`pytest` 8/8 ✅, `makemigrations --check` ✅.

## 2. `user-submissions-new`, brought to the finish line (PR #16)

**State found**: a substantial WIP — a public audio-submission portal (`/submissions/`, optionally
served bare on `USER_SUBMIT_ALT_DOMAIN_NAME` via a new nginx server block), password-free email
login with a word CAPTCHA, ~20 `USER_SUBMIT_*` constance keys, a content-block system for
station-customizable copy, plus platform bumps (Python 3.14 image, Django 6, Postgres 18, Debian
trixie). The final commit was literally "Commit branch progress".

**What was broken or missing, all fixed in PR #16**:

1. **A real regression**: the `notify_api_local` → `tomato_thread_local` refactor *inverted* the
   send-vs-queue condition in `notify_api_multiple()` — notifications published mid-request
   (defeating coalescing) and **crashed with AttributeError** from background tasks/management
   commands. Restored original semantics + 4 regression tests.
2. `SubmitStatus` choices were placeholders (`todo 0/1/2`) → real workflow **pending review →
   approved / rejected**, plus an `asset` FK from approved submissions to the Asset they produced.
3. The form couldn't upload: `file` missing from `Meta.fields`, template rendered only the name
   field → full form; begin/end air dates enforce `USER_SUBMIT_START/END(_REQUIRED)`.
4. `CreateView` never set `created_by` (every save would have failed) and required no login →
   session gating + `USER_SUBMIT_ACTIVE` respected.
5. The admin was an empty shell → moderation changelist (player, filters, search) with
   **approve** (creates a READY Asset from the processed submission, files it under
   `USER_SUBMIT_DEFAULT_ROTATOR`, links it back, idempotent, name-collision-safe) and **reject**.
6. `FILE_FORM_MUST_LOGIN=True` would have 403'd every submitter's upload (they aren't Django
   users) → gated upload endpoints: staff **or** an active portal email session.
7. Sessions stored a `datetime` (JSON serializer can't) → timestamps; "Test Subject" email
   subject; `dispatch(*kwargs)` typo; unclosed `</footer>`; landing `SUBMISSION`/`SUBMISSIONS`
   mismatch; captcha 500 when `/usr/share/dict/words` is missing (CI/dev) → fallback list.
8. Failed audio processing **deleted** submissions silently → they're now marked rejected with
   the reason, and the portal shows it with the configured admin contact.
9. Removed the parallel `django-tinycontent` experiment (git-pinned dep, only used by a leftover
   demo block) in favor of the developed constance confblock system.

**Merge decisions** (fork upgrades vs the branch's own dep bumps): kept Electron 43 / forge 7.11 /
Tailwind 4 / daisyUI 5 / Svelte 5; adopted the branch's newer minors (axios, dayjs, uuid 13,
wait-on 9, wavesurfer); dropped `autoprefixer` (unneeded under Tailwind 4); kept the
`github:duzda` appimage maker (the npm `26.8.1` one crashes under forge 7.11 — caught by CI);
pyproject = Django 6 / Python ^3.13 platform + the pytest dev-deps; both lockfiles regenerated.

**Validation on the PR**: `pytest` 25/25 (14 new tests), `flake8`, `makemigrations --check`,
client lint + production build all pass locally; CI runs on the PR.

## 3. Old branch triage (dtcooper/tomato)

The huge ahead-counts (674–1211) come from a history rewrite on main — these branches predate it
and cannot be meaningfully rebased. Verified against main@`dbbc72e`:

| Branch | Last commit | Verdict |
|---|---|---|
| `user-submissions-new` | 2026-08 | **Finished in PR #16** — delete after it lands |
| `user-submissions` | 2024-09 | Superseded by the above. Delete. |
| `py313`, `py313-experimental-jit` | 2024-10 | Superseded — main is on 3.13 (PR #16 → 3.14 image). Delete. |
| `appimage-linux` | 2023-09 | Superseded — AppImage maker is in main's forge.config.js. Delete. |
| `import-export` | 2023-10 | Superseded — `admin/views/asset_data.py` import/export is in main. Delete. |
| `embed-python`, `embed-python2` | 2023 | Abandoned embed-Python-in-client experiments. Delete. |
| `ws-api-rewrite` | 2023-11 | Abandoned Postgres-triggers websocket design; main went redis pubsub (now fixed by PR #3). Mine for ideas, then delete. |
| `webhid` | 2024-06 | Dormant but possibly interesting (WebHID + MIDI side-by-side for the hardware controller; main ships only webmidi). Archive the diff before deleting. |

## 4. Follow-ups (issue drafts)

Issues are disabled on the fork and not writable upstream from this session, so these are queued
here — paste them into dtcooper/tomato's tracker:

1. **Submission portal follow-ups**: `USER_SUBMIT_ALLOW_ALTERNATES` config exists but alternates
   upload/approval isn't implemented; submitter notification emails on approve/reject; portal
   docs (config keys, alt-domain DNS/nginx setup, moderation how-to); `<noscript>` notice on the
   create form (uploads need JS, same as admin).
2. **Migrate `reconnecting-websocket` → `partysocket`** — dtcooper's own TODO note asks for this.
   PR #2 already fixed the stuck-disconnected bug and added a heartbeat, so it's no longer urgent,
   but partysocket is the maintained successor with a near-identical API. Touchpoints:
   client websocket store, `client/package.json`, `server/tomato/static/vendor/package.json`.
3. **Old-branch cleanup** per the table above.

## 5. Suggested landing order for dtcooper

1. Push `ai-triage` + `user-submissions-finish` to `dtcooper/tomato` (commands above).
2. Review/merge PR #16 into `ai-triage`.
3. Merge `ai-triage` → `main` when satisfied (it's a fast-forward-able merge; CI is green on the
   fork for every step).
4. Close fork PRs #2–#14 as integrated; delete the superseded branches from the triage table.
