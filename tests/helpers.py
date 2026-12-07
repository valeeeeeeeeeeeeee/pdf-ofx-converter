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


def degrade(pdf: Path, out: Path, *, dpi: int = 200, skew: float = 0.0, noise: float = 0.0,
            blur: float = 0.0, jpeg: int | None = None, seed: int = 7) -> Path:
    """Simulate a scan: render every page at ``dpi``, rotate by ``skew`` degrees, add gaussian
    noise and blur, JPEG-compress, and wrap the images in a PDF with no text layer."""
    import io
    import random

    import pypdfium2 as pdfium
    from PIL import Image, ImageFilter

    rnd = random.Random(seed)
    doc = pdfium.PdfDocument(str(pdf))
    pages = []
    for i in range(len(doc)):
        img = doc[i].render(scale=dpi / 72).to_pil().convert("L")
        if skew:
            img = img.rotate(skew, resample=Image.BICUBIC, expand=True, fillcolor=255)
        if noise:
            px = img.load()
            w, h = img.size
            for _ in range(int(w * h * 0.04)):
                x, y = rnd.randrange(w), rnd.randrange(h)
                px[x, y] = max(0, min(255, int(px[x, y] + rnd.gauss(0, noise))))
        if blur:
            img = img.filter(ImageFilter.GaussianBlur(blur))
        if jpeg:
            buf = io.BytesIO()
            img.save(buf, "JPEG", quality=jpeg)
            img = Image.open(io.BytesIO(buf.getvalue())).convert("L")
        pages.append(img.convert("RGB"))
    pages[0].save(out, "PDF", resolution=float(dpi), save_all=True, append_images=pages[1:])
    return out
