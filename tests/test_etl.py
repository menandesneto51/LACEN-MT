"""Janela relida do DW, backup da migração e regra única nos classificadores."""
from argparse import Namespace
from datetime import date

import pandas as pd
import pytest

from etl.calendario import migrar_arquivos, registrar
from etl.run_etl_dw import janela_semanas
from lacen_analysis_pipeline_completo_corrigido import classify_outcome

HOJE = date(2026, 12, 29)
POSITIVIDADE = "positivity_by_target_epiweek_municipio.csv"


def test_primeira_execucao_rele_desde_2024(tmp_path):
    args = Namespace(desde_ano=None, weeks_back=16)
    assert janela_semanas(args, tmp_path, HOJE) == 157  # SE 1/2024 a SE 52/2026
    registrar(tmp_path, POSITIVIDADE)
    assert janela_semanas(args, tmp_path, HOJE) == 16


def test_base_so_convertida_ainda_precisa_ser_relida(tmp_path):
    args = Namespace(desde_ano=None, weeks_back=16)
    registrar(tmp_path, POSITIVIDADE, (2026, 36))
    assert janela_semanas(args, tmp_path, HOJE) == 157
    registrar(tmp_path, POSITIVIDADE, (2023, 52))
    assert janela_semanas(args, tmp_path, HOJE) == 16


def test_desde_ano_tem_prioridade(tmp_path):
    registrar(tmp_path, POSITIVIDADE)
    assert janela_semanas(Namespace(desde_ano=2026, weeks_back=16), tmp_path, HOJE) == 52


def test_migracao_guarda_o_original(tmp_path):
    p = tmp_path / POSITIVIDADE
    pd.DataFrame({"epi_year": [2026], "epi_week": [10], "tests": [3]}).to_csv(p, index=False)
    original = p.read_bytes()
    migrar_arquivos(tmp_path)
    migrar_arquivos(tmp_path)
    assert (tmp_path / "backup_iso" / POSITIVIDADE).read_bytes() == original


@pytest.mark.parametrize("texto,esperado", [
    ("Detectável", "positive"),
    ("Não Detectável", "negative"),
    ("Não reagente", "negative"),
    ("MTB detectado, rifampicina não detectada", "positive"),
    ("Inconclusivo", "inconclusive"),
])
def test_pipeline_de_analise_usa_a_mesma_leitura(texto, esperado):
    assert classify_outcome(texto, "tuberculose") == esperado
