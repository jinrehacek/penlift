import os

import pikepdf
from PIL import Image

import viewcopy


def scan_pdf(path, size=(2480, 3508), pages=2, dpi=300):
    """A scan, A4 at 300 DPI by default: pages of JPEG noise, which compresses about as badly as a real scan."""
    frames = [Image.merge("RGB", [Image.effect_noise(size, 40 + 10 * i + c) for c in range(3)]) for i in range(pages)]
    frames[0].save(path, save_all=True, append_images=frames[1:], resolution=dpi, quality=90)
    return path


def geometry(path):
    with pikepdf.open(path) as pdf:
        return [
            (
                [float(v) for v in p.mediabox],
                [float(v) for v in p.cropbox],
                int(p.obj.get("/Rotate", 0)),
                p.obj.Contents.read_bytes(),
            )
            for p in pdf.pages
        ]


def image_sizes(path):
    with pikepdf.open(path) as pdf:
        return [(int(x.Width), int(x.Height)) for p in pdf.pages for x in p.get_images().values()]


def test_scan_gets_a_lighter_copy_with_the_same_pages(tmp_path):
    src, dst = scan_pdf(str(tmp_path / "scan.pdf")), str(tmp_path / "view.pdf")
    result = viewcopy.make(src, dst)
    assert result["kept"] and result["images"] == 2
    assert os.path.getsize(dst) < 0.5 * os.path.getsize(src)
    assert geometry(dst) == geometry(src)  # ink, text boxes and search marks land where they did
    assert image_sizes(dst) == [(1240, 1754)] * 2  # 150 DPI on an A4 page
    with pikepdf.open(dst) as pdf:
        assert pdf.is_linearized


def test_sharper_copy_at_200_dpi(tmp_path):
    src, dst = scan_pdf(str(tmp_path / "scan.pdf"), pages=1), str(tmp_path / "view.pdf")
    assert viewcopy.make(src, dst, dpi=200)["kept"]
    assert image_sizes(dst) == [(1653, 2339)]  # 200 DPI on an A4 page
    assert geometry(dst) == geometry(src)


def test_rotated_landscape_box_counts_the_long_sides(tmp_path):
    src, dst = scan_pdf(str(tmp_path / "scan.pdf"), size=(3508, 2480), pages=1), str(tmp_path / "view.pdf")
    with pikepdf.open(src, allow_overwriting_input=True) as pdf:
        pdf.pages[0].Rotate = 90
        pdf.save(src)
    assert viewcopy.make(src, dst)["kept"]
    assert image_sizes(dst) == [(1754, 1240)]
    assert geometry(dst) == geometry(src)


def test_low_resolution_and_text_pdfs_get_no_copy(tmp_path):
    low = scan_pdf(str(tmp_path / "low.pdf"), size=(1240, 1754), pages=1, dpi=150)  # A4 at 150 DPI already
    assert not viewcopy.make(low, str(tmp_path / "a.pdf"))["kept"]
    assert not (tmp_path / "a.pdf").exists()
    import cairo

    surface = cairo.PDFSurface(str(tmp_path / "text.pdf"), 595, 842)
    ctx = cairo.Context(surface)
    ctx.move_to(72, 72)
    ctx.show_text("only text")
    surface.finish()
    result = viewcopy.make(str(tmp_path / "text.pdf"), str(tmp_path / "b.pdf"))
    assert (result["images"], result["kept"]) == (0, False)


def test_cpu_budget_stops_early_and_keeps_a_valid_file(tmp_path):
    src, dst = scan_pdf(str(tmp_path / "scan.pdf"), pages=3), str(tmp_path / "view.pdf")
    result = viewcopy.make(src, dst, budget=0)  # the first page runs, then the budget is spent
    assert result["images"] == 1
    if result["kept"]:
        assert image_sizes(dst)[1:] == [(2480, 3508)] * 2
        assert geometry(dst) == geometry(src)
