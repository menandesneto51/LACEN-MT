"""SE oficial (MS): domingo a sábado; pertence ao ano que contém sua quarta-feira."""
from datetime import date, timedelta

import pandas as pd
import pytest

from etl import epi_week as ew


@pytest.mark.parametrize("dia,se", [
    (date(2026, 1, 3), (2025, 53)),
    (date(2026, 1, 4), (2026, 1)),
    (date(2026, 9, 5), (2026, 35)),   # sábado encerra a semana
    (date(2026, 9, 6), (2026, 36)),   # domingo abre a seguinte
    (date(2024, 12, 28), (2024, 52)),
    (date(2024, 12, 29), (2025, 1)),
    (date(2020, 12, 31), (2020, 53)),
])
def test_calendario_oficial(dia, se):
    assert ew.date_to_epi(dia) == se


def test_inicio_e_fim_sao_inversos_em_toda_a_serie():
    d = date(2009, 1, 1)
    while d < date(2032, 1, 1):
        y, w = ew.date_to_epi(d)
        ini, fim = ew.inicio_se(y, w), ew.fim_se(y, w)
        assert ini <= d <= fim and ini.isoweekday() == 7 and (fim - ini).days == 6
        d += timedelta(days=1)


def test_ano_com_53_semanas_na_virada():
    assert ew.semanas_no_ano(2025) == 53 and ew.semanas_no_ano(2026) == 52
    assert ew.shift_se(2025, 53, 1) == (2026, 1)
    assert ew.shift_se(2025, 52, 1) == (2025, 53)
    assert ew.shift_se(2026, 1, -1) == (2025, 53)
    assert ew.shift_se(2024, 52, 1) == (2025, 1)


def test_ultima_semana_completa():
    assert ew.semana_completa_mais_recente(date(2026, 9, 5)) == (2026, 34)  # sábado: ainda em curso
    assert ew.semana_completa_mais_recente(date(2026, 9, 6)) == (2026, 35)


def test_atrasos():
    assert ew.atraso_semanas((2026, 1), (2025, 53)) == 1
    assert ew.atraso_dias_desde_fim_se(2026, 35, date(2026, 9, 8)) == 3


def test_serie_igual_ao_escalar_e_aceita_vazio():
    dias = pd.Series(pd.date_range("2019-12-20", "2027-01-10")).astype("datetime64[ns]")
    epi = ew.series_to_epi(dias)
    assert list(zip(epi["year"], epi["week"])) == [ew.date_to_epi(d.date()) for d in dias]
    epi = ew.series_to_epi(pd.Series([pd.NaT, pd.Timestamp("2026-09-06")]))
    assert pd.isna(epi["year"].iloc[0]) and epi["week"].iloc[1] == 36


def test_conversao_iso_escolhe_a_se_com_seis_dos_sete_dias():
    for y, w in [(2026, 1), (2026, 36), (2025, 52), (2020, 53), (2021, 1)]:
        dias = [date.fromisocalendar(y, w, i) for i in range(1, 8)]
        alvo = ew.iso_para_se(y, w)
        assert sum(ew.date_to_epi(d) == alvo for d in dias) == 6


def test_conversao_iso_nao_junta_semanas_distintas():
    d, vistas = date(2009, 1, 5), []
    while d < date(2031, 1, 1):
        vistas.append(ew.iso_para_se(*d.isocalendar()[:2]))
        d += timedelta(days=7)
    assert len(vistas) == len(set(vistas))


def test_sql_segue_a_mesma_formula():
    """Reproduz em Python a aritmética do T-SQL (DATEDIFF/DATEADD/DATEPART dayofyear)."""
    ano, sem = ew.sql_epi_exprs("[d]")
    assert "iso_week" not in (ano + sem).lower() and "weekday" not in (ano + sem).lower()
    base = date(1899, 12, 31)
    assert base.isoweekday() == 7 and "18991231" in ano
    d = date(2015, 1, 1)
    while d < date(2031, 1, 1):
        quarta = base + timedelta(days=(d - base).days // 7 * 7 + 3)
        assert (quarta.year, (quarta.timetuple().tm_yday - 1) // 7 + 1) == ew.date_to_epi(d)
        d += timedelta(days=1)
