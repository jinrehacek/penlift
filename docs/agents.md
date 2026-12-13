# Reading notes from an agent

An agent or a script can list your notes, look at a page with its handwriting, read a page's printed text and search all your notes. It can't change or delete anything.

## Access

With accounts on, make a token on the Account page under "Agent access". Copy it when it appears: the server keeps only a hash. Send it with every request:

```sh
export PENLIFT=https://notes.example.com
export PENLIFT_TOKEN=pl_...
curl -H "Authorization: Bearer $PENLIFT_TOKEN" "$PENLIFT/api/agent/notes"
```

A token opens only the routes below, and only the notes of the account that made it. Revoke it on the Account page; requests with it fail at once. Deleting the account deletes its tokens.

With accounts off there are no tokens. The routes answer like the rest of the server: freely on a private machine, or with the LAN password (`curl -u any:PASSWORD`) when the server has one.

## Routes

Pages are numbered from 1.

| Route | Answer |
|---|---|
| `GET /api/agent/notes` | `[{"id", "name", "folder", "pages"}]`, by name. `folder` is a path such as `Term 1 / Algebra`, or empty. |
| `GET /api/agent/notes/<id>` | The same fields plus `chapters`: `[{"title", "path", "page", "end"}]`. |
| `GET /api/agent/notes/<id>/pages/<n>.png?dpi=110` | The page as PNG with handwriting, highlights and images, drawn as in the PDF export. `dpi` runs from 30 to 300. |
| `GET /api/agent/notes/<id>/pages/<n>.txt` | The page's printed text, one PDF line per line. Handwriting isn't text yet, so read the picture for that. Scanned pages have no text. |
| `GET /api/agent/search?q=...` | `{"hits": [{"note", "name", "page", "before", "match", "after"}], "searched", "skipped"}`. Case and accents don't matter. |

Search reads a note's text the first time the note is searched, which takes a few seconds for a long book. One search reads at most three new notes and stops after 20 seconds. The notes it didn't reach are listed in `skipped`; search again to reach them. Hits stop at 500.

## Example: what did I write on page 12?

```sh
curl -s -H "Authorization: Bearer $PENLIFT_TOKEN" "$PENLIFT/api/agent/notes/<id>/pages/12.png" -o page12.png
curl -s -H "Authorization: Bearer $PENLIFT_TOKEN" "$PENLIFT/api/agent/notes/<id>/pages/12.txt"
```

An agent that reads images can take the PNG for the handwriting and the text for the print around it.
