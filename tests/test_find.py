import os

import find


def write(path, rows):
    """rows: (page, line, x0, y0, x1, y1, word)"""
    path.write_text("".join("\t".join(map(str, r)) + "\n" for r in rows), encoding="utf-8")
    return path


def test_fold_ignores_case_accents_and_ligatures():
    assert find.fold("Průvodce") == "pruvodce"
    assert find.fold("ŽLUŤOUČKÝ") == "zlutoucky"
    assert find.fold("ﬁle") == "file"
    assert find.fold("Straße") == "strasse"


def test_search_spans_lines_and_returns_a_box_per_line(tmp_path):
    words = write(
        tmp_path / "words.tsv",
        [
            (0, 0, 10, 10, 50, 20, "Kapitola"),
            (0, 0, 55, 10, 90, 20, "první:"),
            (0, 0, 95, 10, 140, 20, "Průvodce"),
            (0, 1, 10, 30, 70, 40, "labyrintem"),
            (0, 1, 75, 30, 120, 40, "algoritmů"),
            (2, 0, 10, 10, 60, 20, "PRŮVODCE"),
            (2, 0, 65, 10, 130, 20, "LABYRINTEM"),
        ],
    )
    hits, more = find.search(words, "pruvodce  Labyrintem")
    assert not more
    assert [h["page"] for h in hits] == [0, 2]
    first = hits[0]
    assert first["rects"] == [[95, 10, 140, 20], [10, 30, 70, 40]]
    assert (first["before"], first["match"], first["after"]) == ("Kapitola první:", "Průvodce labyrintem", "algoritmů")
    assert hits[1]["rects"] == [[10, 10, 130, 20]]


def test_search_finds_parts_of_words_and_caps_the_hits(tmp_path):
    rows = [(p, 0, 0, 0, 10, 10, "banana") for p in range(300)]
    words = write(tmp_path / "words.tsv", rows)
    hits, more = find.search(words, "an")  # twice per word
    assert len(hits) == find.MAX_HITS and more
    assert hits[0]["match"] == "banana"
    assert find.search(words, "   ") == ([], False)
    assert find.search(words, "nothing") == ([], False)


def test_index_follows_a_rewritten_file(tmp_path):
    words = write(tmp_path / "words.tsv", [(0, 0, 0, 0, 10, 10, "old")])
    assert len(find.search(words, "old")[0]) == 1
    write(words, [(0, 0, 0, 0, 10, 10, "new")])
    st = os.stat(words)
    os.utime(words, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))
    assert find.search(words, "old")[0] == []
    assert len(find.search(words, "new")[0]) == 1


def test_extract_writes_words_with_boxes(tmp_path):
    import cairo

    pdf = tmp_path / "t.pdf"
    surface = cairo.PDFSurface(str(pdf), 300, 200)
    ctx = cairo.Context(surface)
    ctx.select_font_face("Sans")
    ctx.set_font_size(12)
    ctx.move_to(20, 50)
    ctx.show_text("Hello <world> & you")
    surface.show_page()
    ctx.move_to(20, 100)
    ctx.show_text("second page")
    surface.show_page()
    surface.finish()
    out = tmp_path / "words.tsv"
    assert find.extract(pdf, out) == 2
    rows = [r.split("\t") for r in out.read_text(encoding="utf-8").splitlines()]
    assert [(r[0], r[6]) for r in rows] == [
        ("0", "Hello"),
        ("0", "<world>"),
        ("0", "&"),
        ("0", "you"),
        ("1", "second"),
        ("1", "page"),
    ]
    x0, y0, x1, y1 = map(float, rows[0][2:6])
    assert 15 < x0 < x1 < 80 and 35 < y0 < y1 < 55  # PDF points from the top left
    assert not list(tmp_path.glob("*.html"))
