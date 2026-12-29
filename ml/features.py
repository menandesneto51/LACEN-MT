# -*- coding: utf-8 -*-
"""Painel semanal com calendário completo, base das previsões.

A base publicada só tem linha quando houve exame. Aqui toda semana observada no
estado vira linha (sem exame = 0), para que "semana seguinte" seja de fato a
semana seguinte. Nada do contexto atual é colado no passado.
"""
from __future__ import annotations

from datetime import date
from typing import Optional, Sequence

import numpy as np
import pandas as pd

from etl.epi_week import date_to_epi, inicio_se, semana_completa_mais_recente

MAX_SEMANAS = 104
JANELA_ATIVA = 8  # série sem exame há mais que isso não é prevista

CLIMA = ("precipitation_sum_mm", "temperature_2m_max", "relative_humidity_2m_min", "n_eventos_climaticos")
FIXAS = (
    "indice_vulnerabilidade", "populacao", "cnes_estabelecimentos", "cnes_leitos_total", "cnes_equipes_esf",
)


def _semana_abs(ano: int, semana: int) -> int:
    return inicio_se(ano, semana).toordinal() // 7


def _com_semana_abs(df: pd.DataFrame) -> pd.DataFrame:
    df = df.dropna(subset=["epi_year", "epi_week"]).copy()
    df["epi_year"] = pd.to_numeric(df["epi_year"]).astype(int)
    df["epi_week"] = pd.to_numeric(df["epi_week"]).astype(int)
    pares = df[["epi_year", "epi_week"]].drop_duplicates()
    pares["t"] = [_semana_abs(y, w) for y, w in pares.itertuples(index=False)]
    return df.merge(pares, on=["epi_year", "epi_week"], how="left")


def prepare_weekly(
    weekly: pd.DataFrame, max_weeks: int = MAX_SEMANAS, hoje: Optional[date] = None
) -> pd.DataFrame:
    """Só semanas completas, nas últimas `max_weeks` do calendário; coluna `t` = semana absoluta."""
    df = weekly.dropna(subset=["municipio"]).copy()
    if "target" in df.columns:
        df["target"] = df["target"].astype(str).str.strip()
    numericas = {"tests", "positives", "notificacoes", "obitos_sim", "risco_composto", *CLIMA, *FIXAS}
    for c in numericas & set(df.columns):
        df[c] = pd.to_numeric(df[c], errors="coerce")
    df = _com_semana_abs(df)
    df = df[df["t"] <= _semana_abs(*semana_completa_mais_recente(hoje))]
    if df.empty:
        return df
    return df[df["t"] > df["t"].max() - max_weeks].reset_index(drop=True)


def completar_calendario(df: pd.DataFrame, chaves: Sequence[str]) -> pd.DataFrame:
    """Uma linha por série e semana, da primeira semana da série até a última do estado."""
    chaves = list(chaves)
    df = df.copy()
    if "notificacoes" not in df.columns:
        df["notificacoes"] = np.nan
    g = df.groupby(chaves + ["t"])
    obs = g[["tests", "positives"]].sum().join(g["notificacoes"].sum(min_count=1)).reset_index()
    if "risco_composto" in df.columns:
        obs = obs.merge(g["risco_composto"].max().reset_index(), on=chaves + ["t"])

    fim = int(df["t"].max())
    series = obs.groupby(chaves, as_index=False)["t"].min()
    n = (fim - series["t"] + 1).to_numpy()
    grade = series.loc[series.index.repeat(n)].reset_index(drop=True)
    grade["t"] += grade.groupby(chaves).cumcount()
    painel = grade.merge(obs, on=chaves + ["t"], how="left")

    # Zero só em semana que o estado tem dado; semana inteira ausente é desconhecida.
    observada = painel["t"].isin(set(obs["t"]))
    for c in ("tests", "positives"):
        painel[c] = painel[c].where(painel[c].notna() | ~observada, 0.0)
    # Notificação: zero só se o SINAN tem carga daquele grupo na semana.
    grupo = [c for c in chaves if c != "municipio"] + ["t"]
    com_sinan = painel.groupby(grupo)["notificacoes"].transform("count") > 0
    painel["notificacoes"] = painel["notificacoes"].where(painel["notificacoes"].notna() | ~com_sinan, 0.0)

    clima = [c for c in CLIMA if c in df.columns]
    if clima:
        painel = painel.merge(
            df.groupby(["municipio", "t"], as_index=False)[clima].first(), on=["municipio", "t"], how="left"
        )
    fixas = [c for c in FIXAS if c in df.columns]
    if fixas:
        ultimo = df.sort_values("t").groupby("municipio", as_index=False)[fixas].last()
        painel = painel.merge(ultimo, on="municipio", how="left")

    se = {t: date_to_epi(date.fromordinal(int(t) * 7)) for t in painel["t"].unique()}
    painel["epi_year"] = painel["t"].map(lambda t: se[t][0])
    painel["epi_week"] = painel["t"].map(lambda t: se[t][1])
    return painel.sort_values(chaves + ["t"]).reset_index(drop=True)


def _movel(painel: pd.DataFrame, chaves: list[str], col: str, w: int) -> pd.Series:
    r = painel.groupby(chaves, sort=False)[col].rolling(w, min_periods=max(2, w // 2)).mean()
    return r.reset_index(level=list(range(len(chaves))), drop=True).reindex(painel.index)


def adicionar_historico(painel: pd.DataFrame, chaves: Sequence[str]) -> pd.DataFrame:
    """Atributos que usam só a semana corrente e as anteriores."""
    chaves = list(chaves)
    p = painel.copy()
    g = p.groupby(chaves, sort=False)
    if "populacao" in p.columns:
        p["incidencia_100k"] = p["positives"] / p["populacao"].where(p["populacao"] > 0) * 1e5
    else:
        p["incidencia_100k"] = np.nan
    for c in ("tests", "positives", "notificacoes", "incidencia_100k"):
        p[f"{c}_lag1"] = g[c].shift(1)
        p[f"{c}_ma4"] = _movel(p, chaves, c, 4)
        p[f"{c}_ma8"] = _movel(p, chaves, c, 8)
        # Referência das anomalias: oito semanas anteriores, sem a corrente.
        p[f"{c}_ref8"] = p.groupby(chaves, sort=False)[f"{c}_ma8"].shift(1)
    p["tests_trend"] = p["tests_ma4"] - p["tests_ma8"]

    def _taxa(suf: str) -> pd.Series:
        return p[f"positives{suf}"] / p[f"tests{suf}"].where(p[f"tests{suf}"] > 0)

    p["positividade"] = _taxa("")
    for suf in ("_ma4", "_ma8", "_ref8"):
        p[f"positividade{suf}"] = _taxa(suf)
    p["positividade_trend"] = p["positividade_ma4"] - p["positividade_ma8"]

    com = p["t"].where(p["tests"] > 0)
    ultimo = com.groupby([p[c] for c in chaves], sort=False).ffill()
    p["semanas_consec_sem_exame"] = p["t"] - ultimo
    p["ativa"] = p["semanas_consec_sem_exame"] < JANELA_ATIVA
    p["tests_pct_estadual"] = p.groupby("t")["tests"].rank(pct=True)
    p["estacao_sen"] = np.sin(2 * np.pi * p["epi_week"] / 52.18)
    p["estacao_cos"] = np.cos(2 * np.pi * p["epi_week"] / 52.18)
    return p


def build_panel_features(weekly: pd.DataFrame, hoje: Optional[date] = None) -> pd.DataFrame:
    """Painel município × alvo × semana."""
    df = prepare_weekly(weekly, hoje=hoje)
    if df.empty:
        return df
    chaves = ["municipio", "target"]
    p = adicionar_historico(completar_calendario(df, chaves), chaves)
    uf = p.groupby(["target", "t"])["positives"].sum(min_count=1).rename("positivos_uf").reset_index()
    p = p.merge(uf, on=["target", "t"], how="left")
    p["modelo_versao"] = "features_v3"
    return p


def latest_week_snapshot(features: pd.DataFrame) -> pd.DataFrame:
    """Última semana do estado, só com séries que tiveram exame nas últimas oito semanas."""
    if features.empty:
        return features
    return features[(features["t"] == features["t"].max()) & features["ativa"]].copy()
