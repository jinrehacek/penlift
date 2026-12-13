# Render benchmark

This compares two ways to draw page backgrounds. One is Penlift's current Poppler images, where the server renders `bg/N.png?dpi=…`. The other is PDF.js in the browser, which fetches the PDF with range requests. Both run on the same page, which lays pages out like the editor: 900 px wide at 100 %, a 1500 px IntersectionObserver margin, and the resolution steps from `sharpen()` in `web/src/editor/zoom.ts`. Only the renderer differs.

Every document and page image goes through `rangeserve.py`. It adds a delay per request and a bandwidth cap shared by all responses, then counts the bytes it writes. App code skips the emulated network because the installed app caches it. PDF.js costs about 1.8 MB of script on a first visit, plus cmaps, fonts and wasm when a document needs them.

PDF.js gets its bytes through a `PDFDataRangeTransport` that starts with a single `Range: bytes=0-65535` request. Without it, PDF.js opens with a full GET and aborts it once it sees range support. Whatever arrived before the abort is wasted, which was 3 MB on localhost. Add `&probe=1` to the page URL to see that behavior.

## Run it

```sh
npm ci   # pdfjs-dist
uv run --with playwright==1.64.0 --with psutil python bench/render/run.py OUT name=book.pdf ... \
    [--browsers chromium,firefox] [--networks local,lan,remote] [--reps 3] [--dpr 1]
```

`run.py` starts its own Penlift server with throwaway data and cache folders, imports the PDFs and runs each mode in a fresh headless browser:

- `png-cold`: Poppler images with the page image cache emptied, as for the first reader of a page.
- `png-warm`: Poppler images after one untimed pass has rendered them.
- `pdfjs`: PDF.js on the imported `note.bg.pdf`.
- `pdfjs-lin`: PDF.js on a linearized copy.

The PNG modes need a checkout from before the editor switched to PDF.js (`git checkout bfed78f`), because that change removed the page image route. On later commits, pass `--arms pdfjs,pdfjs-lin`.

Each run records when the first page is drawn and how long jumps to 25, 50, 75 and 97 % of the document take. It also records browser and server CPU seconds, the browser's peak PSS summed over its processes, and document bytes. Results go to `OUT/results.json` and `OUT/summary.md`.

## Try it by hand

```sh
uv run --with psutil python bench/render/demo.py WORKDIR name=book.pdf ... [--port 8790]
```

This serves a start page on `localhost:8790` with links to each book in every mode and in the real editor, plus a switch for the emulated network. A box in the corner shows the first page time, the last jump and the bytes fetched. Use it to test browsers Playwright can't drive, such as Zen.
