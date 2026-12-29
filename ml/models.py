# -*- coding: utf-8 -*-
"""Previsão de demanda, anomalias e risco predito."""
from __future__ import annotations

from typing import Optional

import numpy as np
import pandas as pd

from .features import completar_calendario, latest_week_snapshot, prepare_weekly
from .train import MODELO_VERSAO, explain_row, familia_agravo, predict_proba_bundle


def _advance_epiweek(year: int, week: int, steps: int = 1) -> tuple[int, int]:
    from etl.epi_week import shift_se

    return shift_se(year, week, steps)


COLUNAS_RISCO = [
    "municipio", "target", "epi_year", "epi_week", "familia", "prob_alerta_proxima_janela",
    "limiar_operacional", "acima_limiar", "faixa_predita", "drivers", "tipo_sinal", "acao_sugerida",
    "metodo", "modelo_versao", "risco_composto", "positividade", "tests", "banda_absoluta",
    "percentil_estadual", "banda_percentil", "banda_risco", "criterio_banda", "legenda_banda",
]
COLUNAS_SILENCIO = [
    "municipio", "target", "epi_year", "epi_week", "prob_silencio_proxima_janela",
    "limiar_operacional", "acima_limiar", "faixa_silencio_predita", "tipo_sinal", "acao_sugerida",
    "metodo", "modelo_versao",
]


def forecast_demanda(weekly: pd.DataFrame, horizon: int = 4, hoje=None) -> pd.DataFrame:
    """Previsão estadual por alvo: média móvel exponencial das últimas 8 semanas do calendário."""
    df = prepare_weekly(weekly, hoje=hoje)
    if df.empty:
        return pd.DataFrame()
    df = df.assign(municipio="MT")
    painel = completar_calendario(df, ["municipio", "target"])
    rows = []
    for target, sub in painel.groupby("target"):
        tail = sub.tail(8)
        if len(sub) < 6 or not tail["tests"].sum() > 0:
            continue
        ewma = tail[["tests", "positives", "notificacoes"]].ewm(span=4, adjust=False).mean().iloc[-1]
        desvio = float(tail["tests"].std(ddof=0) or 0.0)
        ultimo = tail.iloc[-1]
        for step in range(1, horizon + 1):
            fy, fw = _advance_epiweek(int(ultimo["epi_year"]), int(ultimo["epi_week"]), step)
            rows.append({
                "target": target,
                "forecast_step": step,
                "forecast_epi_year": fy,
                "forecast_epi_week": fw,
                "forecast_tests": round(float(ewma["tests"]), 2),
                "forecast_tests_low": round(max(0.0, float(ewma["tests"]) - desvio), 2),
                "forecast_tests_high": round(float(ewma["tests"]) + desvio, 2),
                "forecast_positividade": round(float(ewma["positives"] / ewma["tests"]), 4)
                if ewma["tests"] > 0 else np.nan,
                "forecast_notificacoes": round(float(ewma["notificacoes"]), 2),
                "metodo": "ewma_span4_tail8",
                "modelo_versao": "baseline_v2",
            })
    return pd.DataFrame(rows)


def detect_anomalias(features: pd.DataFrame, z_threshold: float = 2.5) -> pd.DataFrame:
    """Anomalias na última semana: desvio em relação à média das oito semanas anteriores."""
    snap = latest_week_snapshot(features)
    if snap.empty:
        return pd.DataFrame()

    rows = []
    for metric in ("tests", "positividade", "incidencia_100k", "notificacoes"):
        ma = f"{metric}_ref8"
        if metric not in snap.columns or ma not in snap.columns:
            continue
        cur = pd.to_numeric(snap[metric], errors="coerce")
        base = pd.to_numeric(snap[ma], errors="coerce")
        # desvio relativo robusto
        denom = base.abs().clip(lower=1e-6)
        z_proxy = (cur - base) / denom
        tmp = snap.copy()
        tmp["z_proxy"] = z_proxy
        tmp["metric"] = metric
        tmp["valor_atual"] = cur
        tmp["baseline_ma8"] = base
        flag = tmp["z_proxy"].abs() >= (z_threshold / 5.0)  # limiar relativo ~0.5
        # reforço: se tests atual >> ma8
        if metric == "tests":
            flag = flag | ((cur >= 5) & (cur >= base * 2.0))
        if metric == "positividade":
            flag = flag | ((cur >= 0.35) & (cur - base >= 0.15))
        # Com calendário completo há muitos zeros: queda só vale se havia volume antes.
        queda = cur < base
        if metric in ("tests", "notificacoes"):
            flag = flag & np.where(queda, base >= 3, cur >= 5)
        else:
            flag = flag & (~queda | (pd.to_numeric(snap["positives_ref8"], errors="coerce") >= 0.5))
        hit = tmp.loc[flag].copy()
        if hit.empty:
            continue
        hit["tipo_anomalia"] = np.where(hit["z_proxy"] >= 0, "alta_atipica", "queda_atipica")
        hit["severidade"] = np.where(hit["z_proxy"].abs() >= 1.0, "alta", np.where(hit["z_proxy"].abs() >= 0.5, "moderada", "baixa"))
        hit["acao_sugerida"] = np.where(
            hit["tipo_anomalia"].eq("alta_atipica"),
            "Investigar pico atípico e validar capacidade laboratorial/vigilância.",
            "Verificar possível interrupção de fluxo de coleta ou subnotificação.",
        )
        cols = [
            "municipio", "target", "epi_year", "epi_week", "metric",
            "valor_atual", "baseline_ma8", "z_proxy", "tipo_anomalia", "severidade",
            "acao_sugerida",
        ]
        rows.append(hit[[c for c in cols if c in hit.columns]])

    if not rows:
        return pd.DataFrame()
    out = pd.concat(rows, ignore_index=True)
    out["modelo_versao"] = "baseline_v1"
    sev_rank = {"alta": 0, "moderada": 1, "baixa": 2}
    out["_sev"] = out["severidade"].map(sev_rank).fillna(9)
    out = out.sort_values(["_sev", "z_proxy"], ascending=[True, False]).drop(columns=["_sev"])
    return out.reset_index(drop=True)


# Bandas institucionais (absoluto ∩ percentil estadual)
BANDAS_RISCO = ("Baixo", "Moderado", "Alto", "Crítico")
BAND_RANK = {b: i for i, b in enumerate(BANDAS_RISCO)}
LEGENDA_BANDAS_RISCO = (
    "Bandas combinam severidade absoluta (risco composto / positividade / limiar ML) "
    "e percentil estadual da probabilidade predita na família do agravo. "
    "A banda final é o maior entre absoluto e percentil."
)


def _banda_absoluta_row(
    risco_composto: float,
    positividade: float,
    tests: float,
    acima_limiar: bool,
    nivel_risco: str = "",
) -> str:
    """Severidade operacional absoluta (não relativa à distribuição)."""
    nivel = str(nivel_risco or "").strip().lower()
    r = float(risco_composto or 0.0)
    pos = float(positividade or 0.0)
    t = float(tests or 0.0)
    # Alinha aos cortes de nivel_risco do weekly (1 / 2 / 3)
    if nivel == "alto_alerta" or r >= 3.0 or (acima_limiar and r >= 2.0 and pos >= 0.35 and t >= 3):
        return "Crítico"
    if nivel == "alerta" or r >= 2.0 or acima_limiar or (pos >= 0.50 and t >= 2):
        return "Alto"
    if nivel == "atencao" or r >= 1.0 or (pos >= 0.25 and t >= 1):
        return "Moderado"
    return "Baixo"


def _banda_from_percentil(pct: float) -> str:
    """Posição relativa estadual (0–100)."""
    p = float(pct if pd.notna(pct) else 0.0)
    if p >= 90:
        return "Crítico"
    if p >= 75:
        return "Alto"
    if p >= 50:
        return "Moderado"
    return "Baixo"


def _max_banda(a: str, b: str) -> str:
    return a if BAND_RANK.get(a, 0) >= BAND_RANK.get(b, 0) else b


def aplicar_bandas_risco(out: pd.DataFrame, snap: Optional[pd.DataFrame] = None) -> pd.DataFrame:
    """
    Enriquece ml_risco_predito com bandas absoluta + percentil + combinada.
    Preferencialmente usa colunas do snapshot de features (risco_composto, etc.).
    """
    if out is None or out.empty:
        return out if out is not None else pd.DataFrame()

    df = out.copy()
    if snap is not None and not snap.empty:
        keys = [c for c in ("municipio", "target", "epi_year", "epi_week") if c in df.columns and c in snap.columns]
        extras = [c for c in ("risco_composto", "positividade", "tests", "nivel_risco") if c in snap.columns]
        if keys and extras:
            meta = snap[keys + extras].drop_duplicates(subset=keys, keep="last")
            df = df.merge(meta, on=keys, how="left", suffixes=("", "_snap"))

    risco = pd.to_numeric(df.get("risco_composto", 0), errors="coerce").fillna(0)
    pos = pd.to_numeric(df.get("positividade", 0), errors="coerce").fillna(0)
    tests = pd.to_numeric(df.get("tests", 0), errors="coerce").fillna(0)
    acima = df.get("acima_limiar", False)
    if not isinstance(acima, pd.Series):
        acima = pd.Series(False, index=df.index)
    else:
        acima = acima.fillna(False).astype(bool)
    nivel = df["nivel_risco"].astype(str) if "nivel_risco" in df.columns else pd.Series("", index=df.index)

    df["risco_composto"] = np.round(risco, 4)
    df["banda_absoluta"] = [
        _banda_absoluta_row(r, p, t, bool(a), n)
        for r, p, t, a, n in zip(risco, pos, tests, acima, nivel)
    ]

    # Percentil estadual da probabilidade predita (por família; fallback global)
    prob = pd.to_numeric(df.get("prob_alerta_proxima_janela", 0), errors="coerce")
    pct = pd.Series(np.nan, index=df.index, dtype=float)
    if "familia" in df.columns:
        for _, idx in df.groupby("familia", dropna=False).groups.items():
            sub = prob.loc[idx]
            if sub.notna().sum() >= 2:
                pct.loc[idx] = sub.rank(method="average", pct=True) * 100.0
            elif sub.notna().sum() == 1:
                pct.loc[idx] = 50.0
    if pct.isna().all() and prob.notna().any():
        pct = prob.rank(method="average", pct=True) * 100.0
    df["percentil_estadual"] = np.round(pct.fillna(0), 1)
    df["banda_percentil"] = df["percentil_estadual"].map(_banda_from_percentil)
    df["banda_risco"] = [
        _max_banda(a, p) for a, p in zip(df["banda_absoluta"], df["banda_percentil"])
    ]
    df["criterio_banda"] = np.where(
        df["banda_absoluta"].map(BAND_RANK) > df["banda_percentil"].map(BAND_RANK),
        "absoluto",
        np.where(
            df["banda_percentil"].map(BAND_RANK) > df["banda_absoluta"].map(BAND_RANK),
            "percentil",
            "ambos",
        ),
    )
    df["legenda_banda"] = LEGENDA_BANDAS_RISCO
    return df


def score_risco_predito(features: pd.DataFrame, bundle: Optional[dict]) -> pd.DataFrame:
    """Probabilidade de alerta nas duas SE seguintes. Sem modelo aprovado no teste, tabela vazia."""
    snap = latest_week_snapshot(features) if bundle is not None else pd.DataFrame()
    if snap.empty:
        return pd.DataFrame(columns=COLUNAS_RISCO)

    prob = predict_proba_bundle(bundle, snap)
    limiar = float(bundle["threshold"])
    out = snap[["municipio", "target", "epi_year", "epi_week"]].copy()
    out["familia"] = snap["target"].map(familia_agravo)
    out["prob_alerta_proxima_janela"] = prob.round(4)
    out["limiar_operacional"] = round(limiar, 4)
    out["acima_limiar"] = prob >= limiar
    out["faixa_predita"] = np.select(
        [prob >= 2 * limiar, prob >= limiar, prob >= limiar / 2], ["muito_alto", "alto", "moderado"], "baixo"
    )
    out["drivers"] = [explain_row(bundle, r) for _, r in snap.iterrows()]
    out["tipo_sinal"] = "predito"
    out["acao_sugerida"] = np.select(
        [prob >= limiar, prob >= limiar / 2],
        [
            "Priorizar monitoramento ativo e articulação com vigilância municipal.",
            "Acompanhar tendência semanal e reforçar coleta se houver sintoma clínico.",
        ],
        "Manter rotina de vigilância laboratorial.",
    )
    out["metodo"] = "sklearn_gb"
    out["modelo_versao"] = MODELO_VERSAO
    out = aplicar_bandas_risco(out, snap)
    return (
        out.reindex(columns=COLUNAS_RISCO)
        .sort_values("prob_alerta_proxima_janela", ascending=False)
        .reset_index(drop=True)
    )


def score_silencio_predito() -> pd.DataFrame:
    """Previsão de silêncio suspensa: o rótulo antigo media o fim da série, não a falta de exame.

    A tabela sai vazia, com cabeçalho, para substituir a publicada antes. O silêncio
    observado continua em municipios_silenciosos.csv.
    """
    return pd.DataFrame(columns=COLUNAS_SILENCIO)
