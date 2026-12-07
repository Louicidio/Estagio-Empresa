"""
Builder do payload de prompt para geracao de PDI (ciclos 27, 158, 232).

Somente LEITURA da planilha. Gera:
  saida/payload_pdi.jsonl               1 registro por colaborador x ciclo
  saida/_pseudonimos.csv                mapa token -> id_vinculo (local, nao vai no payload)
  exemplos/exemplo_prompt.txt           1 prompt renderizado a partir de prompt_pdi.md
  exemplos/exemplo_prompt_evolucao.txt  1 prompt consolidado a partir de prompt_pdi_evolucao.md

Tambem expoe montar_consolidado(), que junta os ciclos de um colaborador e calcula a
evolucao (series, delta_total, variacao) usada pelo PDI consolidado (gerar_pdi.py).

Nada e enviado a nenhum modelo: o payload e montado e salvo localmente.
PII (nome, e-mail, matricula, nome do lider) nunca entra no payload.

Uso:
    .venv/bin/python preparar_prompt.py
"""

from __future__ import annotations

import datetime as dt
import json
import re
import unicodedata
from pathlib import Path

import pandas as pd

from dados import TOKENS_NA, carregar, numerica, placeholder, presente

OFICIAIS_PERCENTUAL = (
    "percentual_vertical", "percentual_horizontal", "percentual_final",
    "percentual_final_derivado",
)

RAIZ = Path(__file__).resolve().parent
TEMPLATE = RAIZ / "prompt_pdi.md"
TEMPLATE_EVOLUCAO = RAIZ / "prompt_pdi_evolucao.md"
SAIDA = RAIZ / "saida" / "payload_pdi.jsonl"
MAPA = RAIZ / "saida" / "_pseudonimos.csv"
NOMES = RAIZ / "saida" / "_nomes.csv"
EXEMPLO = RAIZ / "exemplos" / "exemplo_prompt.txt"
EXEMPLO_EVOLUCAO = RAIZ / "exemplos" / "exemplo_prompt_evolucao.txt"

# Limiar de "estavel" na escala de cada metrica (notas 0..5, percentuais 0..100).
LIMIARES = {
    "nota_vertical": 0.1,
    "nota_horizontal": 0.1,
    "percentual_final": 2.0,
}

CICLOS = [27, 158, 232]

LIMITE_ESCALA = 1_000.0
FATOR_ESCALA = 1e14
MAX_PERCENTUAL = 100.0
MAX_NOTA = 5.0

COLUNAS = [
    ("nota_vertical", "nota_vertical_final", MAX_NOTA),
    ("nota_horizontal", "nota_horizontal_final", MAX_NOTA),
    ("percentual_vertical", "percentual_vertical", MAX_PERCENTUAL),
    ("percentual_horizontal", "percentual_horizontal", MAX_PERCENTUAL),
    ("percentual_final", "percentual_final", MAX_PERCENTUAL),
]

EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")

TEMPLATE_PADRAO = """Você é um analista de RH. Com base APENAS nos dados de avaliação de
desempenho abaixo (ciclo, notas, nine-box, competências), escreva um PDI em português do
Brasil para este colaborador.

Regras:
- Não invente dados, competências, cargos nem metas que não estejam no JSON.
- Se um campo estiver ausente, escreva "não informado" em vez de preencher.
- Estruture em: 1) Pontos fortes  2) Pontos a desenvolver  3) Ações práticas de
  desenvolvimento  4) Prazo sugerido.
- Tom de coaching, objetivo, sem julgamento de valor sobre a pessoa.
- Cite as competências pelos nomes exatos recebidos.
- Campos terminados em "_bruto" são valores crus da exportação (bug de escala); ignore-os
  e use apenas o campo equivalente sem esse sufixo.

DADOS:
{json_do_registro}
"""

TEMPLATE_EVOLUCAO_PADRAO = """Você é um analista de RH. Abaixo estão as avaliações de
desempenho do MESMO colaborador em vários ciclos, mais uma seção "evolucao" já com as séries
e variações calculadas entre eles. Escreva UM PDI em português do Brasil que resuma a
trajetória e a possível melhora ao longo das avaliações.

Regras:
- Use APENAS os dados do JSON. Não invente dados, competências, cargos nem metas.
- A seção "evolucao" já traz os cálculos: NÃO recalcule. "serie" mapeia id_ciclo -> valor;
  "delta_total" é a diferença do primeiro para o último ciclo; "variacao" é "melhora",
  "piora" ou "estavel". Apenas interprete e narre esses valores.
- Se um campo ou ciclo estiver ausente, escreva "não informado" em vez de preencher.
- Campos terminados em "_bruto" são valores crus da exportação (bug de escala); ignore-os.
- Cite as competências pelos nomes exatos recebidos.
- Tom de coaching, objetivo, sem julgamento de valor sobre a pessoa.
- Estruture em: 1) Síntese da trajetória (o que melhorou, piorou e ficou estável)
  2) Pontos fortes consolidados  3) Pontos a desenvolver (priorize o que piorou ou estagnou)
  4) Evolução por competência (destaque ganhos e quedas)  5) Ações práticas de desenvolvimento
  6) Prazo sugerido.

DADOS:
{json_do_registro}
"""


def valor(v) -> str:
    """Texto de exibicao, preservando acentos e caixa; vazio se placeholder."""
    if v is None:
        return ""
    s = str(v).strip()
    return "" if s.lower() in TOKENS_NA else s


def inteiro(v):
    n = pd.to_numeric(v, errors="coerce")
    return None if pd.isna(n) else int(n)


def normalizar(s: str) -> str:
    s = unicodedata.normalize("NFKD", s)
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", s).strip().upper()


def classificar(bruto, maximo: float):
    """(corrigido, aplicado, suspeito) para um valor numerico bruto.

    O bug de exportacao multiplica valores por 10^14. So aceitamos a correcao se o
    resultado cair na faixa plausivel da coluna (0..100 percentual, 0..5 nota); assim
    um valor suspeito de outra origem (ex.: 4125) e preservado, nao destruido.
    """
    if bruto is None or pd.isna(bruto):
        return None, False, False
    n = float(bruto)
    if n <= LIMITE_ESCALA:
        return n, False, False
    corrigido = n / FATOR_ESCALA
    if 0.0 <= corrigido <= maximo:
        return round(corrigido, 4), True, False
    return None, False, True


def data10(v):
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", str(v).strip())
    if not m:
        return None
    try:
        return dt.date(*(int(g) for g in m.groups()))
    except ValueError:
        return None


def meses_entre(inicio, fim):
    a, b = data10(inicio), data10(fim)
    if not a or not b:
        return None
    return (b.year - a.year) * 12 + (b.month - a.month)


def padrao_nomes(nomes: list[str]):
    validos = sorted(
        {n.strip() for n in nomes if n and " " in n.strip() and len(n.strip()) >= 8},
        key=len, reverse=True,
    )
    if not validos:
        return None
    return re.compile("|".join(re.escape(n) for n in validos), re.IGNORECASE)


def redigir(s: str, nomes_re) -> tuple[str, int]:
    if not s:
        return "", 0
    redacoes = 0
    if nomes_re is not None:
        s, redacoes = nomes_re.subn("[NOME]", s)
    s, n_email = EMAIL.subn("[EMAIL]", s)
    return s, redacoes + n_email


def mapa_tokens(ids) -> dict[int, str]:
    unicos = sorted({int(i) for i in ids if pd.notna(i)})
    return {i: f"C{pos:04d}" for pos, i in enumerate(unicos, start=1)}


def agrupar_nine_box(nb: pd.DataFrame):
    grupos: dict[int, dict] = {}
    duplicados = 0
    for _, r in nb.iterrows():
        chave = inteiro(r["id_ciclo_colaborador"])
        if chave is None:
            continue
        if chave in grupos:
            duplicados += 1
            continue
        grupos[chave] = {
            "eixo_vertical": inteiro(r["eixo_vertical_final"]),
            "eixo_horizontal": inteiro(r["eixo_horizontal_final"]),
            "posicao_inicial": valor(r["nome_posicao_inicial"]),
            "posicao_calibrado": valor(r["nome_posicao_calibrado"]),
            "finalidade": valor(r["finalidade"]),
            "observacoes": valor(r["observacoes"]),
            "informacoes_pdi": valor(r["informacoes_pdi"]),
        }
    return grupos, duplicados


def agrupar_competencias(cp: pd.DataFrame) -> dict[tuple[int, int], list[dict]]:
    grupos: dict[tuple[int, int], list[dict]] = {}
    for _, r in cp.iterrows():
        chave = (inteiro(r["id_ciclo"]), inteiro(r["id_colaborador"]))
        nome = valor(r["nome_ciclo_competencia"])
        bruto = pd.to_numeric(r["nota_avaliacao"], errors="coerce")
        nota, aplicado, suspeito = classificar(bruto, MAX_NOTA)
        item = {
            "id_competencia": inteiro(r["id_ciclo_competencia"]),
            "nome": nome,
            "nome_normalizado": normalizar(nome),
            "nota_avaliacao": nota,
        }
        if aplicado or suspeito:
            item["nota_avaliacao_bruto"] = float(bruto)
        if suspeito:
            item["nota_avaliacao_suspeita"] = True
        grupos.setdefault(chave, []).append(item)
    return grupos


def agrupar_avaliacoes(av: pd.DataFrame) -> dict[tuple[int, int], list[dict]]:
    grupos: dict[tuple[int, int], list[dict]] = {}
    for _, r in av.iterrows():
        chave = (inteiro(r["id_ciclo"]), inteiro(r["id_colaborador_avaliado"]))
        grupos.setdefault(chave, []).append({
            "tipo_avaliador": inteiro(r["tipo_avaliador"]),
            "tipo_avaliador_nome": valor(r["tipo_avaliador_nome"]),
            "aprovacao": valor(r["avaliacao_aprovacao"]),
            "data": valor(r["avaliacao_aprovacao_data"]),
        })
    return grupos


def delta(atual, anterior):
    if atual is None or anterior is None:
        return None
    return round(float(atual) - float(anterior), 4)


def marcar_tendencia(registros: list[dict]) -> None:
    por_token: dict[str, list[dict]] = {}
    for r in registros:
        por_token.setdefault(r["colaborador_token"], []).append(r)

    for lista in por_token.values():
        if len(lista) < 2:
            continue
        lista.sort(key=lambda r: int(r["id_ciclo"]))
        for anterior, atual in zip(lista, lista[1:]):
            atual["tendencia"] = {
                "ciclos_anteriores": [int(x["id_ciclo"]) for x in lista
                                      if int(x["id_ciclo"]) < int(atual["id_ciclo"])],
                "delta_nota_vertical": delta(atual["resultado"]["nota_vertical"],
                                             anterior["resultado"]["nota_vertical"]),
                "delta_percentual_final": delta(atual["resultado"]["percentual_final"],
                                                anterior["resultado"]["percentual_final"]),
            }


def variacao(serie: list, limiar: float) -> dict:
    """Serie por ciclo + delta do primeiro ao ultimo + rotulo de tendencia.

    Ignora valores ausentes (None). Sem nenhum valor, devolve os campos em None.
    """
    pares = [(int(c), float(v)) for c, v in serie if v is not None and not pd.isna(v)]
    valores = [v for _, v in pares]
    if not valores:
        return {"serie": {}, "delta_total": None, "variacao": None,
                "min": None, "max": None, "media": None}
    diferenca = round(valores[-1] - valores[0], 4)
    if diferenca > limiar:
        rotulo = "melhora"
    elif diferenca < -limiar:
        rotulo = "piora"
    else:
        rotulo = "estavel"
    return {
        "serie": {c: v for c, v in pares},
        "delta_total": diferenca,
        "variacao": rotulo,
        "min": min(valores),
        "max": max(valores),
        "media": round(sum(valores) / len(valores), 4),
    }


def _evolucao_competencias(ordenados: list[dict]) -> list[dict]:
    """Alinha competencias pelo nome_normalizado e calcula a evolucao de cada uma."""
    acumulado: dict[str, dict] = {}
    for r in ordenados:
        ciclo = int(r["id_ciclo"])
        for c in r.get("competencias") or []:
            chave = c.get("nome_normalizado") or normalizar(c.get("nome", ""))
            if not chave:
                continue
            item = acumulado.setdefault(chave, {"nome": c.get("nome", ""), "notas": {}})
            item["nome"] = c.get("nome") or item["nome"]  # grafia mais recente vence
            item["notas"][ciclo] = c.get("nota_avaliacao")
    itens = []
    for item in acumulado.values():
        serie = sorted(item["notas"].items())
        detalhe = variacao(serie, LIMIARES["nota_vertical"])
        itens.append({
            "nome": item["nome"],
            "serie": detalhe["serie"],
            "presente_em": [c for c, _ in serie],
            "delta_total": detalhe["delta_total"],
            "variacao": detalhe["variacao"],
        })
    ordem = {"piora": 0, "estavel": 1, "melhora": 2, None: 3}
    itens.sort(key=lambda i: (ordem.get(i["variacao"], 3), i["nome"]))
    return itens


def _resumo_evolucao(ordenados: list[dict], metricas: dict, competencias: list[dict]) -> str:
    """Frase curta e deterministica sobre a trajetoria, para o modelo so narrar."""
    anos = []
    for r in ordenados:
        achado = re.search(r"(\d{4})", str(r.get("ciclo_nome") or ""))
        anos.append(achado.group(1) if achado else str(r["id_ciclo"]))
    if len(ordenados) > 1:
        partes = [f"{len(ordenados)} ciclos ({anos[0]}\u2192{anos[-1]})."]
    else:
        partes = [f"{len(ordenados)} ciclo."]
    for campo, detalhe in metricas.items():
        serie = detalhe["serie"]
        if detalhe["delta_total"] is None:
            continue
        chaves = sorted(serie)
        partes.append(f"{campo} {serie[chaves[0]]}\u2192{serie[chaves[-1]]} "
                      f"({detalhe['variacao']})")
    quedas = [c["nome"] for c in competencias if c["variacao"] == "piora"]
    if quedas:
        partes.append("em queda: " + ", ".join(quedas[:5]))
    return " ".join(partes)


def montar_consolidado(registros: list[dict]) -> dict:
    """Consolida os ciclos de um colaborador num unico item, com a evolucao calculada.

    A secao 'evolucao' e deterministica (serie/delta_total/variacao por metrica e por
    competencia) para o modelo apenas narrar. '_bruto' e 'tendencia' sao descartados aqui.
    """
    ordenados = sorted(registros, key=lambda r: int(r["id_ciclo"]))
    recente = ordenados[-1]

    avaliacoes = []
    for r in ordenados:
        resultado = {k: v for k, v in (r.get("resultado") or {}).items()
                     if not str(k).endswith("_bruto")}
        avaliacoes.append({
            "id_ciclo": int(r["id_ciclo"]),
            "ciclo_nome": r.get("ciclo_nome") or "",
            "resultado": resultado,
            "nine_box": r.get("nine_box"),
            "competencias": r.get("competencias") or [],
            "texto_qualitativo": r.get("texto_qualitativo") or {},
        })

    metricas = {}
    for campo, limiar in LIMIARES.items():
        serie = [(int(r["id_ciclo"]), (r.get("resultado") or {}).get(campo))
                 for r in ordenados]
        metricas[campo] = variacao(serie, limiar)

    competencias = _evolucao_competencias(ordenados)
    nine_box = {
        int(r["id_ciclo"]): {
            "eixo_vertical": nb.get("eixo_vertical"),
            "eixo_horizontal": nb.get("eixo_horizontal"),
            "posicao_calibrado": nb.get("posicao_calibrado"),
            "finalidade": nb.get("finalidade"),
        }
        for r in ordenados if (nb := r.get("nine_box"))
    }

    return {
        "colaborador_token": recente.get("colaborador_token", ""),
        "modo": "consolidado",
        "ciclos": [int(r["id_ciclo"]) for r in ordenados],
        "ciclo_nomes": [r.get("ciclo_nome") or "" for r in ordenados],
        "perfil": recente.get("perfil") or {},
        "avaliacoes": avaliacoes,
        "evolucao": {
            "resumo": _resumo_evolucao(ordenados, metricas, competencias),
            "metricas": metricas,
            "competencias": competencias,
            "nine_box": nine_box,
        },
        "qualidade": {
            "ciclos": len(ordenados),
            "nine_box_ausente": [int(r["id_ciclo"]) for r in ordenados if not r.get("nine_box")],
            "competencias_ausentes": [int(r["id_ciclo"]) for r in ordenados
                                      if not r.get("competencias")],
            "valores_suspeitos": sorted({c for r in ordenados
                                         for c in (r.get("qualidade") or {}).get(
                                             "valores_suspeitos", [])}),
        },
    }


def montar(abas: dict):
    ciclo_info = {}
    for _, r in abas["ciclo"].iterrows():
        i = inteiro(r["id"])
        if i is not None:
            ciclo_info[i] = (valor(r["nome"]), valor(r["data_fim"]))

    cc = abas["ciclo_colaborador"]
    cc = cc[pd.to_numeric(cc["id_ciclo"], errors="coerce").isin(set(CICLOS))]
    sem_nota = ~(presente(cc["nota_vertical_final"]) & presente(cc["nota_horizontal_final"]))
    validos = cc[~sem_nota].reset_index(drop=True)
    excluidos = cc[sem_nota]

    relatorio = {
        "vinculos_por_ciclo": {
            int(cid): int(n)
            for cid, n in validos["id_ciclo"].astype(int).value_counts().sort_index().items()
        },
        "excluidos": len(excluidos),
        "excluidos_placeholder": int(placeholder(excluidos["nota_vertical_final"]).sum())
        if len(excluidos) else 0,
        "correcoes": 0,
        "suspeitos": 0,
        "redacoes": 0,
        "nine_box_duplicado": 0,
        "sem_nine_box": 0,
        "competencias_total": 0,
        "nota_final_ausente": 0,
    }
    relatorio["excluidos_vazios"] = relatorio["excluidos"] - relatorio["excluidos_placeholder"]

    for rotulo, coluna, maximo in COLUNAS:
        numeros = numerica(validos, coluna)
        resultado = [classificar(v, maximo) for v in numeros]
        validos[f"_num_{rotulo}"] = numeros
        validos[f"_corr_{rotulo}"] = pd.Series(
            [r[0] for r in resultado], index=validos.index, dtype="object")
        validos[f"_aplic_{rotulo}"] = pd.Series(
            [r[1] for r in resultado], index=validos.index, dtype=bool)
        validos[f"_susp_{rotulo}"] = pd.Series(
            [r[2] for r in resultado], index=validos.index, dtype=bool)
        relatorio["correcoes"] += int(validos[f"_aplic_{rotulo}"].sum())
        relatorio["suspeitos"] += int(validos[f"_susp_{rotulo}"].sum())

    nb_por_vinculo, relatorio["nine_box_duplicado"] = agrupar_nine_box(
        abas["ciclo_colaborador_nine_box"])
    comp_por_chave = agrupar_competencias(abas["ciclo_colaborador_competencia"])
    aval_por_chave = agrupar_avaliacoes(abas["ciclo_colaborador_avaliacao"])
    nomes_re = padrao_nomes(_todos_os_nomes(abas))
    tokens = mapa_tokens(abas["ciclo_colaborador"]["id_colaborador"])
    nomes: dict[str, str] = {}

    registros = []
    for _, row in validos.iterrows():
        id_ciclo = inteiro(row["id_ciclo"])
        id_colab = inteiro(row["id_colaborador"])
        nome_ciclo, fim_ciclo = ciclo_info.get(id_ciclo, ("", ""))

        resultado = {}
        ausentes = []
        for rotulo, _, _ in COLUNAS:
            corrigido = row[f"_corr_{rotulo}"]
            resultado[rotulo] = None if corrigido is None or pd.isna(corrigido) else float(corrigido)
            if resultado[rotulo] is None:
                ausentes.append(rotulo)
            elif bool(row[f"_aplic_{rotulo}"]):
                resultado[f"{rotulo}_bruto"] = float(row[f"_num_{rotulo}"])
        pv = resultado["percentual_vertical"]
        ph = resultado["percentual_horizontal"]
        resultado["percentual_final_derivado"] = (
            round((pv + ph) / 2, 4) if pv is not None and ph is not None else None)

        nb = dict(nb_por_vinculo.get(inteiro(row["id"]), {}))
        observacoes = nb.pop("observacoes", "")
        informacoes_pdi = nb.pop("informacoes_pdi", "")
        nine_box = nb or None
        if nine_box is None:
            relatorio["sem_nine_box"] += 1

        competencias = comp_por_chave.get((id_ciclo, id_colab), [])
        relatorio["competencias_total"] += len(competencias)

        if not presente(pd.Series([row["nota_final"]])).iloc[0]:
            relatorio["nota_final_ausente"] += 1

        observacoes, n_obs = redigir(observacoes, nomes_re)
        informacoes_pdi, n_pdi = redigir(informacoes_pdi, nomes_re)
        relatorio["redacoes"] += n_obs + n_pdi

        token = tokens.get(id_colab, f"I{id_colab}")
        nome = valor(row["colaborador_nome"])
        if nome:
            nomes[token] = nome  # so para o painel; nunca entra no payload

        registros.append({
            "colaborador_token": token,
            "id_ciclo": id_ciclo,
            "ciclo_nome": nome_ciclo,
            "id_vinculo": inteiro(row["id"]),
            "perfil": {
                "cargo_nome": valor(row["cargo_nome"]),
                "nivel_nome": valor(row["nivel_nome"]),
                "area_nome": valor(row["area_nome"]),
                "unidade_nome": valor(row["unidade_nome"]),
                "status_atual": valor(row["colaborador_status_atual"]),
                "tempo_casa_meses": meses_entre(row["colaborador_data_admissao"], fim_ciclo),
            },
            "resultado": resultado,
            "nine_box": nine_box,
            "competencias": competencias,
            "avaliacoes_360": aval_por_chave.get((id_ciclo, id_colab), []),
            "texto_qualitativo": {
                "observacoes": observacoes,
                "informacoes_pdi": informacoes_pdi,
                "revisar_pii": True,
            },
            "qualidade": {
                "correcao_10e14_aplicada": any(bool(row[f"_aplic_{c}"]) for c, _, _ in COLUNAS),
                "valores_suspeitos": [c for c, _, _ in COLUNAS if bool(row[f"_susp_{c}"])],
                "campos_ausentes": ausentes,
                "nine_box_ausente": nine_box is None,
            },
        })

    marcar_tendencia(registros)
    return registros, relatorio, tokens, nomes


def _todos_os_nomes(abas: dict) -> list[str]:
    nomes = []
    for aba, colunas in (
        ("ciclo_colaborador", ("colaborador_nome", "nome_lider_atual")),
        ("ciclo_colaborador_avaliacao",
         ("colaborador_avaliado_nome", "colaborador_avaliador_nome")),
        ("ciclo_colaborador_competencia", ("colaborador_nome",)),
    ):
        df = abas.get(aba)
        if df is None:
            continue
        for c in colunas:
            if c in df.columns:
                nomes.extend(str(v) for v in df[c].tolist())
    return nomes


def escrever(registros: list[dict], tokens: dict[int, str], nomes: dict[str, str]) -> None:
    SAIDA.parent.mkdir(parents=True, exist_ok=True)
    EXEMPLO.parent.mkdir(parents=True, exist_ok=True)

    with SAIDA.open("w", encoding="utf-8") as f:
        for r in registros:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    with MAPA.open("w", encoding="utf-8", newline="") as f:
        f.write("token,id_colaborador\n")
        for id_colab, token in sorted(tokens.items(), key=lambda kv: kv[1]):
            f.write(f"{token},{id_colab}\n")

    # Mapa token -> nome: so para exibicao no painel. NAO vai para o payload nem para a API.
    with NOMES.open("w", encoding="utf-8", newline="") as f:
        f.write("token,nome\n")
        for token, nome in sorted(nomes.items()):
            f.write(f"{token},{nome}\n")

    if not TEMPLATE.exists():
        TEMPLATE.write_text(TEMPLATE_PADRAO, encoding="utf-8")
    if not TEMPLATE_EVOLUCAO.exists():
        TEMPLATE_EVOLUCAO.write_text(TEMPLATE_EVOLUCAO_PADRAO, encoding="utf-8")

    escolhido = next((r for r in registros if r["nine_box"] and r["competencias"]), registros[0])
    EXEMPLO.write_text(
        TEMPLATE.read_text(encoding="utf-8").replace(
            "{json_do_registro}", json.dumps(escolhido, ensure_ascii=False, indent=2)),
        encoding="utf-8",
    )

    por_token: dict[str, list[dict]] = {}
    for r in registros:
        por_token.setdefault(r["colaborador_token"], []).append(r)
    junto = next((lista for lista in por_token.values() if len(lista) > 1), registros[:1])
    EXEMPLO_EVOLUCAO.write_text(
        TEMPLATE_EVOLUCAO.read_text(encoding="utf-8").replace(
            "{json_do_registro}",
            json.dumps(montar_consolidado(junto), ensure_ascii=False, indent=2)),
        encoding="utf-8",
    )


def autoverificar(registros: list[dict], abas: dict) -> None:
    print("\n-- Autoverificacao")
    texto = SAIDA.read_text(encoding="utf-8")

    nomes = set()
    df = abas["ciclo_colaborador"]
    for c in ("colaborador_nome", "nome_lider_atual", "colaborador_email",
              "colaborador_matricula"):
        nomes.update(str(v).strip() for v in df[c].tolist() if str(v).strip())
    av = abas["ciclo_colaborador_avaliacao"]
    for c in ("colaborador_avaliado_nome", "colaborador_avaliador_nome"):
        nomes.update(str(v).strip() for v in av[c].tolist() if str(v).strip())
    vazamentos = sorted(n for n in nomes if len(n) >= 6 and n in texto)

    fora_faixa = [r["colaborador_token"] for r in registros
                  for k in OFICIAIS_PERCENTUAL
                  if (v := r["resultado"][k]) is not None and not 0 <= v <= 100]
    sem_eixo = [r["colaborador_token"] for r in registros
                if r["nine_box"] and (r["nine_box"]["eixo_vertical"] is None
                                      or r["nine_box"]["eixo_horizontal"] is None)]
    sem_comp = [r["colaborador_token"] for r in registros if not r["competencias"]]
    repetidas = sum(len(c) - len({x["id_competencia"] for x in c}) for c in
                    (r["competencias"] for r in registros))
    suspeitos = sum(len(r["qualidade"]["valores_suspeitos"]) for r in registros)

    def marca(ok: bool) -> str:
        return "OK  " if ok else "FALHA"

    print(f"  [{marca(not vazamentos)}] nenhum nome/e-mail/matricula no payload"
          f" (achados: {len(vazamentos)})")
    print(f"  [{marca(not fora_faixa)}] todo percentual em 0..100 (fora: {len(fora_faixa)})")
    print(f"  [{marca(not sem_eixo)}] nine box com os dois eixos (sem eixo: {len(sem_eixo)})")
    print(f"  [{marca(repetidas == 0)}] nenhuma competencia repetida no registro"
          f" (repeticoes: {repetidas})")
    print(f"  [info ] registros sem competencias: {len(sem_comp)} "
          f"(vinculos sem linha em ciclo_colaborador_competencia)")
    print(f"  [info ] textos qualitativos lidos: "
          f"{sum(1 for r in registros if r['texto_qualitativo']['observacoes'])}")
    print(f"  [info ] valores suspeitos preservados: {suspeitos}")
    if vazamentos:
        print(f"         amostra do vazamento: {vazamentos[:5]}")
    if sem_comp:
        print(f"         sem competencias: {sem_comp}")


def main() -> None:
    abas = carregar()
    registros, relatorio, tokens, nomes = montar(abas)

    print("=" * 78)
    print("PAYLOAD DE PROMPT PARA PDI - ciclos 27 (2023), 158 (2024), 232 (2025)")
    print("=" * 78)
    print(f"  registros gerados       : {len(registros)}")
    print(f"  por ciclo               : {relatorio['vinculos_por_ciclo']}")
    print(f"  excluidos (sem nota)    : {relatorio['excluidos']} "
          f"(placeholder={relatorio['excluidos_placeholder']}, "
          f"vazio={relatorio['excluidos_vazios']})")
    print(f"  competencias por registro: "
          f"{relatorio['competencias_total'] / max(len(registros), 1):.2f}")
    print(f"  nine box ausente        : {relatorio['sem_nine_box']}")
    print(f"  nine box duplicado      : {relatorio['nine_box_duplicado']}")
    print(f"  nota_final consolidada vazia: {relatorio['nota_final_ausente']} "
          f"de {len(registros)}  (pergunta 12)")
    print(f"  correcoes 10^14         : {relatorio['correcoes']}")
    print(f"  valores suspeitos       : {relatorio['suspeitos']}")
    print(f"  redacoes de PII no texto: {relatorio['redacoes']}")

    escrever(registros, tokens, nomes)
    print("\n  gerado: "
          + ", ".join(p.relative_to(RAIZ).as_posix()
                      for p in (SAIDA, MAPA, NOMES, EXEMPLO, TEMPLATE,
                                EXEMPLO_EVOLUCAO, TEMPLATE_EVOLUCAO)))

    autoverificar(registros, abas)


if __name__ == "__main__":
    main()
