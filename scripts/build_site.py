"""Build the browser-only version of pdf-ofx into a static folder (published on GitHub Pages).

    python scripts/build_site.py --out _site

Everything the page needs is copied into the folder, so it never loads code from other sites:
Pyodide (Python in the browser) and a few of its packages, pdfminer.six + pdfplumber wheels,
pdf.js, tesseract.js with the Portuguese model, and this repository's ``pdf_ofx`` package.
Downloads are pinned and checked (npm sha512 integrity, Pyodide lock sha256, PyPI sha256), and
cached in ``~/.cache/pdf-ofx-site``.
"""
from __future__ import annotations

import argparse
import base64
import gzip
import hashlib
import io
import json
import shutil
import sys
import tarfile
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

PYODIDE = "314.0.8"
PDFJS = "6.5.438"
TESSERACT = "7.0.0"
TESSERACT_CORE = "7.0.0"
# Portuguese model from tessdata_fast, the one Linux distributions ship (and the command line was
# validated with); it reads these statements better than the npm-packaged models
TESSDATA_URL = "https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/4.1.0/por.traineddata"
TESSDATA_SHA256 = "c4932b937207a9514b7514d518b931a99938c02a28a5a5a553f8599ed58b7deb"
TESSDATA_POR_NPM = "1.0.0"  # "best" model, used only to re-read dates
WHEELS = {"pdfminer.six": "20260107", "pdfplumber": "0.11.10", "charset-normalizer": "3.4.7"}
# Pyodide packages loaded with loadPackage (cryptography is only needed for encrypted PDFs)
PYODIDE_PACKAGES = ["cryptography"]
PYODIDE_CDN = f"https://cdn.jsdelivr.net/pyodide/v{PYODIDE}/full/"

CACHE = Path.home() / ".cache" / "pdf-ofx-site"

CRYPTOGRAPHY_STUB = '''
import sys, types
def _unavailable(*a, **k):
    raise RuntimeError("PDF com senha: o módulo de criptografia não carregou neste navegador")
for name in ("cryptography", "cryptography.hazmat", "cryptography.hazmat.backends",
             "cryptography.hazmat.primitives", "cryptography.hazmat.primitives.ciphers"):
    sys.modules[name] = types.ModuleType(name)
sys.modules["cryptography.hazmat.backends"].default_backend = _unavailable
_c = sys.modules["cryptography.hazmat.primitives.ciphers"]
_c.Cipher = _unavailable
_c.algorithms = types.SimpleNamespace(AES=_unavailable, ARC4=_unavailable)
_c.modes = types.SimpleNamespace(CBC=_unavailable, ECB=_unavailable)
'''


def fetch(url: str, name: str) -> bytes:
    path = CACHE / name
    if path.exists():
        return path.read_bytes()
    print("download", url)
    req = urllib.request.Request(url, headers={"User-Agent": "pdf-ofx-site-build"})
    with urllib.request.urlopen(req, timeout=120) as r:
        data = r.read()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return data


def npm(pkg: str, version: str) -> tarfile.TarFile:
    meta = json.loads(fetch(f"https://registry.npmjs.org/{pkg}/{version}", f"npm/{pkg.replace('/', '_')}-{version}.json"))
    data = fetch(meta["dist"]["tarball"], f"npm/{pkg.replace('/', '_')}-{version}.tgz")
    algo, b64 = meta["dist"]["integrity"].split("-", 1)
    if base64.b64encode(hashlib.new(algo, data).digest()).decode() != b64:
        raise SystemExit(f"integrity check failed for {pkg}@{version}")
    return tarfile.open(fileobj=io.BytesIO(data), mode="r:gz")


def extract(tf: tarfile.TarFile, members: dict[str, Path]) -> None:
    for src, dst in members.items():
        f = tf.extractfile("package/" + src)
        if f is None:
            raise SystemExit(f"missing {src}")
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(f.read())


def pypi_wheel(name: str, version: str) -> tuple[str, bytes]:
    meta = json.loads(fetch(f"https://pypi.org/pypi/{name}/{version}/json", f"pypi/{name}-{version}.json"))
    for u in meta["urls"]:
        if u["packagetype"] == "bdist_wheel" and u["filename"].endswith("-py3-none-any.whl"):
            data = fetch(u["url"], f"pypi/{u['filename']}")
            if hashlib.sha256(data).hexdigest() != u["digests"]["sha256"]:
                raise SystemExit(f"sha256 mismatch for {u['filename']}")
            return u["filename"], data
    raise SystemExit(f"no pure-Python wheel for {name} {version}")


def pyodide_deps(lock: dict, names: list[str]) -> list[str]:
    seen: list[str] = []

    def walk(n):
        n = n.lower()
        if n in seen:
            return
        for d in lock["packages"][n].get("depends", []):
            walk(d)
        seen.append(n)

    for n in names:
        walk(n)
    return seen


def app_zip() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for p in sorted((ROOT / "pdf_ofx").rglob("*.py")):
            zf.write(p, p.relative_to(ROOT).as_posix())
    return buf.getvalue()


def csp(extra_connect: str = "") -> str:
    # connect-src limits where the page can send data: only this site (program files) and the
    # page's own blob:/data: URLs. A bank statement cannot leave the browser.
    return ("default-src 'self'; "
            "script-src 'self' 'unsafe-inline' 'unsafe-eval' 'wasm-unsafe-eval' blob:; "
            "worker-src 'self' blob:; "
            f"connect-src 'self' blob: data:{extra_connect}; "
            "img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; "
            "font-src 'self' data:; object-src 'none'; base-uri 'none'; form-action 'none'")


def build_id() -> str:
    """Short hash of the code the page runs (app.js + the Python package). It goes into the URLs
    of those files so a browser never mixes a cached old copy with a new page, and into
    version.json so an open or cached page can notice a newer deploy and reload."""
    h = hashlib.sha256((ROOT / "site" / "app.js").read_bytes())
    for p in sorted((ROOT / "pdf_ofx").rglob("*.py")):
        h.update(p.relative_to(ROOT).as_posix().encode() + b"\0" + p.read_bytes())
    return h.hexdigest()[:10]


def index_html(config: dict, extra_connect: str) -> str:
    from pdf_ofx import __version__
    from pdf_ofx.parsers.banks import BANKS

    html = (ROOT / "pdf_ofx" / "webui" / "index.html").read_text(encoding="utf-8")
    banks = [{"key": b.key, "code": b.code, "name": b.name} for b in BANKS]
    html = (html.replace("__TOKEN__", "")
                .replace("__BANKS__", json.dumps(banks, ensure_ascii=False))
                .replace("__VERSION__", f"{__version__} ({config['build']})")
                .replace("tudo processado neste computador", "tudo processado no seu navegador, nada é enviado"))
    head = (f'<meta http-equiv="Content-Security-Policy" content="{csp(extra_connect)}">\n'
            '<meta name="referrer" content="no-referrer">\n')
    html = html.replace('<meta charset="utf-8">\n', '<meta charset="utf-8">\n' + head, 1)
    html = html.replace('accept=".pdf,.png,.jpg,.jpeg,.tif,.tiff,.webp,.bmp"', 'accept=".pdf,.png,.jpg,.jpeg,.webp,.bmp"')
    privacy = ('<p class="small privacy">🔒 Seus extratos não saem deste computador: a conversão roda '
               'dentro do navegador e a página não tem permissão para enviar dados a nenhum servidor. '
               'Funciona até sem internet depois de aberta.</p>\n'
               '    <div id="engine-status" class="small" aria-live="polite"></div>\n')
    html = html.replace('    <input id="picker"', '    ' + privacy + '    <input id="picker"', 1)
    html = html.replace("</style>", ".privacy { margin: 10px 0 0; }\n#engine-status { margin-top: 8px; min-height: 18px; }\n</style>", 1)
    scripts = (f'<script>window.PDFOFX_CONFIG = {json.dumps(config, ensure_ascii=False)};</script>\n'
               '<script src="vendor/pyodide/pyodide.js"></script>\n'
               '<script src="vendor/tesseract/tesseract.min.js"></script>\n'
               f'<script src="app.js?v={config["build"]}"></script>\n')
    return html.replace("<script>\n\"use strict\";", scripts + "<script>\n\"use strict\";", 1)


def build(out: Path, offline_ok: bool = False) -> None:
    if out.exists():
        shutil.rmtree(out)
    vendor = out / "vendor"

    # Pyodide core
    tf = npm("pyodide", PYODIDE)
    core = ["pyodide.js", "pyodide.mjs", "pyodide.asm.mjs", "pyodide.asm.wasm", "python_stdlib.zip",
            "pyodide-lock.json"]
    names = set(tf.getnames())
    core += [n[len("package/"):] for n in ("package/pyodide.asm.js",) if n in names]
    extract(tf, {n: vendor / "pyodide" / n for n in core})
    lock = json.loads((vendor / "pyodide" / "pyodide-lock.json").read_text())
    package_base = None
    for name in pyodide_deps(lock, PYODIDE_PACKAGES):
        info = lock["packages"][name]
        try:
            data = fetch(PYODIDE_CDN + info["file_name"], "pyodide/" + info["file_name"])
        except Exception as exc:
            if not offline_ok:
                raise
            print(f"warning: {info['file_name']} not downloaded ({exc}); the page will use the CDN")
            package_base = PYODIDE_CDN
            continue
        if hashlib.sha256(data).hexdigest() != info["sha256"]:
            raise SystemExit(f"sha256 mismatch for {info['file_name']}")
        (vendor / "pyodide" / info["file_name"]).write_bytes(data)

    # pure-Python wheels from PyPI
    wheels = []
    for name, version in WHEELS.items():
        fname, data = pypi_wheel(name, version)
        (vendor / "wheels").mkdir(parents=True, exist_ok=True)
        (vendor / "wheels" / fname).write_bytes(data)
        wheels.append("vendor/wheels/" + fname)

    # pdf.js
    extract(npm("pdfjs-dist", PDFJS), {"build/pdf.min.mjs": vendor / "pdfjs" / "pdf.min.mjs",
                                       "build/pdf.worker.min.mjs": vendor / "pdfjs" / "pdf.worker.min.mjs"})
    # tesseract.js + core + Portuguese model
    extract(npm("tesseract.js", TESSERACT), {"dist/tesseract.min.js": vendor / "tesseract" / "tesseract.min.js",
                                             "dist/worker.min.js": vendor / "tesseract" / "worker.min.js"})
    tf = npm("tesseract.js-core", TESSERACT_CORE)
    extract(tf, {n[len("package/"):]: vendor / "tesseract-core" / Path(n).name
                 for n in tf.getnames() if n.startswith("package/tesseract-core") and n.endswith("lstm.wasm.js")})
    extract(npm("@tesseract.js-data/por", TESSDATA_POR_NPM),
            {"4.0.0_best_int/por.traineddata.gz": vendor / "tessdata-best" / "por.traineddata.gz"})
    model = fetch(TESSDATA_URL, "tessdata/por-fast-4.1.0.traineddata")
    if hashlib.sha256(model).hexdigest() != TESSDATA_SHA256:
        raise SystemExit("sha256 mismatch for por.traineddata")
    (vendor / "tessdata").mkdir(parents=True, exist_ok=True)
    (vendor / "tessdata" / "por.traineddata.gz").write_bytes(gzip.compress(model, mtime=0))

    (out / "py").mkdir(parents=True, exist_ok=True)
    (out / "py" / "pdf_ofx.zip").write_bytes(app_zip())
    shutil.copy(ROOT / "site" / "app.js", out / "app.js")

    bid = build_id()
    (out / "version.json").write_text(json.dumps({"build": bid}), encoding="utf-8")
    config = {
        "pyodide": "vendor/pyodide/",
        "pyodidePackages": PYODIDE_PACKAGES,
        "wheels": wheels,
        "pythonApp": f"py/pdf_ofx.zip?v={bid}",
        "build": bid,
        "pdfjs": "./vendor/pdfjs/pdf.min.mjs",
        "pdfjsWorker": "vendor/pdfjs/pdf.worker.min.mjs",
        "tesseract": {"workerPath": "vendor/tesseract/worker.min.js", "corePath": "vendor/tesseract-core",
                      "langPath": "vendor/tessdata", "langPathBest": "vendor/tessdata-best"},
        "cryptographyStub": CRYPTOGRAPHY_STUB,
    }
    extra = ""
    if package_base:
        config["packageBaseUrl"] = package_base
        extra = " https://cdn.jsdelivr.net"
    (out / "index.html").write_text(index_html(config, extra), encoding="utf-8")
    (out / ".nojekyll").write_text("")
    size = sum(p.stat().st_size for p in out.rglob("*") if p.is_file())
    print(f"site built in {out} ({size / 1e6:.1f} MB)")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", default="_site")
    ap.add_argument("--offline-ok", action="store_true",
                    help="if Pyodide packages cannot be downloaded, let the page load them from the CDN")
    a = ap.parse_args()
    build(Path(a.out).resolve(), offline_ok=a.offline_ok)


if __name__ == "__main__":
    main()
