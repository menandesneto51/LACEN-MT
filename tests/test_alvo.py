"""Cada exame conta pelo que foi testado, não pelo agravo do pedido."""
import pytest

from etl.build_weekly_from_gal import infer_target, resumir_resultados, weekly_from_dw_agg
import pandas as pd


@pytest.mark.parametrize("pedido,exame,alvo", [
    ("DENGUE", "Dengue, IgM", "dengue"),
    ("DENGUE", "Oropouche, Biologia Molecular", "oropouche"),
    ("DENGUE", "Mayaro, Biologia Molecular", "mayaro"),
    ("DENGUE", "Chikungunya, IgM", "chikungunya"),
    ("DENGUE", "Febre do Nilo Ocidental, Biologia Molecular", "febre_nilo_ocidental"),
    ("CHIKUNGUNYA", "Dengue, IgM", "dengue"),
    ("DENGUE", "Pesquisa de Arbovírus (ZDC)", "dengue"),
    ("COVID-19", "Vírus Respiratórios", "sars_cov_2"),
    ("DENGUE", "Vírus Respiratórios", "v_rus_respirat_rios"),
    ("TUBERCULOSE", "Cultura para Fungos", "cultura_para_fungos"),
    ("MENINGITE", "Bactérias, Cultura", "meningite"),
    ("DENGUE", "", "dengue"),
    ("RAIVA", "Raiva", "raiva_raiva"),
    ("", "", "nao_classificado"),
])
def test_alvo(pedido, exame, alvo):
    assert infer_target(pedido, exame) == alvo


def test_oropouche_positivo_nao_soma_em_dengue():
    bruto = pd.DataFrame({
        "epi_year": 2026, "epi_week": 10, "municipio": "SINOP", "agravo_raw": "dengue",
        "exame_raw": ["oropouche, biologia molecular", "dengue, igm"],
        "metodologia_raw": ["rt-pcr em tempo real", "enzimaimunoensaio"],
        "resultado": ["Detectável", "Não reagente"], "n_registros": [2, 5], "n_liberados": [2, 5],
    })
    pos = weekly_from_dw_agg(resumir_resultados(bruto))[1].set_index("target")
    assert pos.loc["oropouche", "positives"] == 2
    assert pos.loc["dengue", ["tests", "positives"]].tolist() == [5, 0]
