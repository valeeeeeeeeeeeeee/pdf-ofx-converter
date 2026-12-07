"""Apply the user's review edits (from the local UI) to a converted statement and re-check it."""
from __future__ import annotations

import copy
from datetime import date
from decimal import Decimal, InvalidOperation

from .models import Statement, Transaction
from .validate import validate

# flags that validate() adds; they are recomputed after every edit
_CHECK_FLAGS = ("saldo da linha não confere", "data fora de ordem (confira)")
_CHECK_WARNING = "saldos não conferem: "


class ReviewError(ValueError):
    pass


def parse_amount(value) -> Decimal | None:
    """Accepts "1.234,56", "-1234.56", "R$ -12,30", numbers and None/""."""
    if value is None:
        return None
    if isinstance(value, (int, float, Decimal)):
        return Decimal(str(value)).quantize(Decimal("0.01"))
    s = str(value).strip().replace("R$", "").replace(" ", "").replace(" ", "")
    if not s:
        return None
    neg = s.startswith("-") or s.endswith("-") or (s.startswith("(") and s.endswith(")"))
    s = s.strip("-+()")
    if "," in s:
        s = s.replace(".", "").replace(",", ".")
    elif s.count(".") > 1:
        s = s.replace(".", "")
    try:
        v = Decimal(s).quantize(Decimal("0.01"))
    except InvalidOperation as exc:
        raise ReviewError(f"valor inválido: {value!r}") from exc
    return -v if neg else v


def parse_date(value) -> date:
    s = str(value or "").strip()
    try:
        if "/" in s:
            d, m, y = s.split("/")
            return date(int(y), int(m), int(d))
        return date.fromisoformat(s)
    except (ValueError, TypeError) as exc:
        raise ReviewError(f"data inválida: {value!r}") from exc


def apply_review(original: Statement, edits: dict) -> Statement:
    """Return a new statement built from ``original`` and the UI payload.

    ``edits``: ``{"rows": [{"ref": int|None, "date", "amount", "description", "include", "reviewed"}],
    "opening_balance", "closing_balance", "bill_total", "account", "branch"}``. Missing keys keep the
    original values. ``original`` is not modified.
    """
    st = copy.deepcopy(original)
    rows = edits.get("rows")
    if rows is not None:
        txs: list[Transaction] = []
        for r in rows:
            if not r.get("include", True):
                continue
            ref = r.get("ref")
            if ref is not None:
                if not (0 <= int(ref) < len(original.transactions)):
                    raise ReviewError(f"linha desconhecida: {ref}")
                t = copy.deepcopy(original.transactions[int(ref)])
                t.flags = [f for f in t.flags if f not in _CHECK_FLAGS]
            else:
                t = Transaction(date=date.today(), amount=Decimal("0"), description="",
                                sign_source="manual", flags=[])
            if "date" in r:
                t.date = parse_date(r["date"])
            if "amount" in r:
                amt = parse_amount(r["amount"])
                if amt is None:
                    raise ReviewError("valor vazio")
                if ref is not None and amt != t.amount:
                    t.sign_source = "manual"  # the printed row balance stays, as a check on the edit
                t.amount = amt
            if "description" in r:
                desc = str(r["description"]).strip()
                if desc != t.description:
                    t.description = desc
                    t.flags = [f for f in t.flags if f != "descrição não encontrada"]
            if r.get("reviewed"):
                t.flags = []
                t.reviewed = True
            if ref is None and not r.get("reviewed"):
                t.flags.append("incluído manualmente")
            txs.append(t)
        st.transactions = txs
    for key in ("opening_balance", "closing_balance", "bill_total"):
        if key in edits:
            setattr(st, key, parse_amount(edits[key]))
    for key in ("account", "branch"):
        if edits.get(key):
            setattr(st, key, str(edits[key]).strip())
    st.warnings = [w for w in st.warnings if not w.startswith(_CHECK_WARNING)]
    validate(st, st.checkpoints)
    return st


__all__ = ["apply_review", "parse_amount", "parse_date", "ReviewError"]
