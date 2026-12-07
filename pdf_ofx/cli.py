"""Command line: ``pdf-ofx convert extrato.pdf`` (see ``pdf-ofx --help``)."""
from __future__ import annotations

import argparse
import getpass
import json
import logging
import sys
from pathlib import Path

from . import __version__
from .convert import Options, apply_card_date, convert_document, detect_bank, detect_kind
from .extract import PasswordRequired, document_lines, load_document
from .ofx import to_ofx
from .parsers.banks import BANKS
from .summary import render, to_dict


def _load(args):
    password = args.password
    while True:
        try:
            return load_document(args.input, password=password, ocr=args.ocr, ocr_engine=args.ocr_engine)
        except PasswordRequired:
            if password is not None or not sys.stdin.isatty():
                sys.exit(f"erro: {args.input} está protegido por senha (use --password)")
            password = getpass.getpass("PDF protegido por senha. Senha: ")


def cmd_convert(args) -> int:
    doc = _load(args)
    st = convert_document(doc, Options(bank=args.bank, kind=args.kind, exclude_sweeps=args.exclude_sweeps,
                                       branch=args.branch, account=args.account))
    apply_card_date(st, args.card_date)
    if args.json:
        print(json.dumps(to_dict(st), ensure_ascii=False, indent=2))
    else:
        print(render(st, show_all=args.show_all))
    if not st.transactions:
        print("\nNenhum lançamento encontrado; OFX não gerado.", file=sys.stderr)
        return 2
    out = Path(args.output) if args.output else Path(args.input).with_suffix(".ofx")
    out.write_bytes(to_ofx(st, invert_card_sign=args.invert_card_sign, ascii_only=args.ascii,
                           detailed_types=args.detailed_types))
    if not args.json:
        print(f"\nOFX gravado em {out}")
    needs_review = bool(st.flagged) or (st.check and st.check.status == "mismatch")
    return 1 if (needs_review and args.strict) else 0


def cmd_detect(args) -> int:
    doc = _load(args)
    bank = detect_bank(doc)
    print(f"banco: {bank.name} ({bank.code})" if bank else "banco: não identificado")
    print(f"tipo: {detect_kind(doc)}")
    print(f"OCR: {'sim' if doc.used_ocr else 'não'}")
    return 0


def cmd_dump(args) -> int:
    """Print the visual lines the parsers see (debugging new layouts)."""
    doc = _load(args)
    for line in document_lines(doc, split_columns=args.columns):
        pos = " ".join(f"{w.text}@{w.x0:.0f}" for w in line.words) if args.positions else line.text
        print(f"p{line.page + 1} | {pos}")
    return 0


def cmd_banks(args) -> int:
    for b in BANKS:
        print(f"{b.code}  {b.key:<12} {b.name}")
    return 0


def cmd_ui(args) -> int:
    from .web import serve

    serve(port=args.port, open_browser=not args.no_browser)
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="pdf-ofx", description="Converte extratos e faturas (PDF/imagem) em OFX.")
    p.add_argument("--version", action="version", version=__version__)
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="cmd", required=True)

    def common(sp):
        sp.add_argument("input", help="PDF, PDF escaneado ou imagem (JPG/PNG)")
        sp.add_argument("--password", help="senha do PDF")
        sp.add_argument("--ocr", choices=["auto", "off", "force"], default="auto",
                        help="auto: OCR só em páginas sem texto (padrão)")
        sp.add_argument("--ocr-engine", choices=["tesseract", "rapidocr"], default="tesseract")

    c = sub.add_parser("convert", help="converte para OFX e mostra o resumo para conferência")
    common(c)
    c.add_argument("-o", "--output", help="arquivo .ofx de saída (padrão: mesmo nome do PDF)")
    c.add_argument("--bank", help="força o banco (chave ou código COMPE; veja 'pdf-ofx banks')")
    c.add_argument("--kind", choices=["checking", "card"], help="força extrato (checking) ou fatura (card)")
    c.add_argument("--branch", help="agência para o OFX (BRANCHID)")
    c.add_argument("--account", help="conta para o OFX (ACCTID)")
    c.add_argument("--card-date", choices=["purchase", "due"], default="purchase",
                   help="data dos lançamentos da fatura: compra (padrão) ou vencimento")
    c.add_argument("--invert-card-sign", action="store_true",
                   help="inverte o sinal da fatura (compras positivas) para importadores que esperam isso")
    c.add_argument("--exclude-sweeps", action="store_true",
                   help="ignora aplicações/resgates automáticos (Aplic Aut Mais, BB Rende Fácil, RDC)")
    c.add_argument("--ascii", action="store_true", help="remove acentos do OFX")
    c.add_argument("--detailed-types", action="store_true",
                   help="TRNTYPE detalhado (XFER, FEE, INT...) em vez de só CREDIT/DEBIT")
    c.add_argument("--json", action="store_true", help="resumo em JSON")
    c.add_argument("--show-all", action="store_true", help="lista todos os lançamentos no resumo")
    c.add_argument("--strict", action="store_true", help="código de saída 1 se algo precisar de revisão")
    c.set_defaults(func=cmd_convert)

    d = sub.add_parser("detect", help="identifica banco e tipo de documento")
    common(d)
    d.set_defaults(func=cmd_detect)

    du = sub.add_parser("dump", help="mostra as linhas extraídas (para depurar layouts)")
    common(du)
    du.add_argument("--columns", action="store_true", help="lê cada página como duas colunas")
    du.add_argument("--positions", action="store_true", help="mostra a posição x de cada palavra")
    du.set_defaults(func=cmd_dump)

    u = sub.add_parser("ui", help="abre a interface no navegador (local, nada sai do computador)")
    u.add_argument("--port", type=int, default=8765)
    u.add_argument("--no-browser", action="store_true", help="não abre o navegador automaticamente")
    u.set_defaults(func=cmd_ui)

    b = sub.add_parser("banks", help="lista os bancos suportados")
    b.set_defaults(func=cmd_banks)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING, format="%(message)s")
    return args.func(args)


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
