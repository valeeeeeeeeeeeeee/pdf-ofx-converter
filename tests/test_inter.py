"""Banco Inter extrato: the balance-chain parser and the OCR slips seen on a real scanned statement
read in the browser (tesseract.js). Rows are synthetic; the slips are reproduced in the text."""
from datetime import date
from decimal import Decimal as D

from .helpers import PAGE
from .test_banks import run

HEAD = [
    "inter                                   Solicitado em: 10/11/2026 - 19h11",
    "FULANA DE TAL",
    "CPF/CNPJ: ***.123.456-**  Instituição: Banco Inter, Agência: 0001-9, Conta: 1234567-8",
    "Período: 01/10/2026 a 31/10/2026",
    [(40, "Saldo total"), (150, "Saldo disponível:"), (260, "Saldo bloqueado:")],
    [(40, "R$ 2.000,00"), (150, "R$ 2.000,00"), (260, "R$ 0,00")],
]


def row(desc, value, balance):
    return [(45, desc), (400, value), (480, balance)]


def day(text):
    return [(40, text)]


CLEAN = HEAD + [
    day("2 de Outubro de 2026 Saldo do dia: R$ 0,50"),
    row('Pix enviado: "Cp :12345678-Fulano de Tal"', "-R$ 35,00", "-R$ 34,50"),
    row('Resgate: "CDB PORQUINHO BANCO INTER S A"', "R$ 35,00", "R$ 0,50"),
    day("6 de Outubro de 2026 Saldo do dia: R$ 1.120,50"),
    row('Aplicacao: "CDB PORQUINHO BANCO INTER S A"', "-R$ 380,00", "-R$ 379,50"),
    row('Pix recebido: "Cp :87654321-EMPRESA EXEMPLO LTDA"', "R$ 1.500,00", "R$ 1.120,50"),
    day("9 de Outubro de 2026 Saldo do dia: R$ 1.100,50"),
    row('Pix enviado: "Cp :11111111-Beltrano Silva"', "-R$ 20,00", "R$ 1.100,50"),
    day("28 de Outubro de 2026 Saldo do dia: R$ 1.087,93"),
    row('Pix recebido: "Cp :22222222-CICLANO SOUZA"', "R$ 4,73", "R$ 1.105,23"),
    row('Pix enviado: "Cp :22222222-Ciclano Souza"', "-R$ 17,30", "R$ 1.087,93"),
    "Fale com a gente",
    [(40, "SAC: 0800 000 0000 (opção 09)"), (200, "Ouvidoria: 0800 000 0001")],
]

EXPECTED = [
    (date(2026, 10, 2), D("-35.00")), (date(2026, 10, 2), D("35.00")),
    (date(2026, 10, 6), D("-380.00")), (date(2026, 10, 6), D("1500.00")),
    (date(2026, 10, 9), D("-20.00")),
    (date(2026, 10, 28), D("4.73")), (date(2026, 10, 28), D("-17.30")),
]


def got(st):
    return [(t.date, t.amount) for t in st.transactions]


def test_inter_clean(tmp_path):
    st = run(tmp_path, CLEAN)
    assert st.bank_code == "077" and st.layout == "inter-extrato"
    assert got(st) == EXPECTED
    assert st.opening_balance == D("0.50") and st.closing_balance == D("1087.93")
    assert st.check.status == "ok", st.check.detail
    assert st.account == "1234567-8"
    assert not any(t.flags for t in st.transactions)
    assert st.transactions[0].description == "Pix enviado: Fulano de Tal"
    assert st.transactions[3].description == "Pix recebido: EMPRESA EXEMPLO LTDA"


# the same statement as tesseract.js read the real one: every slip below was seen there
OCR = HEAD + [
    day("2 de Outubro de 2026 Saldo do dia: RS 0,50"),
    # minus read as a quote on the value and as "-H$" on the balance
    row('Pix enviado: "Cp :12345 678-Fulano de Tal”', "“R$ 35,00", "-H$ 34,50"),
    # balance "R$ 0,50" read "R$50,50"
    row('Resgate: *CDE PORQUINHO BANCO INTER S A”', "R$ 35,00", "R$50,50"),
    # day header with "AS" for "R$"
    day("6 de Outubro de 2026 Saldo do dia: AS 1.120,50"),
    # minus lost on both, and the running balance misread (378 for 379)
    row('Aplicacao: *CDB PORQUINHO BANCO INTER 5 A”', "“R$ 380,00", '"R$ 378,50'),
    row('Pix recebido: “Cp 87654321-EMPRESA EXEMPLO LTDA” RS', "RS 1.500,00", "R$ 1.120,50"),
    # wrong year and "Saldo do dia;" with a semicolon
    day("9 de Outubro de 2025 Saldo do dia; R5 1.100,50"),
    # closing quote lost, label read with a semicolon
    row('Pix arviado; “Cp -D1111111-Beltrano Silva', "R$ 20,00", "R5 1.100,50"),
    "Fale com a gente",
    [(40, "SAC: 0800 000 0000 jupção 08"), (200, "Ouvidoria: 0800 000 0001")],
    PAGE,
    # month and "dia" misread
    day("28 de Outubra de 2026 Saldo da cia: R5 1.087,93"),
    # value unreadable ("R$di73"): the one amount on the row is the running balance
    row('Pix recebido: “Cp 222222220-CICLANO SOUZA”', "R$di73", "R5 1.105,28"),
    # the minus read as "-A5", the running balance above misread (1.105,23 -> 1.105,28)
    row('Pix enviado: "Cp :22222222-Ciclano Souza” -A5', "-A5 17,30", "R$ 1.087,93"),
]


def test_inter_ocr_slips(tmp_path):
    st = run(tmp_path, OCR)
    assert got(st) == EXPECTED
    assert st.opening_balance == D("0.50") and st.closing_balance == D("1087.93")
    assert st.check.status == "ok", st.check.detail
    descs = [t.description for t in st.transactions]
    assert descs[0] == "Pix enviado: Fulano de Tal"
    assert descs[1] == "Resgate: CDE PORQUINHO BANCO INTER S A"
    assert descs[3] == "Pix recebido: EMPRESA EXEMPLO LTDA"
    assert descs[4] == "Pix enviado: Beltrano Silva"
    # the rows whose value was rebuilt from the balances are flagged for review
    assert any("calculado" in f for f in st.transactions[5].flags)
    assert not any(t.flags for t in st.transactions[:5] + st.transactions[6:])


def test_inter_value_unreadable_is_computed_from_day_balance(tmp_path):
    rows = HEAD + [
        day("27 de Outubro de 2026 Saldo do dia: R$ 1.100,50"),
        row('Pix enviado: "Cp :11111111-Beltrano Silva"', "-R$ 20,00", "R$ 1.100,50"),
        day("28 de Outubro de 2026 Saldo do dia: R5 1.087,93"),
        row('Pix recebido: “Cp 222222220-CICLANO SOUZA”', "R$di73", "R5 1.105,23"),
        row('Pix enviado: "Cp :22222222-Ciclano Souza”', "-A5 17,30", "R$ 1.087,93"),
    ]
    st = run(tmp_path, rows)
    assert got(st)[1:] == [(date(2026, 10, 28), D("4.73")), (date(2026, 10, 28), D("-17.30"))]
    assert any("calculado" in f for f in st.transactions[1].flags)
    assert st.check.status == "ok", st.check.detail


def test_inter_digit_misread_fixed_by_day_balance(tmp_path):
    rows = HEAD + [
        day("2 de Outubro de 2026 Saldo do dia: R$ 0,50"),
        row('Resgate: "CDB PORQUINHO"', "R$ 0,50", "R$ 0,50"),
        day("6 de Outubro de 2026 Saldo do dia: R$ 1.120,50"),
        row('Aplicacao: "CDB PORQUINHO"', "-R$ 380,00", "-R$ 379,50"),
        # 1.500,00 read as 1.560,00; the balances around it are right
        row('Pix recebido: "EMPRESA EXEMPLO LTDA"', "R$ 1.560,00", "R$ 1.120,50"),
    ]
    st = run(tmp_path, rows)
    assert [t.amount for t in st.transactions] == [D("0.50"), D("-380.00"), D("1500.00")]
    assert any("corrigido" in f for f in st.transactions[2].flags)
    assert st.check.status == "ok", st.check.detail


def test_inter_sign_from_row_type_when_minus_is_lost(tmp_path):
    rows = HEAD + [
        day("2 de Outubro de 2026 Saldo do dia: R$ 100,00"),
        row('Pix recebido: "FULANO"', "R$ 100,00", "R$ 100,00"),
        day("3 de Outubro de 2026 Saldo do dia: R$ 60,00"),
        # no minus anywhere and the running balance unreadable: the type says it is money out
        row('Pix enviado: "BELTRANO"', "R$ 40,00", "R$ ?"),
    ]
    st = run(tmp_path, rows)
    assert [t.amount for t in st.transactions] == [D("100.00"), D("-40.00")]
    assert st.check.status == "ok", st.check.detail


def test_inter_unfixable_day_is_reported(tmp_path):
    rows = HEAD + [
        day("2 de Outubro de 2026 Saldo do dia: R$ 100,00"),
        row('Pix recebido: "FULANO"', "R$ 100,00", "R$ 100,00"),
        day("3 de Outubro de 2026 Saldo do dia: R$ 10,00"),
        # two values both wrong: nothing adds up, so the review must say so
        row('Pix enviado: "BELTRANO"', "-R$ 77,00", "R$ 23,00"),
        row('Pix enviado: "CICLANO"', "-R$ 55,00", "R$ 10,00"),
    ]
    st = run(tmp_path, rows)
    assert st.check.status == "mismatch"
    assert any(t.flags for t in st.transactions[1:])


def test_inter_header_and_value_slips(tmp_path):
    """More slips from OCR runs of the same scan at other resolutions."""
    rows = HEAD + [
        day("2 de Outubro de 2026 Saldo do dia: R$ 100,00"),
        row('Pix recebido: "FULANO"', "R$ 100,00", "R$ 100,00"),
        # day "8" read "&" and the year wrong
        day("& de Outubro de 2025 Saldo do dia: R$ 60,00"),
        row('Pix enviado: "BELTRANO"', "-R$ 40,00", "R$ 60,00"),
        day("9 de Outubro de 2026 Sado do da R$ 50,00"),
        # names that start like an OCR'd "R$" ("RE", "AS") stay whole
        row('Pix enviado: "Cp -D0000000-RECEITA FEDERAL"', "-R$ 10,00", "R$ 50,00"),
        # day "10" read "O": the only day between the 9th and the 13th ending in 0
        day("O de Outubro de 2026 Sado do da R$ 1.329.86"),  # decimal comma read as a dot
        row('Pix recebido: "EMPRESA"', "R$ 1.279,86", "R$ 1.329,86"),
        day("13 de Outubro de 2026 Saldo do dia: R$ 1.300,00"),
        # comma lost in the value ("R$473") and "RE 4a": the day's total gives them
        row('Pix recebido: "FULANO"', "R$473", "R$ 1.334,59"),
        row('Pix enviado: "FULANO"', "-R$ 34,59", "R$ 1.300,00"),
        day("14 de Outubro de 2026 Saldo do dia: R$ 1.304,73"),
        row('Pix recebido: "FULANO"', "RE 4a", "R$ 1.304,73"),
    ]
    st = run(tmp_path, rows)
    assert got(st) == [
        (date(2026, 10, 2), D("100.00")), (date(2026, 10, 8), D("-40.00")), (date(2026, 10, 9), D("-10.00")),
        (date(2026, 10, 10), D("1279.86")), (date(2026, 10, 13), D("4.73")), (date(2026, 10, 13), D("-34.59")),
        (date(2026, 10, 14), D("4.73"))]
    assert st.check.status == "ok", st.check.detail
    assert any("deduzido" in f for f in st.transactions[3].flags)
    assert any("calculado" in f for f in st.transactions[4].flags)
    assert st.transactions[2].description == "Pix enviado: RECEITA FEDERAL"
