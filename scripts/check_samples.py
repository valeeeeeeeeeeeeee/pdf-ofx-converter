"""Quick comparison of parser output vs synthetic expectations (development helper)."""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tests.synth import CARD, CHECKING, build  # noqa: E402
from pdf_ofx.convert import convert_document  # noqa: E402
from pdf_ofx.extract import load_document  # noqa: E402

banks = sys.argv[1:] or list(CHECKING)
tmp = Path(tempfile.mkdtemp())
for bank in banks:
    for kind in ("checking", "card"):
        pdf, exp, _ = build(bank, kind, tmp)
        st = convert_document(load_document(pdf))
        got = [(t.date, t.amount) for t in st.transactions]
        want = [(d, a) for d, a, _ in exp]
        ok = got == want and st.bank_code != "000" and st.kind == kind
        desc_bad = [(k, t.description) for (_, _, k), t in zip(exp, st.transactions) if k.lower() not in t.memo.lower()]
        print(f"{'PASS' if ok else 'FAIL'} {bank:12} {kind:8} layout={st.layout} n={len(got)}/{len(want)} "
              f"check={st.check.status} flagged={len(st.flagged)} descbad={len(desc_bad)}")
        if not ok and "-v" not in sys.argv:
            for i, (g, w) in enumerate(zip(got + [None] * 5, want + [None] * 5)):
                if g != w:
                    print("    first diff at", i, "got", g, "want", w)
                    break
            if st.kind != kind or st.bank_code == "000":
                print("    detected", st.bank_name, st.kind)
