
from __future__ import annotations

import csv
import datetime as dt
import json
import os
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import gerar_pdf
import gerar_pdi as pdi

RAIZ = Path(__file__).resolve().parent
PAYLOAD = RAIZ / "saida" / "payload_pdi.jsonl"
MAPA = RAIZ / "saida" / "_pseudonimos.csv"
NOMES = RAIZ / "saida" / "_nomes.csv"
PAINEL = RAIZ / "painel_pdi.html"

HOST = "127.0.0.1"
PORTA = 8765

TOKEN = re.compile(r"^C\d+$", re.IGNORECASE)

MAX_CORPO = 64 * 1024
LIMITE_INSTRUCOES = 2000


def carregar() -> tuple[dict[str, list[dict]], dict[str, str]]:
    for caminho in (PAYLOAD, MAPA):
        if not caminho.exists():
            raise SystemExit(
                f"{caminho.name} ausente.\n"
                "Rode primeiro:  .venv/bin/python preparar_prompt.py"
            )

    registros: dict[str, list[dict]] = {}
    with PAYLOAD.open(encoding="utf-8") as f:
        for linha in f:
            if not linha.strip():
                continue
            r = json.loads(linha)
            registros.setdefault(r["colaborador_token"], []).append(r)
    for lista in registros.values():
        lista.sort(key=lambda r: int(r["id_ciclo"]))

    mapa: dict[str, str] = {}
    with MAPA.open(encoding="utf-8") as f:
        for linha in csv.DictReader(f):
            mapa[linha["id_colaborador"].strip()] = linha["token"].strip()

    return registros, mapa


def buscar(consulta: str, registros: dict, mapa: dict) -> tuple[str | None, list, str | None]:
    chave = consulta.strip()

    if TOKEN.match(chave):
        token = chave.upper()
        if token in registros:
            return token, registros[token], None
        return None, [], f"O token {token} nao existe no payload."

    token = mapa.get(chave)
    if token is None:
        return None, [], (
            f"Id {chave} nao encontrado. Use o id_colaborador da planilha (ex.: 962) "
            "ou o token do payload (ex.: C0001)."
        )
    return token, registros.get(token, []), None


def carregar_nomes() -> dict[str, str]:
    """Mapa token -> nome, so para exibicao no painel. Nunca entra no payload nem no prompt."""
    if not NOMES.exists():
        return {}
    nomes: dict[str, str] = {}
    with NOMES.open(encoding="utf-8") as f:
        for linha in csv.DictReader(f):
            token = (linha.get("token") or "").strip()
            nome = (linha.get("nome") or "").strip()
            if token and nome:
                nomes[token] = nome
    return nomes


def _ano_do_ciclo(nome: str, id_ciclo) -> str:
    achado = re.search(r"(19|20)\d{2}", str(nome or ""))
    return achado.group(0) if achado else str(id_ciclo)


def listar_colaboradores(registros: dict, mapa: dict, nomes: dict | None = None) -> list[dict]:
    """Uma linha por colaborador, para o painel puxar a lista sem consulta previa."""
    nomes = nomes or {}
    id_por_token = {token: chave for chave, token in mapa.items()}
    itens = []
    for token, lista in registros.items():
        recente = lista[-1]
        perfil = recente.get("perfil") or {}
        id_colab = id_por_token.get(token, "")
        tem_ciclo = (pdi.SAIDA / f"PDI_{token}.md").exists()
        tem_consolidado = (pdi.SAIDA / f"PDI_{token}_consolidado.md").exists()
        if tem_ciclo and tem_consolidado:
            escopo = "ambos"
        elif tem_ciclo:
            escopo = "ciclo"
        elif tem_consolidado:
            escopo = "consolidado"
        else:
            escopo = ""
        itens.append({
            "token": token,
            "nome": nomes.get(token, ""),
            "id_colaborador": int(id_colab) if id_colab.isdigit() else None,
            "cargo": perfil.get("cargo_nome") or "",
            "area": perfil.get("area_nome") or "",
            "unidade": perfil.get("unidade_nome") or "",
            "ciclos": [int(r["id_ciclo"]) for r in lista],
            "ciclos_info": [
                {
                    "id": int(r["id_ciclo"]),
                    "ano": _ano_do_ciclo(r.get("ciclo_nome"), r["id_ciclo"]),
                    "nome": r.get("ciclo_nome") or "",
                }
                for r in lista
            ],
            "pdi": {"gerado": bool(escopo), "escopo": escopo},
            "ciclo_nome": recente.get("ciclo_nome") or "",
        })
    itens.sort(key=lambda item: item["token"])
    return itens


def escolher(lista: list, id_ciclo) -> tuple[dict | None, str | None]:
    """Registro pedido; sem id_ciclo usa o ciclo mais recente do colaborador."""
    if not lista:
        return None, "Este colaborador nao tem registro nos ciclos disponiveis."
    if id_ciclo is None:
        return lista[-1], None
    try:
        alvo = int(id_ciclo)
    except (TypeError, ValueError):
        return None, "id_ciclo precisa ser um numero."
    for registro in lista:
        if int(registro["id_ciclo"]) == alvo:
            return registro, None
    return None, f"Nao ha registro no ciclo {alvo} para este colaborador."


CABECALHO = re.compile(r"<!--(.*?)-->", re.S)


def _campo(cabecalho: str, nome: str) -> str | None:
    achado = re.search(rf"(?:^|\|)\s*{nome}=(.+?)(?:\s*\||\s*$)", cabecalho)
    return achado.group(1).strip() if achado else None


def _ciclos_do_campo(valor: str | None) -> list:
    return [int(x) for x in re.findall(r"\d+", valor or "")]


def ler_pdi(caminho: Path, tipo: str) -> dict | None:
    """Le um PDI gravado em disco; devolve os metadados do cabecalho + o corpo (sem o cabecalho).

    O cabecalho (comentario HTML) tem o formato atual
    `modelo=.. | modo=.. | ciclos=[..] | texto_livre=.. | instrucoes=..`; arquivos antigos nao
    tem `modo`/`ciclos`, entao caem nos valores padrao.
    """
    try:
        bruto = caminho.read_text(encoding="utf-8")
    except OSError:
        return None
    achado = CABECALHO.search(bruto)
    cabecalho = achado.group(1) if achado else ""
    modificado = dt.datetime.fromtimestamp(caminho.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
    return {
        "tipo": tipo,
        "arquivo": str(caminho.relative_to(RAIZ)),
        "modelo": _campo(cabecalho, "modelo") or "",
        "modo": _campo(cabecalho, "modo") or tipo,
        "ciclos": _ciclos_do_campo(_campo(cabecalho, "ciclos")),
        "texto_livre": _campo(cabecalho, "texto_livre") == "sim",
        "instrucoes": _campo(cabecalho, "instrucoes") == "sim",
        "modificado": modificado,
        "texto": re.sub(r"^\s*<!--.*?-->\s*", "", bruto, count=1, flags=re.S),
    }


class Painel(BaseHTTPRequestHandler):
    server_version = "PainelPDI"
    registros: dict[str, list[dict]] = {}
    mapa: dict[str, str] = {}
    nomes: dict[str, str] = {}
    colaboradores: list[dict] = []

    def do_GET(self) -> None:
        url = urlparse(self.path)
        if url.path in ("/", "/index.html"):
            self._arquivo(PAINEL, "text/html; charset=utf-8")
        elif url.path == "/api/colaborador":
            self._colaborador(parse_qs(url.query).get("id", [""])[0])
        elif url.path == "/api/consolidado":
            self._consolidado(parse_qs(url.query).get("id", [""])[0])
        elif url.path == "/api/pdi":
            self._pdi_existente(parse_qs(url.query).get("id", [""])[0])
        elif url.path == "/api/pdf":
            params = parse_qs(url.query)
            self._pdf(params.get("id", [""])[0], params.get("tipo", ["ciclo"])[0])
        elif url.path == "/api/colaboradores":
            itens = listar_colaboradores(self.registros, self.mapa, self.nomes)
            self._json(200, {"total": len(itens), "colaboradores": itens})
        else:
            self._json(404, {"erro": "caminho nao encontrado"})

    def do_POST(self) -> None:
        if urlparse(self.path).path == "/api/gerar":
            self._gerar()
        else:
            self._json(404, {"erro": "caminho nao encontrado"})

    def _colaborador(self, consulta: str) -> None:
        if not consulta.strip():
            self._json(400, {"consulta": consulta, "erro": "Informe um id."})
            return

        token, lista, erro = buscar(consulta, self.registros, self.mapa)
        if erro:
            self._json(404, {"consulta": consulta, "erro": erro})
            return

        self._json(200, {
            "consulta": consulta.strip(),
            "token": token,
            "nome": self.nomes.get(token, ""),
            "total": len(lista),
            "registros": lista,
        })

    def _consolidado(self, consulta: str) -> None:
        """Junta os ciclos do colaborador com a evolucao calculada, para pre-visualizar."""
        if not consulta.strip():
            self._json(400, {"consulta": consulta, "erro": "Informe um id."})
            return

        token, lista, erro = buscar(consulta, self.registros, self.mapa)
        if erro:
            self._json(404, {"consulta": consulta, "erro": erro})
            return
        if not lista:
            self._json(404, {"consulta": consulta, "token": token,
                             "erro": "Este colaborador nao tem registro nos ciclos disponiveis."})
            return

        self._json(200, {
            "consulta": consulta.strip(),
            "token": token,
            "total": len(lista),
            "consolidado": pdi.montar_consolidado(lista),
        })

    def _pdi_existente(self, consulta: str) -> None:
        """PDIs ja gravados em disco para o colaborador (por ciclo e consolidado)."""
        if not consulta.strip():
            self._json(400, {"consulta": consulta, "erro": "Informe um id."})
            return

        token, _lista, erro = buscar(consulta, self.registros, self.mapa)
        if erro:
            self._json(404, {"consulta": consulta, "erro": erro})
            return

        self._json(200, {
            "consulta": consulta.strip(),
            "token": token,
            "ciclo": ler_pdi(pdi.SAIDA / f"PDI_{token}.md", "ciclo"),
            "consolidado": ler_pdi(pdi.SAIDA / f"PDI_{token}_consolidado.md", "consolidado"),
        })

    def _corpo(self) -> dict | None:
        try:
            tamanho = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return None
        if tamanho <= 0 or tamanho > MAX_CORPO:
            return None
        try:
            dados = json.loads(self.rfile.read(tamanho).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return None
        return dados if isinstance(dados, dict) else None

    def _gerar(self) -> None:
        dados = self._corpo()
        if dados is None:
            self._json(400, {"erro": "Envie um objeto JSON no corpo (token, id_ciclo, ...)."})
            return

        token, lista, erro = buscar(str(dados.get("token", "")), self.registros, self.mapa)
        if erro:
            self._json(404, {"erro": erro})
            return

        consolidado = bool(dados.get("consolidado"))
        if consolidado:
            if not lista:
                self._json(404, {"erro": "Este colaborador nao tem registro nos ciclos "
                                         "disponiveis.", "token": token})
                return
            escolhido = lista[-1]
        else:
            escolhido, problema = escolher(lista, dados.get("id_ciclo"))
            if problema:
                self._json(404, {"erro": problema, "token": token})
                return

        instrucoes = dados.get("instrucoes")
        instrucoes = instrucoes.strip()[:LIMITE_INSTRUCOES] if isinstance(instrucoes, str) else ""

        try:
            resultado = pdi.gerar_registro(
                escolhido,
                com_texto_livre=bool(dados.get("com_texto_livre")),
                forcar=bool(dados.get("forcar")),
                origem=f"painel ({token})",
                instrucoes=instrucoes,
                consolidado=consolidado,
                registros=lista,
            )
        except pdi.ArquivoExistente as falha:
            self._json(409, {"erro": str(falha), "token": token,
                             "id_ciclo": escolhido["id_ciclo"]})
            return
        except pdi.ConfiguracaoAusente as falha:
            self._json(500, {"erro": str(falha)})
            return
        except pdi.ErroPDI as falha:
            self._json(502, {"erro": str(falha), "token": token,
                             "id_ciclo": escolhido["id_ciclo"]})
            return
        except Exception as falha:  # noqa: BLE001 - nunca derruba o servidor por 1 pedido
            print(f"  erro ao gerar {token}: {falha!r}")
            self._json(500, {"erro": "falha inesperada ao gerar o PDI."})
            return

        self._json(200, {
            "token": token,
            "id_ciclo": escolhido["id_ciclo"],
            "ciclo_nome": escolhido.get("ciclo_nome") or "",
            "modelo": resultado["modelo"],
            "arquivo": resultado["arquivo"],
            "prompt_caracteres": resultado["prompt_caracteres"],
            "texto_livre": resultado["texto_livre"],
            "instrucoes": resultado["instrucoes"],
            "consolidado": resultado["modo"] == "consolidado",
            "ciclos": resultado["ciclos"],
            "texto": resultado["texto"],
        })

    def _pdf(self, consulta: str, tipo: str) -> None:
        """Gera o PDF (nine-box + dados + PDI) do PDI ja gravado, para baixar/compartilhar."""
        if not consulta.strip():
            self._json(400, {"consulta": consulta, "erro": "Informe um id."})
            return

        token, lista, erro = buscar(consulta, self.registros, self.mapa)
        if erro:
            self._json(404, {"consulta": consulta, "erro": erro})
            return
        if not lista:
            self._json(404, {"consulta": consulta, "erro": "Colaborador sem registros."})
            return

        tipo = "consolidado" if (tipo or "").lower() == "consolidado" else "ciclo"
        sufixo = "_consolidado" if tipo == "consolidado" else ""
        gravado = ler_pdi(pdi.SAIDA / f"PDI_{token}{sufixo}.md", tipo)
        if gravado is None:
            self._json(404, {"token": token, "erro": "Gere o PDI antes de baixar o PDF."})
            return

        meta = f'{gravado["modelo"]} · {tipo} · ciclos ' + ", ".join(map(str, gravado["ciclos"] or []))
        try:
            arquivo = gerar_pdf.gerar_pdf(
                nome=self.nomes.get(token, ""), token=token, registros=lista,
                texto_pdi=gravado["texto"], meta=meta,
            )
        except Exception as falha:  # noqa: BLE001 - nao derruba o servidor por 1 pedido
            print(f"  erro ao gerar PDF de {token}: {falha!r}")
            self._json(500, {"erro": "falha ao gerar o PDF."})
            return

        self._bytes(200, arquivo, "application/pdf", {
            "Content-Disposition": f'attachment; filename="PDI_{token}{sufixo}.pdf"',
        })

    def _json(self, status: int, corpo: dict) -> None:
        self._bytes(status, json.dumps(corpo, ensure_ascii=False).encode("utf-8"),
                    "application/json; charset=utf-8")

    def _arquivo(self, caminho: Path, content_type: str) -> None:
        try:
            self._bytes(200, caminho.read_bytes(), content_type)
        except OSError:
            self._json(500, {"erro": f"{caminho.name} nao pode ser lido"})

    def _bytes(self, status: int, corpo: bytes, content_type: str,
               headers: dict | None = None) -> None:
        try:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(corpo)))
            for nome, valor in (headers or {}).items():
                self.send_header(nome, valor)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(corpo)
        except (BrokenPipeError, ConnectionResetError):
            # o navegador desistiu da resposta; nao ha o que responder
            pass

    def log_message(self, formato: str, *args) -> None:
        print(f"  {self.address_string()} {formato % args}")


def main() -> None:
    pdi.carregar_env(pdi.ARQUIVO_ENV)

    registros, mapa = carregar()
    nomes = carregar_nomes()
    Painel.registros, Painel.mapa, Painel.nomes = registros, mapa, nomes
    Painel.colaboradores = listar_colaboradores(registros, mapa, nomes)

    try:
        servidor = ThreadingHTTPServer((HOST, PORTA), Painel)
    except OSError as erro:
        raise SystemExit(
            f"Nao consegui abrir a porta {PORTA}: {erro}\n"
            f"Talvez ja exista um painel rodando em http://{HOST}:{PORTA}"
        )

    total = sum(len(v) for v in registros.values())
    chave = "definida" if os.environ.get("GEMINI_API_KEY", "").strip() else "AUSENTE"
    print(f"painel em http://{HOST}:{PORTA}  "
          f"({len(registros)} colaboradores, {total} registros)")
    print(f"chave do Gemini: {chave}")
    print("Ctrl+C para parar.")
    try:
        servidor.serve_forever()
    except KeyboardInterrupt:
        print("\nparado.")
    finally:
        servidor.server_close()


if __name__ == "__main__":
    main()
