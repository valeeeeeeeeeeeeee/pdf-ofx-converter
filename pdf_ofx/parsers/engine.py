"""A configurable row engine: every bank layout is a ``Spec`` run through ``run_spec``.

The engine walks the visual lines of a document and turns "date ... description ... amount"
rows into transactions, following the rules in docs/research/formats.md:

- dates may be printed only on the first entry of a day (``carry_date``);
- descriptions may wrap before or after the line that carries the amount (``desc_mode``);
- the sign comes, in order, from an explicit marker, the credit/debit column the amount sits
  in, a group header (Nubank "Total de saídas"), the running balance, and finally keywords
  (always flagged for review);
- balance/total lines are not transactions but are captured for validation.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from ..models import Line, Transaction
from ..textutil import Amount, find_amounts, fold, has_letters, match_date, resolve_year

CREDIT_WORDS = ("RECEBID", "CREDITO", "CRED ", "DEPOSITO", "DEP ", "ESTORNO", "RENDIMENTO", "REND ",
                "RESGATE", "SALARIO", "DEVOLUCAO", "REEMBOLSO", "CASHBACK", "TRANSFERENCIA RECEBIDA",
                "PIX RECEB", "TED RECEB", "LIBER")
DEBIT_WORDS = ("PAGAMENTO", "PAGTO", "PAG ", "ENVIAD", "TARIFA", "DEBITO", "DEB ", "SAQUE", "COMPRA",
               "BOLETO", "JUROS", "IOF", "APLICACAO", "APLIC", "TRANSFERENCIA ENVIADA", "PIX ENVIADO",
               "PIX EMIT", "TED ENVIAD", "ANUIDADE", "MULTA", "ENCARGO")
CARD_CREDIT_WORDS = ("PAGAMENTO EFETUADO", "PAGAMENTO RECEBIDO", "PAGAMENTO DE FATURA", "PAGAMENTO FATURA",
                     "PAGAMENTO EM", "ESTORNO", "CREDITO", "CASHBACK", "DEVOLUCAO", "REEMBOLSO")
PAYMENT_WORDS = ("PAGAMENTO EFETUADO", "PAGAMENTO RECEBIDO", "PAGAMENTO DE FATURA", "PAGAMENTO DA FATURA",
                 "PAGAMENTO FATURA", "PAGAMENTO EM", "PGTO", "PAG FATURA", "PAGTO DEBITO", "PAGAMENTO")
IGNORABLE_UNDATED = ("CONVERS", "COTACAO", "DOLAR", "USD", "US$", "SALDO", "TOTAL", "LIMITE", "MINIMO",
                     "FATURA", "PAGAR", "JUROS DO ROTATIVO", "CET", "TAXA", "ENCARGOS", "PARCELAMENTO")
SWEEP_WORDS = ("APLIC AUT MAIS", "BB RENDE FACIL", "RENDE FACIL", "RDC AUTOMATICO", "APLICACAO AUTOMATICA",
               "RESGATE AUTOMATICO")


@dataclass
class Spec:
    kind: str  # "checking" | "card"
    date_kinds: list[str]
    name: str = ""
    lead: str = r""  # regex allowed before the date at line start (e.g. purchase number)
    second_date: bool = False  # BB prints two dates per row; drop the second
    carry_date: bool = True
    trailing_balance: bool = False  # with 2+ amounts on a row, the last one is the running balance
    amount_pick: str = "first"  # which remaining amount is the transaction: "first" | "last"
    cd_at_line_end: bool = False  # Caixa: the row's trailing C/D gives the direction
    sign_mode: str = "marker"  # "marker" | "column" | "group"
    default_sign: int | None = None  # layouts where an unsigned amount means credit (+1)
    column_headers: dict[str, list[str]] = field(default_factory=lambda: {
        "credit": ["CREDITO", "CREDITOS", "CREDITO (R$)", "ENTRADAS"],
        "debit": ["DEBITO", "DEBITOS", "DEBITO (R$)", "SAIDAS"],
        "balance": ["SALDO", "SALDO (R$)"],
    })
    group_markers: dict[str, int] = field(default_factory=dict)  # folded prefix -> sign
    opening: list[str] = field(default_factory=lambda: ["SALDO ANTERIOR", "SALDO INICIAL"])
    closing: list[str] = field(default_factory=lambda: ["SALDO FINAL", "S A L D O"])
    checkpoints: list[str] = field(default_factory=lambda: ["SALDO DO DIA", "SALDO TOTAL DISPONIVEL DIA",
                                                             "SALDO EM C/C", "SALDO DISPONIVEL"])
    checkpoint_re: list[str] = field(default_factory=list)  # folded regexes: also checkpoint lines (OCR-tolerant)
    derive_balances: bool = False  # no opening/closing lines: take them from the first/last running balance
    skip: list[str] = field(default_factory=list)  # folded substrings: line is not a transaction
    skip_re: list[str] = field(default_factory=list)  # regexes on the raw line text
    section_start: list[str] = field(default_factory=list)  # folded regexes
    section_end: list[str] = field(default_factory=list)
    desc_mode: str = "after"  # where wrapped description lines go: "after" | "before" | "both"
    after_prefixes: tuple[str, ...] = ()  # with "both": loose lines starting with these go to the previous row
    max_loose: int = 3
    ignore_star: bool = False  # Sicoob blocked cheque deposits "6.254,00*"
    require_letters: bool = True
    split_columns: bool = False  # read each page as two text columns (card bills)
    section_signs: list[tuple[str, int]] = field(default_factory=list)  # card: folded regex -> sign of rows below
    stop_re: list[str] = field(default_factory=list)  # folded regexes: ignore the rest of this page/column
    undated_charges: list[str] = field(default_factory=list)  # card: folded regex for undated fees (IOF) on the due date
    keep_balance: bool = True  # False when the printed balance has no reliable sign
    glued_cd: bool = False  # amounts carry a glued C/D ("1.234,56D"): OCR fixes for D->0 / C->(
    doc_id_re: str | None = None  # regex for an operation/document id inside the row (kept as doc_id)
    strip_desc: list[str] = field(default_factory=lambda: [r"•+\s*\d{4}", r"\bR\$\s*$", r"\s+-$"])


@dataclass
class Context:
    period: tuple[date, date] | None = None
    ref: date | None = None  # due/issue date for card bills, or a date in the statement month
    exclude_sweeps: bool = False


@dataclass
class EngineResult:
    transactions: list[Transaction]
    opening: Decimal | None = None
    closing: Decimal | None = None
    checkpoints: list[tuple[date | None, Decimal]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    ignored: list[str] = field(default_factory=list)  # rows with an amount that could not be dated


def _word_at(line: Line, char_pos: int):
    pos = 0
    for w in line.words:
        if pos <= char_pos < pos + len(w.text) + 1:
            return w
        pos += len(w.text) + 1
    return line.words[-1] if line.words else None


def _find_header(line: Line, spec: Spec) -> dict[str, float] | None:
    f = fold(line.text)
    found = {}
    for role, names in spec.column_headers.items():
        best = None
        for w in line.words:
            fw = fold(w.text).rstrip(":")
            if any(fw == n or fw == n.split(" ")[0] for n in names):
                best = w.xc
        if best is not None:
            found[role] = best
    if "credit" in found and "debit" in found and ("DATA" in f or "HISTORICO" in f or "LANCAMENTO" in f
                                                   or "DESCRICAO" in f or "SALDO" in f):
        return found
    return None


def _column_role(xc: float, cols: dict[str, float]) -> str:
    return min(cols.items(), key=lambda kv: abs(kv[1] - xc))[0]


def _keyword_sign(text: str, card: bool) -> int | None:
    f = fold(text)
    if card:
        return 1 if any(k in f for k in CARD_CREDIT_WORDS) else None
    c = any(k in f for k in CREDIT_WORDS)
    d = any(k in f for k in DEBIT_WORDS)
    if c and not d:
        return 1
    if d and not c:
        return -1
    return None


def _repair_ocr_line(text: str, kinds: list[str]) -> str:
    """Common OCR slips: the slash of a leading date dropped ("1510 LOJA" for "15/10 LOJA") and a
    decimal comma read as a dot ("55.90" for "55,90"; Brazilian amounts never end in .dd)."""
    text = re.sub(r"(?<=\s)([-+]?(?:R\$\s?)?\d{1,3}(?:\.\d{3})*)\.(\d{2})(?=[-CD*]?(?:\s|$))", r"\1,\2", text)
    m = re.match(r"^(\d{2})(\d{2})(\d{4})?(?=\s+\S)", text)
    if not m:
        return text
    d, mo, y = int(m.group(1)), int(m.group(2)), m.group(3)
    if not (1 <= d <= 31 and 1 <= mo <= 12):
        return text
    if y and "dmy" in kinds and 2000 <= int(y) <= 2099:
        return f"{m.group(1)}/{m.group(2)}/{y}" + text[m.end():]
    if not y and "dm" in kinds:
        return f"{m.group(1)}/{m.group(2)}" + text[m.end():]
    return text


def _clean_desc(desc: str, spec: Spec) -> str:
    desc = desc.strip()
    for rx in spec.strip_desc:
        desc = re.sub(rx, "", desc).strip()
    return re.sub(r"\s{2,}", " ", desc).strip(" -|")


def _signed_line_amount(a: Amount) -> Decimal:
    return a.value * (a.sign or 1)


def run_spec(lines: list[Line], spec: Spec, ctx: Context) -> EngineResult:
    res = EngineResult([])
    card = spec.kind == "card"
    active = not spec.section_start
    cur_date: date | None = None
    group_sign: int | None = None
    cols: dict[str, float] | None = None
    loose: list[str] = []
    last_txn: Transaction | None = None
    last_page = None
    lead_rx = re.compile(r"^\s*(?:" + spec.lead + r")") if spec.lead else None
    start_rx = [re.compile(r) for r in spec.section_start]
    end_rx = [re.compile(r) for r in spec.section_end]
    skip_rx = [re.compile(r) for r in spec.skip_re]
    unresolved_year = 0
    section_sign: int | None = None
    stopped_block = None
    carry_loose: list[str] = []
    sec_rx = [(re.compile(r), sg) for r, sg in spec.section_signs]
    stop_rx = [re.compile(r) for r in spec.stop_re]
    undated_rx = [re.compile(r) for r in spec.undated_charges]
    doc_rx = re.compile(spec.doc_id_re) if spec.doc_id_re else None

    def flush_loose_to(txn: Transaction | None):
        nonlocal loose
        if txn is not None and loose:
            txn.memo_extra.extend(loose[: spec.max_loose])
        loose = []

    for line in lines:
        text = line.text.strip()
        if not text:
            continue
        if line.ocr:
            text = _repair_ocr_line(text, spec.date_kinds)
            if spec.glued_cd:
                text = re.sub(r"(,\d{2})[0O](?=\s|$)", r"\1D", text)
                text = re.sub(r"(,\d{2})[c(\[]", r"\1C", text)
        f = fold(text)
        if line.block != last_page:
            # page headers/footers are not description continuations; in "before" layouts the
            # type line of a row can sit at the bottom of the previous page: keep it aside
            if spec.desc_mode == "after":
                flush_loose_to(last_txn)
            else:
                carry_loose = loose[-1:]
            loose = []
            last_page = line.block
        if stopped_block == line.block:
            continue
        if stop_rx and any(r.search(f) for r in stop_rx):
            stopped_block = line.block
            flush_loose_to(last_txn if spec.desc_mode == "after" else None)
            continue
        sec_hit = next((sg for r, sg in sec_rx if r.search(f)), "none")
        if sec_hit != "none":
            section_sign = sec_hit
            active = True
            loose = []
            continue
        if undated_rx and ctx.ref and any(r.search(f) for r in undated_rx):
            am = find_amounts(text)
            if am:
                t = Transaction(date=ctx.ref, amount=-am[-1].value, description=text[:am[-1].start].strip(" :-"),
                                sign_source="default")
                if ctx.exclude_sweeps is not None:
                    res.transactions.append(t)
                    last_txn = t
            continue

        if start_rx and any(r.search(f) for r in start_rx):
            active = True
            continue
        if end_rx and any(r.search(f) for r in end_rx):
            active = False if start_rx else active
            if not start_rx:
                active = False
            flush_loose_to(last_txn if spec.desc_mode == "after" else None)
            continue
        if not active:
            continue
        if any(r.search(text) for r in skip_rx):
            continue

        hdr = _find_header(line, spec)
        if hdr:
            cols = hdr
            loose = []
            continue

        # date at the start of the line (after an optional lead such as a purchase number)
        offset = 0
        if lead_rx:
            lm = lead_rx.match(text)
            if lm and match_date(text[lm.end():], spec.date_kinds):
                offset = lm.end()
            elif not match_date(text, spec.date_kinds):
                # purchase number glued to the date ("104/12" = "1 04/12"), seen in OCR output
                gm = re.match(r"^\s*\d{1,3}?(?=\d{2}/\d{2}(?![/\d]))", text)
                if gm and gm.end() and match_date(text[gm.end():], spec.date_kinds):
                    offset = gm.end()
        dm = match_date(text[offset:], spec.date_kinds)
        row_date = None
        body_start = 0
        if dm:
            body_start = offset + dm.end
            if dm.year:
                try:
                    row_date = date(dm.year, dm.month, dm.day)
                except ValueError:
                    row_date = None
            else:
                row_date = resolve_year(dm.day, dm.month, ref=ctx.ref, period=ctx.period, card=card)
                if row_date is None:
                    unresolved_year += 1
                    try:
                        row_date = date(date.today().year, dm.month, dm.day)
                    except ValueError:
                        row_date = None
            if spec.second_date:
                dm2 = match_date(text[body_start:], spec.date_kinds)
                if dm2:
                    body_start += dm2.end
        amounts = [a for a in find_amounts(text) if a.start >= body_start]
        if len(amounts) > 1:
            # foreign-currency amounts (US$ 10,00 / USD 10,00) are kept in the memo, not booked
            brl = [a for a in amounts if not re.search(r"(US\$|USD|U\$|EUR|€)\s*[-+]?\s*$", text[max(0, a.start - 6):a.start + (1 if a.marker else 0)])]
            if brl and len(brl) < len(amounts):
                amounts = brl
        # drop numbers that are really dates/installments glued into the description ("03/10")
        body = text[body_start:]

        # balance and summary lines
        def first_signed():
            return _signed_line_amount(amounts[-1]) if amounts else None

        if spec.group_markers:
            hit = next((s for k, s in spec.group_markers.items() if f.startswith(k) or f" {k}" in f), None)
            if hit is not None:
                group_sign = hit
                if row_date:
                    cur_date = row_date
                loose = []
                continue
        if amounts and any(k in f for k in spec.opening):
            if res.opening is None:
                res.opening = first_signed()
            loose = []
            continue
        bare = fold(re.sub(r"[\d.,/:()+\-*R$]|\b[CD]\b", " ", text[body_start:]))
        if amounts and (any(k in f for k in spec.closing) or (bare.replace(" ", "") == "SALDO" and not card)):
            res.closing = first_signed()
            loose = []
            continue
        if amounts and (any(k in f for k in spec.checkpoints) or any(re.search(r, f) for r in spec.checkpoint_re)):
            res.checkpoints.append((row_date or cur_date, first_signed()))
            if row_date:
                cur_date = row_date
            loose = []
            continue
        if any(k in f for k in spec.skip):
            loose = []
            continue

        if not amounts:
            if row_date:
                cur_date = row_date
                if spec.desc_mode == "after":
                    flush_loose_to(last_txn)
                rest = body.strip()
                if rest and has_letters(rest):
                    loose.append(rest)
            elif has_letters(text):
                if spec.desc_mode == "both" and last_txn is not None and \
                        any(f.startswith(p) for p in spec.after_prefixes):
                    last_txn.memo_extra.append(text)
                else:
                    loose.append(text)
                    if len(loose) > 6:
                        loose = loose[-6:]
            continue

        if spec.ignore_star and any(a.marker == "*" for a in amounts):
            loose = []
            continue
        if row_date:
            cur_date = row_date
        elif not spec.carry_date:
            if has_letters(re.sub(r"(?:US|U|R)\$", "", body)) and not any(k in f for k in IGNORABLE_UNDATED) and \
                    any(a.has_currency or a.sign is not None or len(amounts) == 1 for a in amounts):
                res.ignored.append(text)
            loose = [] if spec.desc_mode == "before" else loose
            continue
        if cur_date is None:
            continue

        # choose transaction amount and running balance
        balance = None
        cand = list(amounts)
        if cols and len(cand) >= 1:
            roles = [_column_role(_word_at(line, a.start + (1 if a.marker else 0)).xc, cols) for a in cand]
            bal = [a for a, r in zip(cand, roles) if r == "balance"]
            if bal and len(cand) > 1:
                balance = _signed_line_amount(bal[-1])
                cand = [a for a, r in zip(cand, roles) if r != "balance"] or cand
        elif spec.trailing_balance and len(cand) >= 2:
            balance = _signed_line_amount(cand[-1])
            cand = cand[:-1]
        if spec.amount_pick == "brl":
            rs = [a for a in cand if a.has_currency]
            amt = rs[-1] if rs else cand[-1]
        else:
            amt = cand[0] if spec.amount_pick == "first" else cand[-1]
        desc = _clean_desc(text[body_start:amt.start], spec)
        tail = _clean_desc(text[amt.end:], spec) if spec.amount_pick == "first" and not spec.trailing_balance else ""

        if not loose and carry_loose and not has_letters(desc):
            loose = carry_loose
        carry_loose = []
        no_desc = not has_letters(desc) and not loose and not has_letters(tail)
        if spec.require_letters and no_desc and row_date is not None:
            # dated rows made only of numbers are summary/investment tables, not entries
            continue

        # sign
        sign = None
        source = "marker"
        if spec.cd_at_line_end:
            m = re.search(r"\b([CD])\s*$", text)
            if m:
                sign = 1 if m.group(1) == "C" else -1
        if sign is None and amt.sign is not None:
            sign = amt.sign
        if card:
            if sign is None and section_sign is not None:
                sign, source = section_sign, "section"
            elif sign is None:
                ks = _keyword_sign(desc + " " + " ".join(loose), True)
                sign, source = (1, "keyword") if ks == 1 else (-1, "default")
            elif source == "marker":
                # on a bill an explicit "-", "+" or "C" marks a credit to the cardholder
                sign = 1 if (amt.marker in ("-", "+", "C", "(+)", "(-)") or sign == 1 and amt.marker != "D") else -1
        else:
            if sign is None and cols:
                role = _column_role(_word_at(line, amt.start).xc, cols)
                if role in ("credit", "debit"):
                    sign, source = (1 if role == "credit" else -1), "column"
            if sign is None and spec.sign_mode == "group" and group_sign is not None:
                sign, source = group_sign, "group"
            if sign is None and spec.default_sign is not None:
                sign, source = spec.default_sign, "default"
            if sign is None:
                source = "unresolved"

        doc_id = None
        if doc_rx:
            dmatch = doc_rx.search(desc)
            if dmatch:
                doc_id = dmatch.group(0)
                desc = _clean_desc(desc[:dmatch.start()] + " " + desc[dmatch.end():], spec)
        txn = Transaction(date=cur_date, amount=amt.value * (sign or 1), description=desc,
                          balance=balance if spec.keep_balance else None, sign_source=source, doc_id=doc_id)
        if spec.desc_mode == "split" and loose:
            # all loose lines but the last belong to the previous row; the last one is this
            # row's category/type line (Banco do Brasil app layout)
            if last_txn is not None:
                last_txn.memo_extra.extend(loose[:-1][: spec.max_loose])
            loose = loose[-1:]
        if spec.desc_mode in ("before", "both", "split"):
            prefix = loose[-spec.max_loose:]
            if prefix:
                txn.description = " ".join(prefix + ([desc] if desc else [])).strip()
            loose = []
        else:
            flush_loose_to(last_txn)
        if tail and has_letters(tail):
            txn.memo_extra.append(tail)
        if not txn.description:
            txn.description = (txn.memo_extra.pop(0) if txn.memo_extra else "(sem descrição)")
        if no_desc:
            txn.flags.append("descrição não encontrada")
        if ctx.exclude_sweeps and any(k in fold(txn.description) for k in SWEEP_WORDS):
            last_txn = None
            continue
        res.transactions.append(txn)
        last_txn = txn

    if spec.desc_mode in ("after", "both", "split"):
        flush_loose_to(last_txn)

    _resolve_by_balance(res, card)
    if spec.derive_balances and not card:
        _derive_balances(res)
    for t in res.transactions:
        if t.sign_source == "unresolved":
            ks = _keyword_sign(t.memo, False)
            if ks is None:
                t.amount = -abs(t.amount)
                t.flags.append("sinal desconhecido (assumido débito)")
            else:
                t.amount = abs(t.amount) * ks
                t.flags.append("sinal inferido por palavra-chave")
            t.sign_source = "keyword"
        elif t.sign_source == "keyword" and card:
            t.flags.append("crédito inferido por palavra-chave")
    if unresolved_year:
        res.warnings.append(f"{unresolved_year} data(s) sem ano no PDF: ano atual assumido")
    return res


def _derive_balances(res: EngineResult) -> None:
    """Statements with no opening/closing lines (Inter): opening = first running balance minus its
    amount; closing = the last day's balance (checkpoint), else the last running balance."""
    txs = res.transactions
    if res.opening is None and txs and txs[0].balance is not None:
        res.opening = txs[0].balance - txs[0].amount
    if res.closing is None:
        if res.checkpoints and txs and res.checkpoints[-1][0] is not None and res.checkpoints[-1][0] >= txs[-1].date:
            res.closing = res.checkpoints[-1][1]
        elif txs and txs[-1].balance is not None:
            res.closing = txs[-1].balance


def _resolve_by_balance(res: EngineResult, card: bool) -> None:
    """Use printed running balances to fix unknown signs (and to flag inconsistent rows)."""
    if card:
        return
    prev = res.opening
    for t in res.transactions:
        if t.balance is None:
            if prev is not None and t.sign_source != "unresolved":
                prev = prev + t.amount
            else:
                prev = None
            continue
        if t.sign_source == "unresolved" and prev is not None:
            a = abs(t.amount)
            if prev + a == t.balance:
                t.amount, t.sign_source = a, "balance"
            elif prev - a == t.balance:
                t.amount, t.sign_source = -a, "balance"
        elif prev is not None and prev + t.amount != t.balance and prev - t.amount == t.balance:
            # the printed running balance contradicts the sign we read (typically an OCR'd minus)
            t.amount = -t.amount
            t.sign_source = "balance"
            t.flags.append("sinal corrigido pelo saldo")
        elif t.sign_source == "unresolved" and prev is None:
            pass
        prev = t.balance
