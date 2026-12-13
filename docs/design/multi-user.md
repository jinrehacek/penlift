# Multi-user Penlift: design decisions

Steps 0–5 and 7 are complete. We dropped share links and deferred offline reading. Account deletion, retention and deployment automation remain open. See the [product roadmap](../../TODO.md).

Penlift is moving from a single-user tool to a public, non-commercial, open-source service where anyone can sign up and keep their own notes. The single-user mode stays, so anyone can still run it on their own machine without accounts or email.

## Why we replaced the original server

The following describes the starting point before the Django migration.

`src/serve.py` runs on Python's stdlib `ThreadingHTTPServer` with one shared HTTP Basic password. Four things in it break once there are several users:

- Basic auth has one password and no logout, and installed PWA windows handle its prompt poorly.
- `Library.get` checks only that a note's folder exists, so anyone logged in who knows a note id can open that note.
- `/api/settings` (favorite pens) is one file shared by everyone.
- `web/sw.js` caches every page the user opens, `/n/<id>/` included, and keeps them after logout.

Uploaded files also go straight into poppler (`pdftocairo`, `pdftotext`) and pikepdf in the web process. With public signups, strangers control those files.

## Decisions

### Backend

- The web app is Django. django-allauth provides signup, email verification, password reset and MFA. There is no separate identity provider. If one is added later, allauth can offer it as an OIDC login option.
- The database is Postgres when accounts are on and SQLite in single-user mode. Both use the same Django models.
- Email goes out over SMTP, configured through environment variables.
- All note data stays behind a JSON API, so a native app can use it later.

### Sandboxed worker

Everything that parses or renders an uploaded file on the server runs in a separate Python container: thumbnails, `pdftotext` for snapping, `.sdocx` decoding at upload, and export. The editor draws pages itself with PDF.js, from byte ranges of the note's PDF.

- It's an internal HTTP service, not a job queue, because the editor waits on some of its answers, such as snapping, while the user works.
- In Compose it runs as a non-root user on an internal network shared with the web app.
- Where Landlock is available, a task reads only its note folder and runtime files, and writes only to its own directory in the cache.
- Every poppler and pikepdf call runs with time and memory limits.
- Uploads have a size cap, and the unzipped size of an `.sdocx` is checked before it's extracted.

`penlift edit note.sdocx` reads only the user's own files, so it keeps rendering in-process.

### Accounts and quotas

- Signup is open, with email verification and per-IP rate limits. An admin switch closes signups, and self-hosted installs start with signups closed.
- Uploaded originals and ink count toward a per-user quota. The default is 500 MB, and an admin can change it per user in the Django admin. Exports and text lines are cache: they don't count, and a timer purges them.
- Every note has an owner, and every route under `/n/<id>/` and `/api/notes/<id>/` checks it. Settings such as favorite pens become per user.

### Frontend

- The library uses React, Radix and Tailwind. The editor remains plain TypeScript. `noImplicitAny` is on, and lint bans `any`.
- esbuild compiles it in a Docker build stage. `tsc --noEmit` type-checks it in CI. Node is never in the runtime image.
- `web/editor.html` is split into modules. The new pages (signup, login, verify, reset, account and quota) are plain TS forms.

### PWA and offline

The app stays installable. Offline reading can wait until after launch. If studying away from a connection proves useful, start with a read-only copy on one device.

- A user marks a note "keep offline" from the library card menu or the editor. The choice applies to one device.
- The service worker then caches that note's ink, chapter list and PDF, plus the editor's own files and PDF.js.
- Offline, the library shows only the kept notes. Opening one shows a read-only editor.
- When the device is online, the service worker refreshes kept notes whose ink or background has changed.
- The page calls `navigator.storage.persist()` so the browser is less likely to evict the cache. It shows how much space the kept notes use.
- Logout deletes every cache, kept notes included.

### Modes

- `PENLIFT_ACCOUNTS=off` is the default. It runs one implicit user with no login on localhost, and the existing password option on a LAN.
- The first time `PENLIFT_ACCOUNTS=on` starts, the existing `/data/notes` moves to the first admin account.
- `penlift edit note.sdocx` keeps working unchanged.

### Privacy (GDPR)

A public signup service is likely outside GDPR's household exemption, so the hosted instance follows GDPR. This reading comes from Lindqvist (C-101/01) and has not been checked by a lawyer.

- A privacy page lists what Penlift stores (email, notes, uploaded files, IP addresses in logs), why, for how long, and who processes it, such as the SMTP provider and the host.
- Users can export all their data as a zip of their originals, ink and settings.
- Users can delete their account, which deletes their notes and files at once. Backups age out on a fixed retention period that the privacy page states.
- Logs that contain IP addresses have a retention limit.
- No consent banner while Penlift sets only first-party cookies needed for the service: the session, CSRF and an opt-in "remember me". The operator is in Czechia, where § 89(3) of Act 127/2005 Sb. has required opt-in cookie consent since 2022 but exempts storage strictly necessary for a service the user explicitly asked for. WP29 Opinion 4/2012 reads the ePrivacy exemption the same way. Adding analytics or any third-party script brings back the need for consent.
- The Czech supervisory authority is ÚOOÚ. The privacy page names it as the place to complain.

Self-hosters are the controllers for their own instances. Penlift provides the export and deletion features but takes no responsibility for their deployment.

### Deployment

- The app runs behind Caddy on the operator's server. Caddy is set up outside this repo.
- Backups are a nightly `pg_dump` plus restic of `/data` to off-site storage.

### Python packaging

- `pyproject.toml` declares the dependencies and holds the settings for ruff, ty, pytest and the task runner. uv installs everything from `uv.lock`, so the laptop, CI and Docker get identical versions. `requirements.txt` goes away.
- Docker installs through uv too, not Debian's `python3-*` packages. pycairo publishes no Linux wheels (1.29.2 ships only Windows wheels and source), so uv compiles it. A build stage carries the compiler and the cairo headers. The runtime stage copies the finished venv and keeps only the runtime libraries, plus `poppler-utils` from apt.

### Code checks

- Ruff both lints and formats Python, with a 120-character line limit. Only 7 current lines are longer than that, against 69 longer than 100.
- The lint rules are the defaults (`E`, `F`, `W`) plus `I` (import order), `B` (likely bugs), `UP` (modern syntax), `SIM` (simpler code), `S` (security), `DJ` (Django) and `RUF`.
  - `S603` and `S607` are ignored, because calling poppler by name is intentional. The sandboxed worker is the real defense.
  - `S101` (`assert`) is ignored in tests.
  - `UP031` (`%` formatting) is ignored. Rewriting the 22 format strings would only add churn.
- On the original code these rules found 86 issues, and all are now fixed or ignored. The `zip()` calls got `strict=False` or `itertools.pairwise`, which keeps their behavior. All 15 `B023` hits were in `src/render.py`. Each flagged closure runs in the same loop iteration that defines it, so none was a bug, and `B023` is ignored for that file.
- The first formatting pass rewrites 10 files in one commit. That commit goes in `.git-blame-ignore-revs` so `git blame` skips it.
- Biome lints and formats the TypeScript, with `noExplicitAny` set to error.
- ty type-checks Python. If ty can't type Django models when the port starts, switch to mypy with django-stubs.
- pytest runs the tests, including the existing `unittest` ones unchanged. pytest-cov reports coverage, with no minimum yet.
- lefthook runs `ruff format`, `ruff check --fix` and `biome check --write` on staged files before each commit. `stage_fixed: true` re-stages whatever they fix, so the commit goes through already formatted. A file that is only partly staged has to be re-added by hand.
- `uv run poe check` (poethepoet tasks in `pyproject.toml`) runs everything CI runs, locally.

### CI

GitHub Actions runs on every pull request and every push to `main`. Standard runners are free on public repos. The account's Actions budget is set to $0 so nothing can bill by surprise.

- **Jobs:**
  - lint and format checks with ruff and Biome
  - type checks with ty and `tsc`
  - tests with a coverage report in the job summary
  - a Docker build, then a smoke test that starts the container and expects `GET /` to return 200
  - CodeQL for Python and TypeScript
  - a dependency vulnerability audit
- **Dependabot** updates uv, npm, Docker and Actions dependencies.
- **Pinning.** Every third-party Action is pinned to a commit SHA, and the repo setting that requires SHA pinning is on. Dependabot bumps the SHAs.
- **Speed.** A new push cancels the older run on the same branch. Every job has a timeout. Docs-only changes skip the code jobs.
- **Contributor PRs.** Forks trigger only `pull_request`, never `pull_request_target`, so their code runs without secrets and with a read-only token. A first-time contributor's run waits for approval.
- **Later:**
  - worker tests with hostile files: a zip bomb, a huge PDF, a PDF that hangs poppler
  - one or two Playwright tests that draw a stroke, save, reload and check it
- **Merging.** Only the owner can merge. No one else has write access, so contributors fork and open PRs. The existing `main!!` ruleset already requires a PR and blocks force pushes and deleting `main`. It requires no approving review, because GitHub doesn't let you approve your own PR. Requiring one would push every merge through the bypass, and the bypass would skip the checks too. Add review rules when there's a second maintainer. The owner bypass stays for emergencies. The CI jobs become required status checks in that ruleset once they've run once.

### CD

- Every push to `main` publishes `ghcr.io/jinrehacek/penlift:edge`.
- A `v*` tag publishes `:X.Y.Z`, `:X.Y` and `:stable`.
- Images are built for amd64 and arm64, each on its own native runner, and merged into one manifest. Both runner types are free on public repos.
- Each image carries a build provenance attestation.
- On the server, a systemd timer checks `:stable`. When the digest changes, it runs `pg_dump`, then `docker compose pull` and `up -d`. Migrations run when the container starts. The previous image stays on disk for rollback. GitHub has no credentials to the server.
- `compose.yaml` pulls the GHCR image instead of building, so self-hosters get the same images.

## Work to do

Rough order. Each item should leave single-user mode working.

0. **Tooling and CI.** This comes first, so the Django port happens with checks in place.
   - [x] Add `pyproject.toml` and `uv.lock`, and remove `requirements.txt`.
   - [x] Move the Dockerfile to a uv build stage and a slim runtime stage.
   - [x] Configure ruff and fix the 86 findings, checking the `B023` ones by hand. Make the formatting commit and add it to `.git-blame-ignore-revs`.
   - [x] Add lefthook, poethepoet tasks, pytest with pytest-cov, and ty.
   - [x] Add the CI workflow, CodeQL and Dependabot. Pin Actions by SHA and turn on the SHA-pinning setting.
   - [x] Add the image workflow that builds both architectures and publishes the `edge`, version and `stable` tags to GHCR with provenance.
   - [x] Add the required checks to the `main!!` ruleset.
   - [ ] Set the Actions budget to $0 (Settings → Billing → Budgets; the API doesn't expose it for personal accounts).

1. **Django in single-user mode.**
   - [x] Port every route in `src/serve.py` to Django, keeping the URLs, on SQLite with one implicit user. Postgres works through `PENLIFT_DATABASE_URL`, and CI runs the server tests on both.
   - [x] Keep `penlift serve` and `penlift edit` working, and keep the existing password option for LAN use.
   - Waitress serves the app in-process, so `penlift serve` and the Docker image start it the same way.
   - Django's CSRF check is on, and the pages send the token with every write. Before, any website could post to a LAN install, because the browser resends Basic auth on its own.
2. **Sandboxed worker.**
   - [x] Move `pdftocairo`, `pdftotext`, pikepdf, `.sdocx` decoding and export behind an internal HTTP service in its own container.
   - [x] Run it as a non-root user without internet access, with the read and write limits above and per-call time and memory limits.
   - [x] Enforce the upload size cap and check unzipped size before extracting.
3. **Ownership.**
   - [x] Add an owner to every note and an owner check to every note route.
   - [x] Make settings per user.
4. **Accounts.**
   - [x] Add the `PENLIFT_ACCOUNTS` switch, Postgres, django-allauth with email verification and password reset, and SMTP settings.
   - [x] Add per-IP rate limits and the admin switch that closes signups.
   - [x] Move `/data/notes` to the first admin account the first time accounts are turned on.
   - [x] Offer "Continue with Google" when the operator sets up an OAuth client. Google confirms the address, so these signups need no SMTP. Only Google, and only the `openid email` scopes.
   - Email verification and password reset use a code typed into the page, not a link. A link opens the default browser, which on a phone doesn't share cookies with the installed app.
   - `penlift admin EMAIL` creates an admin whose email counts as verified. Signups start closed.
   - With accounts on, deleting a note removes its files at once. Only the operator could reach a trash folder.
5. **Quotas.**
   - [x] Count originals and ink per user, with a 500 MB default that admins can edit.
   - [x] Reject uploads over quota. Ink saves are never refused, since that would lose drawing.
   - [x] Purge exports and page images on a timer. Page images are gone since the editor renders with PDF.js.
6. **Share links.** Dropped from scope.
7. **Frontend.**
   - [x] Add strict TS, Biome, an esbuild Docker build stage, and the `tsc --noEmit` and Biome jobs in CI.
   - [x] Split `web/editor.html` into modules.
   - [x] Build the signup, login, verify, reset, and account and quota pages.
   - [x] Clear the service worker caches on logout.
8. **Offline reading after launch.**
   - [x] Add the "keep offline" toggle to the library card menu and the editor.
   - [x] Make the service worker cache a kept note's ink, chapters, PDF and the editor's files. The page downloads the whole PDF once; the service worker cuts the byte ranges PDF.js asks for out of it.
   - [x] Show only kept notes in the library when offline.
   - [x] Refresh kept notes that changed since they were cached. Opening a kept note refreshes its ink; the library refreshes notes whose ink changed elsewhere and drops ones the server no longer lists.
   - [x] Request persistent storage and show how much space kept notes use (Settings, under "On this device").
9. **GDPR.**
   - [x] Explain stored data on a public privacy page.
   - [ ] Publish operator contact details, service providers and retention periods.
   - [x] Export the user’s notes, files, folders and settings in a ZIP.
   - [x] Add account deletion. The user confirms with their password, or types their email if they log in with Google only. Notes, files, caches, folders, settings and sign-in details go at once; the last admin can't delete themselves.
   - [ ] Set log retention and backup retention.
10. **Deployment.**
   - [x] Update `compose.yaml` to pull the GHCR images and run the web app, the worker and Postgres.
   - [ ] Add the backup job and the server's update timer, which runs `pg_dump` before every update.
   - [x] Document the env vars and a sample Caddy block in the README.
