# -*- coding: utf-8 -*-
"""Semana epidemiológica oficial (Ministério da Saúde) — fonte única do sistema.

A SE vai de **domingo a sábado** e pertence ao ano que contém a sua quarta-feira
(equivale a dizer que a SE 1 é a primeira com ao menos quatro dias em janeiro).
Não usar `isocalendar()` nem `DATEPART(iso_week, …)`: a semana ISO começa na
segunda e, em anos como 2026, tem numeração uma unidade à frente da oficial.

A SE de referência operacional é a **última semana completa** relativa a `hoje`
(a semana corrente ainda em curso não é tratada como “atual” sem banner).

Âncora temporal GAL: a SE do exame é calculada pela **data da solicitação**
(`Data_Solicitacao*`); coleta/liberação seguem para TAT e frescor do extract.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Iterable, Optional, Tuple, Union

import pandas as pd

DateLike = Union[date, datetime, None]

# Ordem de preferência para âncora da SE no GAL (solicitação primeiro).
GAL_SE_DATE_CANDIDATES: tuple[str, ...] = (
    "Data_Solicitacao_dt",
    "Data_Solicitacao",
    "Data_da_Solicitacao",
    "Dt_Solicitacao",
    "Data_Pedido",
    "Data_Requisicao",
    # Fallbacks se a view não expuser solicitação
    "Data_Coleta_dt",
    "Data_Coleta",
    "Data_Liberacao_dt",
    "Data_Liberacao",
)


def pick_gal_se_date_col(columns: Iterable[str]) -> Optional[str]:
    """Primeira coluna disponível para calcular SE a partir do GAL."""
    cols = set(columns)
    for name in GAL_SE_DATE_CANDIDATES:
        if name in cols:
            return name
    return None


def gal_se_date_is_solicitacao(col: str | None) -> bool:
    """True se a coluna escolhida é de solicitação (não fallback coleta/liberação)."""
    if not col:
        return False
    c = col.casefold()
    return "solicit" in c or "pedido" in c or "requisic" in c


def _as_date(d: DateLike = None) -> date:
    if d is None:
        return date.today()
    if isinstance(d, datetime):
        return d.date()
    return d


def _inicio_semana(d: date) -> date:
    """Domingo que abre a semana de `d`."""
    return d - timedelta(days=d.isoweekday() % 7)


def date_to_epi(d: DateLike = None) -> Tuple[int, int]:
    """Retorna (ano_se, semana_epidemiologica) oficial para a data."""
    quarta = _inicio_semana(_as_date(d)) + timedelta(days=3)
    return quarta.year, (quarta.timetuple().tm_yday - 1) // 7 + 1


def inicio_se(ano: int, semana: int) -> date:
    """Domingo de abertura da SE (4 de janeiro sempre cai na SE 1)."""
    return _inicio_semana(date(int(ano), 1, 4)) + timedelta(weeks=int(semana) - 1)


def fim_se(ano: int, semana: int) -> date:
    """Sábado de encerramento da SE."""
    return inicio_se(ano, semana) + timedelta(days=6)


def semanas_no_ano(ano: int) -> int:
    """52 ou 53, conforme o calendário oficial."""
    return (inicio_se(int(ano) + 1, 1) - inicio_se(ano, 1)).days // 7


def shift_se(ano: int, semana: int, delta: int) -> Tuple[int, int]:
    """Soma `delta` semanas, respeitando anos de 52 e de 53 semanas."""
    return date_to_epi(inicio_se(ano, semana) + timedelta(weeks=int(delta)))


def series_to_epi(datas: pd.Series) -> pd.DataFrame:
    """Versão vetorizada: DataFrame com `year` e `week` (Int64) no índice original."""
    dt = pd.to_datetime(datas, errors="coerce")
    if getattr(dt.dt, "tz", None) is not None:
        dt = dt.dt.tz_localize(None)
    dt = dt.dt.normalize()
    quarta = dt + pd.to_timedelta(3 - (dt.dt.day_of_week + 1) % 7, unit="D")
    return pd.DataFrame({
        "year": quarta.dt.year.astype("Int64"),
        "week": ((quarta.dt.day_of_year - 1) // 7 + 1).astype("Int64"),
    }, index=dt.index)


def iso_para_se(ano_iso: int, semana_iso: int) -> Tuple[int, int]:
    """SE oficial que contém 6 dos 7 dias (segunda a sábado) de uma semana ISO.

    Só para converter agregados antigos cuja data original não existe mais.
    """
    return date_to_epi(date.fromisocalendar(int(ano_iso), int(semana_iso), 1))


def sql_epi_exprs(data_sql: str) -> Tuple[str, str]:
    """Expressões T-SQL (ano, semana) da SE oficial, independentes de DATEFIRST.

    31/12/1899 foi um domingo: contar dias a partir dele acha o início da semana.
    """
    quarta = (
        f"DATEADD(day, (DATEDIFF(day, '18991231', {data_sql}) / 7) * 7 + 3, '18991231')"
    )
    return f"YEAR({quarta})", f"((DATEPART(dayofyear, {quarta}) - 1) / 7 + 1)"


def ano_se(d: DateLike = None) -> int:
    return date_to_epi(d)[0]


def semana_epidemiologica(d: DateLike = None) -> int:
    return date_to_epi(d)[1]


def semana_completa_mais_recente(hoje: DateLike = None) -> Tuple[int, int]:
    """Última SE já encerrada antes de `hoje` (o sábado ainda pertence à SE em curso)."""
    return date_to_epi(_inicio_semana(_as_date(hoje)) - timedelta(days=1))


def format_se(ano: int, semana: int) -> str:
    return f"{int(ano)}-SE{int(semana):02d}"


def epi_ordinal(ano: int, semana: int) -> int:
    """Ordenação aproximada ano×semana (suporta SE 1–53)."""
    return int(ano) * 100 + int(semana)


def atraso_semanas(
    se_esperada: Tuple[int, int],
    se_usada: Tuple[int, int],
) -> int:
    """Diferença em semanas (esperada − usada). Positivo = dados atrasados."""
    y0, w0 = se_esperada
    y1, w1 = se_usada
    return (inicio_se(y0, w0) - inicio_se(y1, w1)).days // 7


def atraso_dias_desde_fim_se(ano: int, semana: int, hoje: DateLike = None) -> int:
    """Dias desde o sábado (fim) da SE usada até `hoje`."""
    return max(0, (_as_date(hoje) - fim_se(ano, semana)).days)
