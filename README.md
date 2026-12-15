# Penlift

Lift your handwriting out of Samsung Notes: export `.sdocx` files to clean PDFs, and edit the ink before exporting.

Samsung Notes puts highlighter ink over the text in its PDF export. Penlift puts it under the text and exports pen ink as vectors, so handwriting stays sharp at any zoom.

[![Penlift editor showing handwritten notes on dot-grid paper](docs/screenshots/editor-handwritten.png)](docs/screenshots/editor-handwritten.png)

## Samsung Notes comparisons

### Fountain pen at 597% zoom

The left panel is a screenshot taken in the Samsung Notes app at 597% zoom. The right panel shows the Penlift PDF at the same scale. Compare the thick downstrokes and thin tips in *metrika*.

[![Fountain pen strokes in a Samsung Notes app screenshot and a Penlift PDF](docs/screenshots/stroke-comparison.png)](docs/screenshots/stroke-comparison.png)

### Highlighters in exported PDFs

Penlift keeps each imported marker's opacity and puts the color beneath the original PDF text.

[![The same highlighted textbook passage in Samsung Notes and Penlift PDFs](docs/screenshots/highlight-comparison.png)](docs/screenshots/highlight-comparison.png)

## Library

```sh
penlift serve                          # http://127.0.0.1:8765, notes kept in ~/.local/share/penlift
```

Drop `.sdocx` exports (or any PDF) onto the page to add them. Handwritten notes without a PDF work too: their pages get Samsung's paper color and dot or line template. Each note opens in the editor; the card menu exports, renames, moves or deletes it.

Folders hold notes and other folders. Drop a whole folder of `.sdocx` and PDF files, or pick one under Upload → Folder, and the library recreates its folders with the notes inside, skipping other files. A dropped folder whose name matches one already in the open folder adds to it. Drag a card onto a folder or onto the path above the cards to move it. Deleting a folder moves what it held up one level.

New notes can be made from pages of others, and the originals stay as they were. Ink, images and bookmarks come along:

- **Join.** Select notes with the circle on each card (or Ctrl+click), in the order you want, then press Join. Each note's bookmarks nest under one named after it.
- **New note from pages.** The card menu takes a page list such as `1-3, 7, 10-` and copies those pages into a new note.
- **Split by chapters.** The card menu copies each chapter into its own note, in a new folder named after the note. It uses the outermost bookmark level with more than one chapter.

It is a PWA: on `localhost` or over HTTPS, Chrome and Edge offer "Install app", which opens it in its own window.

### Self-hosting with Docker

`compose.yaml` runs Penlift with accounts: the web app, the sandboxed worker and Postgres. Create a `.env` file next to it with at least a database password, then start it:

```sh
echo "POSTGRES_PASSWORD=$(openssl rand -hex 24)" > .env
docker compose up -d
docker compose exec web ./penlift admin you@example.com   # asks for a password
```

The web port listens on `127.0.0.1:8765` only. Put an HTTPS reverse proxy in front of it, such as Caddy or `tailscale serve`. Session cookies are HTTPS-only while accounts are on.

Signups start closed. Open them in the admin at `/admin/` under "Server settings", and change a user's storage quota (500 MB by default) on their page there. New users confirm their email with a code that Penlift mails them. Without `PENLIFT_SMTP_URL` the mail goes to the log instead (`docker compose logs web`), which is enough for a server only you use.

#### Continue with Google

People can also sign up and log in with their Google account. Google confirms their address, so they don't need an emailed code, and the server doesn't need SMTP for them. New Google accounts follow the same signup switch as email signups.

1. In the [Google Cloud console](https://console.cloud.google.com/auth/clients), create a project, then an OAuth client of type "Web application".
2. Add the authorized redirect URI `https://YOUR-HOST/accounts/google/login/callback/`, with the port if the address has one.
3. Under "Audience", set the app to "In production". In "Testing", only the test users listed there can log in. Penlift asks only for the email address, so Google doesn't need to review the app.
4. Put the client ID and secret in `.env` as `PENLIFT_GOOGLE_CLIENT_ID` and `PENLIFT_GOOGLE_CLIENT_SECRET`, and run `docker compose up -d`.

Someone who already has an account with the same address is logged into that account. If they never confirmed the address, Penlift deletes the account's password first, so whoever typed in the address can't log in to it.

The first admin takes over the notes that were already in `./data` from single-user mode.

A Caddy site block for the server:

```caddy
notes.example.com {
	reverse_proxy 127.0.0.1:8765
}
```

| Variable | Effect |
|---|---|
| `POSTGRES_PASSWORD` | Database password. Compose refuses to start without it. |
| `PENLIFT_ACCOUNTS` | `on` (Compose's default) for signup and login, `off` for one user without a login |
| `PENLIFT_SMTP_URL` | `smtp://user:password@host:587` (STARTTLS) or `smtps://user:password@host:465`. Without it, mail goes to the log. |
| `PENLIFT_GOOGLE_CLIENT_ID`, `PENLIFT_GOOGLE_CLIENT_SECRET` | A Google OAuth client. Adds "Continue with Google" to the login and signup pages. |
| `PENLIFT_EMAIL_FROM` | Sender of account mail, for example `Penlift <penlift@example.com>` |
| `PENLIFT_ALLOWED_HOSTS` | Comma-separated host names to answer to. Default: any. |
| `PENLIFT_SECURE_COOKIES` | `off` to allow logins over plain HTTP. Default: `on` when accounts are on. |
| `PENLIFT_CACHE_HOURS` | How long an unused export or text-line file stays in the cache, 72 by default |
| `PENLIFT_IMAGE` | The image to run. Default `ghcr.io/jinrehacek/penlift:edge`, built from `main`. Tagged releases publish `:stable`. To run your own build: `docker build -t penlift:local .` and `PENLIFT_IMAGE=penlift:local`. |
| `PENLIFT_DATA_DIR` | Notes folder on the host, `./data` by default |
| `PENLIFT_PORT` | Host port on 127.0.0.1, 8765 by default |

#### Moving a library from `penlift serve`

A library from `penlift serve` keeps its notes and a SQLite database in one folder (`~/.local/share/penlift` by default). To move it into the compose setup, copy the folder to `PENLIFT_DATA_DIR`, start Postgres, and copy the database into it before the first start:

```sh
cp -a ~/.local/share/penlift/. ./data/
docker compose up -d db
docker compose run --rm web ./penlift move-db /data/penlift.sqlite3
docker compose up -d
```

`move-db` copies users, notes and who owns them, folders, settings, quotas and the server settings, then checks the counts. It refuses a database that already has users or notes. Logins don't move, so everyone logs in again. If the old library had no accounts, its notes belong to the first admin you create.

#### Without accounts

`penlift serve`, or a single container, runs one user with no login:

```sh
docker run -p 8765:8765 -v ./data:/data -e PENLIFT_PASSWORD=... ghcr.io/jinrehacek/penlift:edge
```

Set `PENLIFT_PASSWORD` and the server asks for it (HTTP Basic auth, any user name). Without a password, anyone who can reach the port can read and change your notes. Put it behind HTTPS before exposing it beyond your network, since Basic auth sends the password with every request. Deleted notes move to `trash/` in the library folder. With accounts on, deleting a note removes its files at once.

| Variable | Effect |
|---|---|
| `PENLIFT_PASSWORD` | require this password (ignored when accounts are on) |
| `PENLIFT_TRUSTED_PROXY` | the reverse proxy's address, or `*` when only the proxy can reach the port. Required behind an HTTPS proxy: without it the server sees plain HTTP and refuses the browser's saves as cross-site. |
| `PENLIFT_DATABASE_URL` | `postgres://user:password@host:5432/name`. Without it, SQLite in the data folder. |
| `PENLIFT_SECRET_KEY` | signs cookies. Without it, a key is generated once into the data folder. |

The server is Django under waitress. It keeps `penlift.sqlite3` and `secret_key` next to the notes and updates the database schema itself at startup.

Compose runs the web app and worker from the same image. The worker runs as UID 10001, mounts only `./data/notes` read-only, and listens on an internal network shared with the web app. Only the web app publishes a port. Both services mount the `cache` volume. Existing note folders and files must be readable by the worker.

`penlift serve` and a single `docker run` start worker subprocesses locally by default. Give `docker run` a volume at `/data` to keep notes across container replacements. To run a separate worker, start `penlift worker --data DIR` and point the web app at it with `PENLIFT_WORKER_URL`. Both processes need access to the same notes and cache.

| Variable | Effect |
|---|---|
| `PENLIFT_WORKER_URL` | Internal worker URL, `http://worker:8766` in Compose. Unset for local subprocesses. |
| `PENLIFT_WORKER_TOKEN` | Optional shared secret. Set the same value on both services. Compose reads it from the shell environment or `.env`. |
| `PENLIFT_CACHE` | Cache directory. Defaults to `penlift-cache-<uid>` under the system temp directory. |
| `PENLIFT_WORKER_MEMORY_BYTES` | Address space per task, 2 GiB by default. |
| `PENLIFT_WORKER_CPU_SECONDS` | CPU time per process, 60 seconds by default. |
| `PENLIFT_WORKER_WALL_SECONDS` | Elapsed time per task, 120 seconds by default. Set it on both services when using HTTP. |
| `PENLIFT_WORKER_THREADS` | Tasks the worker service runs at once, 8 by default to match the web server's threads. |
| `PENLIFT_WORKER_FILE_BYTES` | Maximum size of each file the task writes, 1 GiB by default. |
| `PENLIFT_WORKER_JSON_BYTES` | Maximum size of each JSON output, 32 MiB by default. Set it on both services when using HTTP. |
| `PENLIFT_SDOCX_MAX_BYTES` | Maximum total uncompressed archive size, 1 GiB by default. |
| `PENLIFT_SDOCX_MAX_ENTRIES` | Maximum archive entry count, 10,000 by default. |

Set processing limits on the worker when running it as a separate service. Upload requests are capped at 300 MiB. On supported Linux hosts, Landlock confines each subprocess to its note, runtime files, and its own output directory. If the kernel or container profile blocks Landlock, Penlift logs a warning and still applies the time and resource limits.

Exports now live in the cache and keep the same download URLs. Regenerate an export to download it again after upgrading from a version that wrote into the note folder. `penlift edit` still writes exports next to the edited file.

## Command line

```sh
penlift export note.sdocx              # writes note.pdf
penlift export note.sdocx --snap       # straight highlights snapped to the text lines -> note.snapped.pdf
penlift edit note.sdocx                # opens the editor in the browser
penlift chapters note.sdocx            # chapter list from the PDF bookmarks, with stroke counts
penlift export note.sdocx --chapter "Linear codes"           # just that chapter, with its bookmarks
penlift export note.sdocx --chapter "Linear codes/Homework"  # disambiguate repeated titles
penlift export note.sdocx --pages 56-63
```

The first run writes `note.ink.json` (the strokes) and `note.bg.pdf` (the document) next to the `.sdocx`. Later runs reuse `note.ink.json`, so edits carry into every export. Delete it to start over from the `.sdocx`.

The pages are TypeScript, so a checkout needs [Node.js](https://nodejs.org/) to build them once: `npm ci && npm run build` writes `web/dist`. Docker images come with it built.

Requires [uv](https://docs.astral.sh/uv/), poppler (`pdftocairo`, `pdftotext`) and the cairo headers, because pycairo has no Linux wheels and uv compiles it. On Debian or Ubuntu, install them with `sudo apt install poppler-utils libcairo2-dev pkg-config`. Then run `uv sync` once and start commands with `uv run`, for example `uv run ./penlift serve`.

## Development

```sh
uv sync                    # install dependencies from uv.lock
npm ci                     # TypeScript, esbuild and Biome
uv run lefthook install    # format and lint staged Python and TypeScript files on every commit
npm run watch              # rebuild web/dist on every change; restart `penlift serve` to pick up new files
uv run poe check           # what CI runs: formatting, lint, types, TypeScript checks, tests with coverage, workflow checks
uv run poe                 # list the other tasks
```

Every pull request runs the same checks in GitHub Actions, plus a dependency audit, CodeQL and a Docker build with a smoke test. Pushes to `main` publish `ghcr.io/jinrehacek/penlift:edge`, and `v*` tags publish versioned and `:stable` images for amd64 and arm64.

## Editor

[![Penlift editor showing a highlighted textbook and its chapter sidebar](docs/screenshots/editor-textbook.png)](docs/screenshots/editor-textbook.png)

| Key | Action |
|---|---|
| V / L / P / H / E | select, lasso, pen, highlighter, stroke eraser |
| click, Shift+click, drag empty space | select ink or an image, add to selection, box-select |
| draw a loop with the lasso (Shift adds) | select the strokes with at least half their length inside it, and images at least half inside |
| drag a corner of one selected image (Shift: free aspect) | resize it from the opposite corner |
| drag selection, arrow keys (Shift = 10) | move |
| Delete | delete selection |
| swatch / width field | recolor / resize the selection, or set it for new strokes |
| Shift while drawing a highlight | straight line |
| Ctrl+Z, Ctrl+Shift+Z | undo, redo |
| C | chapters sidebar: click to jump, hover a row to export that chapter |
| Ctrl+F, Enter / Shift+Enter, Esc | find text in the PDF, ignoring case and accents: next / previous hit, close. The list shows each hit in context |
| 1-8, D | favorite pens in the right-hand dock: use one; D hides the dock; + saves the current pen, right-click removes |
| color dot | color panel: pen and highlighter presets, colors used in the note, custom picker with hex input |
| W, F, T, +/-, Ctrl+0 | fit width (edge to edge), fit page, fit text (experimental), zoom steps (pinch near a preset snaps to it) |
| ←/→, PgUp/PgDn | previous / next page (with a selection, arrows nudge it) |
| ⠿ grip | drag the toolbar or the favorites dock to any edge; same edge = stacked (the ⇄ button toggles) |
| Ctrl+S | save `note.ink.json` (the first save keeps `note.ink.json.orig`) |

A note reopens where you stopped reading, separately in each browser.

Settings → "Two pages side by side" pairs pages like a printed book, with page 1 alone and then 2 and 3, so a textbook's even pages sit on the left. Each browser remembers the choice per note. Arrow keys then turn a pair at a time. A window too narrow for two readable pages, such as a phone or an upright tablet, shows one page until it gets wider.

On a tablet, the first pen stroke switches the device to pen-only. The pen draws; one finger scrolls, two fingers pinch-zoom, and a tap selects with the select tool. Touches while the pen is down or hovering count as a resting palm and are ignored. The pen's eraser end, or its side button held as the pen lands, erases strokes whatever the tool. Settings → "Only the pen draws" switches finger drawing back on for that device.

The magnet button sets text snap. **Straight lines** snaps highlights that cover a single text line, including ones you draw afterwards. **Smart** (experimental) also turns scribbles into textbook-style highlights: a band per line over a paragraph, one box around a display formula. **Off** restores every highlight as drawn. The setting is saved with the note; favorite pens are saved for all notes.

## Scripting

Agents and scripts can read a library over HTTP: list notes, fetch a page with its handwriting as PNG, read its printed text and search every note. With accounts on, they use a read-only token from the Account page. See [docs/agents.md](docs/agents.md).

From the repository root, start Python with `PYTHONPATH=src uv run python` to import the ink helpers.

```python
import ink

d = ink.load("note.ink.json")
ids = [s["id"] for _, s in ink.find(d, page=56, color="#d41111")]
ink.recolor(d, ids, "#8e24aa")
ink.move(d, ids, 0, -20)  # page units: the page is 1440 wide, y grows downwards
ink.delete(d, ids)
ink.add(d, 56, [(100, 200), (400, 200)], tool="highlighter", color="#fcf519", width=34, alpha=0.6)
ink.save(d, "note.ink.json")
```

## The .sdocx format

These were reverse-engineered from four notes, with help from the notes of prior work below. [src/sdocx.py](src/sdocx.py) documents the byte layout.

- A ZIP containing `note.note`, `pageIdInfo.dat` (page order), one `<uuid>.page` per page, and `media/` (background PDF if any; images as `.spi`).
- The page header says which page of the PDF a page shows. A page without one is paper: a background color plus a built-in template (dots or lines).
- Each stroke starts with a float64 point. Each following point is an int16 sign-magnitude x/y delta in 1/32 page units.
- Four channels follow: pressure, time, tilt and orientation. Time is an int32 start plus unsigned int16 deltas in ms; the others are a float32 base plus int16 deltas /4096.
- The trailer holds the ARGB color, the pen size and the pen's jitter tolerance. Strokes marked `04 04 8A` have no color field and are black. Highlighters have alpha below 255.
- Each object ends with `SHA256(uuid + modified_time)`, which does not cover the stroke data. In-place edits therefore keep the file consistent, but re-importing into Samsung Notes is untested. This tool only exports.

Fountain-pen width follows Samsung's own rules in [src/fountain.py](src/fountain.py). Pressure, pen tilt and stroke direction set each point's width, with a floor of a third of the pen size and smoothing over time. Against a 597% screenshot from the tablet, the black ink area matches within 3%. Strokes drawn in the editor use `width × 0.45 × (0.5 + 0.5 × pressure)`.

Penlift decodes rectangular images stored in Samsung’s independent RGBA `.spi` format, including handwriting converted to typeset formulas. Each image is saved as a PNG in `note.images/` and placed on its page in `note.ink.json`, so you can select, move, resize and delete it in the editor. Exports draw images above the page and its highlights and under the pen ink, with their transparency. Cropped, rotated and grouped images, other SPI frame formats, text boxes and shapes remain unsupported.

Notes imported before images could move have them painted into the background. `penlift lift-images [--data DIR]` imports each such note's kept `source.sdocx` again and takes its plain background and images, keeping your strokes. It keeps the old files as `note.bg.pdf.pre-images` and `note.ink.json.pre-images`.

Prior work: [twangodev/sdocx](https://github.com/twangodev/sdocx) (GPL) and [bxff/samsung-notes-format](https://github.com/bxff/samsung-notes-format). `fountain.py` is a Python port of the fountain-pen width rules from twangodev/sdocx; the page header and template rules also follow its notes. Penlift’s SPI decoder follows the [published Maetel bitstream findings](https://github.com/twangodev/sdocx/blob/fc4464ed0dd03cf53a02d4ffddd9f8b18547cca7/docs/reverse-engineering/spi-codec-validation.md) and uses the documented coding tables.

## License

GPL-3.0. See [LICENSE](LICENSE).
