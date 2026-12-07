"""Step 3: realistic synthetic statements and bills for all 13 banks (tests/synth.py).

For each bank and document type: parsed rows equal the expected rows (dates incl. Dec->Jan
rollover, signed amounts), descriptions found, the OFX passes ofxtools' parser, FITIDs are unique
and stable, card purchases are debits, and converting twice gives byte-identical output.
"""
from datetime import datetime
from io import BytesIO

import pytest
from ofxtools.Parser import OFXTree

from pdf_ofx.convert import convert_document
from pdf_ofx.extract import load_document
from pdf_ofx.ofx import to_ofx

from .synth import CHECKING, build

NOW = datetime(2026, 1, 20, 9, 0)
CASES = [(b, k) for b in CHECKING for k in ("checking", "card")]


def convert(pdf):
    return convert_document(load_document(pdf))


@pytest.fixture(scope="module")
def outdir(tmp_path_factory):
    return tmp_path_factory.mktemp("samples")


@pytest.mark.parametrize("bank,kind", CASES)
def test_sample(bank, kind, outdir):
    pdf, exp, _ = build(bank, kind, outdir)
    st = convert(pdf)
    assert st.kind == kind
    assert st.bank_code != "000", "bank not detected"
    assert not st.layout.startswith("generic"), f"fell back to {st.layout}"
    got = [(t.date, t.amount) for t in st.transactions]
    assert got == [(d, a) for d, a, _ in exp]
    for (_, _, key), t in zip(exp, st.transactions):
        assert key.lower() in t.memo.lower(), (key, t.memo)
    assert st.check.status != "mismatch", st.check.detail
    assert not any("sem data" in w for w in st.warnings), st.warnings
    if kind == "card":
        assert st.check.status == "ok", st.check.detail

    data = to_ofx(st, now=NOW)
    tree = OFXTree()
    tree.parse(BytesIO(data))
    ofx = tree.convert()
    s = ofx.statements[0]
    trs = list(s.transactions)
    assert len(trs) == len(exp)
    assert len({t.fitid for t in trs}) == len(trs), "FITIDs must be unique"
    for t, (_, amount, _) in zip(trs, exp):
        assert t.trnamt == amount
        assert t.trntype == ("CREDIT" if amount > 0 else "DEBIT")
    if kind == "card":
        assert all(t.trnamt < 0 for t, e in zip(trs, exp) if "PARC" not in t.memo.upper() and e[1] < 0)

    # re-run: identical bytes (stable FITIDs, deterministic writer)
    assert to_ofx(convert(pdf), now=NOW) == data


needs_tesseract = pytest.mark.skipif(__import__("shutil").which("tesseract") is None, reason="tesseract not installed")


@needs_tesseract
@pytest.mark.parametrize("bank,kind", CASES)
def test_degraded_scan(bank, kind, outdir):
    """150 DPI + skew + noise + JPEG through OCR: rows must match exactly, or the problem must be
    visible in the review summary (never silently wrong)."""
    from .helpers import degrade
    from .synth import card_scenario, checking_scenario

    sc = checking_scenario(n=18) if kind == "checking" else card_scenario(n=10)
    pdf, exp, _ = build(bank, kind, outdir, scenario=sc)
    scan = degrade(pdf, outdir / f"{bank}-{kind}-scan.pdf", dpi=150, skew=-1.2, noise=30, blur=0.4, jpeg=45)
    st = convert(scan)
    assert st.used_ocr
    got = [(t.date, t.amount) for t in st.transactions]
    want = [(d, a) for d, a, _ in exp]
    if got != want:
        visible = st.check.status == "mismatch" or st.flagged or any("sem data" in w for w in st.warnings)
        assert visible, f"silent OCR error: {set(got) ^ set(want)}"
