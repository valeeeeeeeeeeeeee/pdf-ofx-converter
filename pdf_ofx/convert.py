"""Turn a loaded document into a validated Statement."""
from __future__ import annotations

from dataclasses import dataclass
from .extract import document_lines, group_lines
from .meta import extract_meta, month_period
from .models import Document, Statement
from .parsers.banks import BANKS, BANKS_BY_CODE, BANKS_BY_KEY, GENERIC_CARD, GENERIC_CHECKING, Bank
from .parsers.engine import Context, run_spec
from .textutil import fold
from .validate import validate


@dataclass
class Options:
    bank: str | None = None  # key ("itau") or COMPE code ("341"); None = auto
    kind: str | None = None  # "checking" | "card"; None = auto
    exclude_sweeps: bool = False
    branch: str | None = None
    account: str | None = None


def first_page_text(doc: Document) -> str:
    for p in doc.pages:
        lines = group_lines(p.words, p.number)
        if lines:
            return "\n".join(l.text for l in lines)
    return ""


def detect_bank(doc: Document) -> Bank | None:
    for text in (first_page_text(doc), doc.text):
        f = fold(text)
        scored = sorted(((b.score(f), i, b) for i, b in enumerate(BANKS)), key=lambda x: (-x[0], x[1]))
        if scored and scored[0][0] > 0:
            return scored[0][2]
    return None


def detect_kind(doc: Document) -> str:
    f = fold(first_page_text(doc) or doc.text)
    cardish = ("FATURA" in f or "CARTAO DE CREDITO" in f or "CARTÃO DE CRÉDITO" in f)
    billish = any(k in f for k in ("VENCIMENTO", "LIMITE", "PAGAMENTO MINIMO", "TOTAL DA FATURA",
                                   "TOTAL DESTA FATURA", "TRANSACOES DE", "VENCE EM", "FATURA MENSAL"))
    if "EXTRATO DE CONTA" in f or "EXTRATO CONTA CORRENTE" in f:
        return "checking"
    return "card" if cardish and billish else "checking"


def resolve_bank(key_or_code: str | None) -> Bank | None:
    if not key_or_code:
        return None
    k = key_or_code.strip().lower()
    return BANKS_BY_KEY.get(k) or BANKS_BY_CODE.get(k.zfill(3))


def convert_document(doc: Document, opts: Options | None = None) -> Statement:
    opts = opts or Options()
    bank = resolve_bank(opts.bank) or detect_bank(doc)
    kind = opts.kind or detect_kind(doc)
    full = doc.text
    f = fold(full)
    meta = extract_meta(full)

    ctx = Context(exclude_sweeps=opts.exclude_sweeps)
    if kind == "card":
        ctx.ref = meta.due_date or meta.issue_date or meta.month_ref
    else:
        ctx.period = meta.period or (month_period(meta.month_ref) if meta.month_ref else None)
        ctx.ref = meta.month_ref

    variants = (bank.card if kind == "card" else bank.checking) if bank else []
    chosen = next((v for v in variants if v.when(f)), None)
    spec = chosen.spec if chosen else (GENERIC_CARD if kind == "card" else GENERIC_CHECKING)
    layout = chosen.name if chosen else spec.name

    lines = document_lines(doc, split_columns=spec.split_columns)
    res = run_spec(lines, spec, ctx)
    warnings = list(res.warnings)
    if res.ignored:
        warnings.append(f"{len(res.ignored)} linha(s) com valor mas sem data foram ignoradas (confira): "
                        + " | ".join(res.ignored[:5]))
    generic = chosen is None
    if chosen and not res.transactions:
        fallback = GENERIC_CARD if kind == "card" else GENERIC_CHECKING
        res2 = run_spec(document_lines(doc, split_columns=False), fallback, ctx)
        if res2.transactions:
            warnings.append(f"layout '{layout}' não reconheceu lançamentos; usado o parser genérico")
            res, layout, generic = res2, fallback.name, True
    if generic:
        warnings.append("parser genérico: confira todos os lançamentos")
        for t in res.transactions:
            if "parser genérico" not in t.flags:
                t.flags.append("parser genérico")

    st = Statement(
        bank_code=bank.code if bank else "000",
        bank_name=bank.name if bank else "Banco não identificado",
        kind=kind,
        transactions=res.transactions,
        branch=opts.branch or meta.branch,
        account=opts.account or meta.account,
        card_last4=meta.card_last4,
        due_date=meta.due_date,
        opening_balance=res.opening,
        closing_balance=res.closing,
        bill_total=meta.bill_total,
        layout=layout,
        warnings=warnings,
        used_ocr=doc.used_ocr,
        checkpoints=list(res.checkpoints),
    )
    if kind == "checking" and ctx.period:
        st.period_start, st.period_end = ctx.period
    elif kind == "card" and meta.due_date and st.transactions:
        st.period_start = min(t.date for t in st.transactions)
        st.period_end = meta.due_date
    if not bank:
        st.warnings.append("banco não identificado: informe --bank para preencher o BANKID")
    if doc.used_ocr:
        st.warnings.append("PDF lido por OCR: confira valores e datas")
    validate(st, res.checkpoints)
    return st


def apply_card_date(st: Statement, mode: str) -> None:
    """``mode='due'`` posts every card transaction on the bill's due date."""
    if st.kind != "card" or mode != "due":
        return
    if not st.due_date:
        st.warnings.append("--card-date due: vencimento não encontrado, mantidas as datas de compra")
        return
    for t in st.transactions:
        if t.date != st.due_date:
            t.memo_extra.append(f"compra em {t.date:%d/%m/%Y}")
            t.date = st.due_date


__all__ = ["Options", "convert_document", "detect_bank", "detect_kind", "apply_card_date"]
