"""Banco Inter checking statement (extrato), read as a chain of balances.

Layout (docs/research/formats.md, 3.9): one header per day, ``2 de Outubro de 2026 Saldo do dia:
R$ 0,25``, then rows ``Tipo: "contraparte"  -R$ 35,00  -R$ 34,75`` (value, running balance).

Scanned copies are read by OCR, which mangles exactly what matters: the minus before ``R$``
("“R$", "-H$", "-A5"), a digit here and there, a day header's year or month. So the values are not
taken at face value: every day is rebuilt backwards from its ``Saldo do dia``, choosing for each row
the sign (and, when a digit was misread, the value) that makes the printed running balances add up.
The row type ("Pix enviado", "Resgate"…) gives the sign when the balances cannot decide. Each day
must then start where the previous day ended; any day that does not is flagged for review.
"""
from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

from ..models import Line, Transaction
from ..textutil import MONTHS_FULL, find_amounts, fold, normalize, safe_date

# folded row type -> sign (money in +1, money out -1)
LABELS = {
    "PIX ENVIADO": -1, "PIX RECEBIDO": 1, "PIX DEVOLVIDO": 1, "DEVOLUCAO PIX": 1,
    "RESGATE": 1, "APLICACAO": -1, "PAGAMENTO EFETUADO": -1, "PAGAMENTO DE BOLETO": -1,
    "PAGAMENTO DE FATURA": -1, "DEBITO AUTOMATICO": -1, "COMPRA NO DEBITO": -1, "COMPRA": -1,
    "ESTORNO": 1, "CASHBACK": 1, "TRANSFERENCIA ENVIADA": -1, "TRANSFERENCIA RECEBIDA": 1,
    "TED ENVIADA": -1, "TED RECEBIDA": 1, "DEPOSITO": 1, "DEPOSITO RECEBIDO": 1, "RENDIMENTO": 1,
    "TARIFA": -1, "SAQUE": -1, "BOLETO PAGO": -1, "RECARGA": -1, "PORQUINHO": -1,
}
_LABEL_TEXT = {"APLICACAO": "Aplicacao", "DEBITO AUTOMATICO": "Debito automatico"}

_MONTH_NAMES = list(MONTHS_FULL)
# currency marker as OCR reads it: R$, RS, R5, AS, A5, H$, A$; a stray quote/asterisk/tilde before
# it is what is left of a minus sign
_CUR = r"(?:R\$|RS|R5|RE|R€|R§|AS|A5|H\$|A\$|HS)"
_CUR_RX = re.compile(r"(?<![A-Za-z0-9])([-~“”\"'*]?)\s?" + _CUR + r"\s?(?=\d)")
# a currency marker followed by something that is not an amount ("R$di73", "R$473"): a lost value
# (it must hold a digit, so names such as "RECEITA" or "REYES" are left alone)
_GARBLED_RX = re.compile(r"(?<![A-Za-z0-9])[-~“”\"'*]?" + _CUR + r"\s?(?![\d.]*,\d{2}(?!\d))(?=[^\s]*\d)\S+")
# day header; the day itself may come out as "YO" or "&" (see _OCR_DIGITS)
_HEADER_RX = re.compile(r"^\W*(\S{1,2}?)\s*[dD][eoa]?\s+([A-Za-zÀ-ú]{3,})\s+[dD][eoa]?\s+(\d{4})")
_OCR_DIGITS = str.maketrans("OoDQIl|iYTZzSsGB&g", "000011111122556889")
_SALDO_DIA_RX = re.compile(r"SA[LI1]?D[O0]\s+D[OA0]\s+[DC]?[IL1]A")
_SKIP = ("FALE COM A GENTE", "SAC:", "OUVIDORIA", "DEFICIENCIA DE FALA", "SALDO TOTAL",
         "SALDO DISPONIVEL", "SALDO BLOQUEADO", "SOLICITADO EM", "CPF/CNPJ", "PERIODO")
_QUOTES = "\"“”*"


@dataclass
class _Row:
    txn: Transaction
    value: Decimal | None  # magnitude read
    balance: Decimal | None  # running balance as read (signed as read)
    hint: int  # sign from the row type, else from the marker


@dataclass
class _Day:
    date: date | None
    balance: Decimal | None  # "Saldo do dia" as read
    rows: list[_Row] = field(default_factory=list)
    date_doubt: str | None = None
    hint: tuple[str, int | None] = ("", None)  # unresolved date: digits of the day read, month


def _clean_line(text: str) -> str:
    text = normalize(text)
    # decimal comma read as a dot ("600.60"): Brazilian amounts never end in .dd
    text = re.sub(r"(?<![\d.,])(\d{1,3}(?:\.\d{3})*)\.(\d{2})(?=\s|$)", r"\1,\2", text)
    # unify the currency marker; any leftover of a minus before it becomes "-"
    return _CUR_RX.sub(lambda m: ("-R$ " if m.group(1) else "R$ "), text)


def _label(desc: str) -> tuple[str, int | None]:
    """Normalize the row type before the colon ("Pix arviado;" -> "Pix enviado:") and its sign."""
    m = re.match(r"^\s*([^:;\"“”*]{3,30}?)\s*[:;]\s*", desc)
    if not m:
        f = fold(desc)
        for k, s in LABELS.items():
            if f.startswith(k):
                return desc, s
        return desc, None
    raw = fold(m.group(1))
    best = difflib.get_close_matches(raw, list(LABELS), n=1, cutoff=0.75)
    if not best:
        return desc, None
    k = best[0]
    text = _LABEL_TEXT.get(k, k.capitalize())
    return f"{text}: {desc[m.end():].strip()}", LABELS[k]


def _clean_desc(desc: str) -> str:
    desc = desc.strip()
    # OCR noise after the closing quote of the counterparty
    colon = desc.find(":")
    if colon >= 0 and sum(desc.count(c, colon) for c in _QUOTES) >= 2:
        desc = desc[:max(desc.rfind(c) for c in _QUOTES)]
    desc = re.sub("[" + _QUOTES + "]", "", desc)
    # "Cp :60701190-" (bank code of the counterparty), also as OCR reads it ("Cp -D0000000-")
    desc = re.sub(r"\bCp\s*[:;.\-]*\s*[\dDOo][\dDOo ]{5,9}[\dDOo]\s*-\s*", "", desc)
    desc = re.sub(r"(?:\s+-?R\$)+\s*$", "", desc)
    desc = re.sub(r"\s+[-–]?\s*$", "", desc)
    return re.sub(r"\s{2,}", " ", desc).strip(" -|")


def _header_date(text: str, ctx, prev: date | None):
    """Returns (date or None, doubt, (day digits read, month) for an unresolved date)."""
    m = _HEADER_RX.match(text)
    if not m:
        return None, "data do dia não lida", ("", None)
    doubt = None
    day_txt = m.group(1).translate(_OCR_DIGITS)
    month_guess = difflib.get_close_matches(fold(m.group(2)), _MONTH_NAMES, n=1, cutoff=0.6)
    month_guess = MONTHS_FULL[month_guess[0]] if month_guess else None
    if not day_txt.isdigit():
        return None, "data do dia não lida", ("".join(c for c in day_txt if c.isdigit()), month_guess)
    if day_txt != m.group(1):
        doubt = "dia lido por aproximação (confira a data)"
    day = int(day_txt)
    month_word = fold(m.group(2))
    best = difflib.get_close_matches(month_word, _MONTH_NAMES, n=1, cutoff=0.6)
    year = int(m.group(3))
    if best:
        month = MONTHS_FULL[best[0]]
    elif ctx.period and ctx.period[0].month == ctx.period[1].month:
        month, doubt = ctx.period[0].month, "mês lido por aproximação"
    elif prev:
        month, doubt = prev.month, "mês lido por aproximação"
    else:
        return None, "data do dia não lida", (day_txt, None)
    d = safe_date(year, month, day)
    if ctx.period:
        lo, hi = ctx.period
        if d is None or not lo <= d <= hi:
            # OCR misread the year ("2025" for "2026"): take the period's year when that fits
            for y in sorted({lo.year, hi.year}):
                alt = safe_date(y, month, day)
                if alt and lo <= alt <= hi:
                    d = alt
                    break
    if d is None or (ctx.period and not ctx.period[0] <= d <= ctx.period[1]):
        return None, "data do dia não lida", (day_txt, month)
    if prev and d < prev:
        doubt = "data fora de ordem (confira)"
    return d, doubt, ("", None)


def _resolve_dates(days: list[_Day], ctx) -> None:
    """A day whose header date was unreadable ("O de Outubro"): the only day between its neighbours
    that ends with the digits read; else the previous day's date. Both flagged for review."""
    for i, day in enumerate(days):
        if day.date is not None:
            continue
        prev = next((d.date for d in reversed(days[:i]) if d.date), None)
        nxt = next((d.date for d in days[i + 1:] if d.date), None)
        digits, month = day.hint
        lo = prev or (ctx.period[0] if ctx.period else None)
        hi = nxt or (ctx.period[1] if ctx.period else None)
        cands = []
        if lo and hi:
            span = (hi - lo).days
            cands = [lo + timedelta(days=k) for k in range(1 if prev else 0, span if nxt else span + 1)]
            cands = [c for c in cands if (not month or c.month == month) and str(c.day).endswith(digits)]
        if len(cands) == 1:
            day.date, day.date_doubt = cands[0], "dia deduzido (confira a data)"
        else:
            day.date, day.date_doubt = prev, "data do dia não lida (confira a data)"


def _parse(lines: list[Line], ctx) -> list[_Day]:
    days: list[_Day] = []
    for line in lines:
        raw = line.text.strip()
        if not raw:
            continue
        text = _clean_line(raw)
        f = fold(text)
        amounts = find_amounts(text)
        hm = _HEADER_RX.match(text)
        month_like = bool(hm and difflib.get_close_matches(fold(hm.group(2)), _MONTH_NAMES, n=1, cutoff=0.6))
        if month_like or _SALDO_DIA_RX.search(f):
            prev = next((d.date for d in reversed(days) if d.date), None)
            d, doubt, hint = _header_date(text, ctx, prev)
            # the day's balance is the first amount after "Saldo"
            sm = re.search(r"SA[LI1]?D[O0]", f)
            after = [a for a in amounts if sm is None or a.start >= sm.start()] or amounts
            bal = None
            if after:
                a = after[0]
                bal = a.value * (a.sign or 1)
            days.append(_Day(d, bal, date_doubt=doubt, hint=hint))
            continue
        if not days or any(k in f for k in _SKIP):
            continue
        garbled = _GARBLED_RX.search(text)
        cut = min([a.start for a in amounts] + ([garbled.start()] if garbled else []), default=None)
        if cut is None:
            continue  # no amount: a wrapped line or page furniture
        desc = text[:cut]
        if len(re.findall(r"[A-Za-zÀ-ú]", desc)) < 3:
            continue
        value = balance = None
        marker_sign = None
        if len(amounts) >= 2:
            v, b = amounts[-2], amounts[-1]
            value, marker_sign = v.value, (v.sign or 1)
            balance = b.value * (b.sign or 1)
        elif not amounts:
            pass  # value unreadable and no balance either
        elif garbled and garbled.start() < amounts[0].start:
            b = amounts[0]  # value unreadable; the one amount left is the running balance
            balance = b.value * (b.sign or 1)
        else:
            v = amounts[0]
            value, marker_sign = v.value, (v.sign or 1)
        desc, label_sign = _label(_clean_desc(desc))
        hint = label_sign or marker_sign or -1
        day = days[-1]
        txn = Transaction(date=date.min, amount=(value or Decimal(0)) * hint,
                          description=desc, sign_source="keyword" if label_sign else "marker")
        day.rows.append(_Row(txn, value, balance, hint))
    _resolve_dates(days, ctx)
    for day in days:
        for r in day.rows:
            r.txn.date = day.date or (ctx.period[0] if ctx.period else date.today())
            if day.date_doubt:
                r.txn.flags.append(day.date_doubt)
    return days


def _diff(a: Decimal, b: Decimal) -> int:
    sa, sb = f"{abs(a):.2f}", f"{abs(b):.2f}"
    return sum(x != y for x, y in zip(sa, sb)) if len(sa) == len(sb) else 99


def _close(a: Decimal, b: Decimal) -> bool:
    """Two magnitudes that differ only by one OCR digit slip (same length, one digit apart)."""
    return _diff(a, b) <= 1


def _confirmed(rows: list[_Row], i: int, start: Decimal | None) -> bool:
    r = rows[i]
    before = start if i == 0 else rows[i - 1].balance
    return (r.value is not None and r.balance is not None and before is not None
            and abs(r.balance - before) == r.value)


def _settle_day(day: _Day, start: Decimal | None) -> Decimal | None:
    """Give each row of a day its sign (and its value, when OCR lost or misread it) so that the day
    goes from ``start`` (the previous day's balance) to its own "Saldo do dia". Returns where the
    day starts by its rows, or None when the day has no usable balance."""
    rows = day.rows
    end = day.balance
    if end is None:
        end = next((r.balance for r in reversed(rows) if r.balance is not None), None)
    if end is None:
        return None

    # 1. signs, walking back from the day's balance: the sign that lands on the balance printed
    #    on the row above (or on the previous day's balance) wins; otherwise the row type decides
    cur = end
    for i in range(len(rows) - 1, -1, -1):
        r, t = rows[i], rows[i].txn
        if r.value is None:
            cur = None
            break
        if i > 0:
            pb = rows[i - 1].balance
            targets = [pb, -pb] if pb is not None else []
        else:
            targets = [start] if start is not None else []
        fit = [s * r.value for s in (1, -1) if any(cur - s * r.value == x for x in targets)]
        if len(fit) == 1:
            t.amount, t.sign_source = fit[0], "balance"
        else:
            t.amount = r.hint * r.value
        cur = cur - t.amount

    # 2. values OCR could not read. With one per day, the day's total gives it (the values read are
    #    trusted over the running balances, which OCR misreads more often); otherwise the row's own
    #    balance minus the balance before it
    filled: list[_Row] = []
    pending: list[_Row] = []
    single = start is not None and sum(r.value is None for r in rows) == 1
    for i, r in enumerate(rows):
        if r.value is not None:
            continue
        if single:
            pending.append(r)
            continue
        before = start if i == 0 else rows[i - 1].balance
        if r.balance is not None and before is not None:
            r.txn.amount, r.txn.sign_source = r.balance - before, "balance"
            r.txn.flags.append("valor calculado pelo saldo (não lido)")
            filled.append(r)
        else:
            pending.append(r)

    # 3. the day's rows must add up to (end - start): fix the one row that explains a difference
    if start is not None:
        need = end - start
        total = sum((r.txn.amount for r in rows if r not in pending), Decimal(0))
        if len(pending) == 1:
            u = pending.pop().txn
            u.amount, u.sign_source = need - total, "balance"
            u.flags.append("valor calculado pelo saldo do dia (não lido)")
        elif not pending and total != need:
            cands = [(r, need - (total - r.txn.amount)) for r in rows if r.value is not None]
            cands = [(r, a) for r, a in cands if a and _close(a, r.value)]
            # a value that its own running balance confirms is not the misread one
            unconfirmed = [(r, a) for r, a in cands if not _confirmed(rows, rows.index(r), start)]
            cands = unconfirmed or cands
            if len(cands) > 1:
                best = min(_diff(a, r.value) for r, a in cands)
                cands = [(r, a) for r, a in cands if _diff(a, r.value) == best]
            if len(cands) == 1:
                r, a = cands[0]
                r.txn.flags.append(f"valor corrigido pelo saldo do dia (lido {r.value:.2f})".replace(".", ","))
                r.txn.amount, r.txn.sign_source = a, "balance"
            elif len(filled) == 1:
                r = filled[0]
                r.txn.amount = need - (total - r.txn.amount)
    for r in pending:
        r.txn.amount = Decimal(0)
        r.txn.flags.append("valor não lido: preencha")

    # 4. running balances, from the day's balance backwards
    cur = end
    for r in reversed(rows):
        r.txn.balance = cur
        cur = cur - r.txn.amount
    return cur


def parse_inter(lines: list[Line], spec, ctx):
    from .engine import EngineResult

    days = _parse(lines, ctx)
    res = EngineResult([])
    prev_end: Decimal | None = None
    for day in days:
        start = _settle_day(day, prev_end)
        if start is not None and prev_end is not None and start != prev_end:
            for r in day.rows:
                r.txn.flags.append("saldo do dia não confere com o dia anterior")
            res.warnings.append(f"dia {day.date:%d/%m}: começa em {start} mas o dia anterior terminou em {prev_end}"
                                if day.date else "um dia não confere com o anterior")
        if res.opening is None and day.rows:
            res.opening = start
        if day.balance is not None:
            if day.date:
                res.checkpoints.append((day.date, day.balance))
            prev_end = day.balance
        elif day.rows and day.rows[-1].txn.balance is not None:
            prev_end = day.rows[-1].txn.balance
        res.transactions.extend(r.txn for r in day.rows)
    res.closing = prev_end
    return res
