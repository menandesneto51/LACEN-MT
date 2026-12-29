# Correção dos cálculos — plano

**Goal:** implementar `docs/superpowers/specs/2026-12-29-correcao-calculos-design.md`.
**Architecture:** quatro módulos pequenos e testados (semana, resultado, município, qualidade) consumidos pelos scripts existentes.
**Tech Stack:** Python, pandas, scikit-learn, Streamlit, pytest.
**Execução:** nesta sessão, teste antes do código.

## Review Focus
- Virada de ano com 53 semanas.
- Texto misto ("MTB detectado, rifampicina não detectada") e negação ("não positiva").
- Primeira execução com arquivos no calendário antigo.
- Município homônimo/variação de grafia ("D''OESTE", "D OESTE", "POXOREU").
- SINAN sem carga do agravo na SE.

## Tarefas
- [ ] 1. `etl/epi_week.py`: `date_to_epi`, `inicio_se`, `fim_se`, `semanas_no_ano`, `shift_se`, `series_to_epi`, `iso_para_se`, `sql_epi_exprs`; trocar todos os usos ISO.
- [ ] 2. `lacen_resultado.py`: `classificar_resultado(campos) -> positivo|negativo|indeterminado`; usar em marcadores, ETL e pipeline.
- [ ] 3. `lacen_municipios.py`: `canonico`, `eh_mt`, `separar_mt`; aplicar na integração e na leitura do painel.
- [ ] 4. `lacen_sinan.py`: disponibilidade por agravo e SE; aplicar em divergência, indicadores e alerta.
- [ ] 5. `ml/`: painel com calendário completo, rótulos, divisão treino/validação/teste, critério de publicação.
- [ ] 6. `lacen_qualidade.py` + bloqueio nos três scripts de envio; ETL com `--desde-ano`.
- [ ] 7. Painel: aviso de dados anteriores à correção; README; CI; verificação completa.
