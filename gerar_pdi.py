"""
Cliente minimo para gerar um PDI via API do Gemini usando somente a biblioteca padrao.

Sem dependencias externas (urllib + json). Nao altera a planilha nem o payload.

Privacidade:
  - Por padrao envia um registro SINTETICO: nenhum dado real sai da maquina.
  - O texto livre (observacoes / informacoes_pdi) NAO vai no prompt, a menos que se
    passe --com-texto-livre explicitamente.
  - A chave vem de GEMINI_API_KEY (ambiente) ou do arquivo .env na raiz do projeto.
    O .env esta no .gitignore; NUNCA colar a chave dentro de um arquivo versionado.

Aviso: a camada gratuita do Gemini usa o conteudo enviado para melhorar produtos do
Google, e revisores humanos podem ler. Use dado sintetico no tier gratis; dado real
somente em tier pago e com autorizacao formal.

Uso:
    cp .env.exemplo .env          # e preencha GEMINI_API_KEY
    .venv/bin/python gerar_pdi.py --seco
    .venv/bin/python gerar_pdi.py
    .venv/bin/python gerar_pdi.py --token C0492
    .venv/bin/python gerar_pdi.py --token C0492 --consolidado   # PDI unico dos 3 ciclos
    .venv/bin/python gerar_pdi.py --modelo <outro-modelo>

Com --consolidado, os ciclos do colaborador sao juntados num unico registro com uma secao
"evolucao" (series, delta_total, variacao por metrica e por competencia) e o PDI e gravado
como saida/pdi_gerados/PDI_<token>_consolidado.md.

Pelo painel (web, sem terminal):
    .venv/bin/python servidor_pdi.py   # abra http://127.0.0.1:8765 e use "Gerar PDI"

A variavel de ambiente tem prioridade sobre o .env (util para rodadas pontuais).

Resiliencia:
  - 503 (modelo sobrecarregado) e afins sao transitorios: o script repete com espera
    crescente e, se ainda falhar, cai para o modelo de reserva (MODELO_RESERVA).
  - Se o modelo nao responder dentro de TEMPO_LIMITE (ex.: modelo fora do ar, que fica
    pendurado sem devolver erro), ele e tratado como indisponivel e a cadeia passa
    imediatamente para o proximo modelo.
  - Nomes de modelo do Gemini sao aposentados com o tempo; se a API responder 404
    pedindo outro modelo, atualize MODELO_PADRAO para o nome indicado na mensagem.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import time
import urllib.error
import urllib.request
from pathlib import Path

from preparar_prompt import (
    TEMPLATE,
    TEMPLATE_EVOLUCAO,
    TEMPLATE_EVOLUCAO_PADRAO,
    TEMPLATE_PADRAO,
    montar_consolidado,
)

RAIZ = Path(__file__).resolve().parent
PAYLOAD = RAIZ / "saida" / "payload_pdi.jsonl"
SAIDA = RAIZ / "saida" / "pdi_gerados"
ARQUIVO_ENV = RAIZ / ".env"

MODELO_PADRAO = "gemini-3.5-flash-lite"
MODELO_RESERVA = "gemini-3.6-flash"
MODELOS = (MODELO_PADRAO, MODELO_RESERVA)
ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/models/{modelo}:generateContent"
TEMPO_LIMITE = 45

TENTATIVAS = 3
ESPERA_BASE = 2.0
ESPERA_MAXIMA = 20.0
REPETIVEIS = {429, 500, 502, 503, 504}


def carregar_env(caminho: Path) -> None:
    """Le um .env simples (CHAVE=valor) e define o que ainda nao existe no ambiente.

    Variaveis ja presentes no ambiente tem prioridade e nao sao sobrescritas.
    """
    if not caminho.exists():
        return
    for linha in caminho.read_text(encoding="utf-8").splitlines():
        linha = linha.strip()
        if not linha or linha.startswith("#") or "=" not in linha:
            continue
        nome, _, valor = linha.partition("=")
        nome = nome.strip()
        valor = valor.strip().strip('"').strip("'")
        if nome and valor and nome not in os.environ:
            os.environ[nome] = valor


def carregar_template() -> str:
    if TEMPLATE.exists():
        return TEMPLATE.read_text(encoding="utf-8")
    return TEMPLATE_PADRAO


def carregar_template_evolucao() -> str:
    if TEMPLATE_EVOLUCAO.exists():
        return TEMPLATE_EVOLUCAO.read_text(encoding="utf-8")
    return TEMPLATE_EVOLUCAO_PADRAO


def registro_sintetico() -> dict:
    return {
        "aviso": "REGISTRO FICTICIO para teste do pipeline. Nao corresponde a pessoa real.",
        "colaborador_token": "SINTETICO",
        "id_ciclo": 232,
        "ciclo_nome": "Ciclo 2025 (exemplo)",
        "id_vinculo": 0,
        "perfil": {
            "cargo_nome": "ANALISTA DE PROCESSOS",
            "nivel_nome": "TATICO OPERACIONAL",
            "area_nome": "MELHORIA CONTINUA",
            "unidade_nome": "PAPEL",
            "status_atual": "A",
            "tempo_casa_meses": 30,
        },
        "resultado": {
            "nota_vertical": 4.2,
            "nota_horizontal": 3.6,
            "percentual_vertical": 84.0,
            "percentual_vertical_bruto": 8400000000000000.0,
            "percentual_horizontal": 72.0,
            "percentual_final": 79.0,
            "percentual_final_derivado": 78.0,
        },
        "nine_box": {
            "eixo_vertical": 2,
            "eixo_horizontal": 3,
            "posicao_inicial": "Media Alta Contribuicao",
            "posicao_calibrado": "Media Contribuicao",
            "finalidade": "Potencial",
        },
        "competencias": [
            {"id_competencia": 900, "nome": "Comunicacao Assertiva",
             "nome_normalizado": "COMUNICACAO ASSERTIVA", "nota_avaliacao": 4.5},
            {"id_competencia": 901, "nome": "Inovacao",
             "nome_normalizado": "INOVACAO", "nota_avaliacao": 3.4},
            {"id_competencia": 902, "nome": "Foco em resultados",
             "nome_normalizado": "FOCO EM RESULTADOS", "nota_avaliacao": 4.0},
            {"id_competencia": 903, "nome": "Relacionamento Interpessoal",
             "nome_normalizado": "RELACIONAMENTO INTERPESSOAL", "nota_avaliacao": 4.6},
        ],
        "avaliacoes_360": [
            {"tipo_avaliador": 1, "tipo_avaliador_nome": "Autoavaliacao",
             "aprovacao": "True", "data": "2025-06-30 10:00:00.000 -0300"},
            {"tipo_avaliador": 2, "tipo_avaliador_nome": "Lider",
             "aprovacao": "True", "data": "2025-06-30 10:05:00.000 -0300"},
        ],
        "texto_qualitativo": {
            "observacoes": "TEXTO FICTICIO de exemplo, nao vai no prompt por padrao.",
            "informacoes_pdi": "",
            "revisar_pii": True,
        },
        "qualidade": {
            "correcao_10e14_aplicada": True,
            "valores_suspeitos": [],
            "campos_ausentes": [],
            "nine_box_ausente": False,
        },
    }


def buscar_registros(token: str) -> list:
    """Todos os registros (ciclos) de um token, na ordem do payload (por ciclo crescente)."""
    if not PAYLOAD.exists():
        raise SystemExit(
            "saida/payload_pdi.jsonl ausente. Rode primeiro: "
            ".venv/bin/python preparar_prompt.py"
        )
    alvo = token.strip().upper()
    achados = []
    with PAYLOAD.open(encoding="utf-8") as f:
        for linha in f:
            if not linha.strip():
                continue
            r = json.loads(linha)
            if str(r.get("colaborador_token", "")).upper() == alvo:
                achados.append(r)
    if not achados:
        raise SystemExit(f"Token {alvo} nao encontrado no payload.")
    return achados


def buscar_registro(token: str) -> dict:
    return buscar_registros(token)[0]


def limpar_texto_livre(registro: dict) -> dict:
    """Remove 'texto_qualitativo' em qualquer nivel (o consolidado o tem dentro de cada ciclo)."""
    limpo = json.loads(json.dumps(registro))

    def podar(no) -> None:
        if isinstance(no, dict):
            no.pop("texto_qualitativo", None)
            for v in no.values():
                podar(v)
        elif isinstance(no, list):
            for v in no:
                podar(v)

    podar(limpo)
    return limpo


def montar_prompt(registro: dict, instrucoes: str = "", template: str | None = None) -> str:
    """Template renderizado com o JSON; orientacoes do RH (opcionais) entram no fim."""
    prompt = (template or carregar_template()).replace(
        "{json_do_registro}", json.dumps(registro, ensure_ascii=False, indent=2)
    )
    instrucoes = (instrucoes or "").strip()
    if instrucoes:
        prompt += (
            "\n\nORIENTAÇÕES ADICIONAIS DO RH "
            "(priorize estas orientações, sem contrariar as regras acima):\n" + instrucoes
        )
    return prompt


class ErroPDI(Exception):
    """Falha ao gerar o PDI; a mensagem ja esta pronta para exibicao."""


class ConfiguracaoAusente(ErroPDI):
    """Falta a chave da API ou outra configuracao necessaria."""


class ArquivoExistente(ErroPDI):
    """Ja existe um PDI gravado e a sobrescrita nao foi autorizada."""


class ModeloIndisponivel(ErroPDI):
    """Modelo nao respondeu depois das tentativas, ou nao existe mais."""


def _pedir(url: str, corpo: bytes, chave: str) -> dict:
    requisicao = urllib.request.Request(
        url,
        data=corpo,
        method="POST",
        headers={
            "Content-Type": "application/json; charset=utf-8",
            "x-goog-api-key": chave,
        },
    )
    with urllib.request.urlopen(requisicao, timeout=TEMPO_LIMITE) as resposta:
        return json.loads(resposta.read().decode("utf-8"))


def _texto(dados: dict) -> str:
    candidatos = dados.get("candidates") or []
    partes = candidatos[0].get("content", {}).get("parts") if candidatos else None
    texto = "".join(p.get("text", "") for p in (partes or [])).strip()
    if not texto:
        raise ModeloIndisponivel(
            f"resposta sem texto: {json.dumps(dados, ensure_ascii=False)[:300]}"
        )
    return texto


def chamar_modelo(prompt: str, modelo: str, chave: str) -> str:
    """Uma chamada com retentativas; 503 e afins sao transitorios (capacidade do Google)."""
    corpo = json.dumps({
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.4},
    }).encode("utf-8")
    url = ENDPOINT.format(modelo=modelo)
    motivo = "sem tentativa"
    for tentativa in range(TENTATIVAS):
        try:
            return _texto(_pedir(url, corpo, chave))
        except urllib.error.HTTPError as erro:
            detalhe = erro.read().decode("utf-8", errors="replace").strip()
            if erro.code == 404:
                raise ModeloIndisponivel(f"404 (modelo indisponivel): {detalhe[:200]}")
            if erro.code not in REPETIVEIS:
                raise ErroPDI(f"API respondeu {erro.code} em {modelo}: {detalhe[:300]}")
            motivo = f"{erro.code}: {detalhe[:200]}"
        except TimeoutError:
            raise ModeloIndisponivel(
                f"{modelo}: sem resposta em {TEMPO_LIMITE}s (pula para o proximo modelo)"
            )
        except urllib.error.URLError as erro:
            motivo = f"falha de rede: {erro.reason}"
        except ModeloIndisponivel as erro:
            motivo = str(erro)

        if tentativa < TENTATIVAS - 1:
            espera = min(ESPERA_BASE * (2 ** tentativa), ESPERA_MAXIMA) + random.uniform(0, 1)
            print(f"    {modelo}: {motivo}")
            print(f"    aguardando {espera:.1f}s antes da tentativa {tentativa + 2}/{TENTATIVAS}")
            time.sleep(espera)

    raise ModeloIndisponivel(f"{modelo}: {TENTATIVAS} tentativas sem sucesso ({motivo})")


def gerar(prompt: str, modelos: list, chave: str) -> tuple:
    """Percorre a cadeia de modelos; devolve (texto, modelo que respondeu)."""
    falhas = []
    for modelo in modelos:
        print(f"  tentando {modelo}...")
        try:
            return chamar_modelo(prompt, modelo, chave), modelo
        except ModeloIndisponivel as erro:
            falhas.append(f"{modelo} -> {erro}")
            print(f"    indisponivel: {erro}")
    raise ModeloIndisponivel("Nenhum modelo respondeu. " + " | ".join(falhas))


def escrever_saida(nome: str, conteudo: str, forcar: bool, sufixo: str = "") -> Path:
    SAIDA.mkdir(parents=True, exist_ok=True)
    destino = SAIDA / f"PDI_{nome}{sufixo}.md"
    if destino.exists() and not forcar:
        raise ArquivoExistente(
            f"{destino.name} ja existe. Nao sobrescrevo por padrao "
            "(use --forcar no terminal ou clique em Regenerar no painel)."
        )
    destino.write_text(conteudo, encoding="utf-8")
    return destino


def gerar_registro(
    registro: dict,
    com_texto_livre: bool = False,
    modelos: list | None = None,
    forcar: bool = False,
    origem: str = "painel",
    instrucoes: str = "",
    consolidado: bool = False,
    registros: list | None = None,
) -> dict:
    """Monta o prompt, chama o modelo e grava a saida; devolve os metadados do resultado.

    Com consolidado=True, junta os ciclos de `registros` (ou do proprio `registro`) num
    unico item com a secao de evolucao e grava PDI_<token>_consolidado.md.

    Compartilhado pelo CLI (main) e pelo servidor do painel. Levanta ErroPDI em falha,
    em vez de encerrar o processo — por isso nao usa SystemExit.
    """
    if consolidado:
        registro = montar_consolidado(registros or [registro])
        template = carregar_template_evolucao()
        sufixo = "_consolidado"
    else:
        template = carregar_template()
        sufixo = ""

    if not com_texto_livre:
        registro = limpar_texto_livre(registro)

    instrucoes = (instrucoes or "").strip()
    cadeia = list(modelos) if modelos else list(MODELOS)
    prompt = montar_prompt(registro, instrucoes, template=template)

    chave = os.environ.get("GEMINI_API_KEY", "").strip()
    if not chave:
        raise ConfiguracaoAusente(
            "GEMINI_API_KEY nao definida. Preencha o .env na raiz do projeto "
            "(GEMINI_API_KEY=...) ou exporte a variavel de ambiente."
        )

    texto, usado = gerar(prompt, cadeia, chave)
    nome = str(registro.get("colaborador_token", "sintetico"))
    ciclos = registro.get("ciclos") or []
    cabecalho = (
        f"<!-- gerado por gerar_pdi.py | modelo={usado} | origem={origem} | "
        f"modo={'consolidado' if consolidado else 'ciclo'} | "
        f"ciclos={ciclos if consolidado else [registro.get('id_ciclo')]} | "
        f"texto_livre={'sim' if com_texto_livre else 'nao'} | "
        f"instrucoes={'sim' if instrucoes else 'nao'} -->\n\n"
    )
    destino = escrever_saida(nome, cabecalho + texto + "\n", forcar, sufixo)
    return {
        "texto": texto,
        "modelo": usado,
        "arquivo": str(destino.relative_to(RAIZ)),
        "prompt_caracteres": len(prompt),
        "texto_livre": com_texto_livre,
        "instrucoes": bool(instrucoes),
        "modo": "consolidado" if consolidado else "ciclo",
        "ciclos": ciclos if consolidado else [],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Gera um PDI via API do Gemini.")
    parser.add_argument("--token", help="token do payload (ex.: C0492); sem isso usa o sintetico")
    parser.add_argument("--modelo", help="modelo principal; se falhar, cai para o de reserva")
    parser.add_argument("--com-texto-livre", action="store_true",
                        help="inclui observacoes/informacoes_pdi no prompt (requer autorizacao)")
    parser.add_argument("--consolidado", action="store_true",
                        help="junta os 3 ciclos num PDI unico, com a evolucao entre eles")
    parser.add_argument("--seco", action="store_true",
                        help="monta e imprime o prompt, sem chamar a API")
    parser.add_argument("--forcar", action="store_true", help="sobrescreve saida existente")
    args = parser.parse_args()

    carregar_env(ARQUIVO_ENV)

    if args.token:
        registros = buscar_registros(args.token)
        origem = f"payload ({args.token})"
    else:
        registros = [registro_sintetico()]
        origem = "sintetico"

    registro = registros[0]

    cadeia = ([args.modelo] + [m for m in MODELOS if m != args.modelo]
              if args.modelo else list(MODELOS))

    print(f"  origem do registro : {origem}")
    print(f"  modo               : {'consolidado' if args.consolidado else 'por ciclo'}")
    print(f"  texto livre        : {'incluido' if args.com_texto_livre else 'removido'}")
    print(f"  modelos (em ordem) : {', '.join(cadeia)}")

    if args.seco:
        alvo = montar_consolidado(registros) if args.consolidado else registro
        if not args.com_texto_livre:
            alvo = limpar_texto_livre(alvo)
        template = carregar_template_evolucao() if args.consolidado else None
        prompt = montar_prompt(alvo, template=template)
        print(f"  ciclos             : "
              f"{alvo.get('ciclos') if args.consolidado else [registro.get('id_ciclo')]}")
        print(f"  tamanho do prompt  : {len(prompt)} caracteres")
        print("\n-- prompt (modo seco, nada foi enviado) --\n")
        print(prompt)
        return

    try:
        resultado = gerar_registro(registro, com_texto_livre=args.com_texto_livre,
                                   modelos=cadeia, forcar=args.forcar, origem=origem,
                                   consolidado=args.consolidado, registros=registros)
    except ErroPDI as erro:
        raise SystemExit(f"erro: {erro}")

    print(f"  tamanho do prompt  : {resultado['prompt_caracteres']} caracteres")
    print(f"  modelo que respondeu: {resultado['modelo']}")
    print(f"\n  gravado: {resultado['arquivo']}")


if __name__ == "__main__":
    main()
