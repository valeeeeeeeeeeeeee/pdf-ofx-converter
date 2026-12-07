# Conversor PDF → OFX

Converte extratos bancários e faturas de cartão em PDF (com texto ou escaneados) ou fotos (JPG/PNG) em arquivos OFX, prontos para importar no seu app de finanças. Antes de baixar, você confere e corrige os lançamentos numa tela simples.

Tudo roda **no seu computador**. Nenhum arquivo é enviado para a internet.

Bancos com layout próprio (13): Caixa, Nubank, Bradesco, Itaú, Banco do Brasil, Santander, Mercado Pago, PicPay, Inter, PagBank, C6, BTG e Sicoob. Outros bancos passam por um leitor genérico, com todos os lançamentos marcados para revisão.

## Instalação

Precisa de Python 3.10 ou mais novo.

```sh
pip install -e '.[ocr]'
```

Para ler PDFs escaneados e fotos, instale também o Tesseract com o idioma português:

- Ubuntu/Debian: `sudo apt install tesseract-ocr tesseract-ocr-por`
- macOS: `brew install tesseract tesseract-lang`
- Windows: instalador em https://github.com/UB-Mannheim/tesseract/wiki (marque "Portuguese")

PDFs com texto funcionam sem o Tesseract.

## Uso pela tela (recomendado)

```sh
pdf-ofx ui
```

O navegador abre sozinho em `http://127.0.0.1:8765`. Depois:

1. **Arraste** um ou vários PDFs ou fotos para a área tracejada (ou clique nela para escolher).
2. Escolha um arquivo na lista à esquerda. A etiqueta mostra o estado: **confere**, **revisar N**, **não confere**, **senha** ou **erro**.
3. Confira o resumo: banco, conta ou cartão, período, saldos ou total da fatura, entradas e saídas.
4. Veja a faixa **Conferência**:
   - **Confere**: os lançamentos batem com os saldos (ou com o total da fatura) impressos no PDF.
   - **Não confere**: falta, sobra ou tem valor errado em algum lançamento. Revise antes de importar.
   - **Não verificado**: o PDF não traz saldo ou total para comparar.
5. Corrija o que precisar na tabela. Você pode editar data, descrição e valor (valor negativo é saída), desmarcar a primeira coluna para tirar um lançamento do OFX, **adicionar lançamento** e marcar **conferido** num aviso que já revisou. Também dá para corrigir o saldo inicial e final ou o total da fatura. A conferência é refeita a cada edição.
6. Clique em **Baixar arquivo.ofx**, ou em **Baixar todos (.zip)** para levar todos os arquivos de uma vez.

Se o PDF tiver senha (comum em faturas), digite a senha no campo que aparece na lista.

Se o banco ou o tipo de documento for detectado errado, escolha o certo nos campos **Banco** e **Documento** e o arquivo é lido de novo.

Opções da coluna da esquerda:

- **OCR**: o automático só usa OCR em páginas sem texto. Use "sempre" se o texto do PDF vier embaralhado.
- **Ignorar aplicações/resgates automáticos**: remove as aplicações e resgates automáticos, como "Aplic Aut Mais" do Itaú ou "BB Rende Fácil".
- **Data na fatura**: data da compra (padrão) ou tudo na data de vencimento.
- **Inverter sinal da fatura**: para apps que esperam compras positivas.
- **Remover acentos** e **Tipos detalhados**: para apps que não aceitam acentos ou que usam tipos como tarifa e transferência.

Para fechar, aperte Ctrl+C no terminal. Outras opções: `pdf-ofx ui --port 9000` e `pdf-ofx ui --no-browser`.

## Uso pelo terminal

```sh
pdf-ofx convert extrato.pdf                 # grava extrato.ofx e mostra o resumo
pdf-ofx convert fatura.pdf --password 1234  # PDF com senha
pdf-ofx convert foto.jpg --show-all         # lista todos os lançamentos no resumo
pdf-ofx banks                               # bancos suportados
pdf-ofx --help                              # todas as opções
```

## Dicas

- Nas primeiras conversões de cada banco, confira o resumo com calma. Os layouts foram montados a partir de pesquisa e de PDFs de teste, não de extratos reais seus.
- Em fotos, enquadre a página reta, com boa luz e sem sombra.
- Um lançamento com aviso amarelo não está necessariamente errado. Ele só merece uma olhada (por exemplo: sinal deduzido por palavra-chave ou data fora de ordem).
- Os identificadores (FITID) são estáveis: converter o mesmo PDF de novo gera o mesmo OFX, então o app de finanças não duplica lançamentos.

## Testes

```sh
pip install -e '.[dev]'
pytest
```
