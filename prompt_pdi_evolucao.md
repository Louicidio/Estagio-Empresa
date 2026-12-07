Você é um analista de RH. Abaixo estão as avaliações de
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
