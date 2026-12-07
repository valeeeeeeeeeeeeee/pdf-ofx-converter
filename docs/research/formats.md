# Step 1: Research on Brazilian bank statement formats

Status: research only, written 2026-12-05 for the PDF-to-OFX converter (own use).
Scope: checking-account statements (*extrato*) and credit-card bills (*fatura*), text and scanned PDFs.

There are **no real sample files yet**, so everything below comes from public sources: open-source parsers that were validated against real statements, bank help pages, and the OFX spec. Each layout note carries a confidence mark:

- ✅ **confirmed**: taken from open-source parser code that its author validated on real statements (balances reconciled).
- ⚠️ **partial**: described publicly, but details (exact headers, sign markers) are unconfirmed.
- ❓ **assumption**: no public evidence found; must be confirmed with a real or synthetic sample in step 3.

Because layouts change without notice, step 2 should treat every bank parser as "best effort + balance check" and always fall back to the generic parser with a review flag, never fail silently.

---

## 1. Which 10 banks

The draft list (Itaú, Bradesco, BB, Caixa, Santander, Nubank, Inter, C6, BTG, Sicoob) does not match the Banco Central client ranking. The BC ranking for Dec 2025 (published Jan 2026), by number of clients:

| # | Institution | Clients (M) | COMPE code (BANKID) |
|---|---|---|---|
| 1 | Caixa Econômica Federal | 158.1 | 104 |
| 2 | Nubank (Nu Pagamentos) | 112.0 | 260 |
| 3 | Bradesco | 110.5 | 237 |
| 4 | Itaú Unibanco | 100.3 | 341 |
| 5 | Banco do Brasil | 82.0 | 001 |
| 6 | Santander | 70.7 | 033 |
| 7 | Mercado Pago | 68.8 | 323 |
| 8 | PicPay | 67.0 | 380 |
| 9 | Inter | 42.0 | 077 |
| 10 | PagBank (PagSeguro) | 34.0 | 290 |
| 11 | C6 Bank | 33.5 | 336 |
| 12 | BTG Pactual / Pan | 26.8 | 208 |

Sicoob is a cooperative system (756) and is not in this ranking.

**Decision (user, 2026-12-05):** support **13 banks**: the BC top 10 above plus **C6 (336), BTG Pactual (208) and Sicoob (756)**.

Sources: [Forbes Brasil, Jan 2026](https://forbes.com.br/forbes-money/2026/01/nubank-ultrapassa-112-milhoes-de-clientes-e-se-torna-a-segunda-maior-instituicao-financeira-do-brasil/), [Finsiders, BC Q4 2025 data](https://finsidersbrasil.com.br/estudos-e-relatorios/picpay-c6-e-bradesco-lideram-queixas-contra-bancos-no-4o-tri-diz-bc/), [Melhores Cartões, BC ranking Dec 2025](https://www.melhorescartoes.com.br/bancos-com-mais-clientes-brasil.html).

---

## 2. Patterns shared by all banks

These matter more than any single bank layout, because the generic parser is built from them.

### 2.1 Amount formats seen in Brazilian PDFs

| Pattern | Example | Meaning |
|---|---|---|
| Brazilian decimal | `1.234,56` | thousands `.`, decimals `,` |
| Leading sign | `-1.234,56`, `-R$ 1.234,56`, `R$ -1.234,56` | debit |
| Unicode minus | `−R$ 50,00` (U+2212) | debit/credit on Nubank-style layouts: normalize U+2212, U+2013 and NBSP before parsing |
| Trailing sign | `1.234,56-` | debit (Itaú monthly, Santander) |
| C/D suffix | `1.234,56 C`, `1.234,56 D`, `1.234,56C` | credit/debit (BB, Caixa, Sicoob) |
| (+)/(-) suffix | `1.234,56 (+)` | BB app layout |
| Separate columns | `Crédito` / `Débito` columns | Bradesco, Santander: sign is only the **x position** of the number |
| No sign at all | `50,00` under a "Total de saídas" group | Nubank account: sign comes from the group header |

Amounts must be parsed into `Decimal`, never `float`.

### 2.2 Date formats

| Pattern | Example | Banks |
|---|---|---|
| `dd/mm/aaaa` | `05/11/2025` | BB, Caixa, Bradesco, PagBank, Itaú Empresas |
| `dd/mm` (year elsewhere) | `05/11` | Itaú monthly, Santander, most card bills |
| `dd/mm/aa` | `05/11/25` | Itaú summary tables (these duplicate main entries: skip) |
| `dd MMM` | `05 NOV` | Nubank card bill |
| `dd MMM aaaa` | `05 NOV 2025` | Nubank account day headers |
| `dd-mm-aaaa` | `12-12-2025` | PicPay bill due date |
| long form | `5 de novembro de 2025` | Inter (⚠️) |

Year inference for `dd/mm`: take the year from the statement period or the bill's issue/due date. On card bills, a purchase month later than the due month belongs to the previous year (December purchases on a January bill). Installment purchases (`Parcela 3/10`) keep their **original purchase date** on many bills, which can be months before the period: do not reject them as "out of period".

Month abbreviations: `JAN FEV MAR ABR MAI JUN JUL AGO SET OUT NOV DEZ`.

### 2.3 Lines that are not transactions

Every bank prints balance and total lines that look like transactions and must be skipped (but kept for validation):
`SALDO ANTERIOR`, `SALDO DO DIA`, `SALDO TOTAL DISPONÍVEL DIA`, `S A L D O` (BB, letter-spaced), `Saldo inicial`, `Saldo final do período`, `Total de entradas`, `Total de saídas`, `Total da fatura`, `Pagamento mínimo`, `Limite`, `SALDO BLOQUEADO`.

Automatic investment sweeps (`APLIC AUT MAIS` on Itaú, `BB Rende Fácil` on BB) appear daily. They **are** real movements in the checking balance; whether to include them should be a CLI option (default: include, so balances reconcile).

### 2.4 Multi-line descriptions

Most layouts wrap: a type line (`PIX RECEBIDO`, `Pix - Recebido`) then a detail line (name, document, time). Bradesco and BB also put a "category" line **before** the line that carries the amount. Parsers must join lines by vertical position, not assume one entry per line.

### 2.5 Card-bill specifics (all banks)

- **Installments** (`03/10`, `Parcela 3/10`, `PARC 03/10`): only the current installment is charged. Keep the `n/m` in the memo.
- **International purchases:** a USD (or other currency) amount, a conversion rate (`Dólar de Conversão`, `COTAÇÃO DOLAR R$ 5,3676`) and a separate `IOF` line. Emit the BRL amount; put the original currency amount in the memo; emit IOF as its own transaction.
- **Credits on the bill:** payment of the previous bill, refunds (`ESTORNO`), cashback. These are positive in OFX card terms.
- **Several cards in one bill:** sections per card final (`final 1234`, `•••• 1234`) for holder and additional cards. One OFX account per bill (the main card number), card final in the memo.
- **Reconciliation:** previous balance − payments + charges + fees = bill total. Use this check on every bill.
- **Password-protected PDFs:** bills sent by email are often encrypted (the password is commonly CPF digits). The CLI needs a `--password` option.

### 2.6 Sign recovery strategy (for every parser)

1. Explicit marker in the text (sign, C/D, (+)/(-), trailing `-`).
2. Column position: word x-coordinate falls in the `Crédito` or `Débito` column band (from the header row's x-range).
3. Group header (Nubank "Total de entradas/saídas").
4. **Balance arithmetic:** if a running balance is printed per entry or per day, the sign is whatever makes `previous + amount = printed balance`. This is also the strongest validation for OCR output.
5. Keyword heuristic (`RECEBIDO`, `CRÉDITO`, `DEPÓSITO`, `ESTORNO` → credit; `PAGAMENTO`, `ENVIADO`, `TARIFA`, `SAQUE`, `COMPRA` → debit) as last resort, always flagged for review.

---

## 3. Per-bank layouts

### 3.1 Caixa (104)

**Extrato (internet banking, "Extrato no período de …")** ✅
- Each entry spans 3 extracted lines: description, then date `dd/mm/aaaa`, then `DOC DETAIL R$ valor R$ saldo C|D`.
- Values carry `R$`; the trailing `C`/`D` gives the direction.
- Skip `SALDO ANTERIOR`, `SALDO DO DIA`, `SALDO ANTERIOR AO PERÍODO SOLICITADO`.
- Fingerprint: `GERENCIADOR` + `CAIXA`, or `Extrato no período de`.

**Extrato (app / branch)** ❓ Columns expected as `Data Mov. | Nr. Doc. | Histórico | Valor | Saldo` with `C`/`D` after values. Confirm with a sample.

**Fatura (cartão Caixa)** ❓ Expected `dd/mm`, description, `R$` value; credits marked with `-`. No public parser found.

### 3.2 Nubank (260)

**Fatura** ✅ (main line pattern) / ⚠️ (credit markers)
- Section header `TRANSAÇÕES DE 05 NOV A 05 DEZ`; ignore everything before it.
- Line: `DD MMM [•••• 1234] description R$ 1.234,56`. The card final is optional (present when there are virtual/additional cards).
- Due date: `Data de vencimento: 12 DEZ 2025`; the year for each line is derived from it (if the line date is after the due date, subtract one year).
- Payments and credits are shown with a minus before `R$` (often U+2212 `−`). ⚠️
- Installments in the description (`Parcela 2/10`). International lines show the USD amount and the conversion rate on the next line. ⚠️

**Extrato (NuConta)** ⚠️
- Summary block at the top: `Saldo inicial`, `Rendimento líquido`, `Total de entradas`, `Total de saídas`, `Saldo final do período`.
- Movements grouped by day: a header `05 NOV 2025`, then `Total de entradas + 1.000,00` followed by its lines, then `Total de saídas - 50,00` followed by its lines.
- Individual amounts are unsigned; the sign comes from the group. Pix lines include counterparty name, masked CPF and bank.
- Nubank also emails the account statement as OFX; when the user has that, it is better than the PDF.

### 3.3 Bradesco (237)

**Extrato** ✅
- Header columns: `Data | Lançamento | Dcto. | Crédito (R$) | Débito (R$) | Saldo (R$)`.
- Date `dd/mm/aaaa` appears only on the first entry of each day; later entries inherit it.
- In extracted text, the amount line ends with `DOC VALOR SALDO`; debits come out as negative (`-13.229,77`), credits unsigned.
- Descriptions span lines: a type line (`PIX RECEBIDO`, `PAGTO ELETRON COBRANCA`, `TARIFA BANCARIA`, `RENTAB.INVEST`, `TED`, `DOC`) plus `REM: name dd/mm` (sender) or `DES: name` (recipient), sometimes a continuation line after the amount.
- Skip `SALDO ANTERIOR`, `Total`, `Saldos Invest`, `Os dados acima…`.
- Fingerprint: `Lançamento` + `Dcto.` + `Débito`, or `Nome do usuário:`.
- Use column x-ranges as a cross-check, because the "negative = debit" behavior depends on the PDF generator.

**Fatura** ❓ Expected sections per card, `dd/mm` + description + `R$` value, credits with `-`. No public parser found.

### 3.4 Itaú (341)

**Extrato mensal (PF)** ✅
- Year from the header (`abr 2026`); entries use `dd/mm`, shown only on the first line of the day.
- Debits have a **trailing** minus: `123,45-`. An optional running balance follows the value.
- Skip `SALDO ANTERIOR`, `SALDO EM C/C`, `SALDO FINAL`, `TOTAL`.
- `APLIC AUT MAIS` lines (daily auto-investment sweep into CDB) repeat throughout the statement.
- Summary tables at the end (`Compras a débito`, `Cheques compensados`, `Débitos automáticos`) use `dd/mm/aa` and repeat entries already listed: skip them. Investment tables use `dd/mm` with numbers only (no letters): skip.
- Fingerprint: `extrato mensal` + `itaú`.

**Itaú Empresas, "Lançamentos do período"** ✅
- Columns `Data | Lançamento | Razão Social | CNPJ/CPF | Valor (R$) | Saldo (R$)`.
- **Reverse chronological** order; `SALDO ANTERIOR` is at the end.
- Signed values (`-391,06`); `SALDO TOTAL DISPONÍVEL DIA` per day (validation only).
- Cells are vertically centered, so the description can be above and/or below the date+value line.

**Fatura** ✅
- Page is split into **two text columns** (one public parser splits at x≈350 pt). Extract each half separately.
- Year from the issue date (`Emissão:`); lines `dd/mm description value`; per-card sections (`final 1234`).
- International lines report USD with a per-transaction `Dólar de Conversão`; IOF appears as its own line.
- Category + city appear under the merchant name (keep in memo).

### 3.5 Banco do Brasil (001)

BB has at least three extrato layouts in circulation ✅:

1. **Current internet banking:** `Dt. balancete | Dt. movimento | Ag. origem | Lote | Histórico | Documento | Valor R$ | Saldo`. Value followed by ` C` / ` D`; running balance (also with C/D) printed only on the last line of each day. A continuation line under each entry holds details (Pix name, original date/time). Final balance printed letter-spaced as `S A L D O`.
2. **App / "Dia Lote Documento Histórico Valor":** value followed by `(+)` / `(-)`. A category line (`Pix - Recebido`, `Compra com Cartão`) comes **before** the entry, a detail line after; pdfplumber sometimes merges them into the entry line.
3. **Older (≈2016):** `Dt. movimento | Dt. balancete | Histórico | Documento | Valor R$ | Saldo` without `Ag. origem`/`Lote`; `+` prefix on some descriptions.

- `BB Rende Fácil` lines are automatic sweeps (see 2.3).
- Fingerprints: `Ag. origem` + `Lote`, `Dia Lote Documento`, `Dt. balancete`, `BB Rende F`.

**Fatura (Ourocard)** ⚠️ `dd/mm`, description, city/country, separate `R$` and `US$` columns; credits with `-`. BB also offers the bill as TXT ([bbvisa2ofx](https://pypi.org/project/bbvisa2ofx) converts that TXT to OFX), which is more reliable than the PDF when available.

### 3.6 Santander (033)

**Extrato** ✅ (with a known trap)
- Period from `Resumo - mês/aaaa`; entries `dd/mm description value`.
- Credits and debits are in **two visual columns that are lost in plain text extraction**; some debits show a trailing `-`. A public parser fell back to keyword guessing and flags rows for review.
- **Step 2 must parse Santander by word coordinates** (`pdfplumber.extract_words()` + the header's column x-ranges), not by `extract_text()`.
- Skip `SALDO EM`, `SALDO DISPONÍVEL`, `SALDO ANTERIOR`, `SALDO BLOQUEADO`, `SALDO FINAL`.

**Fatura** ✅
- Page is two large columns; a section can continue into the next column without repeating its header.
- Sections: `Parcelamentos` with `Compra | Data | Descrição | Parcela | R$ | US$`, and `Despesas` with `Data | Descrição | Parcela | R$ | US$`.
- International: `COTAÇÃO DOLAR R$ 5,3676` and `IOF DESPESA NO EXTERIOR 3,76` as a separate line.
- Per-cardholder blocks.

### 3.7 Mercado Pago (323)

**Extrato** ❓/⚠️ Expected a summary (`Saldo inicial`, `Entradas`, `Saídas`, `Saldo final`) and rows `Data | Descrição | ID da operação | Valor | Saldo` with signed `R$` values. Not confirmed by any public parser. The operation ID, if present, is a good FITID seed.

**Fatura (cartão Mercado Pago)** ❓ No public evidence. Generic parser first.

### 3.8 PicPay (380)

**Fatura** ✅ (main pattern)
- Card identification `Picpay Card final 1234`.
- Lines `dd/mm description 1.234,56` (value at the end of the line, no `R$`).
- Due date `Vencimento: 12-12-2025` (hyphens).
- Credit/payment markers ❓.

**Extrato** ❓ No public parser found.

### 3.9 Inter (077)

**Extrato** ✅
- Inter's app exports the statement as **PDF, OFX and CSV**, filterable up to 5 years back with at most 2 years per export ([Inter blog](https://blog.inter.co/super-extrato-inter)). For the checking account, the native OFX/CSV is better than PDF parsing.
- **Confirmed on a real export (Dec 2026):** header `Solicitado em: dd/mm/aaaa - HHhMM`, holder, `CPF/CNPJ … Instituição: Banco Inter, Agência: 0001-9, Conta: …`, `Período: dd/mm/aaaa a dd/mm/aaaa`, then a `Saldo total / Saldo disponível / Saldo bloqueado` block that is the balance **on the request date** (not the period's closing). No `Saldo anterior` line.
- One header per day, `2 de Outubro de 2026 Saldo do dia: R$ 0,25` (the day's closing balance); the first one carries the column titles `Valor | Saldo por transação`. Rows `Tipo: "contraparte"  -R$ 35,00  -R$ 34,75` (value, running balance; both signed with a leading `-`). Pix rows read `Pix enviado: "Cp :60701190-Nome"` (`Cp :<8 digits>-` is stripped from the description). Other types seen: `Pix recebido`, `Aplicacao` / `Resgate` (`CDB PORQUINHO`), `Pagamento efetuado`, `Debito automatico`. Footer `Fale com a gente / SAC / Ouvidoria`.
- Opening balance = first running balance minus its value; closing = last `Saldo do dia`.
- Parsed by a dedicated module (`pdf_ofx/parsers/inter.py`) that rebuilds each day backwards from its `Saldo do dia`: signs come from the running balances (else from the row type), a value OCR lost or misread by one digit comes from the day's total, and every day must start where the previous one ended. OCR slips seen on the real scan (CLI Tesseract and tesseract.js): minus read as `“`/`"`/`*` or lost; `R$` read `RS`, `R5`, `AS`, `H$`, `RE`; values `R$di73`, `R$473`, `600.60`; balances off by one digit; headers `Saldo do cia`, `Sado do da`, year `2025`, day `&` or `O`, month `Outubra`.

**Fatura** ❓ Expected `Data | Movimentação | Beneficiário | Valor` with long-form dates and `+ R$` for credits.

### 3.10 PagBank / PagSeguro (290)

**Extrato** ✅
- Fingerprint: `PagSeguro Internet` + `Extrato da conta`.
- Lines `dd/mm/aaaa Description R$ 1.234,56` (credit) or `-R$ 1.234,56` (debit).
- `Saldo do dia` lines are validation-only: previous day + day's entries must equal it.
- **No opening balance** is printed; the first day can only be checked from zero.

**Fatura** ❓

### 3.11 C6 Bank (336)

**Extrato** ⚠️ (from a small public parser, not balance-validated)
- One line per entry: `dd/mm/aaaa description amount C|D`, where the last token is the direction.
- Descriptions can carry a zero-filled document number (`000000000000`) that should be stripped.
- Skip lines with `SALDO` and `TOTAL DISPONÍVEL PARA SAQUE`.
- This layout is from ≈2023; C6 has redesigned its app since, so confirm with a current sample.

**Fatura** ⚠️
- C6 also offers the card bill as **CSV** (`Fatura_AAAA-MM-DD.csv`), which is more reliable than the PDF when available. A public tool reads that CSV and phone screenshots of the app (Tesseract OCR, Portuguese + English).
- PDF layout ❓: expected per-card sections, `dd/mm` + description + `R$` value, installments `n/m`, credits marked with `-`. Emailed bills are expected to be password-protected ❓.

### 3.12 BTG Pactual (208)

**Extrato** ❓ No public parser or layout description found (only one unpublished repo for BTG statements → accounting import). BTG's PJ accounts integrate with ERPs by API, and Conta Azul imports BTG automatically, which suggests the PDF is rarely parsed. Generic parser first; build a dedicated parser once a sample exists.

**Fatura** ❓ Same: no public evidence. Expected `dd/mm` + description + value, with a USD column for international purchases.

### 3.13 Sicoob (756)

Sicoob is a system of independent cooperatives, so layouts vary by cooperative and by channel. Fingerprint: `SICOOB` + `SISTEMA DE COOPERATIVAS` (extrato), `SICOOB` + `EXTRATO DE CARTÃO DE CRÉDITO` (card).

**Extrato, short layout** ✅
- Header `PERÍODO: dd/mm/aaaa - dd/mm/aaaa` gives the year for `dd/mm` dates (month ≥ start month → start year, else end year).
- Line: `dd/mm description 1.234,56C` / `…D` (C/D glued to the value).
- **Trap:** for values ≥ 1.000,00 the wider column breaks alignment, and plain text extraction gives either the `C`/`D` alone on the next line, or the value on the line **before** the date line and the `C`/`D` after it. Parsing by word coordinates avoids this; a line-based parser must re-join these 2- and 3-line blocks or it silently drops the largest entries.
- `DEP.CHEQUE BLOQ.xD` lines end with `*` instead of C/D (`6.254,00*`): a blocked cheque deposit, **not** a credit yet. The real credit appears later as `LIBER.DEPOSITO BLOQ`. Counting both doubles the money: skip the `*` lines.
- Skip `SALDO ANTERIOR`, `SALDO BLOQ.ANTERIOR`, `SALDO DO DIA`.

**Extrato, detailed layout** ✅ (other cooperatives)
- No `PERÍODO:` line; header like `dd/mm/aaaa EXTRATO CONTA CORRENTE hh:mm:ss`.
- Line: `dd/mm/aaaa [document or "Pix"] description 1.234,56C|D`, followed by detail lines (`REM.:`, `Recebimento Pix`, payee name, masked CPF).
- `RDC AUTOMATICO` (automatic investment) entries are real checking movements: include them.
- Reconcile against `SALDO EM CONTA` in the final summary, **not** `SALDO DISPONÍVEL` (which adds the RDC investment).

**Extrato de aplicações (RDC)** ✅ A separate investment statement (`EXTRATO DE APLICAÇÕES` + `DADOS DA APLICAÇÃO`): `dd/mm/aaaa description value [C|D] balance`. Out of scope for checking OFX; detect it and skip with a message.

**Fatura (Sicoobcard)** ✅
- Two blocks: `MOVIMENTOS` (previous balance `- SALDO ANTERIOR`, payments, charges, interest) and one `GASTOS DE <holder>` block per cardholder, ending at `TOTAL …` or `DEMONSTRATIVO`.
- Lines `dd/mm description value`, value at the end without `R$`, negatives as `-30,00`.
- The year comes from the first `dd/mm/aaaa` date in the header; months after the bill month belong to the previous year.
- **Trap:** installment markers (`01/02`, `02/03`) can wrap to the start of the next line and look like a `dd/mm` date. Treat a leading `nn/nn` as an installment continuation when the previous entry has no value yet and the "month" is outside the bill's month or the one before.

---

## 4. OFX target

### 4.1 Version: OFX 1.0.2 (SGML)

- It is what Brazilian banks themselves emit, and what Brazilian importers are tested against (ERP tools like Conta Azul and Omie, personal finance apps like Mobills and Organizze, plus GnuCash/libofx, KMyMoney, HomeBank, Quicken/Money).
- Open-source BR tools target it too (OFX 1.02 for Conta Azul in one public converter; a public OFX→MySQL importer rejects versions above 2.1.1).
- OFX 2.x (XML) can be added later behind a `--ofx-version 220` flag; the current spec is [OFX 2.2](https://financialdataexchange.org/wp-content/uploads/2025/12/OFX-2.2.pdf). Low priority.

### 4.2 Header and skeleton

```
OFXHEADER:100
DATA:OFXSGML
VERSION:102
SECURITY:NONE
ENCODING:USASCII
CHARSET:1252
COMPRESSION:NONE
OLDFILEUID:NONE
NEWFILEUID:NONE

<OFX>
<SIGNONMSGSRSV1><SONRS>
  <STATUS><CODE>0</CODE><SEVERITY>INFO</SEVERITY></STATUS>
  <DTSERVER>20251205120000[-3:BRT]</DTSERVER>
  <LANGUAGE>POR</LANGUAGE>
</SONRS></SIGNONMSGSRSV1>
<BANKMSGSRSV1><STMTTRNRS>
  <TRNUID>1</TRNUID>
  <STATUS><CODE>0</CODE><SEVERITY>INFO</SEVERITY></STATUS>
  <STMTRS>
    <CURDEF>BRL</CURDEF>
    <BANKACCTFROM>
      <BANKID>341</BANKID><BRANCHID>1234</BRANCHID>
      <ACCTID>12345-6</ACCTID><ACCTTYPE>CHECKING</ACCTTYPE>
    </BANKACCTFROM>
    <BANKTRANLIST>
      <DTSTART>20251101120000[-3:BRT]</DTSTART>
      <DTEND>20251130120000[-3:BRT]</DTEND>
      <STMTTRN>
        <TRNTYPE>DEBIT</TRNTYPE>
        <DTPOSTED>20251105120000[-3:BRT]</DTPOSTED>
        <TRNAMT>-50.00</TRNAMT>
        <FITID>341-12345-6-20251105-a1b2c3d4</FITID>
        <NAME>PIX ENVIADO FULANO</NAME>
        <MEMO>PIX ENVIADO FULANO DE TAL 05/11 14:32</MEMO>
      </STMTTRN>
    </BANKTRANLIST>
    <LEDGERBAL><BALAMT>1234.56</BALAMT><DTASOF>20251130120000[-3:BRT]</DTASOF></LEDGERBAL>
  </STMTRS>
</STMTTRNRS></BANKMSGSRSV1>
</OFX>
```

For card bills, replace the bank block with `<CREDITCARDMSGSRSV1><CCSTMTTRNRS>…<CCSTMTRS>` and `<CCACCTFROM><ACCTID>…</ACCTID></CCACCTFROM>` (no BANKID/BRANCHID/ACCTTYPE).

### 4.3 Field rules and importer quirks

| Field | Rule | Why |
|---|---|---|
| Encoding | Write bytes as **cp1252** with `CHARSET:1252`; offer `--ascii` to strip accents (stdlib `unicodedata` NFKD). | Brazilian banks do this; UTF-8 bytes under a 1252 header show as mojibake (`Ã§`) in most importers. |
| Line endings | CRLF | Matches bank files; some Windows importers are picky. |
| Tags | Close every leaf tag (`<TRNAMT>-50.00</TRNAMT>`). | Valid SGML either way, and closed tags also parse with naive XML-ish parsers (Excel, Power BI, small scripts). |
| `TRNAMT` | Dot decimal, no thousands separator, signed, 2 decimals. | Spec. |
| Sign (checking) | Credits positive, debits negative. | Spec. |
| Sign (card) | Purchases/fees **negative**, payments/refunds **positive** (cardholder's view). Add `--invert-card-sign`. | Spec says so, but importers and some bank files disagree (e.g. a KMyMoney report of inverted card types); the flag is cheap. |
| `TRNTYPE` | Default `CREDIT`/`DEBIT`, consistent with the sign. Optional mapping: Pix/TED/DOC → `XFER`, tarifa → `FEE`, juros/rendimento → `INT`, saque → `ATM`, boleto/pagamento → `PAYMENT`, cheque → `CHECK` + `CHECKNUM`. | Most importers ignore it; a wrong type that disagrees with the sign has caused inverted imports. |
| `DTPOSTED` | `YYYYMMDD120000[-3:BRT]` (noon, fixed −3). | Noon avoids apps shifting the date by a day across time zones; Brazil has had no DST since 2019. |
| `FITID` | Deterministic and stable: hash of account + date + amount + sequence number among same-day same-amount entries. **Do not** include the description. | Importers (GnuCash, ERPs) dedupe by FITID. Converting the same PDF twice must give the same IDs; leaving the description out keeps IDs stable when OCR reads the text slightly differently. If the bank prints a document/operation ID, use it. |
| `NAME` | ≤ 32 characters (1.0.2 limit), truncated. | Some importers reject or cut longer values. |
| `MEMO` | Full description (≤ 255): counterparty, installment `n/m`, original currency, card final. | Some apps show NAME, others MEMO; filling both avoids empty descriptions. |
| `BANKID` | 3-digit COMPE code (table in §1). | ERPs match the file to a registered account by BANKID + ACCTID. |
| `BRANCHID` / `ACCTID` | Agency without check digit; account with digit (`12345-6`). Allow overrides in config, since the PDF may mask them. | Same as above. |
| `CURDEF` | `BRL`. | |
| `LEDGERBAL` | Closing balance from the statement. For cards, the bill total as a negative balance. | Required by the spec in `STMTRS`; some importers fail without it. |
| One statement per file | Never mix accounts or bill + checking in one file. | Simplest for every importer. |
| Card date | Default `DTPOSTED` = purchase date; option `--card-date due` to post everything on the due date. | Personal finance apps that group by bill month (Mobills asks which bill the file belongs to) may prefer the due date. |

---

## 5. Python libraries

| Need | Recommendation | License | Notes |
|---|---|---|---|
| Text + word coordinates | **pdfplumber** 0.11.x | MIT | `extract_words()` gives x/y per word, which Santander, Bradesco and Itaú bills need. `open(path, password=…)` handles encrypted PDFs. |
| Fallback text + page rendering | **pypdfium2** 5.x | Apache-2.0 / BSD-3 | PDFium is tolerant of broken PDFs (a public BR parser saw pdfminer refuse a bank PDF with a damaged xref). Also renders pages to images for OCR at 300 DPI. Preferred over PyMuPDF, which is AGPL. |
| Decryption | pdfplumber/pypdfium2 `password`; **pikepdf** if a file needs re-saving | MPL-2.0 | |
| OCR, default | **Tesseract 5 + `por` data** via **pytesseract** 0.3.x (`image_to_data` for word boxes, `--psm 6`) | Apache-2.0 | Light and well known; needs the Tesseract binary installed. |
| OCR, optional | **RapidOCR** 3.x (PP-OCR models on ONNX Runtime) | Apache-2.0 | Pip-only install, usually better on tables and digits. Offer it as an extra engine behind the same interface. |
| Image cleanup | **opencv-python-headless** | Apache-2.0 | Deskew, binarize, remove table lines before OCR. |
| Not recommended | camelot (needs Ghostscript, built for ruled tables), OCRmyPDF (heavy system deps; only worth it if we want searchable PDFs), PyMuPDF (AGPL), Unidecode (GPL; stdlib is enough) | | |
| OFX writing | Own small writer (string templates) | | The format is tiny; full control over encoding, tag closing and quirks. |
| OFX validation in tests | **ofxparse** 0.21 (MIT) round-trip; **ofxtools** 1.2 (GPL-3, test-only) for stricter checks | | |
| Synthetic PDFs (step 3) | **reportlab** + **Pillow** (noise/rotation/blur for fake scans) | BSD / HPND | |
| CLI / tests | argparse or Typer; pytest | | |

### OCR notes

- Detect a scanned page when `page.chars` is empty or has very few characters; mixed PDFs (text pages + scanned pages) exist.
- Convert OCR output into the same `Word(text, x0, x1, top, bottom)` model as pdfplumber, so the bank parsers do not care where words came from.
- Fix common digit confusions only inside amount/date tokens (`O→0`, `l/I→1`, `S→5`, `B→8`), then validate with balances. OCR rows whose amount or sign cannot be confirmed by a balance go to the review list, not silently into the OFX.

---

## 6. Implications for step 2 (design notes, not built yet)

1. **Pipeline:** open (decrypt) → per page: words from text layer or OCR → detect bank + document type by fingerprints → bank parser (or generic) → `Statement` model → validation → OFX writer + review summary.
2. **Parsers work on positioned words**, with `extract_text()`-style lines as a convenience view. Column bands come from the header row.
3. **Validation is the safety net:** opening balance + Σ transactions = closing balance (and per-day balances where printed; bill-total equation for cards). Any mismatch marks the statement "needs review".
4. **Generic fallback:** find the header row, find date and amount tokens per line, apply the sign strategy in §2.6, and mark every row "review".
5. **Review summary** (step 4 UI, also printed by the CLI): bank, period, count, totals in/out, balance check result, rows flagged.

---

## 7. Open questions to settle with samples (step 3)

- Exact strings and sign markers for every ❓/⚠️ item above, especially Mercado Pago, PicPay extrato, Inter, BTG (everything), current C6 layouts, and Caixa and Bradesco bills.
- Which banks encrypt emailed PDFs, and with which password rule.
- Whether the user's importer is a personal-finance app or an ERP (affects `--card-date` and `--invert-card-sign` defaults). Default for now: spec behavior.

## Sources

- BC client ranking: [Forbes Brasil](https://forbes.com.br/forbes-money/2026/01/nubank-ultrapassa-112-milhoes-de-clientes-e-se-torna-a-segunda-maior-instituicao-financeira-do-brasil/), [Finsiders](https://finsidersbrasil.com.br/estudos-e-relatorios/picpay-c6-e-bradesco-lideram-queixas-contra-bancos-no-4o-tri-diz-bc/), [Melhores Cartões](https://www.melhorescartoes.com.br/bancos-com-mais-clientes-brasil.html), [Investidor10](https://investidor10.com.br/noticias/bancos-digitais-crescem-mais-rapido-mas-bbas3-tambem-se-destaca-em-2025-118236/)
- Checking-account layouts (Caixa, Itaú, BB, Santander, Bradesco, PagBank, Sicoob): [jeanvieir4/conversor-pdf-para-ofx](https://github.com/jeanvieir4/conversor-pdf-para-ofx) (parsers validated against real statements by balance reconciliation)
- Itaú fatura: [gmega/parser-fatura-itau](https://github.com/gmega/parser-fatura-itau), [devfelipepinho/extrator-fatura-itau-pdf](https://github.com/devfelipepinho/extrator-fatura-itau-pdf)
- Nubank and PicPay faturas: [dm1nduc42/projetoCartao](https://github.com/dm1nduc42/projetoCartao)
- Sicoob fatura: [pedrominare/nubank-sicoob-pdf-extractor](https://github.com/pedrominare/nubank-sicoob-pdf-extractor); Sicoob extrato: [jeanvieir4/conversor-pdf-para-ofx](https://github.com/jeanvieir4/conversor-pdf-para-ofx)
- C6 extrato: [charllyslima/C6-bank-automation](https://github.com/charllyslima/C6-bank-automation); C6 bill CSV and screenshots: [danilopopeye/c6bank-transactions](https://github.com/danilopopeye/c6bank-transactions)
- BTG: [Omie BTG API integration](https://ajuda.omie.com.br/pt-BR/articles/11660172-configurando-a-integracao-com-o-banco-btg-pactual-extrato-via-api), [Conta Azul automatic import list](https://contaazul.com/funcionalidades/importar-arquivo-ofx/)
- Santander fatura: [cc2101/fatura-pdf-excel](https://github.com/cc2101/fatura-pdf-excel), [Luciba/fatura_extractor](https://github.com/Luciba/fatura_extractor)
- BB OFX 1.02 for Conta Azul: [Jupzzzz/conversor-extrato-pdf-ofx](https://github.com/Jupzzzz/conversor-extrato-pdf-ofx); BB card TXT: [bbvisa2ofx](https://pypi.org/project/bbvisa2ofx)
- Inter export formats: [Inter blog](https://blog.inter.co/super-extrato-inter)
- Nubank account OFX by email: [maxcelos gist](https://gist.github.com/maxcelos/8d415559449755bf3d85e078256da68c); OFX tags used by BR banks: [renatomb gist](https://gist.github.com/renatomb/c9dfee9ffa95fb9e1815aa09b02cfa06); OFX 1.0.2 header used for Santander cards: [leandropls gist](https://gist.github.com/leandropls/97c22d9eef99946d7fafd6011a52b1c5)
- Mobills OFX import (bill selection for cards): [Mobills help](https://mobills.zendesk.com/hc/en-us/articles/360051606394-How-to-import-my-bank-account-data-OFX-on-Mobills)
- Card sign inversion report: [KMyMoney list](https://mail.kde.org/pipermail/kmymoney/2017-December/002817.html)
- OFX spec: [OFX 2.2 (FDX)](https://financialdataexchange.org/wp-content/uploads/2025/12/OFX-2.2.pdf), [OFX 1.0 archive](https://coverpages.org/OFEXFIN1.html)
- Library versions: PyPI, checked 2026-12-05.
