"""End-to-end check of the browser version: builds synthetic statements, converts them in Chromium
through the built site, and compares with the command-line conversion.

    python scripts/build_site.py --out _site
    python scripts/site_e2e.py _site            # needs node + playwright (npm i playwright)

Text PDFs must match the command line exactly (same transactions, same check). Scanned PDFs and
photos go through tesseract.js, so they are compared with the synthetic expectations instead.
``--no-password`` skips the encrypted PDF (for builds without Pyodide's cryptography package).
"""
from __future__ import annotations

import argparse
import functools
import http.server
import json
import subprocess
import sys
import tempfile
import threading
import zipfile
from datetime import date
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from pdf_ofx.convert import convert_document  # noqa: E402
from pdf_ofx.extract import load_document  # noqa: E402
from pdf_ofx.summary import to_dict  # noqa: E402
from tests.helpers import degrade, make_pdf, render_png  # noqa: E402
from tests.synth import CHECKING, build, checking_scenario  # noqa: E402

PASSWORD = "1234"


# scan profiles for --ocr-all (the hard one is the "all three" profile of scripts/ocr_report.py)
PROFILES = {"normal": dict(dpi=200, skew=0.8, noise=15),
            "dificil": dict(dpi=150, skew=-1.2, noise=30, blur=0.4, jpeg=45)}


def samples(tmp: Path, with_password: bool, ocr_all: str | None):
    text, ocr = [], []
    for bank in CHECKING:
        for kind in ("checking", "card"):
            pdf, exp, _ = build(bank, kind, tmp)
            text.append(pdf)
            if ocr_all:
                ocr.append((degrade(pdf, tmp / f"{bank}-{kind}-escaneado.pdf", **PROFILES[ocr_all]), exp))
    if ocr_all:
        return text, ocr, None
    (tmp / "src").mkdir()
    scan_src, exp_scan, _ = build("inter", "checking", tmp / "src", scenario=checking_scenario(n=15))
    ocr.append((degrade(scan_src, tmp / "inter-escaneado.pdf", skew=1.2, noise=20), exp_scan))
    # a photo is one page: keep the statement short enough to fit
    photo_src, exp_photo, _ = build("itau", "checking", tmp / "src", scenario=checking_scenario(n=12))
    ocr.append((render_png(photo_src, tmp / "itau-foto.png", dpi=200), exp_photo))
    locked = None
    if with_password:
        locked = make_pdf(tmp / "itau-senha.pdf", [
            "Itaú Unibanco S.A. extrato conta corrente", "agência 1234 conta 12345-6",
            "período: 01/12/2025 a 31/12/2025", "data lançamento valor (R$) saldo (R$)",
            "01/12/2025 SALDO ANTERIOR 100,00", "02/12/2025 PIX RECEBIDO JOAO 10,00 110,00",
            "03/12/2025 PAG BOLETO LUZ -30,00 80,00"], password=PASSWORD)
    return text, ocr, locked


def serve(site: Path):
    class Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *args):
            pass

    handler = functools.partial(Quiet, directory=str(site))
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd, f"http://127.0.0.1:{httpd.server_address[1]}/"


def tx_key(d: dict) -> list:
    return [(t["date"], Decimal(t["amount"]), t["description"]) for t in d["transactions"]]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("site")
    ap.add_argument("--no-password", action="store_true")
    ap.add_argument("--ocr-all", choices=list(PROFILES),
                    help="also convert a scanned copy of every sample with this scan profile (slow)")
    a = ap.parse_args()
    tmp = Path(tempfile.mkdtemp(prefix="site-e2e-"))
    text, ocr, locked = samples(tmp, not a.no_password, a.ocr_all)
    files = text + [p for p, _ in ocr] + ([locked] if locked else [])
    httpd, url = serve(Path(a.site).resolve())
    out = tmp / "result.json"
    try:
        subprocess.run(["node", str(ROOT / "site" / "e2e.js"), url, str(out), PASSWORD, *map(str, files)],
                       check=True, timeout=1800)
    finally:
        httpd.shutdown()
    res = json.loads(out.read_text())
    got = res["results"]
    fails = []

    for pdf in text + ([locked] if locked else []):
        want = to_dict(convert_document(load_document(pdf, password=PASSWORD if pdf == locked else None)))
        d = got.get(pdf.name)
        if d is None:
            fails.append(f"{pdf.name}: sem resultado")
            continue
        for k in ("bank_code", "kind", "layout", "count", "total_in", "total_out", "check"):
            if d[k] != want[k]:
                fails.append(f"{pdf.name}: {k} {d[k]!r} != {want[k]!r}")
        if tx_key(d) != tx_key(want):
            fails.append(f"{pdf.name}: lançamentos diferentes da linha de comando")
    for path, exp in ocr:
        d = got.get(path.name)
        if d is None:
            fails.append(f"{path.name}: sem resultado")
            continue
        g = [(date.fromisoformat(t["date"]), Decimal(t["amount"])) for t in d["transactions"]]
        w = [(dt, amt) for dt, amt, _ in exp]
        if g != w:
            fails.append(f"{path.name} (OCR): {len(g)} lançamentos, esperado {len(w)}; "
                         f"primeira diferença: {next(((x, y) for x, y in zip(g, w) if x != y), None)}")
    external = set(res["external"])
    if '"packageBaseUrl"' in (Path(a.site) / "index.html").read_text(encoding="utf-8"):
        # local builds that could not download Pyodide's packages let the page try the CDN
        external = {u for u in external if not u.startswith("https://cdn.jsdelivr.net/pyodide/")}
    if external:
        fails.append("a página acessou outros sites: " + ", ".join(sorted(external)[:5]))
    if res["errors"]:
        fails.append("erros no console: " + " / ".join(res["errors"][:3]))
    if res["zip"]:
        with zipfile.ZipFile(res["zip"]) as zf:
            n = len(zf.namelist())
        if n != sum(1 for d in got.values() if d["count"]):
            fails.append(f"zip com {n} OFX, esperado {len(files)}")
    else:
        fails.append("zip não foi baixado")

    print(f"{len(files)} arquivos convertidos no navegador em {res['seconds']:.0f}s")
    for line in res["list"]:
        print("  ", line)
    for f in fails:
        print("FALHA", f)
    print("OK" if not fails else f"{len(fails)} falha(s)")
    return 1 if fails else 0


if __name__ == "__main__":
    raise SystemExit(main())
