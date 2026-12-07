"""Normalization and parsing of Brazilian amounts and dates."""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

MONTHS = {
    "JAN": 1, "FEV": 2, "MAR": 3, "ABR": 4, "MAI": 5, "JUN": 6,
    "JUL": 7, "AGO": 8, "SET": 9, "OUT": 10, "NOV": 11, "DEZ": 12,
}
MONTHS_FULL = {
    "JANEIRO": 1, "FEVEREIRO": 2, "MARCO": 3, "ABRIL": 4, "MAIO": 5, "JUNHO": 6,
    "JULHO": 7, "AGOSTO": 8, "SETEMBRO": 9, "OUTUBRO": 10, "NOVEMBRO": 11, "DEZEMBRO": 12,
}

_DASHES = {"−": "-", "–": "-", "—": "-", "‒": "-", "﹣": "-", "－": "-"}
_SPACES = {" ": " ", " ": " ", " ": " ", " ": " "}


def normalize(text: str) -> str:
    """Unify minus signs and spaces; keep accents."""
    for k, v in {**_DASHES, **_SPACES}.items():
        text = text.replace(k, v)
    # glyphs without a unicode mapping (often the bullets of masked card numbers)
    text = re.sub(r"\(cid:\d+\)", "•", text)
    return text


def strip_accents(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))


def fold(text: str) -> str:
    """Uppercase, accent-free, single-spaced: used for keyword matching."""
    return re.sub(r"\s+", " ", strip_accents(normalize(text)).upper()).strip()


# ---------------------------------------------------------------- amounts

NUM_RE = re.compile(r"(?<![\d,.])(\d{1,3}(?:\.\d{3})+,\d{2}|\d+,\d{2})(?![\d,]|\.\d)")


@dataclass
class Amount:
    value: Decimal  # always >= 0
    sign: int | None  # +1 / -1 when the text carries a marker, else None
    marker: str  # "", "-", "+", "C", "D", "(+)", "(-)", "*"
    start: int
    end: int  # span of the whole token including markers
    has_currency: bool = False


def parse_number(num: str) -> Decimal:
    return Decimal(num.replace(".", "").replace(",", "."))


def find_amounts(text: str) -> list[Amount]:
    """Find every Brazilian-formatted amount in ``text`` with its sign marker.

    Recognized markers: ``-1,00``, ``- 1,00``, ``-R$ 1,00``, ``R$ -1,00``, ``- R$ 1,00``,
    ``+ R$ 1,00``, ``1,00-``, ``1,00 C``, ``1,00D``, ``1,00 (+)``, ``1,00 (-)``, ``1,00*``.
    """
    text = normalize(text)
    out: list[Amount] = []
    for m in NUM_RE.finditer(text):
        start, end = m.start(), m.end()
        value = parse_number(m.group(1))
        sign: int | None = None
        marker = ""
        has_cur = False
        # look behind for a sign and/or "R$"
        before = text[:start]
        for rx in (r"([-+])\s?R\$\s?$", r"R\$\s?([-+])\s?$", r"([-+])$", r"^\s*([-+])\s$"):
            pm = re.search(rx, before)
            if pm:
                sign = -1 if pm.group(1) == "-" else 1
                marker = pm.group(1)
                has_cur = "R$" in pm.group(0)
                start = pm.start()
                break
        after = text[end:]
        post = re.match(r"(\s?\(([+-])\)|-(?![\d])|\s?([CD])(?![A-Za-zÀ-ú])|\*)", after)
        if post and sign is None:
            tok = post.group(0)
            if post.group(2):
                sign = 1 if post.group(2) == "+" else -1
                marker = f"({post.group(2)})"
            elif post.group(3):
                sign = 1 if post.group(3) == "C" else -1
                marker = post.group(3)
            elif tok == "-":
                sign = -1
                marker = "-"
            elif tok == "*":
                marker = "*"
            end += len(tok)
        elif post and sign is not None and post.group(3):
            # "-1,00 D" style redundancy: consume it
            end += len(post.group(0))
        if re.search(r"R\$\s?$", text[:m.start()]):
            has_cur = True
        out.append(Amount(value, sign, marker, max(start, 0), end, has_cur))
    return out


# ---------------------------------------------------------------- dates

DATE_PATTERNS: dict[str, str] = {
    "dmy": r"(?P<d>\d{2})/(?P<m>\d{2})/(?P<y>\d{4})",
    "dmy2": r"(?P<d>\d{2})/(?P<m>\d{2})/(?P<y>\d{2})(?![\d/])",
    "dmy_dash": r"(?P<d>\d{2})-(?P<m>\d{2})-(?P<y>\d{4})",
    "dm": r"(?P<d>\d{2})/(?P<m>\d{2})(?![/\d])",
    "d_mon_y": r"(?P<d>\d{1,2})\s+(?:de\s+)?(?P<mon>[A-Za-zÇç]{3})[a-zç]*\.?\s+(?:de\s+)?(?P<y>\d{4})",
    "d_mon": r"(?P<d>\d{2})\s+(?P<mon>[A-Za-z]{3})(?![A-Za-z])",
    "d_month_y": r"(?P<d>\d{1,2})\s+de\s+(?P<month>[A-Za-zçÇ]+)\s+de\s+(?P<y>\d{4})",
}


@dataclass
class DateMatch:
    day: int
    month: int
    year: int | None
    start: int
    end: int
    kind: str


def _month_from(m: re.Match) -> int | None:
    gd = m.groupdict()
    if gd.get("m"):
        return int(gd["m"])
    if gd.get("mon"):
        return MONTHS.get(fold(gd["mon"])[:3])
    if gd.get("month"):
        return MONTHS_FULL.get(fold(gd["month"]))
    return None


def match_date(text: str, kinds: list[str], anchored: bool = True, pos: int = 0) -> DateMatch | None:
    text = normalize(text)
    for kind in kinds:
        pat = DATE_PATTERNS[kind]
        rx = re.compile((r"^\s*" if anchored else "") + r"(?:" + pat + r")")
        m = rx.match(text, pos) if anchored else rx.search(text, pos)
        if not m:
            continue
        month = _month_from(m)
        if not month or not 1 <= month <= 12:
            continue
        day = int(m.group("d"))
        if not 1 <= day <= 31:
            continue
        y = m.groupdict().get("y")
        year = None
        if y:
            year = int(y)
            if year < 100:
                year += 2000
        return DateMatch(day, month, year, m.start(), m.end(), kind)
    return None


def find_all_dates(text: str, kinds: list[str]) -> list[DateMatch]:
    out = []
    pos = 0
    while True:
        best = None
        for k in kinds:
            dm = match_date(text, [k], anchored=False, pos=pos)
            if dm and (best is None or dm.start < best.start):
                best = dm
        if not best:
            return out
        out.append(best)
        pos = best.end


def safe_date(y: int, m: int, d: int) -> date | None:
    try:
        return date(y, m, d)
    except ValueError:
        return None


def resolve_year(day: int, month: int, *, ref: date | None = None,
                 period: tuple[date, date] | None = None, card: bool = False) -> date | None:
    """Complete a day/month date.

    - checking statements with a period: month >= start month -> start year, else end year;
    - card bills with a reference (due/issue) date: a month after the reference month
      belongs to the previous year (December purchases on a January bill).
    """
    if period and period[0] and period[1]:
        s, e = period
        if s.year == e.year:
            return safe_date(s.year, month, day)
        return safe_date(s.year if month >= s.month else e.year, month, day)
    if ref:
        y = ref.year - 1 if month > ref.month else ref.year
        return safe_date(y, month, day)
    return None


def has_letters(text: str) -> bool:
    return bool(re.search(r"[A-Za-zÀ-ÿ]", text))
