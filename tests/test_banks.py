"""End-to-end parser tests on synthetic PDFs that follow the layouts in formats.md."""
from datetime import date
from decimal import Decimal as D

from pdf_ofx.convert import Options, convert_document
from pdf_ofx.extract import load_document

from .helpers import PAGE, make_pdf


def run(tmp_path, rows, name="x.pdf", **opts):
    pdf = make_pdf(tmp_path / name, rows)
    return convert_document(load_document(pdf), Options(**opts))


def amounts(st):
    return [t.amount for t in st.transactions]


# ---------------------------------------------------------------- Itaú

def test_itau_monthly(tmp_path):
    st = run(tmp_path, [
        "Itaú Unibanco S.A.   extrato mensal   nov 2025",
        "agência 1234  conta 56789-0",
        [(40, "data"), (100, "lançamentos"), (380, "valor (R$)"), (470, "saldo (R$)")],
        [(40, "31/10"), (100, "SALDO ANTERIOR"), (470, "1.000,00")],
        [(40, "03/11"), (100, "PIX TRANSF FULANO03/11"), (380, "200,00")],
        [(100, "TAR MENSALIDADE"), (380, "30,00-"), (470, "1.170,00")],
        [(40, "10/11"), (100, "APLIC AUT MAIS"), (380, "100,00-"), (470, "1.070,00")],
        [(40, "15/11"), (100, "SISPAG SALARIO EMPRESA"), (380, "2.000,00"), (470, "3.070,00")],
        [(40, "15/11"), (100, "SALDO TOTAL DISPONÍVEL DIA"), (470, "3.070,00")],
        "Compras a débito",
        [(40, "05/11/25"), (100, "PADARIA"), (380, "10,00")],
    ])
    assert st.bank_code == "341" and st.kind == "checking" and st.layout == "itau-mensal"
    assert amounts(st) == [D("200.00"), D("-30.00"), D("-100.00"), D("2000.00")]
    assert st.transactions[1].date == date(2025, 11, 3)
    assert st.opening_balance == D("1000.00")
    assert st.branch == "1234" and st.account == "56789-0"
    assert st.check.status == "ok"
    assert not st.flagged


def test_itau_exclude_sweeps(tmp_path):
    rows = [
        "Itaú Unibanco  extrato mensal  nov 2025",
        [(40, "03/11"), (100, "PIX RECEBIDO"), (380, "200,00")],
        [(40, "10/11"), (100, "APLIC AUT MAIS"), (380, "100,00-")],
    ]
    st = run(tmp_path, rows, exclude_sweeps=True)
    assert amounts(st) == [D("200.00")]


def test_itau_card_two_columns(tmp_path):
    st = run(tmp_path, [
        "Itaú  Fatura do cartão   Vencimento: 10/01/2026   Emissão: 02/01/2026",
        "Total desta fatura R$ 380,00",
        "Lançamentos: compras e saques",
        [(40, "20/12 LOJA DEZEMBRO"), (230, "150,00"), (320, "05/01 MERCADO"), (520, "130,00")],
        [(40, "     VESTUARIO .SAO PAULO"), (320, "28/12 POSTO 02/03"), (520, "100,00")],
    ])
    assert st.kind == "card" and st.layout == "itau-fatura"
    by_desc = {t.description: (t.date, t.amount) for t in st.transactions}
    assert by_desc["LOJA DEZEMBRO"] == (date(2025, 12, 20), D("-150.00"))
    assert by_desc["MERCADO"] == (date(2026, 1, 5), D("-130.00"))
    assert by_desc["POSTO 02/03"][1] == D("-100.00")
    assert st.check.status == "ok"


# ---------------------------------------------------------------- Banco do Brasil

def test_bb_current_layout(tmp_path):
    st = run(tmp_path, [
        "Banco do Brasil   Extrato de conta corrente",
        "Agência: 1234-5  Conta: 98765-4   Período: 01/11/2025 a 30/11/2025",
        "Dt. balancete Dt. movimento Ag. origem Lote Histórico Documento Valor R$ Saldo",
        "31/10/2025 0000 Saldo Anterior 500,00 C",
        "03/11/2025 03/11/2025 0000 14397 Pix - Recebido 31101 1.000,00 C",
        "   03/11 14:32 12345678900 FULANO DE TAL",
        "05/11/2025 05/11/2025 0000 13105 Compra com Cartão 51020 250,50 D 1.249,50 C",
        "   05/11 10:00 SUPERMERCADO",
        "30/11/2025 S A L D O 1.249,50 C",
    ])
    assert st.bank_code == "001" and st.layout == "bb-extrato"
    assert amounts(st) == [D("1000.00"), D("-250.50")]
    assert "FULANO" in st.transactions[0].memo
    assert st.opening_balance == D("500.00") and st.closing_balance == D("1249.50")
    assert st.check.status == "ok"


def test_bb_app_layout(tmp_path):
    st = run(tmp_path, [
        "Banco do Brasil  Extrato",
        "Dia Lote Documento Histórico Valor",
        "Pix - Recebido",
        "03/11/2025 14397 31101 1.000,00 (+)",
        "03/11 14:32 FULANO DE TAL",
        "Compra com Cartão",
        "05/11/2025 13105 51020 250,50 (-)",
        "05/11 10:00 SUPERMERCADO",
    ])
    assert st.layout == "bb-app"
    assert amounts(st) == [D("1000.00"), D("-250.50")]
    assert st.transactions[0].description.startswith("Pix - Recebido")
    assert "FULANO" in st.transactions[0].memo
    assert st.transactions[1].description.startswith("Compra com Cartão")


# ---------------------------------------------------------------- Bradesco (columns, no signs)

def test_bradesco_columns(tmp_path):
    st = run(tmp_path, [
        "Bradesco  Extrato de: Agência: 1234 | Conta: 12345-6",
        [(40, "Data"), (110, "Lançamento"), (300, "Dcto."), (360, "Crédito (R$)"), (440, "Débito (R$)"), (520, "Saldo (R$)")],
        [(40, "01/11/2025"), (110, "SALDO ANTERIOR"), (520, "100,00")],
        [(110, "PIX RECEBIDO")],
        [(40, "03/11/2025"), (110, "REM: FULANO 03/11"), (300, "1234567"), (370, "500,00"), (520, "600,00")],
        [(110, "TARIFA BANCARIA")],
        [(110, "CESTA EXPRESSO"), (300, "0001"), (450, "45,00"), (520, "555,00")],
        [(40, "Total"), (370, "500,00"), (450, "45,00"), (520, "555,00")],
    ])
    assert st.bank_code == "237"
    assert amounts(st) == [D("500.00"), D("-45.00")]
    assert [t.sign_source for t in st.transactions] == ["column", "column"]
    assert "PIX RECEBIDO" in st.transactions[0].description
    assert st.check.detail and not st.flagged


# ---------------------------------------------------------------- Santander (columns lost in text)

def test_santander_columns(tmp_path):
    st = run(tmp_path, [
        "Santander   Extrato Consolidado Inteligente   Resumo - novembro/2025",
        [(40, "Data"), (90, "Descrição"), (330, "Créditos (R$)"), (420, "Débitos (R$)"), (510, "Saldo (R$)")],
        [(40, "03/11"), (90, "PIX RECEBIDO FULANO"), (340, "300,00")],
        [(40, "04/11"), (90, "OUTRO LANCAMENTO"), (430, "80,00-")],
        [(40, "06/11"), (90, "OUTRO SEM SINAL"), (430, "20,00")],
    ])
    assert st.bank_code == "033"
    assert amounts(st) == [D("300.00"), D("-80.00"), D("-20.00")]
    assert st.transactions[0].date == date(2025, 11, 3)


# ---------------------------------------------------------------- Nubank

def test_nubank_card(tmp_path):
    st = run(tmp_path, [
        "Nu Pagamentos S.A.   Fatura   Data de vencimento: 12 JAN 2026",
        "Total a pagar R$ 223,90",
        PAGE,
        "TRANSAÇÕES DE 05 DEZ A 05 JAN",
        "28 DEZ •••• 1234 Uber *Trip R$ 23,90",
        "02 JAN Pagamento em 02 JAN −R$ 500,00",
        "03 JAN Loja X - Parcela 2/10 R$ 200,00",
    ])
    assert st.bank_code == "260" and st.kind == "card"
    assert [(t.date, t.amount) for t in st.transactions] == [
        (date(2025, 12, 28), D("-23.90")), (date(2026, 1, 2), D("500.00")), (date(2026, 1, 3), D("-200.00"))]
    assert st.transactions[0].description == "Uber *Trip"
    assert st.check.status == "ok"


def test_nubank_account_groups(tmp_path):
    st = run(tmp_path, [
        "Nu Pagamentos S.A.  Instituição de Pagamento   VALORES EM R$",
        "Saldo inicial 1.000,00",
        "Total de entradas + 1.500,00",
        "Total de saídas - 120,00",
        "Saldo final do período 2.380,00",
        "03 NOV 2025 Total de entradas + 1.500,00",
        "Transferência recebida pelo Pix FULANO 1.500,00",
        "05 NOV 2025 Total de saídas - 120,00",
        "Compra no débito MERCADO 100,00",
        "Transferência enviada pelo Pix CICLANO 20,00",
    ])
    assert st.layout == "nubank-conta"
    assert [(t.date, t.amount) for t in st.transactions] == [
        (date(2025, 11, 3), D("1500.00")), (date(2025, 11, 5), D("-100.00")), (date(2025, 11, 5), D("-20.00"))]
    assert st.check.status == "ok"


# ---------------------------------------------------------------- Caixa (3-line rows)

def test_caixa_three_line_rows(tmp_path):
    st = run(tmp_path, [
        "CAIXA ECONOMICA FEDERAL  Extrato no período de 01/11/2025 a 30/11/2025",
        "PIX RECEBIDO",
        "03/11/2025",
        "031125 FULANO R$ 150,00 R$ 650,00 C",
        "ENVIO PIX",
        "04/11/2025",
        "041125 CICLANO R$ 50,00 R$ 600,00 D",
    ])
    assert st.bank_code == "104"
    assert amounts(st) == [D("150.00"), D("-50.00")]
    assert st.transactions[0].description.startswith("PIX RECEBIDO")


# ---------------------------------------------------------------- Sicoob

def test_sicoob_short_layout(tmp_path):
    st = run(tmp_path, [
        "SICOOB - SISTEMA DE COOPERATIVAS DE CRÉDITO DO BRASIL",
        "PERÍODO: 01/12/2025 - 31/01/2026",
        "30/11 SALDO ANTERIOR 1.000,00C",
        "03/12 PIX RECEB.OUTRA IF 1.200,00C",
        "05/12 DEP.CHEQUE BLOQ.1D 6.254,00*",
        "10/12 LIBER.DEPOSITO BLOQ 6.254,00C",
        "05/01 PIX EMIT.OUTRA IF 4.554,00D",
    ])
    assert st.bank_code == "756"
    assert [(t.date, t.amount) for t in st.transactions] == [
        (date(2025, 12, 3), D("1200.00")), (date(2025, 12, 10), D("6254.00")), (date(2026, 1, 5), D("-4554.00"))]


def test_sicoob_card(tmp_path):
    st = run(tmp_path, [
        "SICOOB   EXTRATO DE CARTÃO DE CRÉDITO   31/01/2026",
        "Vencimento: 10/02/2026",
        "MOVIMENTOS",
        "- SALDO ANTERIOR 500,00",
        "15/01 PAGAMENTO EFETUADO -500,00",
        "GASTOS DE FULANO DE TAL",
        "20/12 LOJA PARCELADA 02/03 100,00",
        "10/01 RESTAURANTE 80,00",
        "TOTAL FULANO 180,00",
    ])
    assert st.kind == "card" and st.layout == "sicoob-fatura"
    assert [(t.date, t.amount) for t in st.transactions] == [
        (date(2026, 1, 15), D("500.00")), (date(2025, 12, 20), D("-100.00")), (date(2026, 1, 10), D("-80.00"))]


# ---------------------------------------------------------------- PagBank, C6, PicPay

def test_pagbank_daily_balances(tmp_path):
    st = run(tmp_path, [
        "PagSeguro Internet Instituição de Pagamento S.A.   Extrato da conta",
        "03/11/2025 Pix recebido FULANO R$ 100,00",
        "03/11/2025 Saldo do dia R$ 100,00",
        "04/11/2025 Pagamento de boleto -R$ 40,00",
        "04/11/2025 Saldo do dia R$ 60,00",
    ])
    assert st.bank_code == "290"
    assert amounts(st) == [D("100.00"), D("-40.00")]


def test_c6_cd_suffix(tmp_path):
    st = run(tmp_path, [
        "C6 BANK S.A.  Extrato de conta corrente",
        "03/11/2025 PIX RECEBIDO 000000000000 FULANO 250,00 C",
        "04/11/2025 PAGTO BOLETO 000000000000 ENERGIA 99,90 D",
        "04/11/2025 TOTAL DISPONÍVEL PARA SAQUE 150,10 C",
    ])
    assert st.bank_code == "336"
    assert amounts(st) == [D("250.00"), D("-99.90")]
    assert "000000" not in st.transactions[0].description


def test_picpay_card(tmp_path):
    st = run(tmp_path, [
        "PicPay   Fatura do cartão   Picpay Card final 4321",
        "Vencimento: 12-12-2025",
        "05/11 IFOOD *RESTAURANTE 45,90",
        "10/11 ESTORNO COMPRA 10,00",
    ])
    assert st.bank_code == "380" and st.kind == "card" and st.card_last4 == "4321"
    assert amounts(st) == [D("-45.90"), D("10.00")]
    assert st.transactions[1].flags  # credit inferred by keyword -> review


# ---------------------------------------------------------------- generic fallback

def test_generic_unknown_bank(tmp_path):
    st = run(tmp_path, [
        "Banco Qualquer S.A.   Extrato   01/11/2025 a 30/11/2025",
        "Saldo anterior 100,00",
        "03/11/2025 PIX RECEBIDO FULANO 50,00 150,00",
        "04/11/2025 TARIFA PACOTE 10,00 140,00",
    ])
    assert st.bank_code == "000"
    assert amounts(st) == [D("50.00"), D("-10.00")]
    assert [t.sign_source for t in st.transactions] == ["balance", "balance"]
    assert all("parser genérico" in t.flags for t in st.transactions)


def test_balance_mismatch_is_reported(tmp_path):
    st = run(tmp_path, [
        "Itaú Unibanco  extrato mensal  nov 2025",
        [(40, "31/10"), (100, "SALDO ANTERIOR"), (470, "1.000,00")],
        [(40, "03/11"), (100, "PIX RECEBIDO"), (380, "200,00")],
        [(40, "30/11"), (100, "SALDO FINAL"), (470, "1.300,00")],
    ])
    assert st.check.status == "mismatch"
    assert any("não conferem" in w for w in st.warnings)


# ---------------------------------------------------------------- Inter

INTER_ROWS = [
    "inter                                   Solicitado em: 10/11/2025 - 19h11",
    "FULANA DE TAL",
    "CPF/CNPJ: ***.123.456-**  Instituição: Banco Inter, Agência: 0001-9, Conta: 1234567-8",
    "Período: 01/10/2025 a 31/10/2025",
    [(40, "Saldo total"), (150, "Saldo disponível:"), (260, "Saldo bloqueado:")],
    [(40, "R$ 2.000,00"), (150, "R$ 2.000,00"), (260, "R$ 0,00")],
    [(40, "2 de Outubro de 2025 Saldo do dia: R$ 0,50"), (400, "Valor"), (470, "Saldo por transação")],
    [(45, 'Pix enviado: "Cp :12345678-Fulano de Tal"'), (400, "-R$ 35,00"), (480, "-R$ 34,50")],
    [(45, 'Resgate: "CDB PORQUINHO BANCO INTER S A"'), (400, "R$ 35,00"), (480, "R$ 0,50")],
    [(40, "6 de Outubro de 2025 Saldo do dia: R$ 1.120,50")],
    [(45, 'Aplicacao: "CDB PORQUINHO BANCO INTER S A"'), (400, "-R$ 380,00"), (480, "-R$ 379,50")],
    [(45, 'Pix recebido: "Cp :87654321-EMPRESA EXEMPLO LTDA"'), (400, "R$ 1.500,00"), (480, "R$ 1.120,50")],
    "Fale com a gente",
    [(40, "SAC: 0800 000 0000 (opção 09)"), (200, "Ouvidoria: 0800 000 0001")],
    PAGE,
    # OCR misreads seen on a real scan: "Saldo do cia", "RS" for "R$", ";" for ":"
    [(40, "8 de Outubro de 2025 Saldo do cia: R$ 1.115,50")],
    [(45, 'Debito automatico; "108511545"'), (400, "-R$ 5,00"), (480, "RS 1.115,50")],
]


def test_inter_day_headers_without_opening_line(tmp_path):
    st = run(tmp_path, INTER_ROWS)
    assert st.bank_code == "077" and st.kind == "checking" and st.layout == "inter-extrato"
    assert [(t.date, t.amount) for t in st.transactions] == [
        (date(2025, 10, 2), D("-35.00")), (date(2025, 10, 2), D("35.00")),
        (date(2025, 10, 6), D("-380.00")), (date(2025, 10, 6), D("1500.00")),
        (date(2025, 10, 8), D("-5.00"))]
    # the "Saldo total" block is today's balance, not the period's
    assert st.opening_balance == D("0.50") and st.closing_balance == D("1115.50")
    assert st.check.status == "ok", st.check.detail
    assert st.account == "1234567-8" and st.branch == "0001"
    assert st.transactions[0].description == "Pix enviado: Fulano de Tal"
    assert st.transactions[3].description == "Pix recebido: EMPRESA EXEMPLO LTDA"
