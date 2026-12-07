"""Human review summary (printed by the CLI; reused by the step 4 UI)."""
from __future__ import annotations

from decimal import Decimal

from .models import Statement


def brl(v: Decimal | None) -> str:
    if v is None:
        return "-"
    s = f"{abs(v):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return ("-" if v < 0 else "") + "R$ " + s


def to_dict(st: Statement) -> dict:
    start, end = st.date_range()
    chk = st.check
    return {
        "bank": st.bank_name,
        "bank_code": st.bank_code,
        "kind": st.kind,
        "layout": st.layout,
        "branch": st.branch,
        "account": st.account,
        "card_last4": st.card_last4,
        "period": [start.isoformat() if start else None, end.isoformat() if end else None],
        "due_date": st.due_date.isoformat() if st.due_date else None,
        "count": len(st.transactions),
        "total_in": str(st.total_in),
        "total_out": str(st.total_out),
        "opening_balance": None if st.opening_balance is None else str(st.opening_balance),
        "closing_balance": None if st.closing_balance is None else str(st.closing_balance),
        "bill_total": None if st.bill_total is None else str(st.bill_total),
        "check": {"status": chk.status, "detail": chk.detail} if chk else None,
        "used_ocr": st.used_ocr,
        "warnings": st.warnings,
        "transactions": [
            {"ref": i, "date": t.date.isoformat(), "amount": str(t.amount), "description": t.description,
             "memo": t.memo, "flags": t.flags, "sign_source": t.sign_source,
             "balance": None if t.balance is None else str(t.balance)}
            for i, t in enumerate(st.transactions)
        ],
    }


def render(st: Statement, show_all: bool = False) -> str:
    start, end = st.date_range()
    kind = "Fatura de cartão" if st.kind == "card" else "Extrato de conta"
    acct = st.account or (f"final {st.card_last4}" if st.card_last4 else "não identificada")
    chk = st.check
    status = {"ok": "OK", "mismatch": "NÃO CONFERE", "unverified": "não verificado"}.get(chk.status, "?") if chk else "?"
    lines = [
        f"{st.bank_name} ({st.bank_code}) · {kind} · layout {st.layout}",
        f"Conta: {acct}" + (f" · Agência {st.branch}" if st.branch else ""),
        f"Período: {start:%d/%m/%Y} a {end:%d/%m/%Y}" if start and end else "Período: -",
    ]
    if st.kind == "card":
        lines.append(f"Vencimento: {st.due_date:%d/%m/%Y}" if st.due_date else "Vencimento: -")
        lines.append(f"Total da fatura: {brl(st.bill_total)}")
    else:
        lines.append(f"Saldo inicial: {brl(st.opening_balance)} · Saldo final: {brl(st.closing_balance)}")
    lines += [
        f"Lançamentos: {len(st.transactions)} · Entradas {brl(st.total_in)} · Saídas {brl(st.total_out)}",
        f"Conferência: {status}" + (f" ({chk.detail})" if chk else ""),
    ]
    flagged = st.flagged
    if flagged:
        lines.append(f"Para revisar: {len(flagged)} lançamento(s)")
    for w in st.warnings:
        lines.append(f"Aviso: {w}")
    rows = st.transactions if show_all else flagged
    if rows:
        lines.append("")
        for t in rows:
            flag = f"  [{'; '.join(t.flags)}]" if t.flags else ""
            lines.append(f"  {t.date:%d/%m/%Y}  {brl(t.amount):>16}  {t.description[:60]}{flag}")
    return "\n".join(lines)
