"""Previsões: calendário completo, rótulos do futuro real e critério de publicação."""
from datetime import date

import numpy as np
import pandas as pd
import pytest

from ml.backtest import tabela_avaliacao
from ml.features import build_panel_features, latest_week_snapshot
from ml.models import detect_anomalias, forecast_demanda, score_risco_predito, score_silencio_predito
from ml.pressao_rede import build_pressao_panel, make_pressao_labels
from ml.train import rotular_risco, separar_no_tempo, treinar

HOJE = date(2026, 12, 1)


def base(linhas):
    df = pd.DataFrame(linhas, columns=["municipio", "target", "epi_year", "epi_week", "tests", "positives"])
    return df.assign(notificacoes=np.nan)


def esparsa():
    """CUIABA tem exame toda semana; JUINA só nas SE 1, 2 e 6."""
    linhas = [("CUIABA", "dengue", 2026, w, 10, 0) for w in range(1, 11)]
    linhas += [("JUINA", "dengue", 2026, w, 4, p) for w, p in ((1, 0), (2, 3), (6, 2))]
    return base(linhas)


def serie(df, mun):
    return df[df["municipio"] == mun].set_index("epi_week")


def test_semana_sem_exame_vira_zero():
    j = serie(build_panel_features(esparsa(), hoje=HOJE), "JUINA")
    assert list(j.index) == list(range(1, 11))
    assert j.loc[4, "tests"] == 0
    assert j.loc[6, "tests_lag1"] == 0


def test_contador_sem_exame_zera_quando_ha_exame():
    j = serie(build_panel_features(esparsa(), hoje=HOJE), "JUINA")
    assert j["semanas_consec_sem_exame"].tolist() == [0, 0, 1, 2, 3, 0, 1, 2, 3, 4]


def test_semana_ausente_no_estado_inteiro_e_desconhecida():
    df = esparsa()
    p = build_panel_features(df[df["epi_week"] != 4], hoje=HOJE)
    assert serie(p, "CUIABA").loc[4, "tests"] != serie(p, "CUIABA").loc[4, "tests"]
    # O desfecho da SE 3 dependeria da SE 4: não é inventado.
    assert 3 not in serie(rotular_risco(p), "CUIABA").index


def test_virada_do_ano_de_53_semanas():
    df = base([("CUIABA", "dengue", 2025, w, 5, 0) for w in (52, 53)] + [("CUIABA", "dengue", 2026, 1, 5, 0)])
    p = build_panel_features(df, hoje=HOJE)
    assert list(zip(p["epi_year"], p["epi_week"])) == [(2025, 52), (2025, 53), (2026, 1)]


def test_rotulo_usa_as_duas_semanas_seguintes_reais():
    r = serie(rotular_risco(build_panel_features(esparsa(), hoje=HOJE)), "JUINA")
    # SE 2 tem positivos na própria semana, mas nada nas SE 3 e 4.
    assert r["y_alerta"].to_dict() == {1: 1, 2: 0, 3: 0, 4: 1, 5: 1, 6: 0, 7: 0, 8: 0}


def test_futuro_desconhecido_nao_vira_zero():
    r = rotular_risco(build_panel_features(esparsa(), hoje=HOJE))
    assert r["epi_week"].max() == 8
    p = make_pressao_labels(build_pressao_panel(esparsa(), hoje=HOJE))
    assert p["epi_week"].max() == 9


def test_atributos_nao_mudam_quando_chega_o_futuro():
    df = esparsa()
    ate7 = build_panel_features(df[df["epi_week"] <= 7], hoje=HOJE)
    tudo = build_panel_features(df, hoje=HOJE)
    tudo = tudo[tudo["epi_week"] <= 7].reset_index(drop=True)
    pd.testing.assert_frame_equal(ate7, tudo, check_dtype=False)


def test_serie_antiga_nao_e_prevista():
    df = pd.concat([esparsa(), base([("SINOP", "dengue", 2025, 30, 9, 4)])])
    assert "SINOP" not in set(latest_week_snapshot(build_panel_features(df, hoje=HOJE))["municipio"])


def test_semana_corrente_incompleta_fica_fora():
    p = build_panel_features(esparsa(), hoje=date(2026, 3, 4))  # quarta-feira da SE 9
    assert p["epi_week"].max() == 8


def test_anomalia_compara_com_as_semanas_anteriores():
    df = esparsa()
    df.loc[(df["municipio"] == "CUIABA") & (df["epi_week"] == 10), "tests"] = 40
    a = detect_anomalias(build_panel_features(df, hoje=HOJE))
    pico = a[(a["municipio"] == "CUIABA") & (a["metric"] == "tests")].iloc[0]
    assert pico["baseline_ma8"] == 10 and pico["tipo_anomalia"] == "alta_atipica"


def test_previsao_de_demanda_continua_da_ultima_semana():
    f = forecast_demanda(esparsa(), hoje=HOJE)
    assert f["forecast_epi_week"].tolist() == [11, 12, 13, 14]
    assert f["forecast_tests"].iloc[0] == pytest.approx(10, abs=1)


def painel_sintetico(com_sinal):
    rng = np.random.default_rng(0)
    n_t, n_m = 100, 40
    t = np.repeat(np.arange(n_t), n_m)
    x = rng.random(n_t * n_m)
    y = rng.random(len(x)) < (0.6 * x**3 if com_sinal else 0.15)
    return pd.DataFrame({"t": t, "x": x, "ref": rng.random(len(x)), "y": y.astype(int)})


def test_blocos_nao_se_sobrepoem_e_guardam_o_horizonte():
    b = separar_no_tempo(painel_sintetico(True), 2)
    assert b["treino"]["t"].max() + 2 < b["validacao"]["t"].min()
    assert b["validacao"]["t"].max() + 2 < b["teste"]["t"].min()


def test_modelo_com_sinal_e_publicado():
    bundle, a = treinar(painel_sintetico(True), ["x"], "y", 2, "ref")
    assert a["publicado"] and a["auc"] > 0.7 and 0 < bundle["threshold"] < 1


def test_modelo_sem_sinal_nao_e_publicado():
    _, a = treinar(painel_sintetico(False), ["x"], "y", 2, "ref")
    assert not a["publicado"] and "AUC" in a["motivo"]
    assert tabela_avaliacao("risco", a).loc[0, "status"] == "ok"


def test_poucos_eventos_nao_publica():
    df = painel_sintetico(True)
    df["y"] = 0
    bundle, a = treinar(df, ["x"], "y", 2, "ref")
    assert bundle is None and "poucos eventos" in a["motivo"]


def test_sem_modelo_a_tabela_sai_vazia_com_cabecalho():
    r = score_risco_predito(build_panel_features(esparsa(), hoje=HOJE), None)
    assert r.empty and "banda_risco" in r.columns
    assert score_silencio_predito().empty
