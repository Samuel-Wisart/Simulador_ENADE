# Simulador ENADE (CC e SI)

App local para fazer simulados com as questões das provas anteriores do ENADE, filtrando por curso, tema (objeto de conhecimento), ano, nível e tipo. Não há gabarito: o app só mostra as questões e registra o que você já fez.

**Só quer estudar?** O repositório já vem com `dados/questoes.js` e as imagens em `img/`. Baixe e:

- **Windows:** dê dois cliques em `iniciar.bat`;
- **Linux / macOS:** no terminal, dentro da pasta, rode `bash iniciar.sh`.

Os dois precisam do Python 3 instalado. Use Chrome ou Edge (ou Brave, Opera…) para o progresso ser gravado direto no CSV; em Firefox e Safari ele fica salvo no navegador e você usa Exportar/Importar CSV. O passo 1 abaixo só é necessário para regenerar os recortes.

> **Sobre o conteúdo:** as questões são das provas do ENADE publicadas pelo INEP (https://www.gov.br/inep, seção Enade → Provas e gabaritos) e algumas reproduzem trechos e imagens de terceiros, com a fonte citada na própria prova. Este projeto não tem vínculo com o INEP; uso apenas para estudo. A classificação por tema e nível é uma estimativa feita para este projeto e pode ter erros.

## Estrutura esperada (para regenerar os dados)

```
ENADE Treinamento/
├── ENADE2026/            ← planilhas e PDFs das provas (BCC/ e BSI/)
└── simulador/            ← esta pasta
    ├── index.html, style.css, app.js
    ├── iniciar.bat
    ├── preparar_dados.py
    ├── ajustes_manuais.json   (opcional)
    ├── relatorio_recorte.txt  (gerado)
    ├── dados/questoes.js      (gerado)
    └── img/CC|SI/<ano>/…png   (gerado)
```

## 1. Preparar os dados (uma vez)

Instale as dependências:

```
pip install openpyxl pymupdf pytesseract pillow
```

O Tesseract (OCR) é opcional: só é usado quando o cabeçalho "QUESTÃO N" não sai legível no texto do PDF. Com os PDFs atuais todas as questões foram achadas sem OCR, mas, se precisar, instale no Windows pelo instalador do UB Mannheim (https://github.com/UB-Mannheim/tesseract/wiki). Na tela "Choose Components", abra "Additional language data" e marque **Portuguese**. O script procura o `tesseract.exe` em `C:\Program Files\Tesseract-OCR\`; se você instalou em outro lugar, defina a variável `TESSERACT_CMD` com o caminho completo. No Linux: `sudo apt install tesseract-ocr tesseract-ocr-por`; no macOS: `brew install tesseract tesseract-lang`.

Na pasta `simulador`, rode:

```
python preparar_dados.py
```

O script acha a pasta `ENADE2026` ao lado (ou use `--base "caminho\ENADE2026"`), gera `dados/questoes.js`, recorta as questões em `img/` e escreve o `relatorio_recorte.txt`.

Outras opções:

| Comando | O que faz |
|---|---|
| `--so-dados` | Só regenera `questoes.js` (depois de editar a planilha), mantendo os recortes. |
| `--cursos SI --anos 2017` | Refaz só esses recortes. |
| `--dpi 200` | Gera imagens com mais resolução (o padrão é 170). |
| `--sem-ocr` | Não usa o Tesseract. |
| `--grade CC 2005 17` | Gera `grade_CC_2005_p17.png`: a página com uma grade de coordenadas. |

## 2. Abrir o app

Dê dois cliques em **`iniciar.bat`** (no Linux/macOS: `bash iniciar.sh`). Ele sobe `python -m http.server` (só em 127.0.0.1) e abre o navegador em `http://localhost:8000/`. Deixe a janela "Servidor ENADE" (ou o terminal, no Linux/macOS) aberta enquanto estuda.

Se existir a pasta `ENADE2026` ao lado do simulador, o servidor serve a pasta de cima e o endereço vira `http://localhost:8000/simulador/`; assim o link "Abrir o PDF da prova", que aparece quando falta um recorte, também funciona.

### Progresso em CSV

- Na primeira vez, em **Arquivo CSV → Criar novo CSV…**, salve `progresso_enade.csv` onde quiser. Se você já tiver um, use **Abrir CSV existente…**.
- A cada mudança (marcar ou desmarcar alternativa, marcar como feita, revisar), o CSV inteiro é regravado, com separador `;` e UTF-8 com BOM, para abrir certo no Excel.
- Nas próximas vezes, o app lembra o arquivo. O Chrome pede para liberar de novo: é só clicar em **Reconectar CSV**.
- Tudo também fica salvo no navegador (localStorage). Em navegadores sem a File System Access API, como o Firefox, use **Exportar CSV** e **Importar CSV**.
- Se o CSV estiver aberto no Excel, a gravação falha (o Excel trava o arquivo). Feche o Excel e o app grava de novo na próxima alteração.

## 3. Corrigir recortes com `ajustes_manuais.json`

1. Abra o `relatorio_recorte.txt`. Cada questão aparece com as páginas e retângulos usados, por exemplo `CC-2005-43  texto  1 img  p.17 [30, 43, 283, 193]`. As coordenadas são `[x0, y0, x1, y1]` em pontos do PDF (1/72 de polegada), com origem no canto superior esquerdo.
2. Se precisar achar coordenadas novas, rode `python preparar_dados.py --grade CC 2005 17` e veja a imagem gerada. Há uma linha a cada 25 pt e um número a cada 50 pt.
3. Edite o `ajustes_manuais.json`:

```json
{
  "CC-2005-43": { "pagina": 17, "bbox": [30, 43, 283, 200] },
  "SI-2021-33": [
    { "pagina": 36, "bbox": [24, 71, 546, 738] },
    { "pagina": 37 }
  ]
}
```

- `pagina` começa em 1.
- Sem `bbox`, o script usa a página inteira (sem cabeçalho e rodapé).
- Uma lista gera várias imagens, na ordem dada.
- Chaves que começam com `_` são ignoradas (servem de comentário).

4. Rode de novo: `python preparar_dados.py --cursos SI --anos 2021`. Isso refaz só aquele ano.

O id segue o padrão `CURSO-ANO-NÚMERO`, como `CC-2017-09` ou `CC-2017-D02` (discursiva).
