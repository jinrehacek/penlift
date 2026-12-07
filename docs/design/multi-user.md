# Multi-user Penlift: design decisions

Status: agreed 2026-12-07, not started.

Penlift is moving from a single-user tool to a public, non-commercial, open-source service where anyone can sign up and keep their own notes. The single-user mode stays, so anyone can still run it on their own machine without accounts or email.

## Why the current server can't stay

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

Everything that parses or renders an uploaded file runs in a separate Python container: page images, thumbnails, `pdftotext` for snapping, `.sdocx` decoding at upload, and export.

- It's an internal HTTP service, not a job queue, because the editor requests page images while the user scrolls.
- It has no network access and doesn't run as root.
- It reads only the requesting user's note folder and writes only to its cache.
- Every poppler and pikepdf call runs with time and memory limits.
- Uploads have a size cap, and the unzipped size of an `.sdocx` is checked before it's extracted.

`penlift edit note.sdocx` reads only the user's own files, so it keeps rendering in-process.

### Accounts, quotas and sharing

- Signup is open, with email verification and per-IP rate limits. An admin switch closes signups, and self-hosted installs start with signups closed.
- Uploaded originals and ink count toward a per-user quota. The default is 500 MB, and an admin can change it per user in the Django admin. Exports and page images are cache: they don't count, and a timer purges them.
- Every note has an owner, and every route under `/n/<id>/` and `/api/notes/<id>/` checks it. Settings such as favorite pens become per user.
- Read-only share links open the editor with the tools disabled and offer a PDF download. A link is a secret URL that its owner can revoke. Links don't expire unless the owner sets an expiry.

### Frontend

- The frontend is strict TypeScript with no framework. `noImplicitAny` is on, and lint bans `any`.
- esbuild compiles it in a Docker build stage. `tsc --noEmit` type-checks it in CI. Node is never in the runtime image.
- `web/editor.html` is split into modules. The new pages (signup, login, verify, reset, account and quota, share view) are plain TS forms.

### PWA and offline

The app stays installable, and offline reading ships at launch. Offline editing is out of scope. It would mean rendering PDFs in the browser, moving the snapping code to the client, and resolving conflicts between devices. Revisit it only if users ask to edit without a connection.

Writing happens in Samsung Notes, which works offline, so Penlift only needs to cover reading. The case that matters is studying your notes on a train.

- A user marks a note "keep offline" from the library card menu or the editor. The choice applies to one device.
- The service worker then caches that note's ink, chapter list and page images at a single resolution, plus the editor's own files.
- Offline, the library shows only the kept notes. Opening one shows the read-only editor view that share links use.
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

## Work to do

Rough order. Each item should leave single-user mode working.

1. **Django in single-user mode.**
   - [ ] Port every route in `src/serve.py` to Django, keeping the URLs, on SQLite with one implicit user.
   - [ ] Keep `penlift serve` and `penlift edit` working, and keep the existing password option for LAN use.
2. **Sandboxed worker.**
   - [ ] Move `pdftocairo`, `pdftotext`, pikepdf, `.sdocx` decoding and export behind an internal HTTP service in its own container.
   - [ ] Give it no network access, a non-root user, the read and write limits above, and per-call time and memory limits.
   - [ ] Enforce the upload size cap and check unzipped size before extracting.
3. **Ownership.**
   - [ ] Add an owner to every note and an owner check to every note route.
   - [ ] Make settings per user.
4. **Accounts.**
   - [ ] Add the `PENLIFT_ACCOUNTS` switch, Postgres, django-allauth with email verification and password reset, and SMTP settings.
   - [ ] Add per-IP rate limits and the admin switch that closes signups.
   - [ ] Move `/data/notes` to the first admin account the first time accounts are turned on.
5. **Quotas.**
   - [ ] Count originals and ink per user, with a 500 MB default that admins can edit.
   - [ ] Reject uploads over quota.
   - [ ] Purge exports and page images on a timer.
6. **Share links.**
   - [ ] Add revocable secret links with optional expiry.
   - [ ] The links open a read-only editor view with a PDF download.
7. **Frontend.**
   - [ ] Add strict TS, an esbuild Docker build stage, `tsc --noEmit` and an `any` lint rule in CI.
   - [ ] Split `web/editor.html` into modules.
   - [ ] Build the signup, login, verify, reset, account and quota, and share-view pages.
   - [ ] Clear the service worker caches on logout.
8. **Offline reading.** This builds on the read-only view from step 6.
   - [ ] Add the "keep offline" toggle to the library card menu and the editor.
   - [ ] Make the service worker cache a kept note's ink, chapters, page images and the editor's files.
   - [ ] Show only kept notes in the library when offline.
   - [ ] Refresh kept notes that changed since they were cached.
   - [ ] Request persistent storage and show how much space kept notes use.
9. **GDPR.**
   - [ ] Add the privacy page.
   - [ ] Add data export.
   - [ ] Add account deletion.
   - [ ] Set log retention and backup retention.
10. **Deployment.**
   - [ ] Update `compose.yaml` to run the web app, the worker and Postgres.
   - [ ] Add the backup job.
   - [ ] Document the env vars and a sample Caddy block in the README.
