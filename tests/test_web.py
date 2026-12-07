"""Local UI: review edits and the HTTP API (server on a random loopback port)."""
import io
import json
import threading
import urllib.error
import urllib.request
import zipfile
from datetime import date
from decimal import Decimal
from http.server import ThreadingHTTPServer
from urllib.parse import quote

import pytest
from ofxtools.Parser import OFXTree

from pdf_ofx.convert import convert_document
from pdf_ofx.extract import load_document
from pdf_ofx.review import ReviewError, apply_review, parse_amount
from pdf_ofx.web import Store, index_html, make_handler

from .helpers import make_pdf
from .synth import build, card_scenario, checking_scenario

TOKEN = "test-token"


def test_parse_amount():
    assert parse_amount("1.234,56") == Decimal("1234.56")
    assert parse_amount("-R$ 12,30") == Decimal("-12.30")
    assert parse_amount("12,30-") == Decimal("-12.30")
    assert parse_amount("-1234.5") == Decimal("-1234.50")
    assert parse_amount("") is None
    with pytest.raises(ReviewError):
        parse_amount("abc")


@pytest.fixture(scope="module")
def checking(tmp_path_factory):
    pdf, exp, _ = build("itau", "checking", tmp_path_factory.mktemp("w"), scenario=checking_scenario(n=12))
    return pdf, exp


@pytest.fixture(scope="module")
def card(tmp_path_factory):
    pdf, exp, _ = build("nubank", "card", tmp_path_factory.mktemp("w"), scenario=card_scenario(n=10))
    return pdf, exp


def _rows(st):
    return [{"ref": i, "date": t.date.isoformat(), "amount": str(t.amount), "description": t.description}
            for i, t in enumerate(st.transactions)]


def test_review_edit_breaks_and_restores_balance(checking):
    st = convert_document(load_document(checking[0]))
    assert st.check.status == "ok"
    rows = _rows(st)
    rows[3]["amount"] = str(Decimal(rows[3]["amount"]) + Decimal("1.00"))
    bad = apply_review(st, {"rows": rows})
    assert bad.check.status == "mismatch"
    assert any("saldos não conferem" in w for w in bad.warnings)
    assert st.check.status == "ok"  # original untouched
    rows[3]["amount"] = str(st.transactions[3].amount)
    good = apply_review(st, {"rows": rows})
    assert good.check.status == "ok"
    assert not any("saldos não conferem" in w for w in good.warnings)


def test_review_exclude_add_and_reviewed(card):
    st = convert_document(load_document(card[0]))
    rows = _rows(st)
    rows[0]["include"] = False
    rows.append({"ref": None, "date": "2025-12-20", "amount": "-10,00", "description": "AJUSTE MANUAL"})
    out = apply_review(st, {"rows": rows})
    assert len(out.transactions) == len(st.transactions)
    assert out.transactions[-1].description == "AJUSTE MANUAL"
    assert out.transactions[-1].date == date(2025, 12, 20)
    assert "incluído manualmente" in out.transactions[-1].flags
    rows[-1]["reviewed"] = True
    out = apply_review(st, {"rows": rows, "bill_total": "999,99"})
    assert out.transactions[-1].flags == []
    assert out.bill_total == Decimal("999.99")
    assert out.check.status == "mismatch"


def test_reviewed_row_clears_balance_warning(server, checking):
    """Marking the row the balance check flagged as "conferido" must clear the row flag, the file's
    "revisar" count and the "saldos não conferem" warning; unchecking brings them back."""
    status, _, body = _upload(server, checking[0])
    assert status == 200
    up = json.loads(body)
    rows = [{"ref": i, "date": t["date"], "amount": t["amount"], "description": t["description"],
             "include": True, "reviewed": False} for i, t in enumerate(up["transactions"])]
    rows[3]["amount"] = str(Decimal(rows[3]["amount"]) + Decimal("90.00"))  # e.g. an OCR misread kept as is

    def review():
        status, _, body = _post(server + "/api/review", {"id": up["id"], "rows": rows})
        assert status == 200
        return json.loads(body)

    bad = review()
    assert bad["check"]["status"] == "mismatch" and bad["flagged"] == 1
    flagged = [i for i, t in enumerate(bad["transactions"]) if t["flags"]]
    assert len(flagged) == 1
    rows[flagged[0]]["reviewed"] = True
    ok = review()
    assert ok["check"]["status"] == "ok", ok["check"]
    assert "conferida" in ok["check"]["detail"]
    assert ok["flagged"] == 0
    assert not any(t["flags"] for t in ok["transactions"])
    assert not any(w.startswith("saldos não conferem") for w in ok["warnings"])
    rows[flagged[0]]["reviewed"] = False
    again = review()
    assert again["check"]["status"] == "mismatch" and again["flagged"] == 1


def test_reviewed_flag_is_not_readded_by_validation(checking):
    st = convert_document(load_document(checking[0]))
    rows = _rows(st)
    for r in rows:
        r["reviewed"] = True
    rows[3]["amount"] = str(Decimal(rows[3]["amount"]) + Decimal("1.00"))
    out = apply_review(st, {"rows": rows})
    assert out.flagged == [] and all(t.flags == [] for t in out.transactions)


def test_review_rejects_bad_input(card):
    st = convert_document(load_document(card[0]))
    with pytest.raises(ReviewError):
        apply_review(st, {"rows": [{"ref": 999}]})
    with pytest.raises(ReviewError):
        apply_review(st, {"rows": [{"ref": 0, "date": "31/02/2025"}]})


# ---------------------------------------------------------------- HTTP


@pytest.fixture(scope="module")
def server():
    store = Store()
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(store, TOKEN, set()))
    port = httpd.server_address[1]
    httpd.RequestHandlerClass = make_handler(store, TOKEN, {f"127.0.0.1:{port}"})
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{port}"
    httpd.shutdown()
    httpd.server_close()


def _post(url, data, headers=None, token=TOKEN):
    h = {"X-Token": token, **(headers or {})}
    if not isinstance(data, bytes):
        data = json.dumps(data).encode()
        h["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=h, method="POST")
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, r.headers, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.headers, e.read()


def _upload(server, path, name=None, options=None):
    return _post(server + "/api/upload", path.read_bytes(), {
        "X-Filename": quote(name or path.name), "X-Options": quote(json.dumps(options or {})),
        "Content-Type": "application/octet-stream"})


def test_index_has_token_and_banks():
    html = index_html("abc").decode()
    assert '"abc"' in html and "Nubank" in html and "__" not in html.split("<script>")[1][:200]


def test_api_requires_token_and_host(server, checking):
    status, _, _ = _post(server + "/api/upload", b"x", token="wrong")
    assert status == 403
    req = urllib.request.Request(server + "/", headers={"Host": "evil.example:80"})
    with pytest.raises(urllib.error.HTTPError) as e:
        urllib.request.urlopen(req)
    assert e.value.code == 403
    with urllib.request.urlopen(server + "/") as r:
        assert b"PDF" in r.read()


def test_upload_review_download_zip(server, checking, card):
    status, _, body = _upload(server, checking[0], "extrato itaú.pdf")
    assert status == 200, body
    a = json.loads(body)
    assert a["bank"].startswith("Ita") and a["check"]["status"] == "ok"
    assert len(a["transactions"]) == len(checking[1]) and a["ofx_name"] == "extrato itaú.ofx"

    rows = [{"ref": t["ref"], "date": t["date"], "amount": t["amount"], "description": t["description"]}
            for t in a["transactions"]]
    rows[1]["amount"] = "0,01"
    status, _, body = _post(server + "/api/review", {"id": a["id"], "rows": rows})
    assert status == 200 and json.loads(body)["check"]["status"] == "mismatch"

    rows[1]["amount"] = a["transactions"][1]["amount"]
    rows[2]["description"] = "DESCRIÇÃO EDITADA"
    status, headers, ofx = _post(server + "/api/ofx", {"id": a["id"], "rows": rows})
    assert status == 200 and "attachment" in headers["Content-Disposition"]
    tree = OFXTree()
    tree.parse(io.BytesIO(ofx))
    stmt = tree.convert().statements[0]
    assert len(stmt.transactions) == len(rows)
    assert any(t.name == "DESCRIÇÃO EDITADA"[:32] for t in stmt.transactions)

    status, _, body = _upload(server, card[0], options={"exclude_sweeps": False})
    b = json.loads(body)
    assert status == 200 and b["kind"] == "card"
    status, headers, z = _post(server + "/api/zip", {"items": [
        {"id": a["id"], "rows": rows}, {"id": b["id"], "options": {"invert_card_sign": True}}]})
    assert status == 200
    names = zipfile.ZipFile(io.BytesIO(z)).namelist()
    assert names == ["extrato itaú.ofx", card[0].stem + ".ofx"]


def test_password_flow_and_reconvert(server, tmp_path):
    pdf = tmp_path / "senha.pdf"
    make_pdf(pdf, ["Banco Inter", "Extrato", "Saldo anterior R$ 0,00",
                   "01/12/2025 Pix recebido R$ 10,00"], password="1234")
    status, _, body = _upload(server, pdf)
    info = json.loads(body)
    assert status == 401 and info["password_required"] and info["id"]
    status, _, body = _post(server + "/api/reconvert", {"id": info["id"], "options": {"password": "errada"}})
    assert status == 401 and json.loads(body)["error"] == "senha incorreta"
    status, _, body = _post(server + "/api/reconvert", {"id": info["id"], "options": {"password": "1234"}})
    assert status == 200, body
    assert json.loads(body)["bank_code"] == "077"


def test_bad_file_type(server, tmp_path):
    f = tmp_path / "notas.txt"
    f.write_text("oi")
    status, _, body = _upload(server, f)
    assert status == 400 and "não suportado" in json.loads(body)["error"]
