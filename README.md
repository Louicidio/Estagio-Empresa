# Painel de PDI

Ferramenta local para consultar avaliações de desempenho e gerar **PDIs** (Planos de
Desenvolvimento Individual) com apoio do Gemini. Roda na própria máquina, sem build, sem
banco de dados e sem autenticação — é uma ferramenta interna de RH.

A entrada é uma exportação em XLSX de uma plataforma de avaliação de desempenho; o
repositório inclui uma base fictícia para demonstração.

## O que o painel faz

**Busca e seleção.** Uma barra de busca filtra os colaboradores por nome, token, id, cargo
ou área. A lista mostra também um selo indicando se o PDI daquele colaborador já foi gerado
(e se é de um ciclo ou consolidado).

**Perfil.** Ao escolher alguém, aparecem cargo, nível, área e o nine-box final do ciclo.
Quando o colaborador tem vários ciclos, há um seletor de ciclo e a caixa *"Consolidar as
avaliações (trajetória)"*, que junta todos os ciclos num único PDI.

**Nine-box.** Gráfico de dispersão com comportamentos no eixo vertical e entregas no
horizontal. Plota a posição de cada ciclo, permitindo ver a movimentação do colaborador
entre anos. Tem suporte a teclado e tooltip por ponto.

**PDI.** O botão *Gerar PDI* envia o registro pseudonimizado ao Gemini e exibe o texto
gerado. Se já existir um PDI salvo, o botão vira *Regenerar* — nada é sobrescrito sem
confirmação. O campo *Orientações para esta geração* permite passar instruções extras
apenas para aquela chamada.

**Ações sobre o PDI.** Copiar texto, baixar PDF, enviar por e-mail e compartilhar por
WhatsApp (o compartilhamento usa a API nativa do navegador quando disponível).

**Tema.** Alterna entre claro e escuro, com a preferência guardada no navegador.

**Exportação em PDF.** `gerar_pdf.py` monta um documento com o nine-box desenhado,
a tabela de dados dos ciclos e o texto do PDI, pronto para impressão ou envio.

## Como rodar

Pré-requisitos: Python 3.11+ e as fontes DejaVu (usadas no PDF):

```bash
sudo apt install fonts-dejavu-core
```

Na raiz do projeto:

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt

cp .env.exemplo .env          # preencha GEMINI_API_KEY (só necessário para gerar PDI)

.venv/bin/python preparar_prompt.py    # gera saida/ a partir da planilha
.venv/bin/python servidor_pdi.py       # abre em http://127.0.0.1:8765
```

`preparar_prompt.py` só precisa rodar de novo quando a planilha de entrada mudar.
Sem `saida/payload_pdi.jsonl` o servidor não sobe. Sem a chave do Gemini o painel abre e
navega normalmente; apenas *Gerar PDI* falha.

## Dados de entrada

O repositório traz `entrada/avaliacao_exemplo.xlsx`: uma base **fictícia** (10
colaboradores, 3 ciclos) com o mesmo esquema da exportação esperada, apenas para o projeto
rodar e ser demonstrado. Ela já inclui os casos que o código trata — registros sem nota e
percentuais corrompidos pelo bug de escala.

Para usar dados reais, coloque a exportação em `entrada/avaliacao.xlsx`. Quando esse
arquivo existe, o `dados.py` passa a usá-lo no lugar do exemplo, e o `preparar_prompt.py` o
consome automaticamente. Ele não é versionado (ver `.gitignore`).

O esquema esperado tem cinco abas: `ciclo`, `ciclo_colaborador`,
`ciclo_colaborador_avaliacao`, `ciclo_colaborador_competencia` e
`ciclo_colaborador_nine_box`.

## Acessar de outro dispositivo

O servidor escuta só em `127.0.0.1`. O painel expõe dados de RH, então **não o exponha na
internet** — use apenas a rede local.

Túnel SSH (na máquina do painel, `sudo apt install openssh-server`), e no cliente:

```bash
ssh -N -L 8765:127.0.0.1:8765 usuario@IP_DA_MAQUINA
```

Ou, sem instalar SSH, publicando a porta apenas na LAN:

```bash
socat TCP-LISTEN:8080,bind=$(hostname -I | awk '{print $1}'),reuseaddr,fork TCP:127.0.0.1:8765
```

## Estrutura

| Arquivo | Papel |
| --- | --- |
| `dados.py` | Leitura e auditoria da planilha (somente leitura, não imprime PII) |
| `preparar_prompt.py` | Transforma a planilha no payload pseudonimizado |
| `gerar_pdi.py` | Cliente da API do Gemini (também usável pela CLI) |
| `servidor_pdi.py` | Servidor HTTP e endpoints do painel |
| `painel_pdi.html` | Interface completa em um arquivo, sem dependências |
| `gerar_pdf.py` | Geração do PDF (nine-box + dados + PDI) |
| `entrada/avaliacao_exemplo.xlsx` | Base fictícia de demonstração (10 colaboradores) |

Endpoints: `/api/colaboradores`, `/api/colaborador`, `/api/consolidado`, `/api/pdi`,
`/api/pdf` e `POST /api/gerar`.

## Privacidade

- O payload enviado ao Gemini é pseudonimizado: usa tokens (`C0492`), nunca nomes.
- Nomes ficam só em `saida/_nomes.csv`, para exibir no painel, e não entram no prompt.
- Texto livre (observações) não vai no prompt sem `--com-texto-livre`.
- `.env`, `saida/`, `relatorios/` e a planilha real (`entrada/avaliacao.xlsx`) estão no
  `.gitignore`.

> A camada gratuita do Gemini pode usar o conteúdo para melhorar produtos e admite revisão
> humana. Use dados sintéticos no tier gratuito; dados reais apenas em tier pago e com
> autorização formal.

## CLI

```bash
.venv/bin/python gerar_pdi.py --seco                       # monta o prompt, não chama a API
.venv/bin/python gerar_pdi.py --token C0492                # PDI de um ciclo
.venv/bin/python gerar_pdi.py --token C0492 --consolidado  # PDI único dos ciclos
```

Os ciclos considerados estão fixos em `CICLOS = [27, 158, 232]` no topo de
`preparar_prompt.py`; ajuste se a planilha usar outros.
