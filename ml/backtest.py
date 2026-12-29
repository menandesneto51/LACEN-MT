# -*- coding: utf-8 -*-
"""Tabela de desempenho no período de teste, a partir da avaliação do treino."""
from __future__ import annotations

import pandas as pd


def tabela_avaliacao(modelo: str, aval: dict) -> pd.DataFrame:
    comum = {
        "modelo": modelo,
        "status": "ok" if aval.get("auc") is not None else "skipped",
        "publicado": bool(aval.get("publicado")),
        "motivo": aval.get("motivo", ""),
        "metodo": "teste_temporal_60_20_20",
        "threshold": aval.get("threshold"),
        "n_train": aval.get("n_treino"),
        "n_test": aval.get("n_teste"),
        "n_train_weeks": aval.get("semanas_treino"),
        "n_test_weeks": aval.get("semanas_teste"),
    }
    medidas = (
        "n", "n_eventos", "n_alerta_emitido", "n_confirmado", "auc", "ap", "precision", "recall",
        "brier", "confirmacao", "pos_rate", "precision_at_20", "precision_at_50",
        "auc_referencia", "ap_referencia",
    )
    linhas = [{**comum, "escopo": "global", **{m: aval.get(m) for m in medidas}}]
    for fam, a in (aval.get("familias") or {}).items():
        linhas.append({**comum, "escopo": f"familia:{fam}", **{m: a.get(m) for m in medidas}})
    return pd.DataFrame(linhas)
