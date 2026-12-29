# -*- coding: utf-8 -*-
"""Treino e avaliação com separação no tempo: treino → validação → teste.

O limiar e a calibração saem da validação; o desempenho informado é o do teste,
que o modelo não viu. Entre os blocos ficam de fora as semanas cujo rótulo
enxergaria o bloco seguinte.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Optional, Sequence

import numpy as np
import pandas as pd

STORE = Path(__file__).resolve().parent / "models_store"

HORIZONTE_RISCO = 2
MIN_EVENTOS = 20
AUC_MINIMA = 0.70
MODELO_VERSAO = "sklearn_v3"

FEATURE_COLS_RISCO = [
    "positives", "positives_lag1", "positives_ma4", "positives_ma8",
    "positividade_ma4", "positividade_ma8", "positividade_trend",
    "tests", "tests_lag1", "tests_ma4", "tests_ma8", "tests_trend",
    "tests_pct_estadual", "semanas_consec_sem_exame", "positivos_uf",
    "precipitation_sum_mm", "temperature_2m_max", "n_eventos_climaticos",
    "indice_vulnerabilidade", "cnes_estabelecimentos", "cnes_leitos_total", "cnes_equipes_esf",
    "estacao_sen", "estacao_cos",
]


def familia_agravo(target: object) -> str:
    t = str(target or "").casefold()
    if any(x in t for x in ("tuberculose", "baciloscopia", "rifampicina", "lf_lam")):
        return "tuberculose"
    if "hepatite" in t:
        return "hepatite"
    if any(x in t for x in ("dengue", "zika", "chikungunya", "oropouche", "mayaro", "febre_amarela", "nilo_ocidental", "saint_louis")):
        return "arbovirose"
    if any(x in t for x in ("influenza", "sars_cov", "covid", "respirat", "virus_respiratorio")):
        return "respiratorio"
    return "outros"


def rotular_risco(painel: pd.DataFrame) -> pd.DataFrame:
    """y_alerta: nas duas semanas seguintes, 2+ positivos ou positividade ≥25% com 2+ exames.

    Sem as duas semanas observadas o desfecho é desconhecido e a linha não entra.
    """
    df = painel.copy()
    g = df.groupby(["municipio", "target"], sort=False)
    pos = sum(g["positives"].shift(-k) for k in range(1, HORIZONTE_RISCO + 1))
    ex = sum(g["tests"].shift(-k) for k in range(1, HORIZONTE_RISCO + 1))
    y = (pos >= 2) | ((ex >= 2) & (pos >= 0.25 * ex))
    df["y_alerta"] = y.astype(float).where(pos.notna() & ex.notna())
    return df[df["y_alerta"].notna() & df["ativa"]]


def separar_no_tempo(df: pd.DataFrame, horizonte: int) -> dict[str, pd.DataFrame]:
    ts = np.sort(df["t"].unique())
    a, b = int(len(ts) * 0.6), int(len(ts) * 0.8)
    if a == 0 or b >= len(ts):
        return {k: df.iloc[:0] for k in ("treino", "validacao", "teste")}
    ini_val, ini_teste = ts[a], ts[b]
    return {
        "treino": df[df["t"] < ini_val - horizonte],
        "validacao": df[(df["t"] >= ini_val) & (df["t"] < ini_teste - horizonte)],
        "teste": df[df["t"] >= ini_teste],
    }


def _matrix(df: pd.DataFrame, cols: Sequence[str]) -> pd.DataFrame:
    return df.reindex(columns=list(cols)).apply(pd.to_numeric, errors="coerce").fillna(0.0)


def _best_threshold(y_true: np.ndarray, y_prob: np.ndarray) -> float:
    """Limiar de maior F1 entre os valores previstos."""
    from sklearn.metrics import precision_recall_curve

    prec, rec, thr = precision_recall_curve(y_true, y_prob)
    f1 = 2 * prec[:-1] * rec[:-1] / np.clip(prec[:-1] + rec[:-1], 1e-9, None)
    return float(thr[int(np.argmax(f1))])


def _precision_at_k(y_true: np.ndarray, y_prob: np.ndarray, k: int) -> float:
    ordem = np.argsort(-np.asarray(y_prob), kind="stable")[:k]
    return float(np.asarray(y_true)[ordem].mean())


def medir(y: np.ndarray, prob: np.ndarray, limiar: float) -> dict:
    from sklearn.metrics import average_precision_score, brier_score_loss, roc_auc_score

    y = np.asarray(y).astype(int)
    pred = prob >= limiar
    vp = int((pred & (y == 1)).sum())
    dois = len(np.unique(y)) > 1
    precisao = vp / int(pred.sum()) if pred.any() else None
    return {
        "n": int(len(y)), "n_eventos": int(y.sum()), "pos_rate": float(y.mean()),
        "auc": float(roc_auc_score(y, prob)) if dois else None,
        "ap": float(average_precision_score(y, prob)) if dois else None,
        "brier": float(brier_score_loss(y, np.clip(prob, 0, 1))),
        "n_alerta_emitido": int(pred.sum()), "n_confirmado": vp,
        "precision": precisao, "confirmacao": precisao,
        "recall": vp / int(y.sum()) if y.any() else None,
        "precision_at_20": _precision_at_k(y, prob, 20),
        "precision_at_50": _precision_at_k(y, prob, 50),
    }


def treinar(
    rotulado: pd.DataFrame, cols: Sequence[str], ycol: str, horizonte: int, referencia: str
) -> tuple[Optional[dict], dict]:
    """Devolve (modelo, avaliação).

    `referencia` é a previsão ingênua (ex.: média recente): modelo que não a supera
    não é publicado.
    """
    aval: dict = {"publicado": False, "modelo_versao": MODELO_VERSAO}
    blocos = separar_no_tempo(rotulado, horizonte)
    for nome, b in blocos.items():
        aval[f"n_{nome}"], aval[f"semanas_{nome}"] = int(len(b)), int(b["t"].nunique())
        eventos = int(b[ycol].sum())
        if eventos < MIN_EVENTOS or eventos == len(b):
            aval["motivo"] = f"poucos eventos para avaliar ({eventos} no bloco de {nome})"
            return None, aval

    from sklearn.calibration import CalibratedClassifierCV
    from sklearn.ensemble import GradientBoostingClassifier
    from sklearn.frozen import FrozenEstimator

    X = {k: _matrix(b, cols) for k, b in blocos.items()}
    y = {k: b[ycol].astype(int).to_numpy() for k, b in blocos.items()}
    base = GradientBoostingClassifier(
        random_state=42, max_depth=3, n_estimators=80, learning_rate=0.08, subsample=0.5
    ).fit(X["treino"], y["treino"])
    modelo = CalibratedClassifierCV(FrozenEstimator(base), method="sigmoid").fit(X["validacao"], y["validacao"])

    limiar = _best_threshold(y["validacao"], modelo.predict_proba(X["validacao"])[:, 1])
    prob = modelo.predict_proba(X["teste"])[:, 1]
    aval.update(medir(y["teste"], prob, limiar), threshold=limiar)
    ref = blocos["teste"][referencia].fillna(0.0).to_numpy(dtype=float)
    r = medir(y["teste"], ref, np.inf)
    aval["auc_referencia"], aval["ap_referencia"] = r["auc"], r["ap"]

    fam = blocos["teste"]["target"].map(familia_agravo) if "target" in rotulado else None
    aval["familias"] = {}
    for f in sorted(fam.unique()) if fam is not None else []:
        m = (fam == f).to_numpy()
        if MIN_EVENTOS <= y["teste"][m].sum() < m.sum():
            aval["familias"][f] = medir(y["teste"][m], prob[m], limiar)

    if aval["auc"] < AUC_MINIMA:
        aval["motivo"] = f"AUC {aval['auc']:.2f} no teste, abaixo do mínimo de {AUC_MINIMA:.2f}"
    elif aval["ap"] <= aval["ap_referencia"]:
        aval["motivo"] = "não supera a repetição da média recente"
    else:
        aval.update(publicado=True, motivo="")
    imp = sorted(zip(cols, map(float, base.feature_importances_)), key=lambda x: -x[1])
    aval["importance"] = [{"feature": f, "importance": round(v, 5)} for f, v in imp[:15]]
    return {
        "model": modelo, "features": list(cols), "threshold": limiar,
        "importance": aval["importance"], "avaliacao": aval,
    }, aval


def salvar_avaliacao(nome: str, aval: dict, store_dir: Path | str = STORE) -> None:
    """Grava só a avaliação: o modelo é treinado a cada rodada e usado em memória."""
    store = Path(store_dir)
    store.mkdir(parents=True, exist_ok=True)
    meta = store / ("meta.json" if nome == "risco" else f"{nome}_meta.json")
    meta.write_text(json.dumps(aval, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def treinar_risco(features: pd.DataFrame, store_dir: Path | str = STORE) -> tuple[Optional[dict], dict]:
    if features.empty:
        return None, {"publicado": False, "motivo": "sem dados semanais"}
    bundle, aval = treinar(
        rotular_risco(features), FEATURE_COLS_RISCO, "y_alerta", HORIZONTE_RISCO, "positives_ma4"
    )
    salvar_avaliacao("risco", aval, store_dir)
    return bundle, aval


def predict_proba_bundle(bundle: dict, df: pd.DataFrame) -> np.ndarray:
    return bundle["model"].predict_proba(_matrix(df, bundle["features"]))[:, 1]


def explain_row(bundle: dict, row: pd.Series, top_n: int = 5) -> str:
    """Variáveis de maior peso no modelo e o valor delas nesta linha."""
    partes = []
    for d in bundle.get("importance", [])[:top_n]:
        v = pd.to_numeric(row.get(d["feature"]), errors="coerce")
        partes.append(f"{d['feature']}={'sem dado' if pd.isna(v) else format(float(v), '.3g')}")
    return "; ".join(partes)
