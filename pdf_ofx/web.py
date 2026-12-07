"""Local web UI: ``pdf-ofx ui`` opens a page on 127.0.0.1 to drop PDFs/images, review and fix the
transactions, and download the OFX. Nothing leaves the computer: the server only listens on the
loopback address and every file is processed in this process.
"""
from __future__ import annotations

import io
import json
import logging
import secrets
import shutil
import tempfile
import threading
import time
import webbrowser
import zipfile
from dataclasses import dataclass, field
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from pathlib import Path
from urllib.parse import unquote

from . import __version__
from .convert import Options, apply_card_date, convert_document
from .extract import PasswordRequired, load_document
from .models import Statement
from .ofx import to_ofx
from .parsers.banks import BANKS
from .review import ReviewError, apply_review
from .summary import to_dict

log = logging.getLogger(__name__)

MAX_UPLOAD = 80 * 1024 * 1024
ALLOWED_SUFFIXES = {".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".webp", ".bmp"}
# pdfium and Tesseract are not thread-safe / are CPU heavy: one conversion at a time
_convert_lock = threading.Lock()


@dataclass
class Item:
    filename: str
    data: bytes
    statement: Statement | None = None
    password: str | None = None
    extra: dict = field(default_factory=dict)


class Store:
    def __init__(self):
        self.items: dict[str, Item] = {}
        self.lock = threading.Lock()

    def add(self, item: Item) -> str:
        key = secrets.token_hex(8)
        with self.lock:
            self.items[key] = item
        return key

    def get(self, key: str) -> Item:
        with self.lock:
            item = self.items.get(key)
        if item is None:
            raise LookupError("arquivo não encontrado (recarregue a página)")
        return item


def ofx_name(filename: str) -> str:
    return (Path(filename).stem or "extrato") + ".ofx"


def remove_tree(path: Path, attempts: int = 5, delay: float = 0.1) -> bool:
    """Delete a temp folder without ever raising. On Windows a file can stay locked for a moment
    (antivirus/indexer scanning it), and a failed cleanup must not hide the real result or error."""
    for i in range(attempts):
        try:
            shutil.rmtree(path)
            return True
        except FileNotFoundError:
            return True
        except OSError as exc:
            if i == attempts - 1:
                log.warning("não foi possível apagar %s: %s", path, exc)
                return False
            time.sleep(delay * (i + 1))
    return False


def convert_item(item: Item, opts: dict) -> dict:
    """Convert (or re-convert with new options) one uploaded file; returns the UI payload."""
    suffix = Path(item.filename).suffix.lower()
    if suffix not in ALLOWED_SUFFIXES:
        raise ValueError(f"tipo de arquivo não suportado: {suffix or '(sem extensão)'}")
    password = opts.get("password") or item.password
    with _convert_lock:
        tmp = Path(tempfile.mkdtemp(prefix="pdf-ofx-"))
        try:
            path = tmp / ("input" + suffix)
            path.write_bytes(item.data)
            doc = load_document(path, password=password, ocr=opts.get("ocr") or "auto",
                                ocr_engine=opts.get("ocr_engine") or "tesseract")
            st = convert_document(doc, Options(bank=opts.get("bank") or None, kind=opts.get("kind") or None,
                                               exclude_sweeps=bool(opts.get("exclude_sweeps"))))
        finally:
            remove_tree(tmp)
    item.password = password
    item.statement = st
    return payload(st, item)


def payload(st: Statement, item: Item) -> dict:
    d = to_dict(st)
    d["filename"] = item.filename
    d["ofx_name"] = ofx_name(item.filename)
    d["flagged"] = len(st.flagged)
    return d


def build_ofx(item: Item, edits: dict) -> tuple[Statement, bytes]:
    if item.statement is None:
        raise ValueError("arquivo ainda não convertido")
    st = apply_review(item.statement, edits)
    opts = edits.get("options") or {}
    apply_card_date(st, opts.get("card_date") or "purchase")
    if not st.transactions:
        raise ValueError("nenhum lançamento incluído")
    data = to_ofx(st, invert_card_sign=bool(opts.get("invert_card_sign")),
                  ascii_only=bool(opts.get("ascii")), detailed_types=bool(opts.get("detailed_types")))
    return st, data


def index_html(token: str) -> bytes:
    html = resources.files("pdf_ofx").joinpath("webui/index.html").read_text(encoding="utf-8")
    banks = [{"key": b.key, "code": b.code, "name": b.name} for b in BANKS]
    return (html.replace("__TOKEN__", token)
                .replace("__BANKS__", json.dumps(banks, ensure_ascii=False))
                .replace("__VERSION__", __version__)).encode("utf-8")


def make_handler(store: Store, token: str, allowed_hosts: set[str]):
    class Handler(BaseHTTPRequestHandler):
        server_version = "pdf-ofx"
        sys_version = ""

        def log_message(self, fmt, *args):  # quiet by default
            log.info("%s - " + fmt, self.address_string(), *args)

        # ---- helpers
        def _send(self, status: int, body: bytes, ctype: str, extra: dict | None = None):
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _json(self, obj, status: int = 200):
            self._send(status, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

        def _error(self, status: int, msg: str, **extra):
            self._json({"error": msg, **extra}, status)

        def _host_ok(self) -> bool:
            # blocks DNS-rebinding: only requests addressed to the loopback name we serve on
            return (self.headers.get("Host") or "").lower() in allowed_hosts

        def _api_ok(self) -> bool:
            return secrets.compare_digest(self.headers.get("X-Token") or "", token)

        def _body(self) -> bytes:
            n = int(self.headers.get("Content-Length") or 0)
            if n > MAX_UPLOAD:
                raise OverflowError
            return self.rfile.read(n) if n else b""

        def _json_body(self) -> dict:
            raw = self._body()
            return json.loads(raw.decode("utf-8")) if raw else {}

        # ---- routes
        def do_GET(self):
            if not self._host_ok():
                return self._error(HTTPStatus.FORBIDDEN, "host não permitido")
            if self.path in ("/", "/index.html"):
                return self._send(200, index_html(token), "text/html; charset=utf-8",
                                  {"Content-Security-Policy": "default-src 'self'; style-src 'unsafe-inline'; "
                                                              "script-src 'unsafe-inline'; img-src data:"})
            if self.path == "/health":
                return self._json({"ok": True, "version": __version__})
            return self._error(HTTPStatus.NOT_FOUND, "não encontrado")

        def do_POST(self):
            if not self._host_ok():
                return self._error(HTTPStatus.FORBIDDEN, "host não permitido")
            if not self._api_ok():
                return self._error(HTTPStatus.FORBIDDEN, "token inválido (recarregue a página)")
            try:
                route = {
                    "/api/upload": self._upload,
                    "/api/reconvert": self._reconvert,
                    "/api/review": self._review,
                    "/api/ofx": self._ofx,
                    "/api/zip": self._zip,
                    "/api/forget": self._forget,
                }.get(self.path)
                if route is None:
                    return self._error(HTTPStatus.NOT_FOUND, "não encontrado")
                return route()
            except OverflowError:
                return self._error(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "arquivo grande demais (máx. 80 MB)")
            except PasswordRequired:
                return self._error(HTTPStatus.UNAUTHORIZED, "PDF protegido por senha", password_required=True)
            except (ReviewError, ValueError, LookupError) as exc:
                return self._error(HTTPStatus.BAD_REQUEST, str(exc))
            except RuntimeError as exc:  # e.g. OCR engine missing
                return self._error(HTTPStatus.INTERNAL_SERVER_ERROR, str(exc))
            except Exception as exc:  # pragma: no cover - keep the UI alive, log the bug
                log.exception("erro inesperado")
                return self._error(HTTPStatus.INTERNAL_SERVER_ERROR, f"erro inesperado: {exc}")

        def _upload(self):
            filename = unquote(self.headers.get("X-Filename") or "arquivo.pdf")
            filename = Path(filename.replace("\\", "/")).name or "arquivo.pdf"
            opts = json.loads(unquote(self.headers.get("X-Options") or "{}"))
            data = self._body()
            if not data:
                raise ValueError("arquivo vazio")
            item = Item(filename=filename, data=data)
            key = store.add(item)
            try:
                result = convert_item(item, opts)
            except PasswordRequired:
                return self._error(HTTPStatus.UNAUTHORIZED, "PDF protegido por senha",
                                   password_required=True, id=key)
            result["id"] = key
            return self._json(result)

        def _reconvert(self):
            req = self._json_body()
            item = store.get(req.get("id", ""))
            try:
                result = convert_item(item, req.get("options") or {})
            except PasswordRequired:
                wrong = bool((req.get("options") or {}).get("password"))
                return self._error(HTTPStatus.UNAUTHORIZED, "senha incorreta" if wrong else "PDF protegido por senha",
                                   password_required=True, id=req.get("id"))
            result["id"] = req["id"]
            return self._json(result)

        def _review(self):
            req = self._json_body()
            item = store.get(req.get("id", ""))
            if item.statement is None:
                raise ValueError("arquivo ainda não convertido")
            st = apply_review(item.statement, req)
            result = payload(st, item)
            result["id"] = req["id"]
            return self._json(result)

        def _ofx(self):
            req = self._json_body()
            item = store.get(req.get("id", ""))
            _, data = build_ofx(item, req)
            name = ofx_name(item.filename)
            return self._send(200, data, "application/x-ofx",
                              {"Content-Disposition": f"attachment; filename*=UTF-8''{_quote(name)}"})

        def _zip(self):
            req = self._json_body()
            buf = io.BytesIO()
            used: set[str] = set()
            with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
                for entry in req.get("items") or []:
                    item = store.get(entry.get("id", ""))
                    _, data = build_ofx(item, entry)
                    name = ofx_name(item.filename)
                    base, n = name[:-4], 2
                    while name in used:
                        name, n = f"{base} ({n}).ofx", n + 1
                    used.add(name)
                    zf.writestr(name, data)
            if not used:
                raise ValueError("nenhum arquivo pronto para baixar")
            return self._send(200, buf.getvalue(), "application/zip",
                              {"Content-Disposition": "attachment; filename=ofx.zip"})

        def _forget(self):
            req = self._json_body()
            with store.lock:
                store.items.pop(req.get("id", ""), None)
            return self._json({"ok": True})

    return Handler


def _quote(name: str) -> str:
    from urllib.parse import quote

    return quote(name, safe="")


def running_instance(host: str, port: int, timeout: float = 1.0) -> str | None:
    """URL of a pdf-ofx UI of this same version already serving on ``port``, else None.
    A different version (an old copy left open after an update) is not reused."""
    import urllib.request

    url = f"http://{'[::1]' if host == '::1' else host}:{port}/"
    try:
        with urllib.request.urlopen(url + "health", timeout=timeout) as r:
            info = json.loads(r.read().decode("utf-8"))
    except Exception:
        return None
    return url if info.get("ok") and info.get("version") == __version__ else None


def serve(host: str = "127.0.0.1", port: int = 8765, open_browser: bool = True) -> None:
    if host not in ("127.0.0.1", "localhost", "::1"):
        raise SystemExit("por segurança a interface só escuta no próprio computador (127.0.0.1)")
    running = running_instance(host, port)
    if running:  # already open (e.g. its window was left behind): reuse it instead of starting a 2nd copy
        print(f"pdf-ofx {__version__}: a interface já está aberta em {running}")
        if open_browser:
            webbrowser.open(running)
        return
    token = secrets.token_urlsafe(24)
    store = Store()
    httpd = None
    for p in [port] + list(range(port + 1, port + 20)) + [0]:
        try:
            httpd = ThreadingHTTPServer((host, p), make_handler(store, token, set()))
            break
        except OSError:
            continue
    if httpd is None:  # pragma: no cover
        raise SystemExit("não foi possível abrir uma porta local")
    real_port = httpd.server_address[1]
    allowed = {f"127.0.0.1:{real_port}", f"localhost:{real_port}", f"[::1]:{real_port}"}
    httpd.RequestHandlerClass = make_handler(store, token, allowed)
    url = f"http://127.0.0.1:{real_port}/"
    print(f"pdf-ofx {__version__}: interface aberta em {url}")
    print("Os arquivos são processados neste computador. Ctrl+C para encerrar.")
    if open_browser:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nencerrado")
    finally:
        httpd.server_close()


def main(argv: list[str] | None = None) -> int:
    import argparse

    ap = argparse.ArgumentParser(prog="pdf-ofx-ui", description="Abre a interface local do conversor PDF → OFX")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no-browser", action="store_true", help="não abre o navegador automaticamente")
    ap.add_argument("-v", "--verbose", action="store_true")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO if a.verbose else logging.WARNING, format="%(message)s")
    serve(port=a.port, open_browser=not a.no_browser)
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
