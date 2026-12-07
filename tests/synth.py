"""Realistic synthetic statements and card bills for all 13 banks.

Each ``render_*`` function draws one layout (as described in docs/research/formats.md) from a shared
scenario and returns ``(rows, expected)``. ``expected`` lists ``(date, amount, keyword)`` in the order
the parser should emit them, with amounts in the account holder's view (card purchases negative).

Scenarios cover: multi-page documents, Dec->Jan year rollover, values over 1.000 (and over
10.000), negative and zero running balances, wrapped descriptions, and on card bills:
installments, refunds (estornos), payment of the previous bill, international purchases with IOF.
These are stand-ins built from public descriptions, not copies of real documents.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal as D
from pathlib import Path

from .helpers import PAGE, make_pdf

MES = ["JAN", "FEV", "MAR", "ABR", "MAI", "JUN", "JUL", "AGO", "SET", "OUT", "NOV", "DEZ"]
MES_FULL = ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro",
            "outubro", "novembro", "dezembro"]


def brl(v: D) -> str:
    s = f"{abs(v):,.2f}"
    return s.replace(",", "X").replace(".", ",").replace("X", ".")


# ------------------------------------------------------------------ scenarios

@dataclass
class CTx:
    date: date
    desc: str
    amount: D
    wrap: str | None = None  # second description line
    balance: D = D(0)


@dataclass
class Checking:
    start: date
    end: date
    opening: D
    txs: list[CTx]

    @property
    def closing(self) -> D:
        return self.txs[-1].balance if self.txs else self.opening


CHECK_TEMPLATES = [
    ("PIX RECEBIDO MARIA SOUZA", D("350.00"), "CPF ***.123.456-** BANCO 260"),
    ("PAGTO BOLETO ENERGIA ELETRICA", D("-187.43"), None),
    ("COMPRA CARTAO DEBITO SUPERMERCADO BOM PRECO", D("-96.10"), "LOJA 0042 SAO PAULO"),
    ("TED RECEBIDA EMPRESA LTDA SALARIO", D("12345.67"), None),
    ("PIX ENVIADO JOAO PEREIRA", D("-1234.56"), "CHAVE TELEFONE"),
    ("TARIFA PACOTE SERVICOS", D("-39.90"), None),
    ("RENDIMENTO POUPANCA", D("4.21"), None),
    ("PAGTO CARTAO CREDITO", D("-2345.67"), None),
    ("SAQUE BANCO 24 HORAS", D("-200.00"), None),
    ("PIX RECEBIDO ANA LIMA", D("75.50"), None),
    ("DEBITO AUTOMATICO INTERNET", D("-129.99"), None),
    ("TRANSFERENCIA ENVIADA ALUGUEL", D("-1800.00"), "REF DEZEMBRO"),
]


def checking_scenario(n: int = 66, start: date = date(2025, 12, 15), opening: D = D("120.00")) -> Checking:
    txs: list[CTx] = []
    bal = opening
    # first, a large debit that takes the balance negative, then one that zeroes it
    d = start
    special = [("PAGTO BOLETO CONDOMINIO", D("-1500.00"), None)]
    for i in range(n):
        d = start + timedelta(days=i // 3)
        if i == 0:
            desc, amt, wrap = special[0]
        elif i == 2:
            desc, amt, wrap = ("PIX RECEBIDO ACERTO", -bal if bal < 0 else D("10.00"), None)
        else:
            desc, amt, wrap = CHECK_TEMPLATES[i % len(CHECK_TEMPLATES)]
        if amt == 0:
            amt = D("10.00")
        bal = bal + amt
        txs.append(CTx(d, desc, amt, wrap, bal))
    return Checking(start, txs[-1].date + timedelta(days=1), opening, txs)


@dataclass
class KTx:
    date: date
    desc: str
    amount: D  # holder view: purchase < 0
    inst: tuple[int, int] | None = None
    usd: D | None = None
    kind: str = "buy"  # buy | refund | payment | iof
    category: str = "SERVICOS"


@dataclass
class Card:
    due: date
    close: date
    txs: list[KTx]
    holder: str = "FULANO DE TAL"
    last4: str = "4321"

    @property
    def charges(self) -> D:
        return -sum((t.amount for t in self.txs if t.amount < 0), D(0))

    @property
    def total(self) -> D:
        # previous balance was paid in full: total = purchases - refunds
        return self.charges - sum((t.amount for t in self.txs if t.kind == "refund"), D(0))


BUYS = [("SUPERMERCADO EXTRA", D("234.56"), "SUPERMERCADO"), ("UBER *TRIP", D("23.90"), "TRANSPORTE"),
        ("RESTAURANTE SABOR", D("87.30"), "RESTAURANTE"), ("POSTO SHELL", D("250.00"), "VEICULOS"),
        ("FARMACIA PAGUE MENOS", D("45.99"), "SAUDE"), ("NETFLIX.COM", D("55.90"), "ENTRETENIMENTO"),
        ("MAGAZINE LUIZA", D("2345.67"), "ELETRONICOS"), ("PADARIA PAO QUENTE", D("12.50"), "SUPERMERCADO")]


def card_scenario(n: int = 40, due: date = date(2026, 1, 10)) -> Card:
    close = due - timedelta(days=8)
    first = close - timedelta(days=30)
    txs = [KTx(first + timedelta(days=1), "PAGAMENTO EFETUADO", D("1500.00"), kind="payment")]
    txs.append(KTx(date(2025, 10, 15), "LOJA PARCELADA", D("-150.00"), inst=(3, 10)))
    for i in range(n):
        d = first + timedelta(days=2 + i * 28 // n)
        name, amt, cat = BUYS[i % len(BUYS)]
        txs.append(KTx(d, name, -amt, category=cat))
        if i == n // 4:
            txs.append(KTx(d, "ESTORNO NETFLIX.COM", D("55.90"), kind="refund"))
        if i == n // 2:
            txs.append(KTx(d, "AMAZON US", D("-110.00"), usd=D("20.00"), category="SERVICOS"))
            txs.append(KTx(d, "IOF COMPRA INTERNACIONAL", D("-3.85"), kind="iof"))
        if i == 3 * n // 4:
            txs.append(KTx(d, "ELETRO SHOP", D("-1234.50"), inst=(1, 12)))
    return Card(due, close, txs)


def exp_checking(s: Checking):
    return [(t.date, t.amount, t.desc.split()[0]) for t in s.txs]


def exp_card(c: Card, txs=None):
    return [(t.date, t.amount, t.desc.split()[0]) for t in (txs or c.txs)]


def chunk(rows: list, size: int, header: list) -> list:
    out = list(header)
    for i in range(0, len(rows), size):
        if i:
            out.append(PAGE)
            out += header
        out += rows[i:i + size]
    return out


def dm(d: date) -> str:
    return f"{d:%d/%m}"


def dmy(d: date) -> str:
    return f"{d:%d/%m/%Y}"


# ------------------------------------------------------------------ checking statements

def r_itau_checking(s: Checking):
    head = [f"Itaú Unibanco S.A.   extrato mensal   {MES[s.start.month - 1].lower()} {s.start.year}",
            f"período: {dmy(s.start)} a {dmy(s.end)}   agência 1234  conta 56789-0",
            [(40, "data"), (100, "lançamentos"), (390, "valor (R$)"), (480, "saldo (R$)")]]
    rows = [[(40, dm(s.start - timedelta(days=1))), (100, "SALDO ANTERIOR"), (480, brl(s.opening))]]
    prev = None
    for i, t in enumerate(s.txs):
        last_of_day = i + 1 == len(s.txs) or s.txs[i + 1].date != t.date
        cells = [(40, dm(t.date))] if t.date != prev else []
        cells += [(100, t.desc), (390, brl(t.amount) + ("-" if t.amount < 0 else ""))]
        if last_of_day:
            cells.append((480, brl(t.balance) + ("-" if t.balance < 0 else "")))
        rows.append(cells)
        if t.wrap:
            rows.append([(100, t.wrap)])
        prev = t.date
    return chunk(rows, 48, head), exp_checking(s)


def r_bb_checking(s: Checking):
    head = ["Banco do Brasil S.A.   Extrato de conta corrente",
            f"Agência: 1234-5  Conta: 98765-4   Período: {dmy(s.start)} a {dmy(s.end)}",
            "Dt. balancete Dt. movimento Ag. origem Lote Histórico Documento Valor R$ Saldo"]
    rows = [f"{dmy(s.start - timedelta(days=1))} 0000 Saldo Anterior {brl(s.opening)} {'C' if s.opening >= 0 else 'D'}"]
    for i, t in enumerate(s.txs):
        last = i + 1 == len(s.txs) or s.txs[i + 1].date != t.date
        cd = "C" if t.amount > 0 else "D"
        line = f"{dmy(t.date)} {dmy(t.date)} 0000 14397 {t.desc.title()} {31100 + i} {brl(t.amount)} {cd}"
        if last:
            line += f" {brl(t.balance)} {'C' if t.balance >= 0 else 'D'}"
        rows.append(line)
        if t.wrap:
            rows.append(f"   {dm(t.date)} 10:{i % 60:02d} {t.wrap}")
    rows.append(f"{dmy(s.end)} S A L D O {brl(s.closing)} {'C' if s.closing >= 0 else 'D'}")
    return chunk(rows, 48, head), exp_checking(s)


def r_bradesco_checking(s: Checking):
    head = ["Bradesco   Extrato Mensal / Por Período   Agência: 1234 | Conta: 12345-6",
            [(40, "Data"), (110, "Lançamento"), (300, "Dcto."), (360, "Crédito (R$)"), (440, "Débito (R$)"),
             (520, "Saldo (R$)")]]
    rows = [[(40, dmy(s.start - timedelta(days=1))), (110, "SALDO ANTERIOR"), (520, f"{'-' if s.opening < 0 else ''}{brl(s.opening)}")]]
    prev = None
    for i, t in enumerate(s.txs):
        rows.append([(110, t.desc)])
        cells = [(40, dmy(t.date))] if t.date != prev else []
        cells += [(110, f"REM: {t.wrap}" if t.wrap and t.amount > 0 else "-"), (300, str(1000 + i)),
                  (370 if t.amount > 0 else 450, brl(t.amount)),
                  (520, f"{'-' if t.balance < 0 else ''}{brl(t.balance)}")]
        rows.append(cells)
        prev = t.date
    return chunk(rows, 46, head), exp_checking(s)


def r_santander_checking(s: Checking):
    head = [f"Santander   Extrato Consolidado Inteligente   Resumo - {MES_FULL[s.start.month - 1]}/{s.start.year}",
            f"Período: {dmy(s.start)} a {dmy(s.end)}",
            [(40, "Data"), (90, "Descrição"), (300, "Nº Documento"), (370, "Créditos (R$)"), (450, "Débitos (R$)"),
             (525, "Saldo (R$)")]]
    rows = [[(40, dm(s.start - timedelta(days=1))), (90, "SALDO ANTERIOR"), (525, brl(s.opening))]]
    for i, t in enumerate(s.txs):
        last = i + 1 == len(s.txs) or s.txs[i + 1].date != t.date
        cells = [(40, dm(t.date)), (90, t.desc[:38]), (300, str(400000 + i)),
                 (380 if t.amount > 0 else 460, brl(t.amount) + ("-" if t.amount < 0 else ""))]
        if last:
            cells.append((525, brl(t.balance) + ("-" if t.balance < 0 else "")))
        rows.append(cells)
    return chunk(rows, 48, head), exp_checking(s)


def r_caixa_checking(s: Checking):
    head = [f"CAIXA ECONOMICA FEDERAL   Extrato no período de {dmy(s.start)} a {dmy(s.end)}",
            "Data Mov. Nr. Doc. Histórico Valor Saldo"]
    rows = []
    for i, t in enumerate(s.txs):
        rows += [t.desc, dmy(t.date),
                 f"{t.date:%d%m%y} {(t.wrap or 'CX')[:20]} R$ {brl(t.amount)} R$ {brl(t.balance)} {'C' if t.amount > 0 else 'D'}"]
    return chunk(rows, 45, head), exp_checking(s)


def r_nubank_checking(s: Checking):
    s = Checking(s.start, s.end, D("5000.00"), [])  # Nubank accounts cannot go negative
    base = checking_scenario(opening=D("5000.00"))
    head = ["Nu Pagamentos S.A. - Instituição de Pagamento   VALORES EM R$"]
    rows = [f"Saldo inicial {brl(base.opening)}", f"Saldo final do período {brl(base.closing)}"]
    by_day: dict[date, list[CTx]] = {}
    for t in base.txs:
        by_day.setdefault(t.date, []).append(t)
    order = []
    for d, ts in by_day.items():
        ins = [t for t in ts if t.amount > 0]
        outs = [t for t in ts if t.amount < 0]
        if ins:
            rows.append(f"{d.day:02d} {MES[d.month - 1]} {d.year} Total de entradas + {brl(sum(t.amount for t in ins))}")
            for t in ins:
                rows.append(f"{t.desc.title()} {brl(t.amount)}")
                order.append(t)
        if outs:
            hdr = f"Total de saídas - {brl(-sum(t.amount for t in outs))}"
            rows.append((f"{d.day:02d} {MES[d.month - 1]} {d.year} " if not ins else "") + hdr)
            for t in outs:
                rows.append(f"{t.desc.title()} {brl(t.amount)}")
                if t.wrap:
                    rows.append(t.wrap.title())
                order.append(t)
    return chunk(rows, 50, head), [(t.date, t.amount, t.desc.split()[0].title()) for t in order]


def r_mercadopago_checking(s: Checking):
    head = ["EXTRATO DE CONTA   Mercado Pago Instituição de Pagamento Ltda.",
            f"Periodo: De {s.start:%d-%m-%Y} al {s.end:%d-%m-%Y}   Agência: 1  Conta: 56856405982",
            f"Saldo inicial: R$ {brl(s.opening)}",
            "DETALHE DOS MOVIMENTOS",
            "Data Descrição ID da operação Valor Saldo"]
    rows = []
    for i, t in enumerate(s.txs):
        sign = "-" if t.amount < 0 else ""
        bsign = "-" if t.balance < 0 else ""
        rows.append(f"{t.date:%d-%m-%Y} {t.desc.title()} {90000000000 + i} R$ {sign}{brl(t.amount)} R$ {bsign}{brl(t.balance)}")
    rows.append(f"Saldo final: R$ {'-' if s.closing < 0 else ''}{brl(s.closing)}")
    return chunk(rows, 48, head), [(t.date, t.amount, t.desc.split()[0].title()) for t in s.txs]


def r_picpay_checking(s: Checking):
    # assumption: no public layout found (formats.md 3.8)
    head = ["PicPay Instituição de Pagamento S.A.   Extrato de conta",
            f"Período: {dmy(s.start)} a {dmy(s.end)}", "Data Descrição Valor Saldo"]
    rows = [f"Saldo anterior R$ {brl(s.opening)}"]
    for t in s.txs:
        rows.append(f"{dmy(t.date)} {t.desc.title()} {'-' if t.amount < 0 else ''}R$ {brl(t.amount)} "
                    f"{'-' if t.balance < 0 else ''}R$ {brl(t.balance)}")
    rows.append(f"Saldo final R$ {'-' if s.closing < 0 else ''}{brl(s.closing)}")
    return chunk(rows, 48, head), [(t.date, t.amount, t.desc.split()[0].title()) for t in s.txs]


def r_inter_checking(s: Checking):
    """Inter app/internet-banking export: no opening line, one header per day with the day's
    closing balance, rows "Tipo: "contraparte"" with value and running balance in two columns.
    The 'Saldo total' block at the top is the balance on the request date, not the period's."""
    def money(v: D) -> str:
        return f"{'-' if v < 0 else ''}R$ {brl(v)}"

    head = ["inter   Solicitado em: " + dmy(s.end + timedelta(days=10)) + " - 19h11",
            "FULANA DE TAL SILVA",
            "CPF/CNPJ: ***.123.456-**  Instituição: Banco Inter, Agência: 0001-9, Conta: 1234567-8",
            f"Período: {dmy(s.start)} a {dmy(s.end)}",
            [(40, "Saldo total"), (150, "Saldo disponível:"), (260, "Saldo bloqueado:")],
            [(40, "R$ 9.876,54"), (150, "R$ 9.876,54"), (260, "R$ 0,00")],
            "(bloqueado + disponível)"]
    rows = []
    by_day: dict[date, list[CTx]] = {}
    for t in s.txs:
        by_day.setdefault(t.date, []).append(t)
    for i, (d, ts) in enumerate(by_day.items()):
        hdr = f"{d.day} de {MES_FULL[d.month - 1].capitalize()} de {d.year} Saldo do dia: {money(ts[-1].balance)}"
        rows.append([(40, hdr), (400, "Valor"), (470, "Saldo por transação")] if i == 0 else hdr)
        for j, t in enumerate(ts):
            kind, _, who = t.desc.partition(" ")
            label = {"PIX": "Pix enviado" if t.amount < 0 else "Pix recebido"}.get(kind, kind.title())
            if kind == "PIX":
                who = f"Cp :{60701190 + j}-" + " ".join(t.desc.split()[2:]).title()
            else:
                label, who = {"PAGTO": "Pagamento efetuado", "COMPRA": "Compra no debito"}.get(kind, "Lancamento"), t.desc.title()
            rows.append([(45, f'{label}: "{who}"'), (400, money(t.amount)), (480, money(t.balance))])
    rows += ["Fale com a gente",
             [(40, "SAC: 0800 000 0000 (opção 09)"), (200, "Ouvidoria: 0800 000 0001"),
              (360, "Deficiência de fala e audição: 0800 000 0002")]]
    return chunk(rows, 48, head), [(t.date, t.amount, t.desc.split()[0].title()) for t in s.txs]


def r_pagbank_checking(s: Checking):
    head = ["PagSeguro Internet Instituição de Pagamento S.A.   Extrato da conta",
            f"Período: {dmy(s.start)} a {dmy(s.end)}"]
    rows = []
    for i, t in enumerate(s.txs):
        rows.append(f"{dmy(t.date)} {t.desc.title()} {'-' if t.amount < 0 else ''}R$ {brl(t.amount)}")
        if i + 1 == len(s.txs) or s.txs[i + 1].date != t.date:
            # PagBank prints the balance; the account starts from zero in this scenario
            pass
    return chunk(rows, 48, head), [(t.date, t.amount, t.desc.split()[0].title()) for t in s.txs]


def r_c6_checking(s: Checking):
    head = ["C6 BANK S.A.   Extrato de conta corrente   Agência: 0001  Conta: 1234567-8",
            f"Período: {dmy(s.start)} a {dmy(s.end)}", "Data Lançamento Data Contábil Descrição Valor"]
    rows = [f"{dmy(s.start - timedelta(days=1))} SALDO ANTERIOR {brl(s.opening)} C"]
    for t in s.txs:
        rows.append(f"{dmy(t.date)} {dmy(t.date)} {t.desc} 000000000000 {brl(t.amount)} {'C' if t.amount > 0 else 'D'}")
    return chunk(rows, 48, head), exp_checking(s)


def r_btg_checking(s: Checking):
    head = ["BTG Pactual   01. Conta corrente   Agência 0050  Conta 123456",
            f"Período do extrato: {dmy(s.start)} a {dmy(s.end)}",
            [(40, "Data lançamento"), (130, "Descrição do lançamento"), (380, "Entradas / Saídas (R$)"),
             (500, "Saldo (R$)")]]
    rows = [f"Saldo de abertura em {dmy(s.start)} {'-' if s.opening < 0 else ''}{brl(s.opening)}"]
    for t in s.txs:
        rows.append([(40, dmy(t.date)), (130, t.desc.title()[:40]),
                     (390, f"{'-' if t.amount < 0 else ''}{brl(t.amount)}"),
                     (500, f"{'-' if t.balance < 0 else ''}{brl(t.balance)}")])
    rows.append(f"Saldo de fechamento em {dmy(s.end)} {'-' if s.closing < 0 else ''}{brl(s.closing)}")
    return chunk(rows, 46, head), [(t.date, t.amount, t.desc.split()[0].title()) for t in s.txs]


def r_sicoob_checking(s: Checking):
    head = ["SICOOB - SISTEMA DE COOPERATIVAS DE CRÉDITO DO BRASIL   EXTRATO CONTA CORRENTE",
            f"PERÍODO: {dmy(s.start)} - {dmy(s.end)}"]
    rows = [f"{dm(s.start - timedelta(days=1))} SALDO ANTERIOR {brl(s.opening)}{'C' if s.opening >= 0 else 'D'}"]
    for i, t in enumerate(s.txs):
        if i == 5:
            rows.append(f"{dm(t.date)} DEP.CHEQUE BLOQ.1D 6.254,00*")
        rows.append(f"{dm(t.date)} {t.desc} {brl(t.amount)}{'C' if t.amount > 0 else 'D'}")
        if t.wrap:
            rows.append(t.wrap)
        last = i + 1 == len(s.txs) or s.txs[i + 1].date != t.date
        if last:
            rows.append(f"{dm(t.date)} SALDO DO DIA {brl(t.balance)}{'C' if t.balance >= 0 else 'D'}")
    return chunk(rows, 48, head), exp_checking(s)


# ------------------------------------------------------------------ card bills

def _inst(t: KTx, fmt: str = "{:02d}/{:02d}") -> str:
    return (" " + fmt.format(*t.inst)) if t.inst else ""


def r_nubank_card(c: Card):
    def nd(d):
        return f"{d.day:02d} {MES[d.month - 1]}"
    head1 = [f"Nu Pagamentos S.A.   Fatura do cartão   Data de vencimento: {nd(c.due)} {c.due.year}",
             f"Total a pagar R$ {brl(c.total)}", PAGE]
    rows = []
    for t in c.txs:
        desc = t.desc + (f" - Parcela {t.inst[0]}/{t.inst[1]}" if t.inst else "")
        if t.kind == "iof":
            desc = 'IOF de "Amazon US"'
        if t.amount > 0:
            rows.append(f"{nd(t.date)} {desc} −R$ {brl(t.amount)}")
        else:
            rows.append(f"{nd(t.date)} •••• {c.last4} {desc} R$ {brl(t.amount)}")
        if t.usd:
            rows.append(f"USD {brl(t.usd)}   Conversão: US$ 1 = R$ {brl(-t.amount / t.usd)}")
    hdr = [f"TRANSAÇÕES DE {nd(c.close - timedelta(days=30))} A {nd(c.close)}"]
    exp = [(t.date, t.amount, ("IOF" if t.kind == "iof" else t.desc.split()[0])) for t in c.txs]
    return head1 + chunk(rows, 50, hdr), exp


def r_itau_card(c: Card):
    """Two text columns; category under each merchant; future installments section must be ignored;
    IOF of international purchases is an undated 'Repasse de IOF' line."""
    head = [f"Itaú Unibanco   Fatura do cartão   Cartão 5432.XXXX.XXXX.{c.last4}",
            f"Vencimento: {dmy(c.due)}   Emissão: {dmy(c.close)}   Total desta fatura {brl(c.total)}"]
    items = []
    exp = []
    for t in c.txs:
        if t.kind == "iof":
            continue
        val = brl(t.amount) if t.amount < 0 else "-" + brl(t.amount)
        items.append([(dm(t.date), f"{t.desc}{_inst(t)}", val)])
        if t.usd:
            items[-1].append(("", f"USD {brl(t.usd)}  Dólar de Conversão R$ {brl(-t.amount / t.usd)}", ""))
        else:
            items[-1].append(("", f"{t.category.lower()} .SAO PAULO", ""))
        exp.append((t.date, t.amount, t.desc.split()[0]))
    iof = next(t for t in c.txs if t.kind == "iof")
    per_col = 22
    rows: list = list(head)
    col_x = [(30, 65, 235), (305, 340, 515)]
    pages = [items[i:i + per_col * 2] for i in range(0, len(items), per_col * 2)]
    for pi, page in enumerate(pages):
        if pi:
            rows.append(PAGE)
            rows += head
        rows.append([(30, "Lançamentos: compras e saques"), (305, "Lançamentos: compras e saques")])
        left, right = page[:per_col], page[per_col:]
        if pi == len(pages) - 1:
            right = right + [[("", "Repasse de IOF em R$ " + brl(-iof.amount), "")],
                             [("", "Compras parceladas - próximas faturas", "")],
                             [("15/10", "LOJA PARCELADA 04/10", "150,00")]]
        L = [r for it in left for r in it]
        R = [r for it in right for r in it]
        for i in range(max(len(L), len(R))):
            cells = []
            for (x0, x1, x2), src in ((col_x[0], L), (col_x[1], R)):
                if i < len(src):
                    a, b, v = src[i]
                    cells += [(x0, a)] if a else []
                    cells += [(x1, b)] if b else []
                    cells += [(x2, v)] if v else []
            rows.append(cells)
    exp.append((c.due, iof.amount, "Repasse"))
    return rows, exp


def r_santander_card(c: Card):
    head = [f"Santander   Fatura do cartão   Vencimento {dmy(c.due)}   Total a pagar R$ {brl(c.total)}",
            f"FULANO DE TAL - 4258 XXXX XXXX {c.last4}"]
    items, exp = [], []
    n = 0
    for t in c.txs:
        if t.kind == "iof":
            items.append([("", f"IOF DESPESA NO EXTERIOR", brl(-t.amount), "")])
            exp.append((c.due, t.amount, "IOF"))
            continue
        n += 1
        val = brl(-t.amount) if t.amount < 0 else "-" + brl(t.amount)
        usd = brl(t.usd) if t.usd else ""
        items.append([(f"{n} {dm(t.date)}", f"{t.desc}{_inst(t)}", val, usd)])
        if t.usd:
            items[-1].append(("", f"COTAÇÃO DOLAR R$ {brl(-t.amount / t.usd).replace(',', ',')}", "", ""))
        exp.append((t.date, t.amount, t.desc.split()[0]))
    per_col = 40
    rows = list(head)
    col_x = [(30, 85, 215, 260), (305, 360, 490, 540)]
    pages = [items[i:i + per_col * 2] for i in range(0, len(items), per_col * 2)]
    for pi, page in enumerate(pages):
        if pi:
            rows.append(PAGE)
            rows += head
        rows.append([(30, "Despesas"), (305, "Despesas")])
        rows.append([(30, "Data Descrição"), (215, "R$"), (260, "US$"), (305, "Data Descrição"), (490, "R$"), (540, "US$")])
        L = [r for it in page[:per_col] for r in it]
        R = [r for it in page[per_col:] for r in it]
        for i in range(max(len(L), len(R))):
            cells = []
            for xs, src in ((col_x[0], L), (col_x[1], R)):
                if i < len(src):
                    for x, v in zip(xs, src[i]):
                        if v:
                            cells.append((x, v))
            rows.append(cells)
    return rows, exp


def r_bradesco_card(c: Card):
    head = ["Bradesco Cartões   Fatura Mensal", f"Total de fatura Vencimento",
            f"R$ {brl(c.total)} {dmy(c.due)}", "Histórico de Lançamentos",
            f"{c.holder}   Cartão 4066 XXXX XXXX {c.last4}"]
    rows, exp = [], []
    for t in c.txs:
        if t.kind == "iof":
            rows.append(f"{dm(t.date)} IOF TRANSACOES EXTERIOR {brl(-t.amount)}")
        elif t.amount > 0:
            rows.append(f"{dm(t.date)} {t.desc} {brl(t.amount)}-")
        else:
            usd = f" US$ {brl(t.usd)}" if t.usd else ""
            rows.append(f"{dm(t.date)} {t.desc}{_inst(t)}{usd} {brl(t.amount)}")
        exp.append((t.date, t.amount, t.desc.split()[0] if t.kind != "iof" else "IOF"))
    rows.append(f"Total da fatura em real {brl(c.total)}")
    return head + _paged(rows, 50), exp


def r_bb_card(c: Card):
    head = ["OUROCARD VISA INFINITE   Banco do Brasil   bb.com.br", f"Vencimento {dmy(c.due)}",
            f"Total da Fatura R$ {brl(c.total)}", "Lançamentos nesta fatura", f"{c.holder} (Cartão {c.last4})"]
    rows, exp = [], []
    sec = None
    for t in c.txs:
        if t.category != sec and t.kind == "buy":
            rows.append(t.category.title())
            sec = t.category
        if t.kind == "iof":
            rows.append(f"{dm(t.date)} IOF COMPRA NO EXTERIOR R$ {brl(-t.amount)}")
        elif t.amount > 0:
            rows.append(f"{dm(t.date)} {('PGTO DEBITO CONTA' if t.kind == 'payment' else t.desc)} R$ -{brl(t.amount)}")
        else:
            inst = f" PARC {t.inst[0]:02d}/{t.inst[1]:02d}" if t.inst else ""
            usd = f" US$ {brl(t.usd)}" if t.usd else ""
            rows.append(f"{dm(t.date)} {t.desc}{inst} SP{usd} R$ {brl(t.amount)}")
        exp.append((t.date, t.amount, "PGTO" if t.kind == "payment" else ("IOF" if t.kind == "iof" else t.desc.split()[0])))
    rows.append(f"Total da Fatura R$ {brl(c.total)}")
    return head + _paged(rows, 50), exp


def r_mercadopago_card(c: Card):
    head = ["Mercado Pago   Fatura do cartão", f"Vence em {dmy(c.due)}",
            f"Total R$ {brl(c.total)}"]
    mov = [t for t in c.txs if t.amount > 0]
    buys = [t for t in c.txs if t.amount <= 0]
    rows = ["Movimentações na fatura"]
    for t in mov:
        rows.append(f"{dm(t.date)} {'Pagamento da fatura' if t.kind == 'payment' else t.desc} R$ {brl(t.amount)}")
    rows.append(f"Cartão Visa [****{c.last4}]")
    for t in buys:
        inst = f" Parcela {t.inst[0]} de {t.inst[1]}" if t.inst else ""
        rows.append(f"{dm(t.date)} {t.desc}{inst} R$ {brl(t.amount)}")
    rows.append(f"Total R$ {brl(c.total)}")
    exp = [(t.date, t.amount, "Pagamento" if t.kind == "payment" else t.desc.split()[0]) for t in mov + buys]
    return head + _paged(rows, 50), exp


def r_picpay_card(c: Card):
    head = [f"PicPay   Fatura do cartão   Picpay Card final {c.last4}", f"Vencimento: {c.due:%d-%m-%Y}",
            f"Total da fatura {brl(c.total)}"]
    rows = []
    for t in c.txs:
        if t.amount > 0:
            rows.append(f"{dm(t.date)} {t.desc} -{brl(t.amount)}")
        else:
            rows.append(f"{dm(t.date)} {t.desc}{_inst(t)} {brl(t.amount)}")
    return head + _paged(rows, 50), exp_card(c)


def r_inter_card(c: Card):
    def ld(d):
        return f"{d.day:02d} de {MES[d.month - 1].lower()}. {d.year}"
    head = ["Banco Inter   inter.co   Fatura do cartão", f"Vencimento {dmy(c.due)}",
            f"Total da fatura R$ {brl(c.total)}", "Data Movimentação Beneficiário Valor"]
    rows = []
    for t in c.txs:
        inst = f" (Parcela {t.inst[0]:02d} de {t.inst[1]:02d})" if t.inst else ""
        val = f"+ R$ {brl(t.amount)}" if t.amount > 0 else f"R$ {brl(t.amount)}"
        rows.append(f"{ld(t.date)} {t.desc}{inst} {val}")
    return head + _paged(rows, 50), exp_card(c)


def _simple_card(bank_head: list[str], c: Card, credit_fmt="-R$ {v}", debit_fmt="R$ {v}"):
    rows = []
    for t in c.txs:
        if t.amount > 0:
            rows.append(f"{dm(t.date)} {t.desc} " + credit_fmt.format(v=brl(t.amount)))
        else:
            usd = f" US$ {brl(t.usd)}" if t.usd else ""
            rows.append(f"{dm(t.date)} {t.desc}{_inst(t)}{usd} " + debit_fmt.format(v=brl(t.amount)))
    return bank_head + _paged(rows, 50), exp_card(c)


def r_caixa_card(c: Card):
    return _simple_card(["CAIXA   Cartão de Crédito CAIXA   Fatura", f"Vencimento {dmy(c.due)}",
                         f"Total da fatura R$ {brl(c.total)}", "Data Descrição Valor"], c,
                        credit_fmt="{v}-", debit_fmt="{v}")


def r_pagbank_card(c: Card):
    return _simple_card(["PagBank   PagSeguro Internet   Fatura do cartão de crédito", f"Vencimento: {dmy(c.due)}",
                         f"Total da fatura R$ {brl(c.total)}"], c)


def r_c6_card(c: Card):
    return _simple_card(["C6 BANK   Fatura do cartão C6 Carbon", f"Vencimento: {dmy(c.due)}",
                         f"Valor da fatura R$ {brl(c.total)}", f"Cartão final {c.last4}"], c)


def r_btg_card(c: Card):
    return _simple_card(["BTG Pactual   Fatura do cartão de crédito", f"Vencimento {dmy(c.due)}",
                         f"Total da fatura R$ {brl(c.total)}"], c)


def r_sicoob_card(c: Card):
    head = [f"SICOOB   EXTRATO DE CARTÃO DE CRÉDITO   {dmy(c.close)}", f"Vencimento: {dmy(c.due)}",
            f"Total desta fatura {brl(c.total)}"]
    mov = [t for t in c.txs if t.kind == "payment"]
    rest = [t for t in c.txs if t.kind != "payment"]
    rows = ["MOVIMENTOS", f"- SALDO ANTERIOR {brl(mov[0].amount)}"]
    for t in mov:
        rows.append(f"{dm(t.date)} PAGAMENTO EFETUADO -{brl(t.amount)}")
    rows.append(f"GASTOS DE {c.holder}")
    for t in rest:
        if t.amount > 0:
            rows.append(f"{dm(t.date)} {t.desc} -{brl(t.amount)}")
        else:
            rows.append(f"{dm(t.date)} {t.desc}{_inst(t)} {brl(t.amount)}")
    rows.append(f"TOTAL {c.holder} {brl(c.charges)}")
    return head + _paged(rows, 50), exp_card(c, mov + rest)


def _paged(rows, n):
    out = []
    for i in range(0, len(rows), n):
        if i:
            out.append(PAGE)
        out += rows[i:i + n]
    return out


CHECKING = {
    "caixa": r_caixa_checking, "nubank": r_nubank_checking, "bradesco": r_bradesco_checking,
    "itau": r_itau_checking, "bb": r_bb_checking, "santander": r_santander_checking,
    "mercadopago": r_mercadopago_checking, "picpay": r_picpay_checking, "inter": r_inter_checking,
    "pagbank": r_pagbank_checking, "c6": r_c6_checking, "btg": r_btg_checking, "sicoob": r_sicoob_checking,
}
CARD = {
    "caixa": r_caixa_card, "nubank": r_nubank_card, "bradesco": r_bradesco_card, "itau": r_itau_card,
    "bb": r_bb_card, "santander": r_santander_card, "mercadopago": r_mercadopago_card,
    "picpay": r_picpay_card, "inter": r_inter_card, "pagbank": r_pagbank_card, "c6": r_c6_card,
    "btg": r_btg_card, "sicoob": r_sicoob_card,
}


def build(bank: str, kind: str, out_dir: Path, scenario=None):
    if kind == "checking":
        sc = scenario or checking_scenario()
        rows, exp = CHECKING[bank](sc)
    else:
        sc = scenario or card_scenario()
        rows, exp = CARD[bank](sc)
    pdf = make_pdf(out_dir / f"{bank}-{kind}.pdf", rows, font_size=8, leading=13)
    return pdf, exp, sc
