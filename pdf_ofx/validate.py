"""Balance checks: the safety net for every parser and for OCR output."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from .models import Statement

ZERO = Decimal("0")


@dataclass
class CheckResult:
    status: str  # "ok" | "mismatch" | "unverified"
    detail: str
    checkpoints_ok: int = 0
    checkpoints_bad: list[str] = field(default_factory=list)


def flag_out_of_order(st: Statement) -> int:
    """Flag isolated rows whose date breaks the statement's chronological order: the usual sign
    of an OCR misread day ("10/12" read for "19/12"). Installment rows keep their old purchase date
    and are left alone."""
    import re

    ts = st.transactions
    if len(ts) < 3:
        return 0
    asc = sum(1 for a, b in zip(ts, ts[1:]) if b.date >= a.date)
    if asc < 0.8 * (len(ts) - 1):
        return 0  # not a chronological layout (e.g. reverse order)
    n = 0
    for i in range(1, len(ts) - 1):
        p, t, nx = ts[i - 1], ts[i], ts[i + 1]
        if t.reviewed:
            continue
        if re.search(r"\b\d{1,2}\s*/\s*\d{1,2}\b|PARC", t.memo.upper()):
            continue
        if st.kind == "card" and st.due_date and t.date == st.due_date:
            continue  # undated bill fees (IOF, encargos) are posted on the due date
        if (t.date < p.date and nx.date >= p.date) or (t.date > nx.date and nx.date >= p.date):
            t.flags.append("data fora de ordem (confira)")
            n += 1
    return n


def validate(st: Statement, checkpoints: list[tuple[date | None, Decimal]] | None = None) -> CheckResult:
    net = sum((t.amount for t in st.transactions), ZERO)
    flag_out_of_order(st)
    if st.kind == "checking":
        res = _check_checking(st, net, checkpoints or [])
    else:
        res = _check_card(st, net)
    st.check = res
    if res.status == "mismatch":
        st.warnings.append("saldos não conferem: " + res.detail)
    return res


def _check_checking(st: Statement, net: Decimal, checkpoints) -> CheckResult:
    res: CheckResult
    if st.opening_balance is not None and st.closing_balance is not None:
        expected = st.opening_balance + net
        if expected == st.closing_balance:
            res = CheckResult("ok", f"saldo inicial {st.opening_balance} + lançamentos {net} = saldo final {st.closing_balance}")
        else:
            res = CheckResult("mismatch", f"saldo inicial {st.opening_balance} + lançamentos {net} = {expected}, "
                                          f"mas o extrato mostra {st.closing_balance} (diferença {st.closing_balance - expected})")
    else:
        res = CheckResult("unverified", "saldo inicial e/ou final não encontrado no PDF")

    # per-day balances ("Saldo do dia"): cumulative net up to that date must match
    if checkpoints and st.opening_balance is not None:
        by_date: dict[date, Decimal] = {}
        for d, v in checkpoints:
            if d is not None:
                by_date[d] = v
        txs = sorted(st.transactions, key=lambda t: t.date)
        for d, v in sorted(by_date.items()):
            cum = st.opening_balance + sum((t.amount for t in txs if t.date <= d), ZERO)
            if cum == v:
                res.checkpoints_ok += 1
            else:
                res.checkpoints_bad.append(f"{d:%d/%m}: esperado {cum}, extrato {v}")
        if res.checkpoints_bad and res.status != "mismatch":
            if res.status == "ok":
                res.detail += f"; {len(res.checkpoints_bad)} saldo(s) diário(s) divergente(s)"
            else:
                res.status = "mismatch"
                res.detail = "saldos diários divergentes: " + "; ".join(res.checkpoints_bad[:3])
        elif res.status == "unverified" and res.checkpoints_ok:
            res.status = "ok"
            res.detail = f"{res.checkpoints_ok} saldo(s) diário(s) conferem"

    # running balance printed on each row
    bad_rows = good_rows = vouched = 0
    prev = st.opening_balance
    for t in st.transactions:
        if t.balance is not None and prev is not None and prev + t.amount != t.balance and t.reviewed:
            vouched += 1  # the user checked this row: accept it and carry on from its printed balance
        elif t.balance is not None and prev is not None and prev + t.amount != t.balance:
            bad_rows += 1
            if "saldo da linha não confere" not in t.flags:
                t.flags.append("saldo da linha não confere")
        elif t.balance is not None and prev is not None:
            good_rows += 1
        prev = t.balance if t.balance is not None else (prev + t.amount if prev is not None else None)
    if bad_rows and res.status == "unverified":
        res.status = "mismatch"
        res.detail = f"{bad_rows} linha(s) com saldo corrente divergente"
    elif good_rows and res.status == "unverified":
        res.status = "ok"
        res.detail = f"saldo corrente confere em {good_rows} linha(s) (saldo final não impresso)"
    if vouched:
        res.detail += f"; {vouched} linha(s) com saldo divergente marcada(s) como conferida(s)"
    return res


def _check_card(st: Statement, net: Decimal) -> CheckResult:
    charges = -sum((t.amount for t in st.transactions if t.amount < 0), ZERO)
    credits = sum((t.amount for t in st.transactions if t.amount > 0), ZERO)
    if st.bill_total is None:
        return CheckResult("unverified", f"total da fatura não encontrado (compras {charges}, créditos {credits})")
    from .parsers.engine import PAYMENT_WORDS
    from .textutil import fold

    payments = sum((t.amount for t in st.transactions if t.amount > 0
                    and any(k in fold(t.memo) for k in PAYMENT_WORDS)), ZERO)
    if st.bill_total in (charges - credits, charges, charges - (credits - payments)):
        return CheckResult("ok", f"lançamentos conferem com o total da fatura {st.bill_total}")
    # previous balance and its payment usually cancel out but are not always listed
    return CheckResult("mismatch", f"total da fatura {st.bill_total}; compras {charges}, créditos {credits} "
                                     f"(diferença pode ser saldo anterior/pagamento)")
