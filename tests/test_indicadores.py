"""Indicadores da rede: denominadores, repetição, risco e canal endêmico."""
import pandas as pd
import pytest

import lacen_indicadores as L
from etl.epi_week import shift_se
from lacen_integracao_final_only import _nivel_maximo

POP = pd.DataFrame({"municipio": ["CUIABA", "SINOP"], "ano": 2025, "populacao": [600_000, 200_000]})


def _semanal(n=110, fim=(2026, 20), exames=10, positivos=2, municipio="CUIABA", alvo="dengue"):
    linhas = [(*shift_se(*fim, -k), alvo, municipio, exames, positivos) for k in range(n)]
    d = pd.DataFrame(linhas, columns=["epi_year", "epi_week", "target", "municipio", "tests", "positives"])
    return d.assign(notificacoes=0.0, obitos_sim=0.0, risco_composto=0.0)


def _sinan(por_semana, alvo="tuberculose", fim=(2026, 20), semanas=400, municipio="CUIABA"):
    linhas = [(*shift_se(*fim, -k), alvo, municipio, por_semana) for k in range(semanas)]
    return pd.DataFrame(linhas, columns=["epi_year", "epi_week", "target", "municipio", "notificacoes_sinan"])


def test_populacao_repete_ultimo_ano():
    p = L.completar_populacao(POP, [2024, 2026, 2027]).set_index(["municipio", "ano"])["populacao"]
    assert p["CUIABA", 2026] == p["CUIABA", 2027] == 600_000
    assert ("CUIABA", 2024) not in p.index  # não inventa o passado


def test_populacao_entra_uma_vez_na_taxa_anual():
    w = _semanal(20, exames=100, positivos=40)
    a = L.resumo_anual(w, POP).iloc[0]
    assert a["populacao"] == 800_000
    assert a["incidencia_100k"] == pytest.approx(800 / 800_000 * 1e5)


def test_taxa_de_2026_e_preenchida():
    w = _semanal(1).assign(populacao=float("nan"), solicitacoes_100k=float("nan"))
    out = L.preencher_taxas(w, POP).iloc[0]
    assert out["solicitacoes_100k"] == pytest.approx(10 / 600_000 * 1e5)


def test_notificacao_nao_se_repete_entre_exames_do_agravo():
    w = pd.concat([_semanal(1, alvo="tuberculose", exames=9), _semanal(1, alvo="tuberculose_cultura", exames=3)])
    w = w.assign(agravo_sinan="tuberculose", notificacoes=5.0, obitos_sim=1.0, sinan_disponivel=True)
    out = L.sem_repetir_notificacao(w).set_index("target")
    assert out["notificacoes"].sum() == 5 and out["obitos_sim"].sum() == 1
    assert out.loc["tuberculose", "notificacoes"] == 5
    assert not out.loc["tuberculose_cultura", "sinan_disponivel"]  # não informado, e não zero


def test_agravo_sem_correspondencia_no_sinan_nao_e_agrupado():
    w = pd.concat([_semanal(1, alvo="fungos"), _semanal(1, alvo="raiva")]).assign(agravo_sinan="", obitos_sim=1.0)
    assert L.sem_repetir_notificacao(w)["obitos_sim"].sum() == 2


def test_risco_sem_evidencia_nao_e_critico():
    r = pd.DataFrame({
        "positives_8sem": [0, 1, 0], "notificacoes_8sem": [0, 0, None],
        "banda_risco": ["Crítico", "Crítico", "Baixo"], "faixa_risco": ["alto_alerta", "alto_alerta", "habitual"],
    })
    out = L.limitar_risco_sem_evidencia(r)
    assert out["banda_risco"].tolist() == ["Moderado", "Crítico", "Baixo"]
    assert out["faixa_risco"].tolist() == ["atencao", "alto_alerta", "habitual"]


def test_nivel_maximo_nao_e_alfabetico():
    assert _nivel_maximo(pd.Series(["habitual", "alerta", "atencao"])) == "alerta"
    assert _nivel_maximo(pd.Series(["alerta", "alto_alerta"])) == "alto_alerta"


def test_semana_parcial_nao_fecha_a_janela():
    w = _semanal(20)
    w.loc[w["epi_week"].eq(20), "tests"] = 2
    assert L.ultima_consolidada(w) == (2026, 19)


def test_ano_mal_lido_nao_gera_positividade():
    w = _semanal(200, exames=50, positivos=10)
    w.loc[w["epi_year"] >= 2025, "positives"] = 0
    assert L.anos_com_leitura(w).isdisjoint({2025, 2026})
    t = L.indicadores_agravo(w, POP, (2026, 20)).iloc[0]
    assert t["periodo_positividade"] == "2024" and t["positividade"] == pytest.approx(0.2)
    assert pd.isna(t["positivos"])


def test_variacao_anual_so_quando_comparavel():
    w = _semanal()
    assert L.indicadores_agravo(w, POP, (2026, 20)).at[0, "variacao"] == 0
    assert pd.isna(L.indicadores_agravo(w, POP, (2026, 20), comparar=False).at[0, "variacao"])


def test_municipios_incluem_quem_nao_envia():
    t = L.indicadores_municipio(_semanal(), POP, (2026, 20)).set_index("municipio")
    assert len(t) == 142
    assert t.loc["CUIABA", "situacao"] == "Regular" and t.loc["CUIABA", "semanas_com_envio"] == 52
    assert t.loc["SINOP", "situacao"] == "Sem envio" and pd.isna(t.loc["SINOP", "semanas_sem_exame"])


def test_exames_por_notificacao_acha_municipio_sem_exame():
    s = pd.concat([_sinan(2), _sinan(1, municipio="SINOP")])
    a, m, fim = L.exames_por_notificacao(_semanal(alvo="tuberculose"), s)
    assert fim == (2026, 16)
    assert a.at[0, "notificacoes"] == 156 and a.at[0, "exames"] == 520
    assert m[m["sem_exame"]]["municipio"].tolist() == ["SINOP"]


def test_agravo_sem_carga_nao_entra_no_cruzamento():
    s = pd.concat([_sinan(2), _sinan(50, alvo="dengue", fim=(2020, 20))])
    a, _, _ = L.exames_por_notificacao(_semanal(), s)
    assert "Dengue" not in a["agravo"].tolist()


def test_canal_classifica_so_semana_consolidada():
    s = _sinan(4)
    s.loc[s["epi_year"].eq(2026) & s["epi_week"].eq(10), "notificacoes_sinan"] = 9
    c = L.canal_endemico(s, "tuberculose").set_index("semana")
    assert c.loc[10, "zona"] == "Acima do canal" and c.loc[9, "zona"] == "Sucesso"
    assert c.loc[17, "zona"] == "" and not c.loc[17, "consolidada"]
    assert L.canal_endemico(s, "dengue").empty


def test_completude():
    c = L.completude({"GAL": _semanal(10), "SINAN": _sinan(1, fim=(2026, 10), semanas=10)}, anos=1).set_index("base")
    assert c.loc["GAL", "completude"] == 0.5 and c.loc["SINAN", "ultima_semana"] == "2026-SE10"
