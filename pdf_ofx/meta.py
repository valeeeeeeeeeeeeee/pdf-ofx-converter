"""Statement-level metadata: account, card, period, due date, bill total."""
from __future__ import annotations

import calendar
import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from .textutil import MONTHS, MONTHS_FULL, find_amounts, fold, match_date, normalize, safe_date

DATE_KINDS = ["dmy", "dmy_dash", "d_month_y", "d_mon_y"]


@dataclass
class Meta:
    branch: str | None = None
    account: str | None = None
    card_last4: str | None = None
    period: tuple[date, date] | None = None
    due_date: date | None = None
    issue_date: date | None = None
    month_ref: date | None = None  # first day of the statement month
    bill_total: Decimal | None = None


def _date_after(label_rx: str, text: str) -> date | None:
    for m in re.finditer(label_rx, text, flags=re.IGNORECASE):
        dm = match_date(text[m.end():m.end() + 40], DATE_KINDS, anchored=False)
        if dm and dm.year and dm.start < 15:
            d = safe_date(dm.year, dm.month, dm.day)
            if d:
                return d
    return None


def extract_meta(text: str) -> Meta:
    text = normalize(text)
    f = fold(text)
    meta = Meta()

    m = re.search(r"AG[EÊ]NCIA(?:\s*/\s*CONTA)?[:\s]*(\d{3,5})(?:-[\dX])?(?:\s*/\s*(\d[\d.]*-?[\dX]))?", f)
    if m:
        meta.branch = m.group(1)
        if m.group(2):
            meta.account = m.group(2)
    if not meta.branch:
        m = re.search(r"\bAG\.?\s*:?\s*(\d{4})\b", f)
        if m:
            meta.branch = m.group(1)
    if not meta.account:
        m = re.search(r"\bCONTA(?:\s+CORRENTE)?(?:\s*N[ºO°.]*)?[:\s]+(\d[\d.]{2,}-?[\dX])\b", f)
        if m:
            meta.account = m.group(1)

    m = re.search(r"(?:FINAL\s*|•{2,}\s*|\*{4}\s*|X{4}\s*|\.{4}\s*)(\d{4})\b", normalize(text).upper())
    if m:
        meta.card_last4 = m.group(1)

    # period "01/11/2025 a 30/11/2025", "PERÍODO: 01/11/2025 - 30/11/2025", "de ... até ..."
    m = re.search(r"(\d{2}/\d{2}/\d{4})\s*(?:A|ATE|-|À|a|até)\s*(\d{2}/\d{2}/\d{4})", text, flags=re.IGNORECASE)
    if m:
        a = match_date(m.group(1), ["dmy"])
        b = match_date(m.group(2), ["dmy"])
        da, db = safe_date(a.year, a.month, a.day), safe_date(b.year, b.month, b.day)
        if da and db and da <= db:
            meta.period = (da, db)

    meta.due_date = _date_after(r"vencimento|vence em", text)
    meta.issue_date = _date_after(r"emiss[aã]o|fechamento", text)

    # month reference: "Resumo - novembro/2025", "nov 2025", "NOVEMBRO DE 2025", "11/2025"
    m = re.search(r"\b(" + "|".join(MONTHS_FULL) + r")\s*(?:/|DE)?\s*(\d{4})\b", f)
    if m:
        meta.month_ref = safe_date(int(m.group(2)), MONTHS_FULL[m.group(1)], 1)
    if not meta.month_ref:
        m = re.search(r"\b(" + "|".join(MONTHS) + r")\s*/?\s*(\d{4})\b", f)
        if m:
            meta.month_ref = safe_date(int(m.group(2)), MONTHS[m.group(1)], 1)

    m = re.search(r"(TOTAL DESTA FATURA|TOTAL DA FATURA|VALOR TOTAL DA FATURA|TOTAL DA SUA FATURA|"
                  r"TOTAL DE SUA FATURA|TOTAL A PAGAR|VALOR DA FATURA|VALOR TOTAL|TOTAL DOS LANCAMENTOS ATUAIS|\bTOTAL R\$)", f)
    if m:
        tail = f[m.end():m.end() + 60]
        am = find_amounts(tail)
        if am:
            meta.bill_total = am[0].value
    return meta


def month_period(d: date) -> tuple[date, date]:
    return date(d.year, d.month, 1), date(d.year, d.month, calendar.monthrange(d.year, d.month)[1])
