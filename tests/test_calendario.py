import pandas as pd

from etl import calendario as cal
from etl.build_weekly_from_gal import publish_weekly_inputs, resumir_resultados, weekly_from_dw_agg


def _csv(p, linhas):
    pd.DataFrame(linhas, columns=["epi_year", "epi_week", "target", "municipio", "tests", "positives"]).to_csv(p, index=False)


def test_arquivo_sem_registro_e_convertido_uma_unica_vez(tmp_path):
    p = tmp_path / "sinan_weekly_municipio.csv"
    _csv(p, [(2026, 1, "dengue", "CUIABA", 1, 0), (2026, 2, "dengue", "CUIABA", 2, 0)])
    assert not cal.eh_oficial(tmp_path, p.name)
    assert cal.migrar_arquivos(tmp_path) == [p.name]
    d = pd.read_csv(p)
    # ISO 2026-S1 (29/12 a 04/01) = SE 53 de 2025; ISO S2 = SE 1
    assert list(zip(d.epi_year, d.epi_week)) == [(2025, 53), (2026, 1)]
    assert cal.migrar_arquivos(tmp_path) == []
    assert list(pd.read_csv(p).epi_week) == [53, 1]
    assert cal.aproximado_ate(tmp_path, p.name) == (2026, 1)


def test_arquivo_novo_registrado_nao_e_tocado(tmp_path):
    p = tmp_path / "sim_weekly_municipio.csv"
    _csv(p, [(2026, 1, "x", "CUIABA", 1, 0)])
    cal.registrar(tmp_path, p.name)
    assert cal.migrar_arquivos(tmp_path) == [] and cal.aproximado_ate(tmp_path, p.name) is None


def test_publicacao_substitui_toda_a_janela_e_nao_mistura_calendarios(tmp_path):
    for nome in ("weekly_tests_by_target_municipio.csv", "positivity_by_target_epiweek_municipio.csv"):
        _csv(tmp_path / nome, [
            (2023, 10, "dengue", "CUIABA", 7, 3),
            (2026, 10, "dengue", "SINOP", 99, 0),   # dentro da janela: sai, mesmo sem dado novo nela
        ])
    novo = pd.DataFrame([(2026, 5, "dengue", "CUIABA", 4, 1), (2026, 20, "dengue", "CUIABA", 5, 2)],
                        columns=["epi_year", "epi_week", "target", "municipio", "tests", "positives"])
    publish_weekly_inputs(novo.drop(columns="positives"), novo, tmp_path)
    d = pd.read_csv(tmp_path / "positivity_by_target_epiweek_municipio.csv")
    assert sorted(zip(d.epi_year, d.epi_week, d.tests)) == [(2023, 10, 7), (2026, 5, 4), (2026, 20, 5)]
    assert cal.eh_oficial(tmp_path, "positivity_by_target_epiweek_municipio.csv")
    assert cal.aproximado_ate(tmp_path, "positivity_by_target_epiweek_municipio.csv") == (2026, 4)


def test_agregado_do_dw_conta_positivos_pela_regra_unica():
    base = dict(epi_year=2026, epi_week=30, municipio="GLORIA D''OESTE", n_liberados=1, metodologia_raw="")
    linhas = [
        dict(agravo_raw="tuberculose", exame_raw="teste rápido molecular para tuberculose", resultado="MTB DETECTADO|Rifampicina não detectada", n_registros=3),
        dict(agravo_raw="tuberculose", exame_raw="teste rápido molecular para tuberculose", resultado="MTB não detectado", n_registros=5),
        dict(agravo_raw="hepatite b", exame_raw="hepatite b, anti-hbs", resultado="Reagente", n_registros=8),
        dict(agravo_raw="hepatite b", exame_raw="hepatite b, hbsag", resultado="Reagente", n_registros=2),
        dict(agravo_raw="agravo novo", exame_raw="exame sem regra", resultado="Detectável", n_registros=1),
        dict(agravo_raw="dengue", exame_raw="dengue, igm", resultado="", n_registros=4),
    ]
    agg = resumir_resultados(pd.DataFrame([{**base, **l} for l in linhas]))
    _, pos = weekly_from_dw_agg(agg)
    p = pos.set_index("target")
    assert p.loc["tuberculose", ["tests", "positives", "negatives"]].tolist() == [8, 3, 5]
    assert p.loc["hepatite_b_hbv", ["tests", "positives"]].tolist() == [10, 2]  # anti-HBs não é infecção
    assert p.loc["dengue", ["tests", "positives", "negatives"]].tolist() == [4, 0, 0]
    assert p.loc["agravo_novo_exame_sem_regra", "positives"] == 1
    assert set(pos["municipio"]) == {"GLORIA D'OESTE"}
