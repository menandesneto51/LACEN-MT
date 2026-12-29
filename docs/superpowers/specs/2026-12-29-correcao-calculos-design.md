# Correção dos cálculos — desenho

**Por quê:** o alerta do CIEVS usa positividade, semana, SINAN, municípios e previsões. A avaliação
de 29/12/2026 encontrou erro em todos. O objetivo é que cada número publicado seja correto ou venha
marcado como indisponível.

## O que muda

| Tema | Decisão |
|---|---|
| Semana | Calendário oficial do MS (domingo–sábado; a SE pertence ao ano que contém sua quarta-feira) em todo o sistema, a partir de uma única biblioteca (`etl/epi_week.py`). |
| Positivos | Uma regra só (`lacen_resultado.py`), aplicada campo a campo. O DW devolve os textos agrupados e o Python classifica. Marcador que não indica infecção (ex.: anti-HBs) não conta como positivo. |
| SINAN | Sem carga do agravo na SE: "SINAN indisponível até a SE X"; não gera lacuna nem cobrança ao município. |
| Municípios | Nome canônico único (`lacen_municipios.py`); residentes fora de MT saem de rankings e alertas e ficam em arquivo próprio. |
| Previsões | Séries com todas as semanas do calendário, sem informação do futuro, limiar escolhido em validação e medido em teste separado. Previsão que não passa no critério não é publicada. |
| Proteção | Testes automáticos e bloqueio do envio quando a positividade desaba, o GAL está atrasado ou o calendário é o antigo. |

**Fora do escopo:** visual, divisão de arquivos grandes, carga nova do SINAN a partir do DW.

## Abordagens consideradas

1. **Corrigir na origem e recalcular (escolhida).** Exige rodar o ETL na VPN, mas os números ficam certos.
2. Corrigir só na exibição. Rápido, mas os positivos perdidos no DW não são recuperáveis depois de agregados.
3. Reescrever o pipeline. Risco alto e sem ganho para este problema.

## Transição do calendário

`saida_pipeline/calendario_se.json` registra o calendário de cada arquivo semanal. Sem registro = ISO (antigo).
Na primeira execução o ETL recalcula o GAL desde 2024 (ou `--desde-ano`). O que não pode ser recalculado
dali (GAL anterior, SINAN, SIM, clima) é convertido para a SE oficial que contém 6 dos 7 dias da semana
antiga e fica registrado como aproximado. Nunca se misturam os dois calendários no mesmo arquivo.

## Bloqueio do envio

Bloqueia: calendário antigo; GAL com mais de 2 SE de atraso; positividade das últimas 8 SE abaixo de 25%
da referência histórica. Avisa sem bloquear: SINAN atrasado; agravo com muitos exames e nenhum positivo.
Uma pessoa pode liberar com `--forcar-envio`.
