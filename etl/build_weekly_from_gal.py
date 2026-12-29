# -*- coding: utf-8 -*-
"""Constrói weekly_tests / positivity a partir do staging DW ou CSV GAL local."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

import numpy as np
import pandas as pd

from etl.calendario import aproximado_ate, migrar_arquivos, registrar
from etl.epi_week import (
    date_to_epi,
    format_se,
    semana_completa_mais_recente,
    series_to_epi,
    shift_se,
)
from lacen_municipios import canonico
from lacen_resultado import classificar_resultado

ROOT = Path(__file__).resolve().parents[1]

_TARGET_RULES = [
    (r"\bdengue\b", "dengue"),
    (r"\bzika\b", "zika"),
    (r"chikung", "chikungunya"),
    (r"oropouche", "oropouche"),
    (r"mayaro", "mayaro"),
    (r"nilo\s*ocidental", "febre_nilo_ocidental"),
    (r"saint\s*louis", "encefalite_saint_louis"),
    (r"febre\s*amarela", "febre_amarela"),
    (r"influenza", "influenza"),
    (r"sars\s*cov|covid", "sars_cov_2"),
    (r"hepatite\s*c|\bhcv\b", "hepatite_c_hcv"),
    (r"hepatite\s*b|\bhbv\b|hbsag", "hepatite_b_hbv"),
    (r"hepatite\s*a", "hepatite_a"),
    (r"hepatite", "hepatite"),
    (r"tubercul|\bmtb\b|baciloscopia|rifampicina|lf[\s_-]?lam", "tuberculose"),
    (r"leptosp", "leptospira"),
    (r"hantav", "hantavirus"),
    (r"mening", "meningite"),
    (r"mal[aá]ria", "malaria"),
    (r"\bhiv\b", "hiv"),
    (r"s[ií]filis", "sifilis"),
    (r"hanseni", "hanseniase"),
    (r"leishman", "leishmaniose"),
]


def _log(msg: str) -> None:
    print(msg, flush=True)


# Exames que não nomeiam a doença: valem para o agravo do pedido, se compatível.
_EXAMES_GENERICOS = [
    (r"v[ií]rus\s+respirat", {"influenza", "sars_cov_2"}),
    (r"arbov[ií]rus", {"dengue", "zika", "chikungunya"}),
    (r"v[ií]rus,\s*biologia", None),  # None = qualquer agravo
    (r"bact[eé]rias|fungos|criptococos", {"meningite"}),
]


def _pela_regra(texto: str) -> str | None:
    return next((alvo for pat, alvo in _TARGET_RULES if re.search(pat, texto)), None)


def _slug(texto: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", texto).strip("_")[:80]


def infer_target(agravo: object, exame: object = "") -> str:
    """Alvo pelo exame feito; o agravo do pedido só decide quando o exame não nomeia a doença."""
    pedido, feito = str(agravo or "").casefold().strip(), str(exame or "").casefold().strip()
    alvo = _pela_regra(feito)
    if alvo:
        return alvo
    do_pedido = _pela_regra(pedido)
    if do_pedido and feito:
        for pat, compativeis in _EXAMES_GENERICOS:
            if re.search(pat, feito) and (compativeis is None or do_pedido in compativeis):
                return do_pedido
        return _slug(feito) or do_pedido
    return do_pedido or _slug(f"{pedido} {feito}") or "nao_classificado"


def _exame_conta_positividade(exame: str, metodologia: str, agravo: str) -> bool:
    """Falso só quando a regra do marcador diz que ele não indica infecção (ex.: anti-HBs)."""
    from lacen_agente_marcadores import classificar_exame

    c = classificar_exame(exame, metodologia=metodologia, agravo=agravo)
    return c.conta_positividade_agregada or c.marcador == "nao_mapeado"


def resumir_resultados(bruto: pd.DataFrame) -> pd.DataFrame:
    """Classifica os textos de resultado agrupados pelo DW e soma por SE×município×exame.

    Entrada: uma linha por texto distinto, com `resultado` (campos separados por '|')
    e `n_registros`. Saída: `n_positivos`, `n_negativos` e `n_sem_conclusao`.
    """
    df = bruto.copy()
    for c in ("agravo_raw", "exame_raw", "metodologia_raw", "resultado"):
        df[c] = df[c].fillna("").astype(str) if c in df.columns else ""
    for c in ("n_registros", "n_liberados"):
        df[c] = pd.to_numeric(df[c], errors="coerce").fillna(0).astype(int) if c in df.columns else 0

    df["leitura"] = df["resultado"].map({t: classificar_resultado([t]) for t in df["resultado"].unique()})
    chave = ["exame_raw", "metodologia_raw", "agravo_raw"]
    exames = df[chave].drop_duplicates()
    exames["conta"] = [_exame_conta_positividade(*t) for t in exames.itertuples(index=False)]
    df = df.merge(exames, on=chave, how="left")

    n = df["n_registros"]
    df["n_positivos"] = n.where(df["leitura"].eq("positivo") & df["conta"], 0)
    df["n_negativos"] = n.where(df["leitura"].eq("negativo") & df["conta"], 0)
    df["n_sem_conclusao"] = n.where(df["leitura"].eq("indeterminado"), 0)
    somas = {c: (c, "sum") for c in (
        "n_registros", "n_positivos", "n_negativos", "n_sem_conclusao", "n_liberados",
    )}
    return df.groupby(
        ["epi_year", "epi_week", "municipio", "agravo_raw", "exame_raw"], as_index=False
    ).agg(**somas)


def textos_nao_lidos(bruto: pd.DataFrame, top: int = 200) -> pd.DataFrame:
    """Textos preenchidos que a regra não reconhece — para revisão da equipe."""
    df = bruto[["exame_raw", "resultado", "n_registros"]].copy()
    df["resultado"] = df["resultado"].fillna("").astype(str).str.strip("| ")
    df = df[df["resultado"].ne("")]
    df = df[[classificar_resultado([t]) == "indeterminado" for t in df["resultado"]]]
    return (
        df.groupby(["exame_raw", "resultado"], as_index=False)["n_registros"].sum()
        .sort_values("n_registros", ascending=False).head(top)
    )


_CHAVE = ["epi_year", "epi_week", "target", "municipio"]


def _montar_semanal(df: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    pos = df.groupby(_CHAVE, as_index=False)[["tests", "positives", "negatives"]].sum()
    pos["positivity"] = np.where(pos["tests"] > 0, pos["positives"] / pos["tests"], np.nan)
    return pos[_CHAVE + ["tests"]].copy(), pos


def weekly_from_dw_agg(agg: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Converte a agregação do DW → weekly_tests + positivity."""
    if agg is None or agg.empty:
        return _montar_semanal(pd.DataFrame(columns=_CHAVE + ["tests", "positives", "negatives"]))
    df = agg.copy()
    df["municipio"] = df["municipio"].map(canonico)
    df["epi_year"] = pd.to_numeric(df["epi_year"], errors="coerce")
    df["epi_week"] = pd.to_numeric(df["epi_week"], errors="coerce")
    df = df.dropna(subset=["epi_year", "epi_week"])
    df = df[df["municipio"].ne("")].astype({"epi_year": int, "epi_week": int})
    df["target"] = [infer_target(a, e) for a, e in zip(df["agravo_raw"], df["exame_raw"])]
    return _montar_semanal(df.rename(columns={
        "n_registros": "tests", "n_positivos": "positives", "n_negativos": "negatives",
    }))


def weekly_from_local_gal(
    gal_path: Path | str,
    *,
    year_min: int = 2024,
    chunksize: int = 200_000,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Agregação leve do CSV GAL local (fallback offline)."""
    gal_path = Path(gal_path)
    header = pd.read_csv(gal_path, nrows=0, encoding="latin1")
    cols = set(header.columns)

    def pick(*cands: str) -> Optional[str]:
        for c in cands:
            if c in cols:
                return c
        return None

    # SE = data da solicitação (fallback coleta/liberação se ausente)
    from etl.epi_week import gal_se_date_is_solicitacao, pick_gal_se_date_col

    date_col = pick_gal_se_date_col(cols) or pick(
        "Data_Solicitacao_dt",
        "Data_Solicitacao",
        "Data_Coleta_dt",
        "Data_Liberacao_dt",
        "Data_Liberacao",
    )
    mun_col = pick("Municipio_Residencia_Paciente", "Municipio_Solicitante")
    agravo_col = pick("Agravo_Requisicao", "Agravo_Gal")
    exame_col = pick("Exame")
    met_col = pick("Metodologia")
    res_cols = [c for c in (f"Campo_Resultado_{i}" for i in range(1, 7)) if c in cols]
    if not date_col or not mun_col:
        raise ValueError(f"Colunas insuficientes em {gal_path.name}")
    if not gal_se_date_is_solicitacao(date_col):
        print(
            f"[SE][AVISO] weekly local sem solicitação — âncora {date_col}",
            flush=True,
        )
    else:
        print(f"[SE] weekly local ancorada em {date_col}", flush=True)

    usecols = [c for c in (date_col, mun_col, agravo_col, exame_col, met_col, *res_cols) if c]
    parts = []
    for chunk in pd.read_csv(
        gal_path, usecols=usecols, encoding="latin1",
        chunksize=chunksize, low_memory=False,
    ):
        dt = pd.to_datetime(chunk[date_col], errors="coerce", dayfirst=True)
        epi = series_to_epi(dt)
        mask = epi["year"].between(year_min, date_to_epi()[0]).fillna(False).astype(bool)
        chunk = chunk.loc[mask].copy()
        if chunk.empty:
            continue
        epi = epi.loc[mask]
        chunk["epi_year"] = epi["year"].astype(int)
        chunk["epi_week"] = epi["week"].astype(int)
        chunk["municipio"] = chunk[mun_col]
        chunk["agravo_raw"] = chunk[agravo_col] if agravo_col else ""
        chunk["exame_raw"] = chunk[exame_col] if exame_col else ""
        chunk["metodologia_raw"] = chunk[met_col] if met_col else ""
        chunk["resultado"] = (
            chunk[res_cols].fillna("").astype(str).agg("|".join, axis=1) if res_cols else ""
        )
        chunk["n_registros"] = 1
        parts.append(resumir_resultados(chunk))

    return weekly_from_dw_agg(pd.concat(parts, ignore_index=True) if parts else None)


def _ordinal(df: pd.DataFrame) -> pd.Series:
    return pd.to_numeric(df["epi_year"], errors="coerce") * 100 + pd.to_numeric(
        df["epi_week"], errors="coerce"
    )


def _substituir_janela(old: pd.DataFrame, new: pd.DataFrame) -> pd.DataFrame:
    """Troca toda a faixa de SE coberta por `new`; fora dela, mantém o histórico."""
    if old.empty or new.empty:
        return (new if old.empty else old).copy()
    o, n = _ordinal(old), _ordinal(new)
    fora = old[(o < n.min()) | (o > n.max())]
    return pd.concat([fora, new], ignore_index=True)


def publish_weekly_inputs(tests: pd.DataFrame, pos: pd.DataFrame, outdir: Path | str) -> dict:
    """Atualiza CSVs que a integração final consome; preserva histórico antigo."""
    outdir = Path(outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    migrar_arquivos(outdir)

    wt_path = outdir / "weekly_tests_by_target_municipio.csv"
    pos_path = outdir / "positivity_by_target_epiweek_municipio.csv"

    def _publicar(path: Path, novo: pd.DataFrame) -> pd.DataFrame:
        old = pd.read_csv(path, low_memory=False) if path.exists() else pd.DataFrame()
        merged = _substituir_janela(old, novo)
        ate = aproximado_ate(outdir, path.name)
        if ate and not novo.empty:
            primeira = tuple(int(v) for v in novo[["epi_year", "epi_week"]].sort_values(
                ["epi_year", "epi_week"]).iloc[0])
            o = _ordinal(merged)
            antes = merged[o < primeira[0] * 100 + primeira[1]]
            ate = min(ate, shift_se(*primeira, -1)) if not antes.empty else None
        registrar(outdir, path.name, ate)
        return merged

    merged_t = _publicar(wt_path, tests)
    merged_p = _publicar(pos_path, pos)

    merged_t.to_csv(wt_path, index=False, encoding="utf-8-sig")
    merged_p.to_csv(pos_path, index=False, encoding="utf-8-sig")
    try:
        merged_t.to_parquet(outdir / "weekly_tests_by_target_municipio.parquet", index=False)
        merged_p.to_parquet(outdir / "positivity_by_target_epiweek_municipio.parquet", index=False)
    except Exception:
        pass

    se_max = None
    if not merged_t.empty:
        y = int(pd.to_numeric(merged_t["epi_year"], errors="coerce").max())
        w = int(pd.to_numeric(merged_t.loc[merged_t["epi_year"] == y, "epi_week"], errors="coerce").max())
        se_max = (y, w)

    return {
        "weekly_tests_rows": int(len(merged_t)),
        "positivity_rows": int(len(merged_p)),
        "se_max": format_se(*se_max) if se_max else None,
        "paths": {"tests": str(wt_path.name), "positivity": str(pos_path.name)},
    }


def choose_se_operacional(
    weekly: pd.DataFrame,
    hoje=None,
    *,
    max_atraso_sem_aviso: int = 2,
) -> dict:
    """Define SE usada vs esperada; nunca silencia atraso > limiar."""
    from etl.epi_week import atraso_dias_desde_fim_se, atraso_semanas

    esp = semana_completa_mais_recente(hoje)
    info = {
        "hoje": str(pd.Timestamp(hoje or pd.Timestamp.today()).date()),
        "se_esperada": format_se(*esp),
        "se_esperada_tuple": esp,
        "se_usada": None,
        "se_usada_tuple": None,
        "atraso_se": None,
        "atraso_dias": None,
        "se_fonte": None,
        "aviso": None,
    }
    if weekly is None or weekly.empty:
        info["aviso"] = "Sem dados semanais — impossível fixar SE."
        return info

    w = weekly.copy()
    w["epi_year"] = pd.to_numeric(w["epi_year"], errors="coerce")
    w["epi_week"] = pd.to_numeric(w["epi_week"], errors="coerce")
    weeks = (
        w[["epi_year", "epi_week"]].dropna().drop_duplicates()
        .sort_values(["epi_year", "epi_week"])
    )
    if weeks.empty:
        info["aviso"] = "Sem pares epi_year/epi_week válidos."
        return info

    # Preferir SE esperada se houver linhas; senão última presente no DW/local
    ey, ew = esp
    has_esp = ((weeks["epi_year"] == ey) & (weeks["epi_week"] == ew)).any()
    if has_esp:
        usada = (ey, ew)
        fonte = "se_completa_calendario"
    else:
        usada = (int(weeks.iloc[-1]["epi_year"]), int(weeks.iloc[-1]["epi_week"]))
        fonte = "ultima_se_presente_nos_dados"

    atr = atraso_semanas(esp, usada)
    info.update({
        "se_usada": format_se(*usada),
        "se_usada_tuple": usada,
        "atraso_se": atr,
        "atraso_dias": atraso_dias_desde_fim_se(usada[0], usada[1], hoje),
        "se_fonte": fonte,
    })
    if atr > max_atraso_sem_aviso:
        info["aviso"] = (
            f"ATRASO: SE usada {info['se_usada']} está {atr} semanas atrás da "
            f"esperada {info['se_esperada']} ({info['hoje']}). "
            "Não tratar como semana corrente sem justificativa (DW/VPN/carga)."
        )
        _log(f"[SE] !!! {info['aviso']}")
    else:
        _log(f"[SE] esperada={info['se_esperada']} usada={info['se_usada']} atraso_se={atr}")
    return info
