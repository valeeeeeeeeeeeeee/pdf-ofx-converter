"""Core data model shared by extraction, parsers and the OFX writer."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal


@dataclass
class Word:
    text: str
    x0: float
    x1: float
    top: float
    bottom: float

    @property
    def xc(self) -> float:
        return (self.x0 + self.x1) / 2


@dataclass
class Line:
    words: list[Word]
    page: int = 0
    block: int = 0  # page*2 + column when pages are read as two columns
    ocr: bool = False

    @property
    def text(self) -> str:
        return " ".join(w.text for w in self.words)

    @property
    def top(self) -> float:
        return min(w.top for w in self.words) if self.words else 0.0

    def __str__(self) -> str:  # pragma: no cover - debug helper
        return self.text


@dataclass
class Page:
    number: int
    width: float
    height: float
    words: list[Word]
    source: str = "text"  # "text" or "ocr"


@dataclass
class Document:
    path: str
    pages: list[Page]

    @property
    def text(self) -> str:
        from .extract import group_lines

        return "\n".join(l.text for p in self.pages for l in group_lines(p.words, p.number))

    @property
    def used_ocr(self) -> bool:
        return any(p.source == "ocr" for p in self.pages)


@dataclass
class Transaction:
    date: date
    amount: Decimal  # signed, account holder's view: money in > 0, money out < 0
    description: str
    memo_extra: list[str] = field(default_factory=list)
    balance: Decimal | None = None  # running balance printed after this entry, if any
    sign_source: str = "marker"  # marker | column | group | balance | keyword | default
    doc_id: str | None = None  # bank document / operation id, if printed
    flags: list[str] = field(default_factory=list)
    trntype: str | None = None
    reviewed: bool = False  # marked "conferido" in the UI: the user vouches for this row

    @property
    def needs_review(self) -> bool:
        return bool(self.flags) and not self.reviewed

    @property
    def memo(self) -> str:
        parts = [self.description] + [m for m in self.memo_extra if m]
        return " | ".join(p.strip() for p in parts if p and p.strip())


@dataclass
class Statement:
    bank_code: str  # COMPE code, e.g. "341"
    bank_name: str
    kind: str  # "checking" or "card"
    transactions: list[Transaction] = field(default_factory=list)
    branch: str | None = None
    account: str | None = None
    card_last4: str | None = None
    period_start: date | None = None
    period_end: date | None = None
    due_date: date | None = None
    opening_balance: Decimal | None = None
    closing_balance: Decimal | None = None
    bill_total: Decimal | None = None  # card bills: amount due (positive number)
    layout: str = ""
    warnings: list[str] = field(default_factory=list)
    used_ocr: bool = False
    check: object | None = None  # validate.CheckResult
    checkpoints: list = field(default_factory=list)  # (date, balance) pairs printed in the PDF

    @property
    def flagged(self) -> list[Transaction]:
        return [t for t in self.transactions if t.needs_review]

    @property
    def total_in(self) -> Decimal:
        return sum((t.amount for t in self.transactions if t.amount > 0), Decimal("0"))

    @property
    def total_out(self) -> Decimal:
        return sum((t.amount for t in self.transactions if t.amount < 0), Decimal("0"))

    def date_range(self) -> tuple[date | None, date | None]:
        ds = [t.date for t in self.transactions]
        start = self.period_start or (min(ds) if ds else None)
        end = self.period_end or (max(ds) if ds else None)
        return start, end
