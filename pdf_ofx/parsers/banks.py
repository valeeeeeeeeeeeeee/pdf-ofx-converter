"""Bank definitions: fingerprints and layout specs for the 13 supported banks.

Layout notes and confidence levels: docs/research/formats.md, section 3.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable

from .engine import Spec

DMY = ["dmy"]
CARD_SKIP = ["TOTAL", "VENCIMENTO", "LIMITE", "MINIMO", "SALDO ANTERIOR", "FATURA ANTERIOR"]


def card_spec(**kw) -> Spec:
    base = dict(kind="card", date_kinds=["dm"], carry_date=False, amount_pick="brl", desc_mode="after",
                max_loose=1, opening=[], closing=[], checkpoints=[], skip=list(CARD_SKIP))
    base.update(kw)
    return Spec(**base)


def checking_spec(**kw) -> Spec:
    base = dict(kind="checking", date_kinds=DMY, carry_date=True, trailing_balance=True)
    base.update(kw)
    return Spec(**base)


@dataclass
class Variant:
    name: str
    spec: Spec
    when: Callable[[str], bool] = lambda f: True


@dataclass
class Bank:
    key: str
    code: str  # COMPE
    name: str
    fingerprints: list[str]  # regexes on folded text; any hit counts
    checking: list[Variant] = field(default_factory=list)
    card: list[Variant] = field(default_factory=list)

    def score(self, f: str) -> int:
        return sum(1 for rx in self.fingerprints if re.search(rx, f))


GENERIC_CHECKING = checking_spec(name="generic", date_kinds=["dmy", "dmy_dash", "d_month_y", "d_mon_y", "dm"],
                                 desc_mode="after")
GENERIC_CARD = card_spec(name="generic-card", date_kinds=["dmy", "dm", "d_mon_y", "d_mon"],
                         lead=r"\d{1,3}\s+")

BANKS: list[Bank] = [
    Bank("caixa", "104", "Caixa Econômica Federal",
         [r"CAIXA ECONOMICA", r"GERENCIADOR CAIXA", r"\bCAIXA\b.*EXTRATO NO PERIODO", r"CAIXA\.GOV\.BR",
          r"CARTAO CAIXA", r"\bCAIXA\b"],
         checking=[Variant("caixa-extrato", checking_spec(cd_at_line_end=True, desc_mode="before", max_loose=1,
                                                          keep_balance=False,
                                                          skip=["SALDO ANTERIOR AO PERIODO"]))],
         card=[Variant("caixa-fatura", card_spec())]),
    Bank("nubank", "260", "Nubank",
         [r"NU PAGAMENTOS", r"NUBANK", r"NU FINANCEIRA", r"NUCONTA"],
         checking=[Variant("nubank-conta", checking_spec(
             date_kinds=["d_mon_y"], trailing_balance=False, sign_mode="group",
             group_markers={"TOTAL DE ENTRADAS": 1, "TOTAL DE SAIDAS": -1},
             opening=["SALDO INICIAL"], closing=["SALDO FINAL"],
             checkpoints=["SALDO DO DIA", "RENDIMENTO LIQUIDO", "SALDO LIQUIDO"],
             skip=["VALORES EM R$"]))],
         card=[Variant("nubank-fatura", card_spec(date_kinds=["d_mon"], section_start=[r"^TRANSACOES DE"],
                                                  skip=["TOTAL", "LIMITE", "MINIMO"]))]),
    Bank("bradesco", "237", "Bradesco",
         [r"BRADESCO", r"BANCO BRADESCO"],
         checking=[Variant("bradesco-extrato", checking_spec(
             desc_mode="both", after_prefixes=("REM", "DES:", "DES "), default_sign=1,
             skip=["TOTAL", "SALDOS INVEST", "SALDO INVEST", "OS DADOS ACIMA"],
             strip_desc=[r"\s+\d{3,}$", r"\bR\$\s*$"]))],
         card=[Variant("bradesco-fatura", card_spec())]),
    Bank("itau", "341", "Itaú Unibanco",
         [r"ITAU UNIBANCO", r"\bITAU\b", r"BANCO ITAU", r"ITAU EMPRESAS", r"ITAUCARD"],
         checking=[
             Variant("itau-empresas", checking_spec(desc_mode="before", trailing_balance=False, default_sign=1,
                                                    checkpoints=["SALDO TOTAL DISPONIVEL DIA"]),
                     when=lambda f: "LANCAMENTOS DO PERIODO" in f and "RAZAO SOCIAL" in f),
             Variant("itau-mensal", checking_spec(
                 date_kinds=["dm"], skip=["TOTAL"], default_sign=1, skip_re=[r"^\s*\d{2}/\d{2}/\d{2}\b"],
                 checkpoints=["SALDO TOTAL DISPONIVEL DIA", "SALDO EM C/C", "SALDO DISPONIVEL"])),
         ],
         card=[Variant("itau-fatura", card_spec(
             split_columns=True, stop_re=[r"COMPRAS PARCELADAS\s*-\s*PROXIMAS FATURAS"],
             undated_charges=[r"^REPASSE DE IOF"],
             skip=["TOTAL", "LIMITE", "MINIMO", "PAGAMENTO EFETUADO EM", "PREVISAO", "POSTAGEM", "EMISSAO",
                   "VENCIMENTO"]))]),
    Bank("bb", "001", "Banco do Brasil",
         [r"BANCO DO BRASIL", r"BB RENDE FACIL", r"AG\. ORIGEM", r"DT\. BALANCETE", r"OUROCARD", r"\bBB\.COM\.BR"],
         checking=[
             Variant("bb-app", checking_spec(desc_mode="split", trailing_balance=False, max_loose=2,
                                             strip_desc=[r"^(?:\d+\s+)+", r"(?:\s+[\d.]{4,})+$"]),
                     when=lambda f: "DIA LOTE DOCUMENTO" in f),
             Variant("bb-extrato", checking_spec(second_date=True, closing=["S A L D O", "SALDO FINAL"],
                                                 strip_desc=[r"^(?:\d+\s+)+", r"(?:\s+[\d.]{4,})+$", r"^\+"])),
         ],
         card=[Variant("bb-fatura", card_spec())]),
    Bank("santander", "033", "Santander",
         [r"SANTANDER"],
         checking=[Variant("santander-extrato", checking_spec(
             date_kinds=["dm", "dmy"], trailing_balance=False,
             skip=["SALDO EM", "SALDO DISPONIVEL", "SALDO BLOQUEADO"]))],
         card=[Variant("santander-fatura", card_spec(split_columns=True, lead=r"\d{1,3}\s+", amount_pick="first",
                                                     undated_charges=[r"^IOF DESPESA NO EXTERIOR"]))]),
    Bank("mercadopago", "323", "Mercado Pago",
         [r"MERCADO PAGO", r"MERCADOPAGO"],
         checking=[Variant("mercadopago-extrato", checking_spec(date_kinds=["dmy", "dmy_dash"], default_sign=1,
                                                                opening=["SALDO INICIAL"],
                                                                closing=["SALDO FINAL"]))],
         card=[Variant("mercadopago-fatura", card_spec(
             date_kinds=["dm", "dmy"], section_signs=[(r"MOVIMENTACOES NA FATURA", 1), (r"^CARTAO \w+ \[", -1)],
             section_start=[r"MOVIMENTACOES NA FATURA", r"^CARTAO \w+ \["], section_end=[r"^TOTAL R\$"]))]),
    Bank("picpay", "380", "PicPay",
         [r"PICPAY"],
         checking=[Variant("picpay-extrato", checking_spec(date_kinds=["dmy", "dm"]))],
         card=[Variant("picpay-fatura", card_spec(amount_pick="last"))]),
    Bank("inter", "077", "Banco Inter",
         [r"BANCO INTER\b", r"INTER\.CO\b", r"BANCOINTER", r"INTER&CO"],
         checking=[Variant("inter-extrato", checking_spec(
             date_kinds=["d_month_y", "dmy"], default_sign=1, derive_balances=True,
             checkpoints=["SALDO DO DIA"],
             # day header "2 de Outubro de 2026 Saldo do dia: R$ 0,25"; OCR reads "Saldo do cia", "Saido"
             checkpoint_re=[r"^\d{1,2} DE [A-Z]+ DE \d{4}\W+SA[LI1]?DO\b"],
             # header block "Saldo total / disponivel / bloqueado" is the balance on the request date
             opening=[], closing=[],
             skip=["SALDO TOTAL", "SALDO DISPONIVEL", "SALDO BLOQUEADO", "SAC:", "OUVIDORIA"],
             skip_re=[r"^\s*(?:-?R[$S]\s*[\d.]+,\d{2}\s*){2,}$"],  # the values of that block
             strip_desc=[r"[\"“”*]", r"\bCp\s*[:;.\-]*\s*\d[\d ]{5,9}\d\s*-\s*", r"\bR\$\s*$", r"\s+-$"]))],
         card=[Variant("inter-fatura", card_spec(date_kinds=["d_mon_y", "dmy", "dm"]))]),
    Bank("pagbank", "290", "PagBank",
         [r"PAGSEGURO INTERNET", r"PAGBANK"],
         checking=[Variant("pagbank-extrato", checking_spec(trailing_balance=False, default_sign=1,
                                                            checkpoints=["SALDO DO DIA"]))],
         card=[Variant("pagbank-fatura", card_spec())]),
    Bank("c6", "336", "C6 Bank",
         [r"\bC6 BANK\b", r"BANCO C6", r"C6 CARBON", r"\bC6\b"],
         checking=[Variant("c6-extrato", checking_spec(second_date=True, skip=["TOTAL DISPONIVEL PARA SAQUE"],
                                                       strip_desc=[r"\b0{6,}\b", r"\bR\$\s*$"]))],
         card=[Variant("c6-fatura", card_spec())]),
    Bank("btg", "208", "BTG Pactual",
         [r"BTG PACTUAL", r"\bBTG\b"],
         checking=[Variant("btg-extrato", checking_spec(
             date_kinds=["dmy", "dmy_dash", "dm"], default_sign=1,
             opening=["SALDO DE ABERTURA", "SALDO ANTERIOR", "SALDO INICIAL"],
             closing=["SALDO DE FECHAMENTO", "SALDO FINAL"],
             skip=["TOTAL DE ENTRADAS", "TOTAL DE SAIDAS", "SALDO BLOQUEADO"],
             skip_re=[r"^\s*\d+\s*/\s*\d+\s*$"]))],
         card=[Variant("btg-fatura", card_spec(date_kinds=["dm", "dmy"]))]),
    Bank("sicoob", "756", "Sicoob",
         [r"SICOOB", r"SISTEMA DE COOPERATIVAS", r"SICOOBCARD"],
         checking=[Variant("sicoob-extrato", checking_spec(
             date_kinds=["dmy", "dm"], trailing_balance=False, ignore_star=True, glued_cd=True,
             opening=["SALDO ANTERIOR", "SALDO BLOQUEADO ANTERIOR", "SALDO BLOQ.ANTERIOR"],
             closing=["SALDO EM CONTA"], checkpoints=["SALDO DO DIA", "SALDO DISPONIVEL"]),
             when=lambda f: not ("EXTRATO DE APLICA" in f and "EXTRATO CONTA CORRENTE" not in f))],
         card=[Variant("sicoob-fatura", card_spec(
             amount_pick="last", section_start=[r"^GASTOS DE ", r"^MOVIMENTOS"],
             section_end=[r"^TOTAL ", r"^DEMONSTRATIVO"], skip=["SALDO ANTERIOR", "LIMITE"]))]),
]

BANKS_BY_KEY = {b.key: b for b in BANKS}
BANKS_BY_CODE = {b.code: b for b in BANKS}
