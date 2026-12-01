# sdocx-ink

Export handwriting from Samsung Notes `.sdocx` files to clean PDFs, and edit the ink before exporting.

Samsung Notes draws highlighters on top of the page with round ends. This tool draws them under the text, with flat ends and slightly rounded corners. Pen ink is vector output, so it stays sharp at any zoom.

## Use

```sh
sdocx-ink export note.sdocx              # writes note.pdf
sdocx-ink export note.sdocx --snap       # straight highlights snapped to the text lines -> note.snapped.pdf
sdocx-ink edit note.sdocx                # opens the editor in the browser
sdocx-ink chapters note.sdocx            # chapter list from the PDF bookmarks, with stroke counts
sdocx-ink export note.sdocx --chapter "Linear codes"           # just that chapter, with its bookmarks
sdocx-ink export note.sdocx --chapter "Linear codes/Homework"  # disambiguate repeated titles
sdocx-ink export note.sdocx --pages 56-63
```

The first run writes `note.ink.json` (the strokes) and `note.bg.pdf` (the document) next to the `.sdocx`. Later runs reuse `note.ink.json`, so edits carry into every export. Delete it to start over from the `.sdocx`.

Requires Python 3, `pikepdf`, `pycairo` and poppler's `pdftoppm` / `pdftotext`.

## Editor

| Key | Action |
|---|---|
| V / P / H / E | select, pen, highlighter, stroke eraser |
| click, Shift+click, drag empty space | select, add to selection, box-select |
| drag selection, arrow keys (Shift = 10) | move |
| Delete | delete selection |
| swatch / width field | recolor / resize the selection, or set it for new strokes |
| Shift while drawing a highlight | straight line |
| Ctrl+Z, Ctrl+Shift+Z | undo, redo |
| C | chapters sidebar: click to jump, hover a row to export that chapter |
| Ctrl+S | save `note.ink.json` (the first save keeps `note.ink.json.orig`) |

The magnet button turns text snap on: highlights that cover a single text line, including ones you draw afterwards, snap to that line. Turning it off restores them as drawn. The setting is saved with the note. Export writes `note.pdf`. Pinch or Ctrl+wheel zooms around the pointer; click the percentage to fit the width.

## Scripting

```python
import ink
d = ink.load("note.ink.json")
ids = [s["id"] for _, s in ink.find(d, page=56, color="#d41111")]
ink.recolor(d, ids, "#8e24aa")
ink.move(d, ids, 0, -20)          # page units: the page is 1440 wide, y grows downwards
ink.delete(d, ids)
ink.add(d, 56, [(100, 200), (400, 200)], tool="highlighter", color="#fcf519", width=34, alpha=0.6)
ink.save(d, "note.ink.json")
```

## The .sdocx format

These were reverse-engineered from one file (2,406 strokes). `sdocx.py` documents the byte layout.

- A ZIP containing `note.note`, `pageIdInfo.dat` (page order), one `<uuid>.page` per page, and `media/` (background PDF).
- Each stroke starts with a float64 point. Each following point is an int16 sign-magnitude x/y delta in 1/32 page units.
- Four channels follow: pressure, time, tilt and orientation. Each is a float32 base plus int16 deltas; pressure, tilt and orientation deltas are /4096.
- The trailer holds the ARGB color and the width. Highlighters have alpha below 255.
- Each object ends with `SHA256(uuid + modified_time)`, which does not cover the stroke data. In-place edits therefore keep the file consistent, but re-importing into Samsung Notes is untested. This tool only exports.

The pen width is `width × 0.45 × (0.5 + 0.5 × pressure)`, fitted by pixel comparison against Samsung's own PDF export.

Prior work: [twangodev/sdocx](https://github.com/twangodev/sdocx) and [bxff/samsung-notes-format](https://github.com/bxff/samsung-notes-format). No code from either is used here.
