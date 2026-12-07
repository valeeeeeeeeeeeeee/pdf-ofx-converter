from datetime import date, datetime
from decimal import Decimal as D
import shutil

import pytest

from pdf_ofx.cli import main
from pdf_ofx.convert import Options, convert_document
from pdf_ofx.extract import PasswordRequired, load_document
from pdf_ofx.models import Statement, Transaction
from pdf_ofx.ofx import fitids, to_ofx

from .helpers import image_only_pdf, make_pdf, render_png

ITAU_ROWS = [
    "Itaú Unibanco S.A.   extrato mensal   nov 2025",
    "agência 1234  conta 56789-0",
    [(40, "data"), (100, "lançamentos"), (380, "valor (R$)"), (470, "saldo (R$)")],
    [(40, "31/10"), (100, "SALDO ANTERIOR"), (470, "1.000,00")],
    [(40, "03/11"), (100, "PIX RECEBIDO JOÃO"), (380, "200,00")],
    [(40, "04/11"), (100, "TAR MENSALIDADE"), (380, "30,00-"), (470, "1.170,00")],
]


def _parse_ofx(data: bytes):
    from io import BytesIO

    from ofxtools.Parser import OFXTree

    tree = OFXTree()
    tree.parse(BytesIO(data))
    return tree.convert()


def checking_stmt():
    return Statement("341", "Itaú", "checking", [
        Transaction(date(2025, 11, 3), D("200.00"), "PIX RECEBIDO JOÃO & CIA"),
        Transaction(date(2025, 11, 3), D("200.00"), "PIX RECEBIDO JOÃO & CIA"),
        Transaction(date(2025, 11, 4), D("-30.00"), "TAR MENSALIDADE"),
    ], branch="1234", account="56789-0", opening_balance=D("1000"), closing_balance=D("1370"),
        period_start=date(2025, 11, 1), period_end=date(2025, 11, 30))


def test_ofx_checking_parses_with_ofxtools():
    data = to_ofx(checking_stmt(), now=datetime(2025, 12, 1))
    assert data.startswith(b"OFXHEADER:100\r\nDATA:OFXSGML\r\nVERSION:102")
    assert "JOÃO".encode("cp1252") in data  # cp1252, not UTF-8
    ofx = _parse_ofx(data)
    stmt = ofx.statements[0]
    assert stmt.account.bankid == "341" and stmt.account.acctid == "56789-0"
    assert [t.trnamt for t in stmt.transactions] == [D("200.00"), D("200.00"), D("-30.00")]
    assert stmt.balance.balamt == D("1370.00")
    assert len({t.fitid for t in stmt.transactions}) == 3


def test_fitids_are_stable_and_ignore_description():
    a = checking_stmt()
    b = checking_stmt()
    b.transactions[2].description = "TAR MENSAL1DADE"  # OCR noise
    assert fitids(a) == fitids(b)


def test_ofx_card_and_invert():
    st = Statement("260", "Nubank", "card", [
        Transaction(date(2025, 12, 28), D("-23.90"), "Uber"),
        Transaction(date(2026, 1, 2), D("500.00"), "Pagamento"),
    ], card_last4="1234", due_date=date(2026, 1, 12), bill_total=D("23.90"))
    ofx = _parse_ofx(to_ofx(st))
    s = ofx.statements[0]
    assert s.account.acctid == "XXXX1234"
    assert [t.trnamt for t in s.transactions] == [D("-23.90"), D("500.00")]
    assert s.balance.balamt == D("-23.90")
    inv = _parse_ofx(to_ofx(st, invert_card_sign=True)).statements[0]
    assert [t.trnamt for t in inv.transactions] == [D("23.90"), D("-500.00")]


def test_ascii_and_name_limit():
    st = checking_stmt()
    st.transactions[0].description = "TRANSFERÊNCIA RECEBIDA PELO PIX DE UM NOME MUITO LONGO"
    data = to_ofx(st, ascii_only=True).decode("cp1252")
    assert "TRANSFERENCIA" in data
    name = data.split("<NAME>")[1].split("</NAME>")[0]
    assert len(name) <= 32


def test_password_protected_pdf(tmp_path):
    pdf = make_pdf(tmp_path / "p.pdf", ITAU_ROWS, password="12345")
    with pytest.raises(PasswordRequired):
        load_document(pdf)
    st = convert_document(load_document(pdf, password="12345"))
    assert len(st.transactions) == 2


def test_cli_convert(tmp_path, capsys):
    pdf = make_pdf(tmp_path / "itau.pdf", ITAU_ROWS)
    out = tmp_path / "out.ofx"
    assert main(["convert", str(pdf), "-o", str(out)]) == 0
    text = capsys.readouterr().out
    assert "Itaú Unibanco (341)" in text and "Lançamentos: 2" in text
    assert _parse_ofx(out.read_bytes()).statements[0].transactions[0].trnamt == D("200.00")


def test_cli_json_and_detect(tmp_path, capsys):
    pdf = make_pdf(tmp_path / "itau.pdf", ITAU_ROWS)
    assert main(["convert", str(pdf), "-o", str(tmp_path / "o.ofx"), "--json"]) == 0
    import json

    d = json.loads(capsys.readouterr().out)
    assert d["bank_code"] == "341" and d["count"] == 2 and d["check"]["status"] == "ok"
    assert main(["detect", str(pdf)]) == 0
    assert "Itaú" in capsys.readouterr().out


needs_tesseract = pytest.mark.skipif(shutil.which("tesseract") is None, reason="tesseract not installed")


@needs_tesseract
def test_ocr_scanned_pdf(tmp_path):
    rows = [
        "Itau Unibanco S.A.   extrato mensal   nov 2025",
        [(40, "31/10"), (100, "SALDO ANTERIOR"), (470, "1.000,00")],
        [(40, "03/11"), (100, "PIX RECEBIDO FULANO"), (380, "200,00")],
        [(40, "04/11"), (100, "TAR MENSALIDADE"), (380, "30,00-"), (470, "1.170,00")],
        [(40, "12/11"), (100, "PAGTO BOLETO ENERGIA"), (380, "1.234,56-"), (470, "-64,56")],
    ]
    pdf = make_pdf(tmp_path / "t.pdf", rows, font_size=11, leading=18)
    scanned = image_only_pdf(render_png(pdf, tmp_path / "t.png", dpi=200), tmp_path / "scan.pdf")
    doc = load_document(scanned)
    assert doc.used_ocr
    st = convert_document(doc)
    assert st.bank_code == "341"
    assert [t.amount for t in st.transactions] == [D("200.00"), D("-30.00"), D("-1234.56")]
    assert any("OCR" in w for w in st.warnings)


@needs_tesseract
def test_ocr_image_input(tmp_path):
    rows = [
        "PagSeguro Internet Instituicao de Pagamento S.A.   Extrato da conta",
        "03/11/2025 Pix recebido FULANO R$ 100,00",
        "04/11/2025 Pagamento de boleto -R$ 40,00",
    ]
    pdf = make_pdf(tmp_path / "pb.pdf", rows, font_size=11, leading=18)
    png = render_png(pdf, tmp_path / "pb.png", dpi=200)
    st = convert_document(load_document(png))
    assert st.bank_code == "290"
    assert [t.amount for t in st.transactions] == [D("100.00"), D("-40.00")]
