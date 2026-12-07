"""
Auditoria de qualidade dos dados de avaliacao de desempenho.

Uso:
    .venv/bin/python dados.py

Planilha de entrada: usa entrada/avaliacao.xlsx quando presente (base real, fora do
versionamento); caso contrario, entrada/avaliacao_exemplo.xlsx (dados ficticios).

Principios deste script:
  - Somente LEITURA. A planilha original nunca e alterada.
  - Valores lidos CRUS (sem o pandas converter 'NaN'/'NA' em nulo), para que o
    placeholder textual apareca e possa ser contado.
  - Linhas sem nota (vazio ou placeholder) sao EXCLUIDAS das analises de notas,
    e a quantidade excluida e sempre reportada.
  - Nao imprime nomes, e-mails, matriculas nem conteudo de comentarios.
"""

from __future__ import annotations

import datetime as dt
import re
from collections import defaultdict
from pathlib import Path

import numpy as np
import pandas as pd
from openpyxl import load_workbook

RAIZ = Path(__file__).resolve().parent
PLANILHA_REAL = RAIZ / "entrada" / "avaliacao.xlsx"
PLANILHA_EXEMPLO = RAIZ / "entrada" / "avaliacao_exemplo.xlsx"
PLANILHA = PLANILHA_REAL if PLANILHA_REAL.exists() else PLANILHA_EXEMPLO

COLUNAS_PII = {
    "colaborador_nome", "colaborador_email", "colaborador_matricula", "nome_lider_atual",
    "colaborador_avaliado_nome", "colaborador_avaliador_nome", "observacoes", "informacoes_pdi",
}
COLUNAS_TEXTO_LIVRE = {"observacoes", "informacoes_pdi"}

TOKENS_NA = {
    "nan", "na", "n/a", "#n/a", "null", "none", "<na>", "n/a n/a", "#na",
    "-", "--", "nao informado", "não informado", "sem informacao", "sem informação",
    "#error!", "#value!", "#ref!", "#div/0!", "#name?", "s/i",
}

MAX_EXEMPLOS = 20
LIMITE_ESCALA = 1_000.0

CHAVES = {
    "ciclo": ["id"],
    "ciclo_colaborador": ["id_ciclo", "id_colaborador"],
    "ciclo_colaborador_avaliacao": ["id_ciclo", "id_colaborador_avaliado", "id_colaborador_avaliador"],
    "ciclo_colaborador_competencia": ["id_ciclo", "id_colaborador", "id_ciclo_competencia"],
    "ciclo_colaborador_nine_box": ["id_ciclo", "id_ciclo_colaborador"],
}


def secao(titulo: str) -> None:
    print(f"\n{'=' * 78}\n{titulo}\n{'=' * 78}")


def sub(titulo: str) -> None:
    print(f"\n-- {titulo}")


def e_pii(coluna: str) -> bool:
    return str(coluna) in COLUNAS_PII


def e_id(coluna: str) -> bool:
    c = str(coluna).lower()
    return c == "id" or c.startswith("id_") or c.endswith("_id")


def _texto(s: pd.Series) -> pd.Series:
    return s.astype("string").fillna("").str.strip().str.lower()


def presente(s: pd.Series) -> pd.Series:
    txt = _texto(s)
    return txt.ne("") & ~txt.isin(TOKENS_NA)


def placeholder(s: pd.Series) -> pd.Series:
    return _texto(s).isin(TOKENS_NA)


def carregar() -> dict[str, pd.DataFrame]:
    return pd.read_excel(
        PLANILHA, sheet_name=None, dtype=object, keep_default_na=False, na_values=[],
    )


def numerica(df: pd.DataFrame, coluna: str) -> pd.Series:
    return pd.to_numeric(df[coluna], errors="coerce")


def inventario(abas: dict[str, pd.DataFrame]) -> None:
    secao("1. INVENTARIO DAS ABAS")
    print(f"  arquivo: {PLANILHA.name}  ({PLANILHA.stat().st_size / 1024:.0f} KB)")
    for nome, df in abas.items():
        print(f"  {nome:<34}{len(df):>7} linhas x {df.shape[1]:>3} colunas")


def perfil_colunas(abas: dict[str, pd.DataFrame]) -> None:
    secao("2. PERFIL DAS COLUNAS (dados brutos, sem exclusoes)")
    print("  'ausente' = vazio ou placeholder textual (ex.: 'NaN').")
    for nome, df in abas.items():
        sub(f"{nome}  ({len(df)} linhas)")
        print(f"    {'coluna':<36}{'preench':>8}{'ausente':>8}{'unicos':>8}   tipo")
        for col in df.columns:
            s = df[col]
            ok = presente(s)
            preench = int(ok.sum())
            unicos = int(s[ok].nunique())
            frac_num = float(numerica(df, col)[ok].notna().sum()) / max(preench, 1)
            if preench == 0:
                tipo = "vazia"
            elif frac_num > 0.95:
                tipo = "numerica"
            else:
                tipo = "texto"
            marca = " [PII]" if e_pii(col) else ""
            print(f"    {col:<36}{preench:>8}{len(df) - preench:>8}{unicos:>8}   {tipo}{marca}")
            if e_pii(col):
                if col in COLUNAS_TEXTO_LIVRE:
                    tam = s[ok].astype(str).str.len()
                    if not tam.empty:
                        print(f"        {'tamanho do texto:':<34}"
                              f"min={tam.min()} mediana={int(tam.median())} max={tam.max()}")
            elif 0 < unicos <= MAX_EXEMPLOS:
                print(f"        {'valores:':<34}{sorted(s[ok].unique().tolist(), key=str)}")


def separar_sem_nota(abas: dict[str, pd.DataFrame]) -> tuple[pd.DataFrame, pd.DataFrame]:
    cc = abas["ciclo_colaborador"]
    ok = presente(cc["nota_vertical_final"]) & presente(cc["nota_horizontal_final"])
    return cc[ok].copy(), cc[~ok].copy()


def relatar_linhas_excluidas(abas: dict[str, pd.DataFrame], excluidas: pd.DataFrame) -> None:
    secao("3. LINHAS SEM AVALIACAO (EXCLUIDAS DAS ANALISES DE NOTA)")
    cc = abas["ciclo_colaborador"]
    print(f"  linhas excluidas           : {len(excluidas)} de {len(cc)}")
    print(f"  ... com placeholder 'NaN'  : "
          f"{int(placeholder(excluidas['nota_vertical_final']).sum())}")
    print(f"  ... com celula vazia       : "
          f"{int((~presente(excluidas['nota_vertical_final'])
                   & ~placeholder(excluidas['nota_vertical_final'])).sum())}")
    print(f"  distribuicao por ciclo     : {excluidas['id_ciclo'].astype(str).value_counts().to_dict()}")
    print(f"  distribuicao por status    : {excluidas['colaborador_status_atual'].value_counts().to_dict()}")
    status_i = int((cc["colaborador_status_atual"].astype(str) == "I").sum())
    com_nota = int((presente(cc["nota_vertical_final"])
                    & (cc["colaborador_status_atual"].astype(str) == "I")).sum())
    print(f"\n  ATENCAO: existem {status_i} linhas com status 'I' e {com_nota} delas POSSUEM nota.")
    print("  Logo, o status sozinho NAO explica a ausencia de nota: a exclusao deve ser")
    print("  pela nota ausente, nao pelo status. Confirme a causa com o RH.")


def chaves_e_duplicidades(abas: dict[str, pd.DataFrame]) -> None:
    secao("4. CHAVES CANDIDATAS E DUPLICIDADES")
    for nome, chave in CHAVES.items():
        df = abas[nome]
        if [c for c in chave if c not in df.columns]:
            print(f"  {nome}: colunas ausentes")
            continue
        print(f"  {nome:<34} chave={chave}  linhas={len(df):>6}  "
              f"duplicadas={int(df.duplicated(subset=chave).sum())}")


def integridade(abas: dict[str, pd.DataFrame]) -> None:
    secao("5. INTEGRIDADE REFERENCIAL ENTRE ABAS")
    cc = abas["ciclo_colaborador"]
    ids_vinculo = set(cc["id"].tolist())
    ids_colab = set(cc["id_colaborador"].tolist())

    nb = abas["ciclo_colaborador_nine_box"]
    print(f"  nine_box.id_ciclo_colaborador orfaos de ciclo_colaborador.id: "
          f"{len(set(nb['id_ciclo_colaborador'].tolist()) - ids_vinculo)}")

    av = abas["ciclo_colaborador_avaliacao"]
    for campo in ("id_colaborador_avaliado", "id_colaborador_avaliador"):
        print(f"  avaliacao.{campo:<32} distintos={av[campo].nunique():>5}  "
              f"orfaos={len(set(av[campo].tolist()) - ids_colab)}")

    cp = abas["ciclo_colaborador_competencia"]
    print(f"  competencia.id_colaborador orfaos: "
          f"{len(set(cp['id_colaborador'].tolist()) - ids_colab)}")
    print(f"  ciclo_colaborador sem nine_box correspondente: "
          f"{len(ids_vinculo - set(nb['id_ciclo_colaborador'].tolist()))}")


def faixas_numericas(abas: dict[str, pd.DataFrame]) -> None:
    secao("6. FAIXAS NUMERICAS (somente linhas com nota; identificadores fora)")
    for nome, df in abas.items():
        linhas = []
        for col in df.columns:
            if e_pii(col) or e_id(col):
                continue
            s = numerica(df, col).dropna()
            if len(s) < max(1, 0.05 * len(df)):
                continue
            linhas.append((col, len(s), int((s == 0).sum()),
                           float(s.min()), float(s.max()),
                           int((s > LIMITE_ESCALA).sum())))
        if not linhas:
            continue
        sub(nome)
        print(f"    {'coluna':<32}{'n':>7}{'zeros':>7}{'min':>11}{'max':>11}{'suspeitos>1e3':>15}")
        for col, n, zeros, vmin, vmax, susp in linhas:
            print(f"    {col:<32}{n:>7}{zeros:>7}{vmin:>11.4g}{vmax:>11.4g}{susp:>15}")


def anomalia_de_escala(abas: dict[str, pd.DataFrame]) -> None:
    secao("7. ANOMALIA DE ESCALA (valores multiplicados por 10^14)")
    cc = abas["ciclo_colaborador"]
    nv = numerica(cc, "nota_vertical_final")
    pv = numerica(cc, "percentual_vertical")
    infladas = (pv > LIMITE_ESCALA).fillna(False)
    esperado = (nv * 20 * 1e14)[infladas]
    bate = np.isclose(pv[infladas].astype(float), esperado.astype(float), rtol=1e-12)
    print(f"  percentual_vertical > 1e3          : {int(infladas.sum())}")
    print(f"  desses, = nota_vertical*20*10^14   : {int(bate.sum())} "
          f"({int(bate.sum()) / max(int(infladas.sum()), 1) * 100:.1f}%)")
    ok = (pv <= 100) & pv.notna() & nv.notna()
    print(f"  percentual_vertical = nota_vertical*20 (0..100): "
          f"{int(np.isclose(pv[ok].astype(float), (nv[ok] * 20).astype(float)).sum())} de {int(ok.sum())}")
    cp = abas["ciclo_colaborador_competencia"]
    for col in ("nota_avaliacao", "nota_final"):
        s = numerica(cp, col)
        print(f"  competencia.{col}: {int((s > LIMITE_ESCALA).sum())} valores > 1e3 de {int(s.notna().sum())}")


def tipos_brutos() -> dict[str, dict]:
    secao("8. ARMAZENAMENTO DAS CELULAS (numero vs texto) - via openpyxl")
    print("  Se 'numero' coincidir com os suspeitos>1e3 da secao 6, a corrupcao e do export.")
    wb = load_workbook(PLANILHA, read_only=True, data_only=True)
    resultado: dict[str, dict] = {}
    for ws in wb.worksheets:
        cabecalho: list = []
        info: dict = defaultdict(lambda: {"n": 0, "s": 0, "d": 0, "n_susp": 0})
        for i, linha in enumerate(ws.iter_rows()):
            if i == 0:
                cabecalho = [c.value for c in linha]
                continue
            for j, celula in enumerate(linha):
                if celula.value is None:
                    continue
                nome = cabecalho[j] if j < len(cabecalho) else j
                if celula.data_type == "n":
                    info[nome]["n"] += 1
                    if isinstance(celula.value, (int, float)) and celula.value > LIMITE_ESCALA:
                        info[nome]["n_susp"] += 1
                elif celula.data_type == "d":
                    info[nome]["d"] += 1
                elif celula.data_type in ("s", "str", "inlineStr"):
                    info[nome]["s"] += 1
        resultado[ws.title] = dict(info)
        mistos = {k: v for k, v in info.items() if v["n"] and v["s"]}
        if mistos:
            sub(ws.title)
            for k, v in mistos.items():
                print(f"    {k:<32} numero={v['n']:>5} (suspeitos={v['n_susp']:>5})  texto={v['s']:>5}")
    wb.close()
    return resultado


def rotulo_bruto(brutos: dict[str, dict], nome: str, col: str) -> str:
    info = brutos.get(nome, {}).get(col)
    if not info:
        return "?"
    partes = []
    for chave, rotulo in (("d", "data nativa"), ("n", "numero"), ("s", "texto")):
        if info.get(chave):
            partes.append(f"{rotulo}={info[chave]}")
    return "misto (" + ", ".join(partes) + ")" if len(partes) > 1 else partes[0].split("=")[0]


def placeholders(abas: dict[str, pd.DataFrame]) -> None:
    secao("9. PLACEHOLDERS DE AUSENCIA DISFARCADOS DE VALOR")
    achados = defaultdict(int)
    for nome, df in abas.items():
        for col in df.columns:
            s = df[col]
            for valor, n in _texto(s[placeholder(s)]).value_counts().items():
                achados[(nome, col, str(valor))] += int(n)
    if not achados:
        print("  nenhum encontrado")
    for (nome, col, valor), n in sorted(achados.items(), key=lambda x: -x[1]):
        print(f"    {nome}.{col:<34} {valor!r:<12} -> {n} celulas")


def formatos_de_data(abas: dict[str, pd.DataFrame], brutos: dict[str, dict]) -> None:
    secao("10. FORMATOS DE DATA")
    iso = re.compile(r"^\d{4}-\d{2}-\d{2}")
    com_fuso = re.compile(r"[-+]\d{4}$")
    for nome, df in abas.items():
        for col in df.columns:
            if "data" not in str(col).lower():
                continue
            s = df[col]
            ok = presente(s)
            if not ok.any():
                continue
            valores = s[ok]
            primeiro = valores.iloc[0]
            if isinstance(primeiro, (dt.datetime, dt.date, pd.Timestamp)):
                tipo = "data (objeto datetime)"
            elif pd.api.types.is_datetime64_any_dtype(valores):
                tipo = "datetime64"
            else:
                tipo = "texto"
            txt = valores.astype(str)
            print(f"  {nome}.{col}")
            print(f"      bruto no arquivo    : {rotulo_bruto(brutos, nome, str(col))}")
            print(f"      tipo apos a leitura : {tipo}")
            print(f"      formato ISO         : {int(txt.str.match(iso).sum())} de {int(ok.sum())}")
            print(f"      com fuso -0300      : {int(txt.str.contains(com_fuso, regex=True).sum())}")


def cobertura_por_ciclo(abas: dict[str, pd.DataFrame]) -> None:
    secao("11. COBERTURA POR CICLO")
    mapa = dict(zip(abas["ciclo"]["id"].astype(str), abas["ciclo"]["nome"].astype(str)))
    for nome in ("ciclo_colaborador", "ciclo_colaborador_nine_box",
                 "ciclo_colaborador_competencia", "ciclo_colaborador_avaliacao"):
        print(f"  {nome}:")
        cont = abas[nome]["id_ciclo"].astype(str).value_counts()
        for cid in sorted(cont.index, key=float):
            print(f"      ciclo {cid:<5} {mapa.get(cid, '?'):<48}{cont[cid]:>6}")


def competencias_por_ciclo(abas: dict[str, pd.DataFrame]) -> None:
    secao("12. CATALOGO DE COMPETENCIAS POR CICLO")
    cp = abas["ciclo_colaborador_competencia"]
    for cid, grupo in cp.groupby("id_ciclo", sort=False):
        itens = (grupo.groupby(["id_ciclo_competencia", "nome_ciclo_competencia"], sort=False)
                 .size().reset_index(name="n"))
        itens = itens.sort_values("id_ciclo_competencia", key=lambda s: s.astype(float))
        print(f"  ciclo {cid}: {len(itens)} competencias")
        for _, r in itens.iterrows():
            print(f"      id={r['id_ciclo_competencia']:<8} n={r['n']:<5} {r['nome_ciclo_competencia']!r}")


def resumo(abas: dict[str, pd.DataFrame], excluidas: pd.DataFrame) -> None:
    secao("13. RESUMO PARA TRIAGEM")
    cc = abas["ciclo_colaborador"]
    nb = abas["ciclo_colaborador_nine_box"]
    print(f"  colaboradores distintos:        {cc['id_colaborador'].nunique()}")
    print(f"  ciclos distintos:               {cc['id_ciclo'].nunique()}")
    print(f"  vinculos colaborador x ciclo:   {len(cc)}")
    print(f"  linhas sem avaliacao:           {len(excluidas)} (excluidas das notas)")
    print(f"  email ausente:                  "
          f"{int((~presente(cc['colaborador_email'])).sum())} de {len(cc)}")
    print(f"  nine_box com informacoes_pdi:   "
          f"{int(presente(nb['informacoes_pdi']).sum())} de {len(nb)}")
    print(f"  nota_final consolidada ausente: "
          f"{int((~presente(cc['nota_final'])).sum())} de {len(cc)}")


def main() -> None:
    abas = carregar()
    validas, excluidas = separar_sem_nota(abas)
    abas_validas = dict(abas, ciclo_colaborador=validas)

    inventario(abas)
    perfil_colunas(abas)
    relatar_linhas_excluidas(abas, excluidas)
    chaves_e_duplicidades(abas)
    integridade(abas)
    faixas_numericas(abas_validas)
    anomalia_de_escala(abas_validas)
    brutos = tipos_brutos()
    placeholders(abas)
    formatos_de_data(abas, brutos)
    cobertura_por_ciclo(abas)
    competencias_por_ciclo(abas)
    resumo(abas, excluidas)


if __name__ == "__main__":
    main()
