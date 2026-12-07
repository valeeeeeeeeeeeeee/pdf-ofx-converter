from datetime import date
from decimal import Decimal

import pytest

from pdf_ofx.textutil import find_amounts, fold, match_date, resolve_year


@pytest.mark.parametrize("text,value,sign,marker", [
    ("PIX RECEBIDO 1.234,56", "1234.56", None, ""),
    ("-R$ 50,00", "50.00", -1, "-"),
    ("R$ -50,00", "50.00", -1, "-"),
    ("- R$ 50,00", "50.00", -1, "-"),
    ("−R$ 50,00", "50.00", -1, "-"),
    ("+ R$ 10,00", "10.00", 1, "+"),
    ("TAR 123,45-", "123.45", -1, "-"),
    ("PIX 1.234,56C", "1234.56", 1, "C"),
    ("PIX 1.234,56 D", "1234.56", -1, "D"),
    ("PIX 50,00 (+)", "50.00", 1, "(+)"),
    ("PIX 50,00 (-)", "50.00", -1, "(-)"),
    ("DEP.CHEQUE BLOQ.1D 6.254,00*", "6254.00", None, "*"),
    ("PIX - FULANO 50,00", "50.00", None, ""),
    ("R$ 9,90", "9.90", None, ""),
])
def test_find_amounts(text, value, sign, marker):
    a = find_amounts(text)[0]
    assert a.value == Decimal(value)
    assert a.sign == sign
    assert a.marker == marker


def test_amount_with_balance():
    a = find_amounts("TAR MENSALIDADE 30,00- 1.170,00")
    assert [x.value for x in a] == [Decimal("30.00"), Decimal("1170.00")]
    assert a[0].sign == -1 and a[1].sign is None


def test_no_false_amounts_in_ids():
    assert find_amounts("DOC 201.601.250.006.341 CPF 123.456.789-00") == []


@pytest.mark.parametrize("text,kinds,expected", [
    ("05/11/2025 PIX", ["dmy"], (5, 11, 2025)),
    ("05/11 PIX", ["dm"], (5, 11, None)),
    ("05/11/25 COMPRA", ["dmy2"], (5, 11, 2025)),
    ("12-12-2025", ["dmy_dash"], (12, 12, 2025)),
    ("07 NOV Uber", ["d_mon"], (7, 11, None)),
    ("05 NOV 2025 Total", ["d_mon_y"], (5, 11, 2025)),
    ("5 de Novembro de 2025", ["d_month_y"], (5, 11, 2025)),
    ("05 de nov. 2025", ["d_mon_y"], (5, 11, 2025)),
    ("1 de março de 2026", ["d_month_y"], (1, 3, 2026)),
])
def test_match_date(text, kinds, expected):
    dm = match_date(text, kinds)
    assert (dm.day, dm.month, dm.year) == expected


def test_dm_does_not_match_full_date():
    assert match_date("05/11/2025", ["dm"]) is None


def test_resolve_year_card_rollover():
    due = date(2026, 1, 10)
    assert resolve_year(20, 12, ref=due, card=True) == date(2025, 12, 20)
    assert resolve_year(3, 1, ref=due, card=True) == date(2026, 1, 3)


def test_resolve_year_period_crossing_years():
    period = (date(2025, 12, 15), date(2026, 1, 14))
    assert resolve_year(20, 12, period=period) == date(2025, 12, 20)
    assert resolve_year(2, 1, period=period) == date(2026, 1, 2)


def test_fold():
    assert fold("Saldo  do dia – Crédito") == "SALDO DO DIA - CREDITO"
