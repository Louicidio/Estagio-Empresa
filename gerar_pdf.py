"""
Gera um PDF (nine-box + tabela de dados + PDI) para download e compartilhamento.

Somente LEITURA: recebe nome/token, os registros dos ciclos e o texto do PDI, e devolve
os bytes do PDF. Nada e enviado a lugar nenhum.

Usa fpdf2 e a fonte DejaVu (Unicode) para acentos e simbolos.
"""

from __future__ import annotations

import math
import re
from pathlib import Path

from fpdf import FPDF

FONTE = Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf")
FONTE_B = Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf")
FONTE_I = Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Oblique.ttf")
FONTE_BI = Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-BoldOblique.ttf")

INK = (36, 42, 50)
SUAVE = (104, 116, 128)
BORDA = (206, 214, 221)
CELULA = (246, 248, 250)
CORES_CICLO = [
    (14, 124, 138),
    (124, 77, 168),
    (196, 86, 54),
    (39, 125, 90),
    (150, 110, 20),
]

CELULAS = [
    ("Contribuição", "Insuficiente"),
    ("Baixa", "Contribuição"),
    ("Média", "Contribuição"),
    ("Média Alta", "Contribuição"),
    ("Alta", "Contribuição"),
]

MARGEM = 16.0
LARGURA_UTIL = 210.0 - 2 * MARGEM


def _ano(registro: dict) -> str:
    achado = re.search(r"(\d{4})", str(registro.get("ciclo_nome") or ""))
    return achado.group(1) if achado else str(registro.get("id_ciclo"))


def _nome_celula(v: int, h: int) -> str:
    nivel = (3 - v) + (h - 1)
    return " ".join(CELULAS[nivel]) if 0 <= nivel < len(CELULAS) else ""


def _pontos(registros: list[dict]) -> list[dict]:
    pontos = []
    for r in registros:
        nb = r.get("nine_box") or {}
        v, h = nb.get("eixo_vertical"), nb.get("eixo_horizontal")
        if not isinstance(v, int) or not isinstance(h, int) or not (1 <= v <= 3 and 1 <= h <= 3):
            continue
        pontos.append({
            "v": v,
            "h": h,
            "ano": _ano(r),
            "posicao": nb.get("posicao_inicial") or _nome_celula(v, h),
            "cor": CORES_CICLO[len(pontos) % len(CORES_CICLO)],
            "resultado": r.get("resultado") or {},
        })
    return pontos


def _desenhar_matriz(pdf: FPDF, x: float, y: float, lado: float, pontos: list[dict]) -> None:
    cel = lado / 3
    pdf.set_font("DejaVu", "", 7)
    for v in (1, 2, 3):
        for h in (1, 2, 3):
            cx, cy = x + (h - 1) * cel, y + (v - 1) * cel
            pdf.set_fill_color(*CELULA)
            pdf.set_draw_color(*BORDA)
            pdf.rect(cx, cy, cel, cel, style="DF")
            linhas = CELULAS[(3 - v) + (h - 1)]
            pdf.set_font("DejaVu", "", 6.5)
            pdf.set_text_color(*SUAVE)
            pdf.set_xy(cx, cy + 1.0)
            pdf.cell(cel, 3.4, linhas[0], align="C")
            pdf.set_xy(cx, cy + 4.4)
            pdf.cell(cel, 3.4, linhas[1], align="C")

    grupos: dict[tuple, list] = {}
    for p in pontos:
        grupos.setdefault((p["v"], p["h"]), []).append(p)

    raio = cel * 0.13
    for p in pontos:
        grupo = grupos[(p["v"], p["h"])]
        ccx = x + (p["h"] - 0.5) * cel
        ccy = y + (p["v"] - 0.5) * cel + cel * 0.14
        if len(grupo) == 1:
            px, py = ccx, ccy
        else:
            i = grupo.index(p)
            ang = -math.pi / 2 + (2 * math.pi * i) / len(grupo)
            px = ccx + math.cos(ang) * cel * 0.20
            py = ccy + math.sin(ang) * cel * 0.20
        # fpdf2 (>=2.8.1) recebe o CENTRO em circle(x, y, r).
        # Fundo claro com anel na cor do ciclo: o ano em preto fica legivel na impressao.
        pdf.set_fill_color(*(int(0.18 * c + 0.82 * 255) for c in p["cor"]))
        pdf.set_draw_color(*p["cor"])
        pdf.set_line_width(0.45)
        pdf.circle(px, py, raio, style="DF")
        pdf.set_line_width(0.2)
        pdf.set_font("DejaVu", "B", 8)
        pdf.set_text_color(0, 0, 0)
        pdf.text(px - pdf.get_string_width(p["ano"]) / 2, py + 1.0, p["ano"])
    pdf.set_font("DejaVu", "", 8)


def _legenda(pdf: FPDF, x: float, y: float, larg: float, pontos: list[dict]) -> float:
    for p in pontos:
        pdf.set_fill_color(*p["cor"])
        pdf.circle(x + 1.6, y + 1.3, 1.6, style="F")
        pdf.set_font("DejaVu", "", 9)
        pdf.set_text_color(*INK)
        pdf.set_xy(x + 4.6, y)
        pdf.multi_cell(larg - 4.6, 4.4, f"{p['ano']} · {p['posicao']}", new_x="LMARGIN", new_y="NEXT")
        y = pdf.get_y() + 1.6
    return y


def _num(v) -> str:
    if v is None:
        return "não informado"
    try:
        return f"{float(v):.1f}"
    except (TypeError, ValueError):
        return str(v)


def _tabela(pdf: FPDF, x: float, y: float, larg: float, pontos: list[dict]) -> float:
    cols = [("Ciclo", 24), ("Nota vert.", 28), ("Nota hor.", 28), ("% final", 24),
            ("Nine-box", larg - 104)]
    altura = 7.0
    pdf.set_font("DejaVu", "B", 9)
    pdf.set_fill_color(238, 242, 245)
    pdf.set_draw_color(*BORDA)
    pdf.set_text_color(*INK)
    pdf.set_xy(x, y)
    for titulo, w in cols:
        pdf.cell(w, altura, titulo, border=1, fill=True, align="C")
    y += altura

    pdf.set_font("DejaVu", "", 9)
    for p in pontos:
        r = p["resultado"]
        vals = [p["ano"], _num(r.get("nota_vertical")), _num(r.get("nota_horizontal")),
                _num(r.get("percentual_final")), p["posicao"]]
        pdf.set_xy(x, y)
        for i, ((_, w), val) in enumerate(zip(cols, vals)):
            pdf.cell(w, altura, val, border=1, align="L" if i == len(cols) - 1 else "C")
        y += altura
    return y


def _escrever_markdown(pdf: FPDF, texto: str) -> None:
    for linha in texto.splitlines():
        l = linha.rstrip()
        if not l.strip():
            pdf.ln(2.5)
            continue
        titulo = re.match(r"^(#{1,6})\s+(.*)$", l)
        if titulo:
            tamanho = {1: 15, 2: 13, 3: 11.5}.get(len(titulo.group(1)), 11)
            pdf.ln(2.5)
            pdf.set_font("DejaVu", "B", tamanho)
            pdf.set_text_color(*INK)
            pdf.multi_cell(0, tamanho * 0.55, titulo.group(2), markdown=True,
                           new_x="LMARGIN", new_y="NEXT")
            pdf.ln(0.8)
            continue
        pdf.set_font("DejaVu", "", 11)
        pdf.set_text_color(*INK)
        if re.match(r"^\s*[-*]\s+", l):
            pdf.set_x(MARGEM + 4)
            pdf.multi_cell(0, 5.5, "• " + re.sub(r"^\s*[-*]\s+", "", l), markdown=True,
                           new_x="LMARGIN", new_y="NEXT")
        else:
            pdf.multi_cell(0, 5.5, l.strip(), markdown=True, new_x="LMARGIN", new_y="NEXT")


def gerar_pdf(nome: str, token: str, registros: list[dict], texto_pdi: str, meta: str = "") -> bytes:
    pontos = _pontos(registros)

    pdf = FPDF(orientation="P", unit="mm", format="A4")
    pdf.set_auto_page_break(auto=True, margin=MARGEM)
    pdf.add_font("DejaVu", "", str(FONTE))
    pdf.add_font("DejaVu", "B", str(FONTE_B))
    if FONTE_I.exists():
        pdf.add_font("DejaVu", "I", str(FONTE_I))
    if FONTE_BI.exists():
        pdf.add_font("DejaVu", "BI", str(FONTE_BI))
    pdf.set_title("PDI - " + (nome or token))
    pdf.add_page()

    pdf.set_font("DejaVu", "B", 18)
    pdf.set_text_color(*INK)
    pdf.cell(0, 9, "Plano de Desenvolvimento Individual", new_x="LMARGIN", new_y="NEXT")

    pdf.set_font("DejaVu", "", 11)
    pdf.set_text_color(*SUAVE)
    cabecalho = nome or token
    if nome and token:
        cabecalho += f"   ·   {token}"
    pdf.cell(0, 6, cabecalho, new_x="LMARGIN", new_y="NEXT")
    if meta:
        pdf.set_font("DejaVu", "", 9)
        pdf.cell(0, 5, meta, new_x="LMARGIN", new_y="NEXT")
    pdf.ln(3)

    pdf.set_font("DejaVu", "B", 13)
    pdf.set_text_color(*INK)
    pdf.cell(0, 7, "Nine-box", new_x="LMARGIN", new_y="NEXT")

    if not pontos:
        pdf.set_font("DejaVu", "", 11)
        pdf.set_text_color(*SUAVE)
        pdf.multi_cell(0, 6, "Sem nine-box registrado para os ciclos disponíveis.",
                       new_x="LMARGIN", new_y="NEXT")
    else:
        topo = pdf.get_y() + 1
        lado = 100.0
        _desenhar_matriz(pdf, MARGEM, topo, lado, pontos)
        _legenda(pdf, MARGEM + lado + 8, topo + 4, LARGURA_UTIL - lado - 8, pontos)
        pdf.set_xy(MARGEM, topo + lado + 2)
        pdf.set_font("DejaVu", "", 8)
        pdf.set_text_color(*SUAVE)
        pdf.multi_cell(0, 4.5, "Eixo vertical: Comportamentos (maior em cima)  ·  "
                               "Eixo horizontal: Entregas (maior à direita).",
                       new_x="LMARGIN", new_y="NEXT")
        pdf.ln(3)

        pdf.set_font("DejaVu", "B", 13)
        pdf.set_text_color(*INK)
        pdf.cell(0, 7, "Dados das avaliações", new_x="LMARGIN", new_y="NEXT")
        y = _tabela(pdf, MARGEM, pdf.get_y() + 1, LARGURA_UTIL, pontos)
        pdf.set_xy(MARGEM, y)

    pdf.add_page()
    pdf.set_font("DejaVu", "B", 15)
    pdf.set_text_color(*INK)
    pdf.cell(0, 8, "PDI", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(1)
    _escrever_markdown(pdf, texto_pdi)

    return bytes(pdf.output())
