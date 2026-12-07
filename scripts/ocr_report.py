"""Run every bank layout through degraded scans + OCR and print a pass/fail table (markdown).

Usage: python scripts/ocr_report.py [--engine tesseract|rapidocr] [bank ...]
"""
import argparse
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tests.helpers import degrade  # noqa: E402
from tests.synth import CHECKING, card_scenario, checking_scenario, build  # noqa: E402
from pdf_ofx.convert import convert_document  # noqa: E402
from pdf_ofx.extract import load_document  # noqa: E402

PROFILES = {
    "300dpi": dict(dpi=300),
    "150dpi": dict(dpi=150),
    "skew 1.5°": dict(dpi=200, skew=1.5),
    "noise+jpeg": dict(dpi=200, noise=40, blur=0.5, jpeg=35),
    "all three": dict(dpi=150, skew=-1.2, noise=30, blur=0.4, jpeg=45),
}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("banks", nargs="*")
    ap.add_argument("--engine", default="tesseract")
    ap.add_argument("--profiles", nargs="*", default=list(PROFILES))
    a = ap.parse_args()
    banks = a.banks or list(CHECKING)
    tmp = Path(tempfile.mkdtemp())
    print("| bank | doc | " + " | ".join(a.profiles) + " |")
    print("|---|---|" + "---|" * len(a.profiles))
    totals = {p: [0, 0] for p in a.profiles}
    for bank in banks:
        for kind in ("checking", "card"):
            sc = checking_scenario(n=18) if kind == "checking" else card_scenario(n=10)
            pdf, exp, _ = build(bank, kind, tmp, scenario=sc)
            want = [(d, x) for d, x, _ in exp]
            cells = []
            for prof in a.profiles:
                t0 = time.time()
                scan = degrade(pdf, tmp / f"{bank}-{kind}-{prof[:3]}.pdf", **PROFILES[prof])
                st = convert_document(load_document(scan, ocr_engine=a.engine))
                got = [(t.date, t.amount) for t in st.transactions]
                hits = sum(1 for g in got if g in want)
                ok = got == want
                totals[prof][0] += ok
                totals[prof][1] += 1
                visible = (st.check and st.check.status == "mismatch") or st.flagged or \
                    any("sem data" in w for w in st.warnings)
                tag = "" if ok else (", flagged" if visible else ", SILENT")
                cells.append(("PASS" if ok else f"FAIL {hits}/{len(want)}{tag}") + f" ({time.time() - t0:.0f}s)")
            print(f"| {bank} | {kind} | " + " | ".join(cells) + " |", flush=True)
    print("| **total** | | " + " | ".join(f"{v[0]}/{v[1]}" for v in totals.values()) + " |")


if __name__ == "__main__":
    main()
