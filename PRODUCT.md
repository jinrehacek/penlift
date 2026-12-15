# Penlift

## Who it serves

Someone bringing a semester of handwritten Samsung Notes lectures to a laptop should be able to
put them in order and download one sharp PDF with working chapter links. Someone who has never
owned a Samsung device should find Penlift equally useful for a 1,500-page textbook.

## What matters when reading and writing

- Preserve the original PDF. Make pages readable quickly, jump by chapter or search result and
  reopen where the reader stopped. A two-page spread should help when a diagram and its explanation
  sit on facing pages.
- Make the pen feel predictable on a Galaxy Tab with S Pen and on a laptop with a Wacom.
  Test small letters, circles, page loads during writing and the transition at pen lift separately.
  The exported line should look like the one the writer saw.
- Keep familiar Samsung interactions where they help. A reader should be able to select existing
  ink and change its colour, or erase part of a stroke. Keep the chapter outline within reach.
- Give the page room. Keep secondary tools out of the way, including in portrait orientation.
  Let a phone reader navigate, zoom and read comfortably even if editing is limited.

## Ownership and access

The goal is polished, self-hostable open source. A visitor with one file should eventually be
able to open, edit and export it without registering. Explain when a file leaves the device.
Try local PDF opening first. Measure the cost of decoding Samsung files locally before choosing
a runtime. Offline editing must survive a restart and reconnect without dropping unseen pages.

Samsung write-back matters because people still write on their tablets. A successful edit to one
sample establishes feasibility for that sample. General export needs round trips with images,
highlights, PDF backgrounds and editable new strokes. On reimport, aim to keep the reader's
annotations separate from changes to the source.

## Scope

Prioritize reading, handwriting, file handling and library polish. Keep the paginated editor
independent of infinite-canvas work. A general workspace, meeting system and native mobile rewrite
are outside this round. See [the backlog](TODO.md) for experiments and verification.
