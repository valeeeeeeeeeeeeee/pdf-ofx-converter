"""OFX 1.0.2 (SGML) writer tuned for Brazilian importers. See docs/research/formats.md §4."""
from __future__ import annotations

import hashlib
import re
from collections import Counter
from datetime import date, datetime
from decimal import Decimal

from .models import Statement, Transaction
from .textutil import fold, strip_accents

HEADER = (
    "OFXHEADER:100\r\n"
    "DATA:OFXSGML\r\n"
    "VERSION:102\r\n"
    "SECURITY:NONE\r\n"
    "ENCODING:USASCII\r\n"
    "CHARSET:1252\r\n"
    "COMPRESSION:NONE\r\n"
    "OLDFILEUID:NONE\r\n"
    "NEWFILEUID:NONE\r\n"
    "\r\n"
)

TYPE_RULES: list[tuple[tuple[str, ...], str]] = [
    (("TARIFA", "ANUIDADE", "CESTA", "MENSALIDADE PACOTE"), "FEE"),
    (("JUROS", "IOF", "MULTA", "ENCARGO"), "SRVCHG"),
    (("RENDIMENTO", "REND PAGO", "RENTAB"), "INT"),
    (("SAQUE",), "ATM"),
    (("CHEQUE",), "CHECK"),
    (("PIX", "TED", "DOC ", "TRANSF", "TEV"), "XFER"),
    (("PAGAMENTO", "PAGTO", "BOLETO", "TITULO", "CONVENIO"), "PAYMENT"),
    (("COMPRA", "DEBITO VISA", "ELO DEBITO", "MAESTRO"), "POS"),
]


def dt(d: date | datetime) -> str:
    return f"{d:%Y%m%d}120000[-3:BRT]"


def money(v: Decimal) -> str:
    return f"{v.quantize(Decimal('0.01'))}"


def _esc(text: str, ascii_only: bool, limit: int) -> str:
    text = re.sub(r"\s+", " ", text).strip()
    if ascii_only:
        text = strip_accents(text)
    text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    # keep only characters representable in cp1252
    text = text.encode("cp1252", errors="replace").decode("cp1252")
    return text[:limit].rstrip()


def trntype(t: Transaction, detailed: bool) -> str:
    if detailed:
        f = fold(t.memo)
        for keys, typ in TYPE_RULES:
            if any(k in f for k in keys):
                if typ == "INT" and t.amount < 0:
                    continue
                return typ
    return "CREDIT" if t.amount > 0 else "DEBIT"


def fitids(st: Statement) -> list[str]:
    """Stable ids: account + date + amount + occurrence index. Description is left out on
    purpose, so an OCR re-read with slightly different text keeps the same ids."""
    acct = account_id(st)
    seen: Counter = Counter()
    out = []
    for t in st.transactions:
        key = (t.date, t.amount)
        seq = seen[key]
        seen[key] += 1
        raw = f"{st.bank_code}|{acct}|{t.date:%Y%m%d}|{t.amount}|{seq}"
        h = hashlib.sha1(raw.encode()).hexdigest()[:12]
        out.append(f"{t.date:%Y%m%d}{h}")
    return out


def account_id(st: Statement) -> str:
    if st.kind == "card":
        return st.account or (st.card_last4 and f"XXXX{st.card_last4}") or "CARTAO"
    return st.account or "CONTA"


def to_ofx(st: Statement, *, invert_card_sign: bool = False, ascii_only: bool = False,
           detailed_types: bool = False, now: datetime | None = None) -> bytes:
    now = now or datetime.now()
    start, end = st.date_range()
    start = start or now.date()
    end = end or now.date()
    card = st.kind == "card"
    ids = fitids(st)

    o: list[str] = []
    a = o.append
    a("<OFX>")
    a("<SIGNONMSGSRSV1>")
    a("<SONRS>")
    a("<STATUS>")
    a("<CODE>0</CODE>")
    a("<SEVERITY>INFO</SEVERITY>")
    a("</STATUS>")
    a(f"<DTSERVER>{dt(now)}</DTSERVER>")
    a("<LANGUAGE>POR</LANGUAGE>")
    a("</SONRS>")
    a("</SIGNONMSGSRSV1>")
    if card:
        a("<CREDITCARDMSGSRSV1>")
        a("<CCSTMTTRNRS>")
    else:
        a("<BANKMSGSRSV1>")
        a("<STMTTRNRS>")
    a("<TRNUID>1</TRNUID>")
    a("<STATUS>")
    a("<CODE>0</CODE>")
    a("<SEVERITY>INFO</SEVERITY>")
    a("</STATUS>")
    a("<CCSTMTRS>" if card else "<STMTRS>")
    a("<CURDEF>BRL</CURDEF>")
    if card:
        a("<CCACCTFROM>")
        a(f"<ACCTID>{_esc(account_id(st), True, 22)}</ACCTID>")
        a("</CCACCTFROM>")
    else:
        a("<BANKACCTFROM>")
        a(f"<BANKID>{st.bank_code}</BANKID>")
        if st.branch:
            a(f"<BRANCHID>{_esc(st.branch, True, 22)}</BRANCHID>")
        a(f"<ACCTID>{_esc(account_id(st), True, 22)}</ACCTID>")
        a("<ACCTTYPE>CHECKING</ACCTTYPE>")
        a("</BANKACCTFROM>")
    a("<BANKTRANLIST>")
    a(f"<DTSTART>{dt(start)}</DTSTART>")
    a(f"<DTEND>{dt(end)}</DTEND>")
    sign = -1 if (card and invert_card_sign) else 1
    for t, fid in zip(st.transactions, ids):
        amount = t.amount * sign
        a("<STMTTRN>")
        a(f"<TRNTYPE>{trntype(t, detailed_types) if amount == t.amount else ('CREDIT' if amount > 0 else 'DEBIT')}</TRNTYPE>")
        a(f"<DTPOSTED>{dt(t.date)}</DTPOSTED>")
        a(f"<TRNAMT>{money(amount)}</TRNAMT>")
        a(f"<FITID>{fid}</FITID>")
        a(f"<NAME>{_esc(t.description or 'Lancamento', ascii_only, 32)}</NAME>")
        a(f"<MEMO>{_esc(t.memo, ascii_only, 255)}</MEMO>")
        a("</STMTTRN>")
    a("</BANKTRANLIST>")
    if card:
        bal = -(st.bill_total) if st.bill_total is not None else sum((t.amount for t in st.transactions), Decimal("0"))
        bal *= sign
        bal_date = st.due_date or end
    else:
        bal = st.closing_balance
        if bal is None:
            base = st.opening_balance or Decimal("0")
            bal = base + sum((t.amount for t in st.transactions), Decimal("0"))
        bal_date = end
    a("<LEDGERBAL>")
    a(f"<BALAMT>{money(bal)}</BALAMT>")
    a(f"<DTASOF>{dt(bal_date)}</DTASOF>")
    a("</LEDGERBAL>")
    a("</CCSTMTRS>" if card else "</STMTRS>")
    if card:
        a("</CCSTMTTRNRS>")
        a("</CREDITCARDMSGSRSV1>")
    else:
        a("</STMTTRNRS>")
        a("</BANKMSGSRSV1>")
    a("</OFX>")
    body = HEADER + "\r\n".join(o) + "\r\n"
    return body.encode("cp1252", errors="replace")
