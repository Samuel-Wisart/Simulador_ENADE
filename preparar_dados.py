#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
preparar_dados.py — pré-processamento do Simulador ENADE (roda uma vez).

O que este script faz
---------------------
1. Lê as planilhas ENADE_CC.xlsx e ENADE_SI.xlsx (aba "Questões ENADE") e gera
   dados/questoes.js no formato  window.QUESTOES = [...]  (arquivo .js, e não
   .json, para o app funcionar sem fetch). Também gera window.TEMAS com os 20
   objetos de conhecimento de cada curso.
2. Recorta cada questão dos PDFs das provas como imagem PNG em
   img/<curso>/<ano>/<numero>_<k>.png:
     - acha o cabeçalho "QUESTÃO N" / "QUESTÃO DISCURSIVA N" na camada de texto
       (inclusive no texto com fonte corrompida de 2017, decodificado por tabela);
     - se não achar, faz OCR (Tesseract, idioma "por") nas páginas prováveis;
     - detecta páginas em duas colunas e segue a ordem de leitura
       (coluna esquerda -> coluna direita -> próxima página);
     - corta do cabeçalho até o próximo cabeçalho/"RASCUNHO"/"ÁREA LIVRE"
       e descarta cabeçalho e rodapé da página (logo, código de barras, nº da página);
     - textos do tipo "Figura para a questão 61" / "para responder à questão 67"
       viram uma imagem de contexto anexada antes da questão;
     - fallback: página inteira (quando dá para estimar a página).
3. Gera relatorio_recorte.txt com o que precisa de conferência e aplica
   ajustes_manuais.json (se existir) para corrigir recortes na mão.

Uso
---
    python preparar_dados.py                     # acha a pasta ENADE2026 sozinho
    python preparar_dados.py --base "D:\\ENADE2026"
    python preparar_dados.py --so-dados          # só regenera dados/questoes.js
    python preparar_dados.py --cursos SI --anos 2017 2021
    python preparar_dados.py --grade CC 2005 17  # imagem da página 17 com grade de coordenadas
                                                 # (ajuda a montar o ajustes_manuais.json)

Dependências
------------
    pip install openpyxl pymupdf pytesseract pillow
O Tesseract (programa) só é usado se algum cabeçalho não for achado no texto do PDF.
Windows: instale pelo instalador do projeto UB Mannheim
(https://github.com/UB-Mannheim/tesseract/wiki), marcando o idioma "Portuguese"
em "Additional language data". O script procura o tesseract.exe em
"C:\\Program Files\\Tesseract-OCR\\" ou use a variável de ambiente TESSERACT_CMD.
"""

import argparse
import datetime
import hashlib
import json
import os
import re
import shutil
import sys
import unicodedata
from collections import OrderedDict, defaultdict
from urllib.parse import quote

# --------------------------------------------------------------------------
# Dependências
# --------------------------------------------------------------------------
try:
    import openpyxl
except ImportError:
    sys.exit("Falta a biblioteca openpyxl.  Rode:  pip install openpyxl")

try:
    import pymupdf as fitz  # PyMuPDF >= 1.24
except ImportError:
    try:
        import fitz  # PyMuPDF antigo
    except ImportError:
        sys.exit("Falta a biblioteca PyMuPDF.  Rode:  pip install pymupdf")

try:
    from PIL import Image
except ImportError:
    sys.exit("Falta a biblioteca Pillow.  Rode:  pip install pillow")

try:
    import pytesseract
except ImportError:
    pytesseract = None  # OCR fica desativado; o resto funciona


# --------------------------------------------------------------------------
# Configuração
# --------------------------------------------------------------------------
CURSOS = OrderedDict([
    ("CC", {"pasta": "BCC", "planilha": "ENADE_CC.xlsx", "nome": "Ciência da Computação"}),
    ("SI", {"pasta": "BSI", "planilha": "ENADE_SI.xlsx", "nome": "Sistemas de Informação"}),
])
ABA_QUESTOES = "Questões ENADE"

# Nível da planilha de SI (1–3). Conferido na aba "Leia-me":
# "Nível: 1 = reconhecimento/conceito; 2 = aplicação/análise de cenário;
#  3 = cálculo, projeto, elaboração ou raciocínio em várias etapas".
NIVEL_SI = {1: "Básico", 2: "Intermediário", 3: "Avançado"}

DPI_PADRAO = 170          # resolução dos PNGs das questões
DPI_OCR = 220             # resolução usada no OCR
MAX_REGIOES = 4           # uma questão ocupa no máximo 4 regiões (colunas/páginas)
FOLGA_FUNDO = 40          # (pt) se a tinta termina antes disso do fim da coluna, a questão acabou

# As provas de 2014/2017/2021 usam fontes com codificação quebrada. Nos
# cabeçalhos de 2017 o texto sai assim, de forma consistente; a tabela abaixo
# traduz essas sequências (os dígitos aparecem como U+03EC..U+03F5).
TROCAS_FONTE = [
    ("Yh\x1c^d\x08K", "QUESTÃO"),
    ("\x18/^\x12hZ^/s\x04", "DISCURSIVA"),
    ("\x06ƌĞĂ\x03ůŝǀƌĞ", "Área livre"),
]

# Cabeçalho de questão: "QUESTÃO 06", "QUESTÃO DISCURSIVA 03",
# "QUESTÃO 20 – DISCURSIVA" (2005/2008). Nada além de traços/pontos depois.
_DISC = r"D\s*I\s*S\s*C\s*U\s*R\s*S\s*I\s*V\s*A"   # 2005 extrai "DISC URSIVA"
RE_CABECALHO = re.compile(
    r"^\s*QUEST[ÃAÂÄ][O0]\s*(" + _DISC + r"\s*)?([0-9OIl]{1,2})(?![0-9A-Za-z])"
    r"(\s*[-–—]+\s*" + _DISC + r")?[^A-Za-zÀ-ÿ0-9]*$"
)
# Marcadores que encerram uma questão (só valem colados à margem esquerda da coluna)
RE_PARADA = re.compile(r"^\s*(RASCUNHO|[ÁA]REA\s+LIVRE)\b", re.I)
RE_RASCUNHO = re.compile(r"^\s*RASCUNHO\b", re.I)
# Faixas de seção/instruções que também encerram uma questão
RE_SECAO = re.compile(
    r"^\s*(As\s+quest[õo]es\s+(de\s+)?\d|COMPONENTE\s+ESPEC[ÍI]FICO|FORMA[ÇC][ÃA]O\s+GERAL"
    r"|QUESTION[ÁA]RIO\s+DE\s+PERCEP|ATEN[ÇC][ÃA]O\s*!?\s*$|Prezad[oa]\s*\(a\)\s+estudante)",
    re.I,
)
# Texto de apoio compartilhado: "Figura para a questão 61", "para responder às questões 23 e 24"
RE_REFERENCIA = re.compile(
    r"\b(?:para|responder)\s+(?:(?:a|à|às|as)\s+)?quest(?:ão|ao|ões|oes)\s+(\d{1,2})"
    r"(?:\s*(e|a|,)\s*(\d{1,2}))?",
    re.I,
)


# --------------------------------------------------------------------------
# Utilidades gerais
# --------------------------------------------------------------------------
def sem_acento(s):
    return "".join(c for c in unicodedata.normalize("NFD", str(s)) if unicodedata.category(c) != "Mn")


def chave_coluna(s):
    """Normaliza nome de coluna: minúsculas, sem acento, espaços simples."""
    return re.sub(r"\s+", " ", sem_acento(s if s is not None else "").strip().lower())


def texto(v):
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return str(v).strip()


def para_int(v):
    try:
        return int(float(str(v).strip()))
    except (TypeError, ValueError):
        return None


ROMANOS = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100}


def romano_para_int(s):
    s = (s or "").strip().upper()
    if not s or any(c not in ROMANOS for c in s):
        return 999
    total = 0
    for i, c in enumerate(s):
        v = ROMANOS[c]
        total += -v if i + 1 < len(s) and ROMANOS[s[i + 1]] > v else v
    return total


def normalizar_numero(v):
    """'Q11' -> '11', 'Disc. 3' -> 'D3', '41' -> '41', 'D3' -> 'D3', 9.0 -> '9'."""
    s = sem_acento(texto(v)).upper().replace(" ", "")
    m = re.match(r"^(?:Q|QUESTAO)?0*(\d{1,3})$", s)
    if m:
        return m.group(1)
    m = re.match(r"^(?:D|DISC\.?|DISCURSIVA)0*(\d{1,2})$", s)
    if m:
        return "D" + m.group(1)
    raise ValueError("Número de questão não reconhecido: %r" % (v,))


def montar_id(curso, ano, numero):
    if numero.startswith("D"):
        return "%s-%d-D%02d" % (curso, ano, int(numero[1:]))
    return "%s-%d-%02d" % (curso, ano, int(numero))


def normalizar_nivel(v):
    n = para_int(v)
    if n in NIVEL_SI:
        return NIVEL_SI[n]
    t = chave_coluna(v)
    if t.startswith("bas"):
        return "Básico"
    if t.startswith("inter"):
        return "Intermediário"
    if t.startswith("avan"):
        return "Avançado"
    return texto(v)


def normalizar_tipo(v, numero):
    t = chave_coluna(v)
    if t.startswith("disc"):
        return "Discursiva"
    if t.startswith("obj"):
        return "Objetiva"
    return "Discursiva" if numero.startswith("D") else "Objetiva"


# --------------------------------------------------------------------------
# Leitura das planilhas
# --------------------------------------------------------------------------
def achar_aba(wb, nome):
    alvo = chave_coluna(nome)
    for ws in wb.worksheets:
        if chave_coluna(ws.title) == alvo:
            return ws
    for ws in wb.worksheets:
        if chave_coluna(ws.title).startswith(alvo[:8]):
            return ws
    raise KeyError("Aba %r não encontrada (abas: %s)" % (nome, ", ".join(wb.sheetnames)))


def ler_tabela(ws, obrigatorias=("ano", "questao")):
    """Lista de dicts {nome_coluna_normalizado: valor}, achando a linha de cabeçalho."""
    linhas = list(ws.iter_rows(values_only=True))
    for i, linha in enumerate(linhas[:20]):
        nomes = [chave_coluna(c) for c in linha]
        if all(any(n == c for n in nomes) for c in obrigatorias):
            cab, dados = nomes, linhas[i + 1:]
            break
    else:
        raise ValueError("Cabeçalho com %s não encontrado na aba %r" % (obrigatorias, ws.title))
    saida = []
    for linha in dados:
        if not linha or all(texto(v) == "" for v in linha):
            continue
        saida.append({cab[j]: linha[j] for j in range(min(len(cab), len(linha))) if cab[j]})
    return saida


def col(reg, *candidatos):
    """Valor da 1ª coluna cujo nome normalizado é igual (ou começa com) um dos candidatos."""
    for c in candidatos:
        c = chave_coluna(c)
        if c in reg:
            return reg[c]
    for c in candidatos:
        c = chave_coluna(c)
        for k, v in reg.items():
            if k.startswith(c):
                return v
    return None


def ler_objetos(wb):
    """{ 'I': 'Algoritmos e estruturas de dados', ... } da aba 'Objetos (Art. 6...)'."""
    ws = achar_aba(wb, "Objetos")
    objetos = {}
    for linha in ws.iter_rows(values_only=True):
        if not linha or len(linha) < 2:
            continue
        num, nome = texto(linha[0]).upper(), texto(linha[1])
        if re.fullmatch(r"[IVXL]+", num) and nome and num not in objetos:
            objetos[num] = nome
    return OrderedDict(sorted(objetos.items(), key=lambda kv: romano_para_int(kv[0])))


def adicionar_tema(lista, tema):
    if tema["num"] and all(t["num"] != tema["num"] for t in lista):
        lista.append(tema)


def nova_questao(curso, ano, numero, reg, topico, formato, nivel, origem):
    return {
        "id": montar_id(curso, ano, numero),
        "curso": curso,
        "ano": ano,
        "numero": numero,
        "tipo": normalizar_tipo(col(reg, "tipo"), numero),
        "temaPrincipal": None,
        "temasPrincipais": [],
        "temasSecundarios": [],
        "topico": topico,
        "formato": formato,
        "nivel": nivel,
        "origem": origem,
        "imagens": [],
        "pagina": None,
        "pdf": "",
        "recorte": "pendente",
    }


def ler_planilha_cc(caminho):
    """ENADE_CC.xlsx: uma questão pode ter várias linhas (Principal / Secundária)."""
    wb = openpyxl.load_workbook(caminho, data_only=True)
    objetos = ler_objetos(wb)
    grupos = OrderedDict()
    for reg in ler_tabela(achar_aba(wb, ABA_QUESTOES)):
        ano = para_int(col(reg, "ano"))
        if not ano or texto(col(reg, "questao")) == "":
            continue
        numero = normalizar_numero(col(reg, "questao"))
        q = grupos.get((ano, numero))
        if q is None:
            q = grupos[(ano, numero)] = nova_questao(
                "CC", ano, numero, reg,
                topico=texto(col(reg, "tema / conceito cobrado", "tema")),
                formato=texto(col(reg, "formato")),
                nivel=normalizar_nivel(col(reg, "nivel")),
                origem=texto(col(reg, "perfil da prova", "perfil")),
            )
        num = texto(col(reg, "nº objeto (art. 6º)", "nº objeto", "no objeto", "n objeto")).upper()
        nome = texto(col(reg, "objeto de conhecimento")) or objetos.get(num, "")
        tema = {"num": num, "nome": nome}
        if chave_coluna(col(reg, "aderencia")).startswith("princ"):
            adicionar_tema(q["temasPrincipais"], tema)
        else:
            adicionar_tema(q["temasSecundarios"], tema)
    return list(grupos.values()), objetos


def ler_planilha_si(caminho):
    """ENADE_SI.xlsx: uma linha por questão; secundário só com o nº romano."""
    wb = openpyxl.load_workbook(caminho, data_only=True)
    objetos = ler_objetos(wb)
    # Confere o significado do nível na aba Leia-me (só informativo)
    try:
        for linha in achar_aba(wb, "Leia-me").iter_rows(values_only=True):
            for v in linha or ():
                t = texto(v)
                m = re.search(r"N[íi]vel:?\s*1\s*=\s*[^;]+;\s*2\s*=\s*[^;]+;\s*3\s*=\s*[^.]+", t)
                if m:
                    print("   Leia-me (SI): %s  ->  1=Básico, 2=Intermediário, 3=Avançado" % m.group(0))
    except KeyError:
        pass
    questoes = OrderedDict()
    for reg in ler_tabela(achar_aba(wb, ABA_QUESTOES)):
        ano = para_int(col(reg, "ano"))
        if not ano or texto(col(reg, "questao")) == "":
            continue
        numero = normalizar_numero(col(reg, "questao"))
        q = nova_questao(
            "SI", ano, numero, reg,
            topico=texto(col(reg, "topico cobrado", "topico")),
            formato=texto(col(reg, "formato")),
            nivel=normalizar_nivel(col(reg, "nivel (1–3)", "nivel")),
            origem=texto(col(reg, "componente / origem", "componente")),
        )
        num = texto(col(reg, "obj. principal")).upper()
        nome = texto(col(reg, "nome do objeto principal")) or objetos.get(num, "")
        adicionar_tema(q["temasPrincipais"], {"num": num, "nome": nome})
        for sec in re.split(r"[,;/\s]+", texto(col(reg, "obj. secundario")).upper()):
            if re.fullmatch(r"[IVXL]+", sec):
                adicionar_tema(q["temasSecundarios"], {"num": sec, "nome": objetos.get(sec, "")})
        questoes[(ano, numero)] = q
    return list(questoes.values()), objetos


def finalizar_temas(questoes):
    for q in questoes:
        if not q["temasPrincipais"] and q["temasSecundarios"]:
            print("   aviso: %s sem objeto principal; usando o secundário" % q["id"])
            q["temasPrincipais"].append(q["temasSecundarios"].pop(0))
        principais = {t["num"] for t in q["temasPrincipais"]}
        q["temasSecundarios"] = [t for t in q["temasSecundarios"] if t["num"] not in principais]
        q["temaPrincipal"] = q["temasPrincipais"][0] if q["temasPrincipais"] else {"num": "", "nome": "(sem tema)"}


# --------------------------------------------------------------------------
# Imagem: caixa de tinta (ignora linhas verticais finas, como o separador de colunas)
# --------------------------------------------------------------------------
def caixa_tinta(img, limiar=200, min_px=2):
    """Retorna (x0, y0, x1, y1) em pixels da região com tinta, ou None."""
    cinza = img.convert("L")
    w, h = cinza.size
    if w < 2 or h < 2:
        return None
    tinta = cinza.point(lambda v: 255 if v < limiar else 0)
    # média por coluna e por linha (BOX = média exata) -> contagem de pixels escuros
    colunas = [v * h / 255.0 for v in tinta.resize((w, 1), Image.BOX).tobytes()]
    linhas = [v * w / 255.0 for v in tinta.resize((1, h), Image.BOX).tobytes()]
    # colunas que são linha vertical quase de altura total (separador): ignorar
    verticais = [x for x in range(w) if colunas[x] > 0.8 * h]
    n_vert = len(verticais) if len(verticais) <= max(4, w // 100) else 0
    vert_set = set(verticais) if n_vert else set()
    xs = [x for x in range(w) if colunas[x] >= min_px and x not in vert_set]
    ys = [y for y in range(h) if linhas[y] - n_vert >= min_px]
    if not xs or not ys:
        return None
    return (xs[0], ys[0], xs[-1] + 1, ys[-1] + 1)


def remover_fiapo_topo(img, dpi):
    """Se o recorte começa com um pedaço cortado da linha anterior (faixa fina de tinta
    colada na borda de cima, seguida de espaço em branco), pinta esse pedaço de branco."""
    cinza = img.convert("L")
    w, h = cinza.size
    tinta = cinza.point(lambda v: 255 if v < 200 else 0)
    linhas = [v * w / 255.0 for v in tinta.resize((1, h), Image.BOX).tobytes()]
    if not linhas or linhas[0] < 2 and (len(linhas) < 2 or linhas[1] < 2):
        return img
    fim = 0
    while fim < h and linhas[fim] >= 2:
        fim += 1
    branco = 0
    while fim + branco < h and linhas[fim + branco] < 2:
        branco += 1
    if fim < dpi * 6 / 72.0 and branco >= 3 and fim + branco < h:
        img = img.copy()
        img.paste((255, 255, 255) if img.mode == "RGB" else 255, (0, 0, w, fim))
    return img


def eh_cinza(img):
    hsv = img.convert("HSV")
    return hsv.getchannel("S").getextrema()[1] < 40


# --------------------------------------------------------------------------
# Análise de uma prova (PDF)
# --------------------------------------------------------------------------
class Item:
    """Marcador na página: cabeçalho, parada, seção ou referência."""
    __slots__ = ("tipo", "rect", "pagina", "chave", "nums", "fonte", "regiao", "ordem")

    def __init__(self, tipo, rect, pagina, chave=None, nums=None, fonte="texto"):
        self.tipo, self.rect, self.pagina = tipo, rect, pagina
        self.chave, self.nums, self.fonte = chave, nums or [], fonte
        self.regiao, self.ordem = None, None


class Prova:
    def __init__(self, caminho, ocr):
        self.caminho = caminho
        self.doc = fitz.open(caminho)
        self.n = len(self.doc)
        self.ocr = ocr                     # objeto Ocr ou None
        self.ocr_feito = set()
        self.paginas = [self._ler_pagina(i) for i in range(self.n)]
        self._recalcular()

    # ---------- leitura do texto ----------
    @staticmethod
    def _decodificar(txt):
        trocou = False
        for errado, certo in TROCAS_FONTE:
            if errado in txt:
                txt, trocou = txt.replace(errado, certo), True
        if trocou:
            txt = txt.replace("\x03", " ")
            txt = "".join(chr(48 + ord(c) - 0x3EC) if 0x3EC <= ord(c) <= 0x3F5 else c for c in txt)
        return txt

    def _ler_pagina(self, i):
        pag = self.doc[i]
        info = {"linhas": [], "imagens": [], "desenhos": [], "itens": [], "rascunhos": [],
                "W": pag.rect.width, "H": pag.rect.height, "chars": 0}
        for bloco in pag.get_text("dict")["blocks"]:
            if bloco.get("type") == 1:
                info["imagens"].append(fitz.Rect(bloco["bbox"]))
                continue
            for linha in bloco.get("lines", []):
                bruto = "".join(s["text"] for s in linha["spans"])
                txt = self._decodificar(bruto).strip()
                if not txt:
                    continue
                r = fitz.Rect(linha["bbox"])
                info["linhas"].append((txt, r))
                info["chars"] += len(txt)
                self._classificar(info, i, txt, r, "texto")
        try:
            for d in pag.get_drawings():
                r = d.get("rect")
                if r is None or (r.width <= 0.5 and r.height <= 0.5):
                    continue
                # ignora retângulos de fundo/moldura do tamanho da página
                if r.width > 0.8 * info["W"] and r.height > 0.5 * info["H"]:
                    continue
                info["desenhos"].append(fitz.Rect(r))
        except Exception:
            pass
        return info

    def _classificar(self, info, i, txt, r, fonte):
        """Transforma uma linha de texto em marcador, se for o caso."""
        m = RE_CABECALHO.match(txt)
        if m:
            dig = m.group(2).replace("O", "0").replace("I", "1").replace("l", "1")
            if dig.isdigit():
                chave = ("D" if m.group(1) else "") + str(int(dig))
                if any(it.tipo == "cab" and it.chave == chave and abs(it.rect.y0 - r.y0) < 15
                       for it in info["itens"]):
                    return
                info["itens"].append(Item("cab", r, i, chave=chave, fonte=fonte))
                return
        if RE_RASCUNHO.match(txt):
            info["rascunhos"].append(r)
        if RE_PARADA.match(txt):
            if not any(it.tipo == "parada" and abs(it.rect.y0 - r.y0) < 10 and abs(it.rect.x0 - r.x0) < 30
                       for it in info["itens"]):
                info["itens"].append(Item("parada", r, i, fonte=fonte))
            return
        if RE_SECAO.match(txt):
            info["itens"].append(Item("secao", r, i, fonte=fonte))
            return
        m = RE_REFERENCIA.search(txt)
        if m and fonte == "texto":
            a, sep, b = int(m.group(1)), m.group(2), m.group(3)
            nums = [a]
            if b:
                b = int(b)
                nums = list(range(a, b + 1)) if (sep or "").lower() == "a" and 0 < b - a <= 4 else [a, b]
            info["itens"].append(Item("ref", r, i, nums=[str(n) for n in nums], fonte=fonte))

    # ---------- OCR ----------
    def ocr_paginas(self, indices):
        if not self.ocr:
            return 0
        feitas = 0
        for i in indices:
            if i in self.ocr_feito or not (0 <= i < self.n):
                continue
            self.ocr_feito.add(i)
            for txt, r in self.ocr.linhas(self.doc[i]):
                self._classificar(self.paginas[i], i, txt, r, "ocr")
            feitas += 1
        if feitas:
            self._recalcular()
        return feitas

    # ---------- geometria ----------
    def _recalcular(self):
        self._margens()
        self._layout()

    def _margens(self):
        """Topo e base da área útil (sem logo/código de barras/rodapé)."""
        primeiros = sorted(min(it.rect.y0 for it in p["itens"] if it.tipo == "cab")
                           for p in self.paginas if any(it.tipo == "cab" for it in p["itens"]))
        H = self.paginas[0]["H"] if self.paginas else 842
        self.topo = (primeiros[len(primeiros) // 10] - 8) if primeiros else 0.07 * H
        self.topo = max(self.topo, 0.02 * H)
        # rodapé: elementos que se repetem na mesma altura em >= 60% das páginas
        contagem = defaultdict(set)
        for i, p in enumerate(self.paginas):
            for r in [r for _, r in p["linhas"]] + p["desenhos"] + p["imagens"]:
                if r.y0 > 0.82 * p["H"]:
                    contagem[int(r.y0 // 3)].add(i)
        minimo = max(3, 0.6 * self.n)
        ys = [k * 3 for k, pags in contagem.items() if len(pags) >= minimo]
        self.base = (min(ys) - 3) if ys else 0.94 * H
        # margens laterais a partir do texto da área útil
        x0s, x1s = [], []
        for p in self.paginas:
            for _, r in p["linhas"]:
                if self.topo <= r.y0 and r.y1 <= self.base:
                    x0s.append(r.x0)
                    x1s.append(r.x1)
        W = self.paginas[0]["W"] if self.paginas else 595
        if x0s:
            x0s.sort()
            x1s.sort()
            self.esq = max(0, x0s[len(x0s) // 50] - 6)
            self.dir = min(W, x1s[-1 - len(x1s) // 50] + 6)
        else:
            self.esq, self.dir = 0.05 * W, 0.95 * W

    def _calha(self, p, cab_dir):
        """Posição x da divisão entre colunas na página (ou None)."""
        W = p["W"]
        # 1) linha vertical separadora desenhada
        for r in p["desenhos"]:
            if r.width < 3 and r.height > 150 and 0.35 * W < r.x0 < 0.65 * W:
                return (r.x0 + r.x1) / 2
        # 2) entre o fim do texto da esquerda e o cabeçalho da direita
        if cab_dir:
            xr = min(it.rect.x0 for it in cab_dir)
            esquerda = [r.x1 for _, r in p["linhas"] if r.x1 <= xr + 1 and r.x0 < 0.4 * W]
            xl = max(esquerda) if esquerda else xr - 12
            return (min(xl, xr - 2) + xr) / 2
        return None

    def _cruza(self, p, gx, y0, y1):
        """Há texto/figura atravessando a calha entre y0 e y1?"""
        elementos = [r for _, r in p["linhas"]] + p["imagens"] + \
                    [r for r in p["desenhos"] if r.width > 20 and r.height > 4]
        for r in elementos:
            if r.y1 < y0 + 2 or r.y0 > y1 - 2:
                continue
            if r.x0 < gx - 8 and r.x1 > gx + 8:
                return True
        return False

    def _layout(self):
        """Divide cada página em regiões (1 ou 2 colunas) e encaixa os marcadores."""
        calhas = []
        for p in self.paginas:
            cab_dir = [it for it in p["itens"] if it.tipo == "cab" and it.rect.x0 > 0.4 * p["W"]]
            gx = self._calha(p, cab_dir)
            p["_cab_dir"], p["_gx"] = cab_dir, gx
            if gx and cab_dir:
                calhas.append(gx)
        calha_padrao = sorted(calhas)[len(calhas) // 2] if calhas else None

        self.regioes = []
        for i, p in enumerate(self.paginas):
            W = p["W"]
            gx = p["_gx"] or calha_padrao or W / 2
            if p["_cab_dir"]:
                duas = True
            else:
                tem_esq = any(r.x1 < gx - 4 and self.topo < r.y0 < self.base for _, r in p["linhas"])
                tem_dir = any(r.x0 > gx + 4 and self.topo < r.y0 < self.base for _, r in p["linhas"])
                duas = tem_esq and tem_dir and not self._cruza(p, gx, self.topo, self.base)
            p["duas"], p["gx"] = duas, gx
            if duas:
                regs = [dict(pagina=i, col=0, x0=self.esq, x1=gx - 2, y0=self.topo, y1=self.base),
                        dict(pagina=i, col=1, x0=gx + 2, x1=self.dir, y0=self.topo, y1=self.base)]
            else:
                regs = [dict(pagina=i, col=0, x0=self.esq, x1=self.dir, y0=self.topo, y1=self.base)]
            p["regioes"] = []
            for r in regs:
                r["indice"] = len(self.regioes)
                r["itens"] = []
                self.regioes.append(r)
                p["regioes"].append(r)

        # encaixa os marcadores (ignora os que estão fora da área útil)
        self.itens = []
        for p in self.paginas:
            for it in p["itens"]:
                if it.rect.y1 < self.topo - 2 or it.rect.y0 > self.base:
                    continue
                if p["duas"] and it.rect.x0 >= p["gx"] - 2:
                    reg = p["regioes"][1]
                else:
                    reg = p["regioes"][0]
                it.regiao = reg["indice"]
                reg["itens"].append(it)
        for reg in self.regioes:
            reg["itens"].sort(key=lambda it: it.rect.y0)
            for it in reg["itens"]:
                it.ordem = (reg["indice"], it.rect.y0)
                self.itens.append(it)
        self.itens.sort(key=lambda it: it.ordem)

        # primeira ocorrência de cada cabeçalho (o questionário de percepção, no fim, repete 1..9)
        self.cabecalhos = {}
        for it in self.itens:
            if it.tipo == "cab" and it.chave not in self.cabecalhos:
                self.cabecalhos[it.chave] = it

        # referências válidas: a próxima questão depois do texto é uma das citadas
        self.contextos = defaultdict(list)   # chave -> [Item ref]
        validas = set()
        for k, it in enumerate(self.itens):
            if it.tipo != "ref":
                continue
            prox = next((x for x in self.itens[k + 1:] if x.tipo == "cab"), None)
            if prox and prox.chave in it.nums and prox.pagina - it.pagina <= 1 \
                    and self.cabecalhos.get(prox.chave) is prox:
                validas.add(id(it))
                for n in it.nums:
                    if n in self.cabecalhos and self.cabecalhos[n].ordem > it.ordem:
                        self.contextos[n].append(it)
        # referências inválidas deixam de ser marcadores
        for reg in self.regioes:
            reg["itens"] = [it for it in reg["itens"] if it.tipo != "ref" or id(it) in validas]
        self.itens = [it for it in self.itens if it.tipo != "ref" or id(it) in validas]

    # ---------- garantir que os cabeçalhos necessários existam (OCR) ----------
    def garantir(self, chaves, log):
        faltam = [c for c in chaves if c not in self.cabecalhos]
        if not faltam:
            return
        if not self.ocr:
            log("      %d cabeçalho(s) sem texto legível e OCR indisponível: %s" % (len(faltam), ", ".join(faltam)))
            return
        candidatas = set()
        for c in faltam:
            a, b = self.vizinhos(c)
            ini = self.cabecalhos[a].pagina if a else 0
            fim = self.cabecalhos[b].pagina if b else self.n - 1
            if fim - ini > 14:  # intervalo grande: prioriza páginas sem nenhum cabeçalho
                sem = [i for i in range(ini, fim + 1)
                       if not any(it.tipo == "cab" for it in self.paginas[i]["itens"])]
                candidatas.update(sem or range(ini, fim + 1))
            else:
                candidatas.update(range(ini, fim + 1))
        log("      OCR em %d página(s) para achar: %s" % (len(candidatas), ", ".join(faltam)))
        self.ocr_paginas(sorted(candidatas))

    def vizinhos(self, chave):
        """Cabeçalhos achados imediatamente antes/depois (mesmo tipo: D ou objetiva)."""
        disc = chave.startswith("D")
        n = int(chave.lstrip("D"))
        mesmos = sorted((int(c.lstrip("D")), c) for c in self.cabecalhos if c.startswith("D") == disc)
        antes = [c for v, c in mesmos if v < n]
        depois = [c for v, c in mesmos if v > n]
        return (antes[-1] if antes else None), (depois[0] if depois else None)

    # ---------- recorte ----------
    def _tinta_fundo(self, pagina, rect):
        """y (pt) onde a tinta termina dentro de rect, ou None se vazio."""
        if rect.height < 4 or rect.width < 4:
            return None
        pix = self.doc[pagina].get_pixmap(dpi=60, clip=rect, alpha=False)
        img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        cx = caixa_tinta(img, min_px=2)
        if not cx:
            return None
        return rect.y0 + cx[3] * rect.height / pix.height

    def _largura(self, reg, y0, y1):
        """Retângulo do trecho; numa página de duas colunas, alarga se algo atravessa a calha."""
        p = self.paginas[reg["pagina"]]
        if p["duas"] and reg["col"] == 0 and self._cruza(p, p["gx"], y0, y1):
            return fitz.Rect(self.esq, y0, self.dir, y1)
        return fitz.Rect(reg["x0"], y0, reg["x1"], y1)

    def caminhar(self, inicio, ignorar=()):
        """Segue a ordem de leitura a partir de um marcador até o próximo marcador."""
        segmentos = []
        ri = inicio.regiao
        y = inicio.rect.y0 - 6
        ignorar = {id(inicio)} | {id(x) for x in ignorar}
        primeira = True

        def eh_limite(it, reg):
            if id(it) in ignorar:
                return False
            # na 1ª região, só o que vem depois do início; nas seguintes, tudo a partir do topo
            if primeira and it.rect.y0 <= inicio.rect.y0 + 2:
                return False
            if not primeira and it.rect.y0 < y - 4:
                return False
            # "RASCUNHO"/"ÁREA LIVRE" só encerram se estiverem na margem esquerda da coluna
            if it.tipo == "parada" and it.rect.x0 > reg["x0"] + 35:
                return False
            return True

        for _ in range(MAX_REGIOES):
            reg = self.regioes[ri]
            prox = next((it for it in reg["itens"] if eh_limite(it, reg)), None)
            y_fim = (prox.rect.y0 - 6) if prox else reg["y1"]
            if not primeira:
                p = self.paginas[reg["pagina"]]
                # continuação numa coluna cujo trecho é ocupado por algo de largura total: não é continuação
                if p["duas"] and self._cruza(p, p["gx"], y, y_fim):
                    break
            if y_fim - y > 6:
                segmentos.append((reg["pagina"], self._largura(reg, y, y_fim)))
            if prox:
                break
            # continua na próxima região só se a tinta chega ao fim desta
            fundo = self._tinta_fundo(reg["pagina"], fitz.Rect(reg["x0"], y, reg["x1"], y_fim))
            if fundo is None or fundo < reg["y1"] - FOLGA_FUNDO:
                break
            if ri + 1 >= len(self.regioes):
                break
            prox_reg = self.regioes[ri + 1]
            if prox_reg["pagina"] != reg["pagina"]:
                if prox_reg["pagina"] != reg["pagina"] + 1:
                    break
                # discursiva com "RASCUNHO" na mesma página: acabou aqui
                if any(r.y0 > inicio.rect.y0 for r in self.paginas[reg["pagina"]]["rascunhos"]) \
                        and inicio.pagina == reg["pagina"]:
                    break
            ri += 1
            y = self.regioes[ri]["y0"]
            primeira = False
        return segmentos

    def segmentos_questao(self, chave):
        cab = self.cabecalhos.get(chave)
        if not cab:
            return None
        segs = []
        for ref in self.contextos.get(chave, []):
            segs += self.caminhar(ref, ignorar=[])
        segs += self.caminhar(cab)
        return segs

    def pagina_inteira(self, pagina):
        return [(pagina, fitz.Rect(self.esq, self.topo, self.dir, self.base))]

    def renderizar(self, segmentos, destino_sem_ext, dpi):
        """Salva cada segmento como PNG (aparando margens brancas). Retorna caminhos."""
        arquivos = []
        pad = max(6, int(dpi * 0.07))
        for pagina, rect in segmentos:
            pag = self.doc[pagina]
            rect = rect & pag.rect
            if rect.is_empty or rect.height < 4:
                continue
            pix = pag.get_pixmap(dpi=dpi, clip=rect, alpha=False)
            img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
            img = remover_fiapo_topo(img, dpi)
            cx = caixa_tinta(img)
            if not cx or (cx[3] - cx[1]) < dpi * 10 / 72.0:
                continue  # trecho vazio (ou só um fiapo de linha)
            x0, y0 = max(0, cx[0] - pad), max(0, cx[1] - pad)
            x1, y1 = min(img.width, cx[2] + pad), min(img.height, cx[3] + pad)
            img = img.crop((x0, y0, x1, y1))
            if eh_cinza(img):
                img = img.convert("L")
            caminho = "%s_%d.png" % (destino_sem_ext, len(arquivos) + 1)
            img.save(caminho, optimize=True)
            arquivos.append(caminho)
        return arquivos

    def grade(self, pagina, destino, dpi=110):
        """Imagem da página com grade de coordenadas (pt) para montar ajustes manuais."""
        from PIL import ImageDraw
        pag = self.doc[pagina]
        pix = pag.get_pixmap(dpi=dpi, alpha=False)
        img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        d = ImageDraw.Draw(img)
        k = dpi / 72.0
        for v in range(0, int(pag.rect.width) + 1, 25):
            cor = (220, 0, 0) if v % 100 == 0 else (255, 170, 170)
            d.line([(v * k, 0), (v * k, img.height)], fill=cor, width=1)
            if v % 50 == 0:
                d.text((v * k + 2, 2), str(v), fill=(200, 0, 0))
        for v in range(0, int(pag.rect.height) + 1, 25):
            cor = (0, 0, 220) if v % 100 == 0 else (170, 170, 255)
            d.line([(0, v * k), (img.width, v * k)], fill=cor, width=1)
            if v % 50 == 0:
                d.text((2, v * k + 2), str(v), fill=(0, 0, 200))
        img.save(destino)


# --------------------------------------------------------------------------
# OCR (Tesseract)
# --------------------------------------------------------------------------
class Ocr:
    def __init__(self):
        if pytesseract is None:
            raise RuntimeError("pytesseract não instalado (pip install pytesseract)")
        cmd = os.environ.get("TESSERACT_CMD")
        if not cmd and os.name == "nt":
            for c in (r"C:\Program Files\Tesseract-OCR\tesseract.exe",
                      r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
                      os.path.expandvars(r"%LOCALAPPDATA%\Programs\Tesseract-OCR\tesseract.exe")):
                if os.path.exists(c):
                    cmd = c
                    break
        if cmd:
            pytesseract.pytesseract.tesseract_cmd = cmd
        try:
            idiomas = pytesseract.get_languages(config="")
        except Exception as e:
            raise RuntimeError("Tesseract não encontrado (%s)" % e)
        self.lang = "por" if "por" in idiomas else "eng"
        if self.lang != "por":
            print("   aviso: Tesseract sem o idioma 'por'; usando 'eng' (funciona para os cabeçalhos)")

    def linhas(self, pagina):
        pix = pagina.get_pixmap(dpi=DPI_OCR, colorspace=fitz.csGRAY, alpha=False)
        img = Image.frombytes("L", (pix.width, pix.height), pix.samples)
        dados = pytesseract.image_to_data(img, lang=self.lang, config="--psm 3",
                                          output_type=pytesseract.Output.DICT)
        grupos = defaultdict(list)
        for k, t in enumerate(dados["text"]):
            t = (t or "").strip()
            if t:
                chave = (dados["block_num"][k], dados["par_num"][k], dados["line_num"][k])
                grupos[chave].append((dados["left"][k], dados["top"][k],
                                      dados["width"][k], dados["height"][k], t))
        esc = 72.0 / DPI_OCR
        saida = []
        for palavras in grupos.values():
            palavras.sort()
            txt = " ".join(p[4] for p in palavras)
            txt = re.sub(r"QUEST[ÃAÂÄ][O0](?=\d)", lambda m: m.group(0) + " ", txt)
            x0 = min(p[0] for p in palavras)
            y0 = min(p[1] for p in palavras)
            x1 = max(p[0] + p[2] for p in palavras)
            y1 = max(p[1] + p[3] for p in palavras)
            saida.append((txt, fitz.Rect(x0 * esc, y0 * esc, x1 * esc, y1 * esc)))
        return saida


# --------------------------------------------------------------------------
# Programa principal
# --------------------------------------------------------------------------
def achar_base(arg, pasta_script):
    candidatos = [arg] if arg else [
        os.path.join(pasta_script, "ENADE2026"),
        os.path.join(os.path.dirname(pasta_script), "ENADE2026"),
        os.path.join(os.getcwd(), "ENADE2026"),
    ]
    for c in candidatos:
        if c and os.path.isdir(c):
            return os.path.abspath(c)
    sys.exit("Pasta ENADE2026 não encontrada. Use --base \"caminho\\para\\ENADE2026\".")


def caminho_pdf(base, curso, ano):
    return os.path.join(base, CURSOS[curso]["pasta"], "Provas", "Prova-%d.pdf" % ano)


def url_relativa(destino, origem_dir):
    rel = os.path.relpath(destino, origem_dir).replace(os.sep, "/")
    return "/".join(quote(p) for p in rel.split("/"))


def assinatura(caminho):
    h = hashlib.md5()
    with open(caminho, "rb") as f:
        h.update(f.read(2 ** 20))
    return (os.path.getsize(caminho), h.hexdigest())


def limpar_pasta(pasta):
    """Apaga PNGs antigos (tolerante a falta de permissão)."""
    if not os.path.isdir(pasta):
        return
    for nome in os.listdir(pasta):
        if nome.lower().endswith(".png"):
            try:
                os.remove(os.path.join(pasta, nome))
            except OSError:
                pass


def carregar_ajustes(caminho):
    if not os.path.exists(caminho):
        return {}
    with open(caminho, encoding="utf-8-sig") as f:
        dados = json.load(f)
    ajustes = {}
    for k, v in dados.items():
        if k.startswith("_"):
            continue
        lista = v if isinstance(v, list) else [v]
        ajustes[k.strip()] = lista
    print("Ajustes manuais carregados: %d questão(ões)" % len(ajustes))
    return ajustes


def escrever_js(caminho, temas, questoes):
    os.makedirs(os.path.dirname(caminho), exist_ok=True)
    agora = datetime.datetime.now().strftime("%d/%m/%Y %H:%M")
    with open(caminho, "w", encoding="utf-8", newline="\n") as f:
        f.write("// Gerado automaticamente por preparar_dados.py em %s. Não edite à mão.\n" % agora)
        f.write("window.TEMAS = %s;\n" % json.dumps(temas, ensure_ascii=False, indent=1))
        f.write("window.QUESTOES = %s;\n" % json.dumps(questoes, ensure_ascii=False, indent=1))


def fmt_rect(r):
    return "[%d, %d, %d, %d]" % (round(r.x0), round(r.y0), round(r.x1), round(r.y1))


def processar(args):
    pasta_app = os.path.abspath(args.saida or os.path.dirname(os.path.abspath(__file__)))
    base = achar_base(args.base, pasta_app)
    print("Pasta das provas: %s" % base)
    print("Pasta do app:     %s" % pasta_app)

    # ---- 1. planilhas ----
    temas, questoes = OrderedDict(), []
    for curso, cfg in CURSOS.items():
        caminho = os.path.join(base, cfg["pasta"], cfg["planilha"])
        if not os.path.exists(caminho):
            print("AVISO: planilha não encontrada: %s" % caminho)
            continue
        print("Lendo %s ..." % cfg["planilha"])
        qs, objetos = (ler_planilha_cc if curso == "CC" else ler_planilha_si)(caminho)
        finalizar_temas(qs)
        temas[curso] = [{"num": n, "nome": nome} for n, nome in objetos.items()]
        questoes += qs
        print("   %d questões, %d objetos de conhecimento" % (len(qs), len(objetos)))
    questoes.sort(key=lambda q: (list(CURSOS).index(q["curso"]), q["ano"],
                                 q["numero"].startswith("D"), int(q["numero"].lstrip("D"))))
    for q in questoes:
        pdf = caminho_pdf(base, q["curso"], q["ano"])
        q["pdf"] = url_relativa(pdf, pasta_app) if os.path.exists(pdf) else ""

    destino_js = os.path.join(pasta_app, "dados", "questoes.js")
    # recortes de uma execução anterior (reaproveitados no --so-dados e no que não for refeito)
    anterior = {}
    if os.path.exists(destino_js):
        with open(destino_js, encoding="utf-8") as f:
            m = re.search(r"window\.QUESTOES\s*=\s*(\[.*\]);", f.read(), re.S)
        if m:
            try:
                anterior = {q["id"]: q for q in json.loads(m.group(1))}
            except ValueError:
                anterior = {}

    def reaproveitar(q):
        a = anterior.get(q["id"])
        if a:
            for campo in ("imagens", "pagina", "recorte"):
                q[campo] = a.get(campo, q[campo])

    if args.so_dados:
        for q in questoes:
            reaproveitar(q)
        escrever_js(destino_js, temas, questoes)
        print("OK: %s (%d questões; recortes não refeitos)" % (destino_js, len(questoes)))
        return

    # ---- 2. recortes ----
    ocr = None
    if not args.sem_ocr:
        try:
            ocr = Ocr()
            print("OCR: Tesseract disponível (idioma %s)" % ocr.lang)
        except RuntimeError as e:
            print("OCR desativado: %s" % e)

    ajustes = carregar_ajustes(os.path.join(pasta_app, "ajustes_manuais.json"))
    relatorio_ok, relatorio_atencao, relatorio_falha = [], [], []
    provas_cache = {}
    grupos = OrderedDict()
    for q in questoes:
        if (args.cursos and q["curso"] not in args.cursos) or (args.anos and q["ano"] not in args.anos):
            reaproveitar(q)  # fora do filtro: mantém o recorte anterior
            continue
        grupos.setdefault((q["curso"], q["ano"]), []).append(q)

    def log(msg):
        print(msg)

    for (curso, ano), lista in grupos.items():
        pdf = caminho_pdf(base, curso, ano)
        pasta_img = os.path.join(pasta_app, "img", curso, str(ano))
        os.makedirs(pasta_img, exist_ok=True)
        limpar_pasta(pasta_img)
        print("%s %d: %s" % (curso, ano, os.path.relpath(pdf, base)))
        if not os.path.exists(pdf):
            for q in lista:
                q["recorte"] = "sem_pdf"
                relatorio_falha.append("%-12s PDF não encontrado: %s" % (q["id"], pdf))
            continue
        sig = assinatura(pdf)
        prova = provas_cache.get(sig)
        if prova is None:
            prova = provas_cache[sig] = Prova(pdf, ocr)
        prova.garantir([q["numero"] for q in lista], log)

        for q in lista:
            destino = os.path.join(pasta_img, q["numero"])
            segs, status = None, ""
            if q["id"] in ajustes:
                segs = []
                for aj in ajustes[q["id"]]:
                    pg = int(aj["pagina"]) - 1
                    if aj.get("bbox"):
                        segs.append((pg, fitz.Rect(*aj["bbox"])))
                    else:
                        segs += prova.pagina_inteira(pg)
                status = "manual"
                q["pagina"] = int(ajustes[q["id"]][0]["pagina"])
            else:
                cab = prova.cabecalhos.get(q["numero"])
                if cab:
                    segs = prova.segmentos_questao(q["numero"])
                    status = "ocr" if cab.fonte == "ocr" else "texto"
                    q["pagina"] = cab.pagina + 1
                else:
                    a, b = prova.vizinhos(q["numero"])
                    pa = prova.cabecalhos[a].pagina if a else None
                    pb = prova.cabecalhos[b].pagina if b else None
                    if pa is not None and pb is not None and pb - pa <= 1:
                        segs = []
                        for pg in range(pa, pb + 1):
                            segs += prova.pagina_inteira(pg)
                        status = "pagina_inteira"
                        q["pagina"] = pa + 1
                    else:
                        status = "ausente"
                        q["pagina"] = (pa + 1) if pa is not None else ((pb + 1) if pb is not None else None)
            arquivos = prova.renderizar(segs, destino, args.dpi) if segs else []
            q["imagens"] = [url_relativa(a, pasta_app) for a in arquivos]
            if not arquivos and status != "ausente":
                status = "ausente"
            q["recorte"] = status
            descr = "; ".join("p.%d %s" % (pg + 1, fmt_rect(r)) for pg, r in (segs or []))
            linha = "%-12s %-15s %d img  %s" % (q["id"], status, len(arquivos), descr)
            if status in ("texto", "manual"):
                if len(arquivos) > 2:
                    relatorio_atencao.append(linha + "   <- %d pedaços, confira" % len(arquivos))
                else:
                    relatorio_ok.append(linha)
            elif status == "ocr":
                relatorio_atencao.append(linha + "   <- cabeçalho achado por OCR, confira")
            elif status == "pagina_inteira":
                relatorio_atencao.append(linha + "   <- cabeçalho não achado; salvou a página inteira")
            else:
                relatorio_falha.append("%-12s NÃO ENCONTRADA (página estimada: %s)" % (q["id"], q["pagina"] or "?"))
        n_ok = sum(1 for q in lista if q["recorte"] in ("texto", "manual"))
        print("   %d/%d recortadas pelo texto/ajuste, %d por OCR, %d página inteira, %d sem imagem"
              % (n_ok, len(lista), sum(q["recorte"] == "ocr" for q in lista),
                 sum(q["recorte"] == "pagina_inteira" for q in lista),
                 sum(q["recorte"] == "ausente" for q in lista)))

    escrever_js(destino_js, temas, questoes)

    # ---- 3. relatório ----
    caminho_rel = os.path.join(pasta_app, "relatorio_recorte.txt")
    with open(caminho_rel, "w", encoding="utf-8") as f:
        f.write("Relatório de recorte — %s\n" % datetime.datetime.now().strftime("%d/%m/%Y %H:%M"))
        f.write("Coordenadas em pontos do PDF (1/72 pol), origem no canto superior esquerdo: [x0, y0, x1, y1].\n")
        f.write("Para corrigir uma questão, copie página/bbox para ajustes_manuais.json (veja o README).\n\n")
        f.write("== NÃO ENCONTRADAS (%d) ==\n" % len(relatorio_falha))
        f.write("\n".join(relatorio_falha) + "\n\n")
        f.write("== CONFERIR: OCR, página inteira ou muitos pedaços (%d) ==\n" % len(relatorio_atencao))
        f.write("\n".join(relatorio_atencao) + "\n\n")
        f.write("== OK (%d) ==\n" % len(relatorio_ok))
        f.write("\n".join(relatorio_ok) + "\n")
    total = len(relatorio_ok) + len(relatorio_atencao) + len(relatorio_falha)
    print("\nPronto: %d questões | %d ok | %d para conferir | %d sem imagem"
          % (total, len(relatorio_ok), len(relatorio_atencao), len(relatorio_falha)))
    print("Dados:     %s" % destino_js)
    print("Relatório: %s" % caminho_rel)


def gerar_grade(args):
    pasta_app = os.path.abspath(args.saida or os.path.dirname(os.path.abspath(__file__)))
    base = achar_base(args.base, pasta_app)
    curso, ano, pagina = args.grade[0].upper(), int(args.grade[1]), int(args.grade[2])
    prova = Prova(caminho_pdf(base, curso, ano), None)
    destino = os.path.join(pasta_app, "grade_%s_%d_p%d.png" % (curso, ano, pagina))
    prova.grade(pagina - 1, destino)
    print("Grade salva em %s (linhas a cada 25 pt; números a cada 50 pt)" % destino)


def main():
    ap = argparse.ArgumentParser(description="Gera dados/questoes.js e os recortes das questões do ENADE.")
    ap.add_argument("--base", help="pasta ENADE2026 (padrão: procura ao lado/acima do script)")
    ap.add_argument("--saida", help="pasta do app (padrão: a pasta deste script)")
    ap.add_argument("--dpi", type=int, default=DPI_PADRAO, help="resolução dos PNGs (padrão %d)" % DPI_PADRAO)
    ap.add_argument("--cursos", nargs="*", type=str.upper, choices=list(CURSOS), help="só estes cursos")
    ap.add_argument("--anos", nargs="*", type=int, help="só estes anos")
    ap.add_argument("--so-dados", action="store_true", help="só regenera dados/questoes.js")
    ap.add_argument("--sem-ocr", action="store_true", help="não usar Tesseract")
    ap.add_argument("--grade", nargs=3, metavar=("CURSO", "ANO", "PAGINA"),
                    help="gera a imagem de uma página com grade de coordenadas")
    args = ap.parse_args()
    if args.grade:
        gerar_grade(args)
    else:
        processar(args)


if __name__ == "__main__":
    main()
