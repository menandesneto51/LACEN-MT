# -*- coding: utf-8 -*-
"""Registro do calendário (oficial × ISO antigo) de cada arquivo semanal.

Os arquivos gerados antes desta versão usam semana ISO e não guardam a data
original. `migrar_arquivos` os converte uma única vez para a SE oficial que
contém 6 dos 7 dias e anota até quando a conversão é aproximada.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Optional, Tuple

import pandas as pd

from etl.epi_week import iso_para_se

REGISTRO = "calendario_se.json"
BACKUP = "backup_iso"

# arquivo → colunas (ano, semana)
ARQUIVOS: dict[str, tuple[str, str]] = {
    "weekly_tests_by_target_municipio.csv": ("epi_year", "epi_week"),
    "positivity_by_target_epiweek_municipio.csv": ("epi_year", "epi_week"),
    "weekly_alerts.csv": ("epi_year", "epi_week"),
    "climate_weekly_municipio.csv": ("epi_year", "epi_week"),
    "sinan_weekly_municipio.csv": ("epi_year", "epi_week"),
    "sim_weekly_municipio.csv": ("epi_year", "epi_week"),
    "integrated_weekly_surveillance.csv": ("epi_year", "epi_week"),
    "integrated_alerts.csv": ("epi_year", "epi_week"),
    "alerta_historico.csv": ("epi_year", "epi_week"),
    "alerta_emergencia_historico.csv": ("ano_se", "semana_epidemiologica"),
}


def _ler(outdir: Path | str) -> dict:
    p = Path(outdir) / REGISTRO
    if not p.exists():
        return {"calendario": "MS (domingo a sábado)", "arquivos": {}}
    return json.loads(p.read_text(encoding="utf-8"))


def registrar(
    outdir: Path | str, arquivo: str, aproximado_ate: Optional[Tuple[int, int]] = None
) -> None:
    """Declara que `arquivo` está na SE oficial."""
    reg = _ler(outdir)
    reg["arquivos"][arquivo] = {
        "aproximado_ate": list(map(int, aproximado_ate)) if aproximado_ate else None
    }
    (Path(outdir) / REGISTRO).write_text(
        json.dumps(reg, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )


def eh_oficial(outdir: Path | str, arquivo: str = "integrated_weekly_surveillance.csv") -> bool:
    return arquivo in _ler(outdir)["arquivos"]


def aproximado_ate(outdir: Path | str, arquivo: str) -> Optional[Tuple[int, int]]:
    v = (_ler(outdir)["arquivos"].get(arquivo) or {}).get("aproximado_ate")
    return (int(v[0]), int(v[1])) if v else None


def converter_iso(df: pd.DataFrame, ano: str = "epi_year", semana: str = "epi_week") -> pd.DataFrame:
    """Renumera semanas ISO. A correspondência é de uma para uma: nada é somado."""
    out = df.copy()
    y = pd.to_numeric(out[ano], errors="coerce")
    w = pd.to_numeric(out[semana], errors="coerce")
    mapa = {}
    for a, s in set(zip(y.dropna(), w[y.notna()])):
        try:
            mapa[(a, s)] = iso_para_se(int(a), int(s))
        except ValueError:  # ano/semana inexistente na base antiga
            mapa[(a, s)] = (a, s)
    pares = [mapa.get(k, (float("nan"), float("nan"))) for k in zip(y, w)]
    out[ano] = pd.array([p[0] for p in pares], dtype="Float64").astype("Int64")
    out[semana] = pd.array([p[1] for p in pares], dtype="Float64").astype("Int64")
    return out


def migrar_arquivos(outdir: Path | str) -> list[str]:
    """Converte, uma vez, todo arquivo semanal ainda em ISO; o original vai para backup_iso/."""
    outdir = Path(outdir)
    feitos = []
    for nome, (ano, semana) in ARQUIVOS.items():
        p = outdir / nome
        if not p.exists() or eh_oficial(outdir, nome):
            continue
        df = pd.read_csv(p, low_memory=False, encoding="utf-8-sig")
        if not {ano, semana} <= set(df.columns):
            continue
        copia = outdir / BACKUP
        copia.mkdir(exist_ok=True)
        for original in (p, p.with_suffix(".parquet")):
            if original.exists() and not (copia / original.name).exists():
                shutil.copy2(original, copia / original.name)
        df = converter_iso(df, ano, semana)
        validas = df[[ano, semana]].dropna()
        ultima = max(map(tuple, validas.drop_duplicates().astype(int).to_numpy()), default=None)
        tmp = p.with_suffix(".tmp")
        df.to_csv(tmp, index=False, encoding="utf-8-sig")
        tmp.replace(p)
        # A cópia em parquet ficaria no calendário antigo; é regravada na exportação.
        p.with_suffix(".parquet").unlink(missing_ok=True)
        registrar(outdir, nome, ultima)
        feitos.append(nome)
        print(f"[SE] {nome}: convertido do calendário ISO para o oficial (aproximado)", flush=True)
    return feitos
