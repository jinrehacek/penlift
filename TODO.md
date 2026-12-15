# Penlift

Help people get their handwriting out of Samsung Notes, study it on the web and take edits back to the tablet. Keep clean PDF export easy to find. Desktop comes first, including keyboard, mouse and Wacom. Support the Galaxy Tab with S Pen in the browser. Keep the main editor, toolbar and chapter outline familiar.

## Phase 1 · Library and export

The acceptance test is a semester of eleven separate lectures. Select them, fix their order and download one PDF. Opening a chapter should land on the first page of that lecture.

- [x] Import PDF and Samsung Notes files and nested folders together. Show the destination, progress, skipped files and failures.
- [x] Offer gallery and list views. Support search, box selection, Shift ranges, Ctrl or Cmd toggles, keyboard selection, right-click, long press and visible menus.
- [x] Move notes into folders by dragging or choosing a destination. Preview page ranges and chapter splits.
- [x] Sort Lecture 2 before Lecture 10. Let readers reorder the chapters, then download a PDF or create an editable Penlift note without changing the originals.
- [x] Verify eleven lectures and all eleven bookmark destinations with Firefox and Chromium.
- [ ] Repeat on the Galaxy Tab with real lecture files. Check images, pressure, grid paper, highlights, chapter jumps and the original notes.
- [ ] Do a second pass on the library UI, mainly the tablet layout and touch interactions. Desktop works; the tablet has the most to fix.

The library uses React, Radix menus and dialogs, and Tailwind. Keep the editor independent so a pen movement never needs to update the library. Use custom controls where the defaults get in the way.

## Phase 2 · Reading and handwriting

The editor renders pages with PDF.js from byte ranges of the note's PDF ([#25](https://github.com/jinrehacek/penlift/pull/25)). In the benchmark, Poppler page images cost the server about 0.75 s of CPU per page and a second per jump on a page nobody had opened, while PDF.js jumped in 0.2 to 0.3 s and fetched a third of the bytes. Poppler stays on the server for thumbnails, text lines and export. Penlift stays in charge of ink and exports.

- [x] Compare Poppler page images with PDF.js range requests in Firefox and Chromium. The harness and demo live in `bench/render/`.
- [ ] Try PDF.js on the Galaxy Tab and in Zen with the demo. Watch S Pen stalls while pages render.
- [x] Make scanned PDFs light to view. The editor reads a copy with the page JPEGs at 150 DPI: on the 41-page test scan, jumps fell from 4.6 to 1.0 s and a session fetched 12.6 MB instead of 140 MB. Export and search keep the original.

### Samsung Notes write-back

On 2026-12-12 the VIOLET experiment changed 17 green strokes to purple in a 57-stroke note. The first import showed a purple thumbnail and green ink in the editor. The file still contained a green raster copy of the pen layer. A second copy omitted that image and its media entry, changed the internal title and retained the Samsung footer. The user confirmed the purple strokes were editable on a Galaxy Tab S9 FE. This was a manual experiment on one note. Penlift has no general native export command yet.

- [ ] Reproduce the experiment with a disposable fixture. Vary the title and cached image independently. Preserve unrelated media, pressure, timing and the trailing SDK footer. Test save, reopen and re-export on the tablet.
- [ ] Add one new stroke to an existing note. Verify that Samsung's lasso and eraser treat it as an individual stroke. Then try a blank notebook and a second page.
- [ ] Render square grid paper in Penlift. The sample uses template 4. Compare spacing, margins and color with the tablet and Samsung's PDF.
- [ ] Test a lecture with a PDF background, pasted images, formulas and highlights. Distinguish cached ink images from user content. Check that the download keeps the .sdocx extension on Android.
- [ ] On repeat import, offer a new copy or an explicit replacement. Explain which edits replacement would discard. Leave automatic merging undecided.

### Handwriting, reading and navigation

- [ ] Offer plain, dotted, square and ruled paper with adjustable spacing on blank pages. Keep the original
  Samsung template available and leave PDF backgrounds and ink intact when switching paper.
- [ ] On the Galaxy Tab, compare the 1× live preview with the line ahead of the pen against `?ink=classic`, the old preview, with fast circles and small letters.
- [ ] Reproduce the severe S Pen stalls in Brave on the Galaxy Tab. Test Wacom separately. Compare fast circles and small letters against Excalidraw and Krita. Measure stalls separately from jagged curves.
- [ ] Replay identical samples through live preview, finished ink and PDF export. Keep the shape stable on pen lift and allow subtle pressure variation. Preserve imported Samsung pen styles. Measured on a synthetic stroke with pressure from 0.25 to 0.85: the preview and the finished stroke overlap at only 0.81 IoU, and nearly all of the difference is width, not the curve. The preview varies width with each report's pressure, the editor draws one average width, and PDF export varies it per segment again (from 0.5× to 1× of the full width). Choose one width rule for all three.
- [ ] Fix editor touch gestures, portrait toolbar wrapping and phone layouts. Keep occasional actions out of the main toolbar.
- [x] Find text with Ctrl+F, ignoring case and accents, and reopen a note where reading stopped. On a 1,555-page, 301 MB textbook the first search reads the text in about 40 s on the server; later searches take 10 ms.
- [ ] Test text selection, copy and fit modes on 300 to 500 page textbooks and a roughly 1,000 page, 300 MB book. Measure first readable page, jumps, CPU and memory. Check upload and storage limits.
- [ ] Open PDFs directly. Default to keeping study material in the library and allow temporary viewing.

## Agents, transcription and math

- [x] Let an agent list notes, read a page with its handwriting and images, and search across notes without manual screenshots. Respect account ownership. Read-only tokens and the routes in docs/agents.md.
- [ ] Transcribe handwriting and images to searchable text. Keep a link to the original page and region so readers can check and correct the transcription.
- [ ] Turn selected handwritten math into a typeset equation on the page. Preview and correct the LaTeX, insert a movable image and keep the original ink recoverable.
- [ ] Offer inline calculation separately. Writing `2 + 5 =` should suggest `7` beside it. Let the writer accept, correct or dismiss it.
- [ ] Have an agent annotate a copy or create a revision sheet from a lecture. Export to PDF and, once new strokes work, editable Samsung Notes.

## Free hosted service

Keep the 500 MB default for registered users. Track server work in the [multi-user plan](docs/design/multi-user.md).

- [x] Test SQLite to Postgres migration with folders, settings and ownership (`penlift move-db`, tested in CI against Postgres). Verify first-admin adoption on a fresh install.
- [ ] Complete the operator privacy notice and retention rules before public signup. Settings already includes privacy information, a personal ZIP download and account deletion.
- [ ] Allow temporary guest conversion with strict rate limits, bounded concurrency and cleanup. Verify signed-in users can still work under load.
- [ ] Track backup, restore testing and automated updates separately in infrastructure planning.

## Ideas to revisit

- Profile stroke geometry, lasso selection and rendering before moving any of them to Rust or WebAssembly.
- Test opening a local PDF with PDF.js and decoding a local `.sdocx` in a Web Worker without an account or upload.
  Compare TypeScript and WebAssembly on startup time, memory and fidelity. Try a large textbook and a Samsung
  note with images and highlights offline on the Galaxy Tab. Verify that edits survive closing and reopening.
- Compare Concepts and Excalidraw stroke and layer formats. Try a small editable drawing before committing to conversion.

- Tabs with independent reading positions and side-by-side documents. Browser tabs cover the immediate need.
- Offline reading is in (keep a note from its menu). Next: editing offline with a save queue, and a storage budget per device.
- Syncthing pickup from a shared export folder, optional external libraries for self-hosters and Concepts interoperability.
- Contribute reusable decoder or writer improvements upstream when a concrete overlap comes up.
