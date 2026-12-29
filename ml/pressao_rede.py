# -*- coding: utf-8 -*-
"""Previsão de pressão na rede: salto de volume de exames na semana seguinte.

Alta pressão = na SE seguinte, ao menos 5 exames e 1,5 vez a média das oito
últimas semanas do próprio município. O tempo de liberação e o backlog só existem
como foto atual; por isso aparecem ao lado da previsão, mas não entram no treino.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from .backtest import tabela_avaliacao
from .features import adicionar_historico, completar_calendario, latest_week_snapshot, prepare_weekly
from .train import STORE, explain_row, familia_agravo, predict_proba_bundle, salvar_avaliacao, treinar

FEATURE_COLS_PRESSAO = [
    "tests", "tests_lag1", "tests_ma4", "tests_ma8", "tests_trend", "razao_ma8",
    "tests_pct_estadual", "volume_uf_razao", "semanas_consec_sem_exame",
    "precipitation_sum_mm", "temperature_2m_max", "n_eventos_climaticos",
    "cnes_estabelecimentos", "cnes_leitos_total", "cnes_equipes_esf",
    "estacao_sen", "estacao_cos",
]

LABEL_NOTE = "Alta pressão = SE seguinte com 5+ exames e ≥1,5× a média das 8 últimas SE do município."

COLUNAS = [
    "municipio", "epi_year", "epi_week", "prob_pressao_alta_proxima_janela", "limiar_operacional",
    "acima_limiar", "faixa_pressao_predita", "tests", "tests_ma8", "drivers", "tipo_sinal",
    "acao_sugerida", "metodo", "modelo_versao", "rotulo_nota",
]


def build_pressao_panel(weekly: pd.DataFrame, por_familia: bool = False, hoje=None) -> pd.DataFrame:
    df = prepare_weekly(weekly, hoje=hoje)
    if df.empty:
        return df
    chaves = ["municipio"]
    if por_familia:
        df["familia"] = df["target"].map(familia_agravo)
        chaves.append("familia")
    p = adicionar_historico(completar_calendario(df, chaves), chaves)
    p["razao_ma8"] = p["tests"] / p["tests_ma8"].where(p["tests_ma8"] > 0)
    uf = p.groupby([c for c in chaves if c != "municipio"] + ["t"])["tests"].sum(min_count=1).reset_index()
    grupo = [uf["familia"]] if por_familia else [pd.Series(0, index=uf.index)]
    media = uf["tests"].groupby(grupo).transform(lambda s: s.rolling(8, min_periods=4).mean())
    uf["volume_uf_razao"] = uf["tests"] / media.where(media > 0)
    return p.merge(uf.drop(columns="tests"), on=[c for c in uf.columns if c in {"familia", "t"}], how="left")


def make_pressao_labels(painel: pd.DataFrame) -> pd.DataFrame:
    df = painel.copy()
    chaves = ["municipio"] + (["familia"] if "familia" in df.columns else [])
    prox = df.groupby(chaves, sort=False)["tests"].shift(-1)
    conhecido = prox.notna() & df["tests_ma8"].notna()
    df["y_pressao_alta"] = ((prox >= 5) & (prox >= 1.5 * df["tests_ma8"])).astype(float).where(conhecido)
    return df[df["y_pressao_alta"].notna() & df["ativa"]]


def score_pressao(painel: pd.DataFrame, bundle: dict | None) -> pd.DataFrame:
    extra = ["familia"] if "familia" in painel.columns else []
    colunas = COLUNAS[:1] + extra + COLUNAS[1:]
    snap = latest_week_snapshot(painel) if bundle is not None else painel.iloc[:0]
    if snap.empty:
        return pd.DataFrame(columns=colunas)
    out = snap[["municipio", *extra, "epi_year", "epi_week", "tests"]].copy()
    out["tests_ma8"] = snap["tests_ma8"].round(2)
    prob = predict_proba_bundle(bundle, snap)
    limiar = bundle["threshold"]
    out["prob_pressao_alta_proxima_janela"] = prob.round(4)
    out["limiar_operacional"] = round(limiar, 4)
    out["acima_limiar"] = prob >= limiar
    out["faixa_pressao_predita"] = np.select(
        [prob >= 2 * limiar, prob >= limiar, prob >= limiar / 2], ["critica", "alta", "moderada"], "baixa"
    )
    out["drivers"] = [explain_row(bundle, r) for _, r in snap.iterrows()]
    out["tipo_sinal"] = "Predito"
    out["acao_sugerida"] = np.where(
        out["acima_limiar"],
        "Aumento de volume provável: antecipar triagem do backlog e reforçar a liberação em até 48h.",
        "Manter rotina de desempenho da rede laboratorial.",
    )
    out["metodo"] = "sklearn_gb_pressao"
    out["modelo_versao"] = "pressao_v2"
    out["rotulo_nota"] = LABEL_NOTE
    return out[colunas].sort_values("prob_pressao_alta_proxima_janela", ascending=False).reset_index(drop=True)


def run_pressao_pipeline(
    weekly: pd.DataFrame, outdir: Path | str, store_dir: Path | str = STORE, hoje=None
) -> tuple[dict[str, Path], dict]:
    """Treina, avalia, pontua e grava. Devolve (arquivos, avaliação)."""
    outdir = Path(outdir)
    paths = {
        "pressao": outdir / "ml_pressao_rede_predito.csv",
        "pressao_familia": outdir / "ml_pressao_rede_familia_predito.csv",
        "backtest": outdir / "ml_pressao_rede_backtest.csv",
    }

    def _rodar(nome: str, por_familia: bool) -> tuple[pd.DataFrame, dict]:
        painel = build_pressao_panel(weekly, por_familia, hoje)
        if painel.empty:
            return pd.DataFrame(columns=COLUNAS), {"publicado": False, "motivo": "sem dados semanais"}
        bundle, aval = treinar(
            make_pressao_labels(painel), FEATURE_COLS_PRESSAO, "y_pressao_alta", 1, "tests_ma4"
        )
        salvar_avaliacao(nome, aval, store_dir)
        return score_pressao(painel, bundle if aval["publicado"] else None), aval

    escore, aval = _rodar("pressao", False)
    rede_path = outdir / "indicadores_rede_laboratorial.csv"
    if not escore.empty and rede_path.exists():
        from gerar_indicadores_emergencia import _indice_pressao
        from lacen_municipios import separar_mt

        rede = separar_mt(pd.read_csv(rede_path, low_memory=False))[0].drop_duplicates("municipio")
        atual = _indice_pressao(rede)[["municipio", "indice_pressao_rede", "faixa_pressao"]]
        escore = escore.merge(atual, on="municipio", how="left")
    escore.to_csv(paths["pressao"], index=False, encoding="utf-8-sig")

    escore_fam, aval_fam = _rodar("pressao_familia", True)
    escore_fam.to_csv(paths["pressao_familia"], index=False, encoding="utf-8-sig")
    pd.concat(
        [tabela_avaliacao("pressao", aval), tabela_avaliacao("pressao_familia", aval_fam)], ignore_index=True
    ).to_csv(paths["backtest"], index=False, encoding="utf-8-sig")
    return paths, aval
