# pdf-ofx-converter

*Em português: [LEIAME.md](LEIAME.md).*

Converts Brazilian bank statements (*extratos*) and credit-card bills (*faturas*) from PDF, scanned PDF or photo (JPG/PNG) into OFX 1.0.2, and prints a summary to review before importing.

Supported banks (13): Caixa, Nubank, Bradesco, Itaú, Banco do Brasil, Santander, Mercado Pago, PicPay, Inter, PagBank, C6, BTG and Sicoob. Anything else goes through a generic parser with every row flagged for review. Layout research and confidence per bank: [docs/research/formats.md](docs/research/formats.md).

## Browser version (no install)

**https://valeeeeeeeeeeeeee.github.io/pdf-ofx-converter/** runs the same converter entirely in the browser: Pyodide runs the `pdf_ofx` package, pdf.js renders scanned pages and tesseract.js reads them (Portuguese `tessdata_fast` model, the one the CLI was validated with; dates are re-read with the `best` model). The page's Content-Security-Policy only allows connections to its own origin, so statements cannot leave the browser, and every library is served from the site itself.

`scripts/build_site.py` builds it into `_site/` (pinned versions, hashes checked); `.github/workflows/site.yml` tests it in Chromium (`scripts/site_e2e.py`: the 26 text samples must match the CLI exactly, plus a scanned PDF, a photo and an encrypted PDF) and publishes it on GitHub Pages from `main`. The browser glue is `site/app.js`; the Python side is `pdf_ofx/webapp.py`.

## Install

```sh
pip install -e .            # core (text PDFs)
pip install -e '.[ocr]'     # + OCR with Tesseract
# Tesseract itself, with Portuguese data:
#   Ubuntu/Debian: sudo apt install tesseract-ocr tesseract-ocr-por
#   macOS:         brew install tesseract tesseract-lang
#   Windows:       https://github.com/UB-Mannheim/tesseract/wiki (select Portuguese)
pip install -e '.[rapidocr]'  # optional second OCR engine (--ocr-engine rapidocr)
```

## Local UI

`pdf-ofx ui` opens a page on 127.0.0.1: drag and drop several PDFs/photos, review and edit the rows (balance check re-runs on each edit), then download each OFX or a zip. See [LEIAME.md](LEIAME.md).

## Use

```sh
pdf-ofx convert extrato.pdf                 # writes extrato.ofx and prints the review summary
pdf-ofx convert fatura.pdf --password 123   # encrypted PDFs (asks interactively if omitted)
pdf-ofx convert scan.jpg --show-all         # photo or scanned PDF, list every row
pdf-ofx convert fatura.pdf --card-date due  # post bill items on the due date
pdf-ofx convert x.pdf --bank itau --kind checking --account 12345-6 --branch 1234
pdf-ofx detect x.pdf                        # which bank / document type
pdf-ofx dump x.pdf --positions              # the lines the parsers see (to debug a layout)
pdf-ofx banks                               # supported banks and COMPE codes
```

Useful flags: `--invert-card-sign` (importers that expect purchases positive), `--exclude-sweeps` (drop automatic investment sweeps such as Itaú "Aplic Aut Mais" or "BB Rende Fácil"), `--ascii` (strip accents), `--detailed-types` (XFER/FEE/INT… instead of CREDIT/DEBIT), `--json`, `--strict` (exit code 1 when something needs review).

## How it works

1. **Extraction** (`pdf_ofx/extract.py`): pdfplumber words with positions; pages with no text layer are rendered with pypdfium2 and OCR'd (Tesseract `por` by default). Broken PDFs fall back to pypdfium2.
2. **Detection** (`convert.py`): bank by fingerprints on the first page, statement vs card bill by keywords.
3. **Parsing** (`parsers/engine.py`, `parsers/banks.py`): each layout is a `Spec` run by one row engine. Sign comes from explicit markers (`-`, `C/D`, `(+)/(-)`, trailing `-`), the credit/debit column the amount sits in, group headers (Nubank), a per-layout default, the running balance, and finally keywords (flagged).
4. **Validation** (`validate.py`): opening + transactions = closing balance, daily balances, per-row running balances; card bills against the bill total.
5. **OFX** (`ofx.py`): OFX 1.0.2 SGML, cp1252, closed tags, noon `[-3:BRT]` dates, stable FITIDs (no description in the hash), NAME ≤ 32 chars + full MEMO.

## Tests

```sh
pip install -e '.[dev]'
pytest
```

Tests build synthetic PDFs that follow the documented layouts (and rasterize some for OCR). They are stand-ins: real statements may differ, so check the summary of your first conversions per bank.
