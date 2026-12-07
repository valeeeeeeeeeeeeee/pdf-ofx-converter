"""Browser version's Python side (pdf_ofx.webapp), run here with CPython.

OCR is done by tesseract.js in the browser; here a Tesseract-shaped dict is built from the words
of a text PDF, so the OCR path is checked without an OCR engine.
"""
import io
import json
import zipfile

from pdf_ofx import webapp
from pdf_ofx.convert import convert_document
from pdf_ofx.extract import load_document
from pdf_ofx.ofx import to_ofx

from .helpers import make_pdf
from .synth import build, checking_scenario


def _open(tmp_path, key, pdf, **kw):
    return json.loads(webapp.open_file(key, pdf.name, str(pdf), **kw))


def test_text_pdf_matches_command_line(tmp_path):
    pdf, _, _ = build("itau", "checking", tmp_path, scenario=checking_scenario(n=12))
    res = _open(tmp_path, "t1", pdf)
    assert res["ocr_pages"] == []
    d = json.loads(webapp.convert("t1", "{}"))
    st = convert_document(load_document(pdf))
    assert d["id"] == "t1" and d["count"] == len(st.transactions) and d["check"]["status"] == "ok"
    assert [t["amount"] for t in d["transactions"]] == [str(t.amount) for t in st.transactions]

    rows = [{"ref": t["ref"], "include": True, "date": t["date"], "amount": t["amount"],
             "description": t["description"]} for t in d["transactions"]]
    rows[0]["include"] = False
    r = json.loads(webapp.review(json.dumps({"id": "t1", "rows": rows})))
    assert r["count"] == len(rows) - 1

    name, data = webapp.ofx(json.dumps({"id": "t1", "rows": rows, "options": {}}))
    assert name == pdf.stem + ".ofx" and data.startswith(b"OFXHEADER")
    full = to_ofx(st)
    assert data.count(b"<STMTTRN>") == full.count(b"<STMTTRN>") - 1

    z = webapp.zip_all(json.dumps({"items": [{"id": "t1", "rows": rows, "options": {}}]}))
    assert zipfile.ZipFile(io.BytesIO(z)).namelist() == [name]
    webapp.forget("t1")
    assert "error" in json.loads(webapp.convert("t1", "{}"))


def test_password_flow(tmp_path):
    pdf = make_pdf(tmp_path / "p.pdf", ["Itaú extrato", "01/12/2025 SALDO ANTERIOR 100,00",
                                        "02/12/2025 PIX RECEBIDO 10,00 110,00"], password="1234")
    assert _open(tmp_path, "p1", pdf)["password_required"]
    wrong = _open(tmp_path, "p1", pdf, password="0000")
    assert wrong["password_required"] and wrong["error"] == "senha incorreta"
    assert _open(tmp_path, "p1", pdf, password="1234")["ocr_pages"] == []
    assert json.loads(webapp.convert("p1", "{}"))["count"] >= 1


def _tesseract_dict(page, scale):
    """Words of a text page as Tesseract's image_to_data output at ``scale`` px per point."""
    d = {k: [] for k in ("text", "conf", "left", "top", "width", "height", "block_num", "par_num", "line_num")}
    for w in page.words:
        d["text"].append(w.text)
        d["conf"].append(90)
        d["left"].append(round(w.x0 * scale))
        d["top"].append(round(w.top * scale))
        d["width"].append(round((w.x1 - w.x0) * scale))
        d["height"].append(round((w.bottom - w.top) * scale))
        d["block_num"].append(1)
        d["par_num"].append(1)
        d["line_num"].append(round(w.top))
    return d


def test_ocr_pages_go_through_the_same_parser(tmp_path):
    pdf, exp, _ = build("bradesco", "checking", tmp_path, scenario=checking_scenario(n=10))
    doc = load_document(pdf)
    res = _open(tmp_path, "o1", pdf, ocr="force")
    assert [p["page"] for p in res["ocr_pages"]] == [p.number for p in doc.pages]
    assert "error" in json.loads(webapp.convert("o1", "{}"))  # OCR not done yet
    scale = 300 / 72
    for p in doc.pages:
        webapp.set_ocr_page("o1", p.number, json.dumps(_tesseract_dict(p, scale)), "[]", scale, p.width, p.height)
    d = json.loads(webapp.convert("o1", "{}"))
    assert d["used_ocr"]
    assert [(t["date"], t["amount"]) for t in d["transactions"]] == [(x.isoformat(), str(a)) for x, a, _ in exp]


def test_image_and_date_reread(tmp_path):
    img = tmp_path / "foto.jpg"
    img.write_bytes(b"\xff\xd8 not decoded by Python")
    res = _open(tmp_path, "i1", img)
    assert res["ocr_pages"] == [{"page": 0, "image": True}]
    # a short date whose slash was lost next to the row number: "2 15/10" read as "2150"
    data = {"text": ["2150", "LOJA", "PARCELADA", "150,00"], "conf": [90] * 4,
            "left": [100, 300, 420, 900], "top": [50] * 4, "width": [120, 100, 200, 120],
            "height": [30] * 4, "block_num": [1] * 4, "par_num": [1] * 4, "line_num": [1] * 4}
    boxes = json.loads(webapp.reread_boxes(json.dumps(data), 1700, 2200))
    assert boxes and boxes[0][0][0] == 0
    webapp.set_ocr_page("i1", 0, json.dumps(data), json.dumps([[[0, "215/10"]]]), 200 / 72, 612, 792)
    words = webapp.store.get("i1").extra["pages"][0].words
    assert words[0].text == "215/10"
    assert webapp.store.get("i1").extra["pages"][0].width == 612


def test_tiff_is_refused_in_the_browser(tmp_path):
    f = tmp_path / "scan.tif"
    f.write_bytes(b"II*\x00")
    assert "JPG ou PNG" in json.loads(webapp.open_file("x1", f.name, str(f)))["error"]
