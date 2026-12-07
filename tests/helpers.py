"""Build small synthetic PDFs that mimic the layouts in docs/research/formats.md.

A row is either a string (drawn at x=40) or a list of (x, text) cells. ``PAGE`` starts a new page.
These are layout stand-ins built from public descriptions, not copies of real statements.
"""
from __future__ import annotations

from pathlib import Path

PAGE = object()


def make_pdf(path: Path, rows, *, font_size: float = 9, leading: float = 14, password: str | None = None,
             page_size=None) -> Path:
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas

    page_size = page_size or A4
    kw = {}
    if password:
        from reportlab.lib import pdfencrypt

        kw["encrypt"] = pdfencrypt.StandardEncryption(password, canPrint=1)
    c = canvas.Canvas(str(path), pagesize=page_size, **kw)
    w, h = page_size
    y = h - 50

    def new_page():
        nonlocal y
        c.showPage()
        y = h - 50

    c.setFont("Helvetica", font_size)
    for row in rows:
        if row is PAGE:
            new_page()
            c.setFont("Helvetica", font_size)
            continue
        if y < 50:
            new_page()
            c.setFont("Helvetica", font_size)
        cells = [(40, row)] if isinstance(row, str) else row
        for x, text in cells:
            c.drawString(x, y, text)
        y -= leading
    c.save()
    return path


def render_png(pdf: Path, out: Path, dpi: int = 200) -> Path:
    import pypdfium2 as pdfium

    doc = pdfium.PdfDocument(str(pdf))
    doc[0].render(scale=dpi / 72).to_pil().save(out)
    return out


def image_only_pdf(png: Path, out: Path) -> Path:
    """Wrap an image in a PDF with no text layer (a 'scanned' statement)."""
    from PIL import Image

    Image.open(png).convert("RGB").save(out, "PDF", resolution=200.0)
    return out
