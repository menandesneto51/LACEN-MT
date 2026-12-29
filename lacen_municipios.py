# -*- coding: utf-8 -*-
"""Nome canônico dos municípios de MT e separação dos residentes de fora."""
from __future__ import annotations

import json
import re
import unicodedata
from functools import lru_cache
from pathlib import Path

import pandas as pd

GEO = Path(__file__).resolve().parent / "geo" / "mt_municipios.geojson"

# A malha é de 2010 e grafa "Poxoréo"; as bases (GAL, IBGE atual) usam "Poxoréu".
_RENOMEAR = {"POXOREO": "POXOREU"}
_SEM_MALHA = ("BOA ESPERANCA DO NORTE",)  # município instalado depois da malha
_VARIANTES = {
    "SANTO ANTONIO DE LEVERGER": "SANTO ANTONIO DO LEVERGER",
    "SANTO ANTONIO DE LESTE": "SANTO ANTONIO DO LESTE",
    "VILA BELA DA S TRINDADE": "VILA BELA DA SANTISSIMA TRINDADE",
    "VILA BELA DA SS TRINDADE": "VILA BELA DA SANTISSIMA TRINDADE",
    "POXOREO": "POXOREU",
}
# Linhas que não são município: nem entram em ranking, nem são "de fora".
_AGREGADOS = {"", "NAN", "NONE", "NA", "IGNORADO", "NAO INFORMADO", "MT", "MATO GROSSO", "ESTADO", "ESTADUAL", "TODOS"}


def _limpar(texto: object) -> str:
    if texto is None or texto != texto:
        return ""
    s = unicodedata.normalize("NFKD", str(texto))
    s = "".join(c for c in s if not unicodedata.combining(c)).upper()
    s = re.sub(r"[’`´']+", "'", s)
    s = re.sub(r"^\s*\d+\s*[-.]?\s*", "", s).replace("MUNICIPIO DE ", "")
    s = re.sub(r"\s+", " ", s).strip()
    s = re.sub(r"\s*(?:/|-|\()\s*MT\)?$", "", s)
    # "D OESTE", "DOESTE", "D' OESTE" → "D'OESTE" (sem tocar em "DO OESTE")
    return re.sub(r"\bD(?:'\s*|\s+)?OESTE\b", "D'OESTE", s)


@lru_cache(maxsize=1)
def municipios_mt() -> frozenset[str]:
    """Os 142 municípios de MT, na grafia usada pelas bases."""
    dados = json.loads(GEO.read_text(encoding="utf-8"))
    nomes = {_limpar(f["properties"]["name"]) for f in dados["features"]}
    return frozenset({_RENOMEAR.get(n, n) for n in nomes} | set(_SEM_MALHA))


@lru_cache(maxsize=20_000)
def _canonico(texto: str) -> str:
    s = _limpar(texto)
    return _VARIANTES.get(s, s)


def canonico(texto: object) -> str:
    """Grafia única: maiúsculas, sem acento e com "D'OESTE" uniforme."""
    return "" if texto is None or texto != texto else _canonico(str(texto))


def eh_mt(texto: object) -> bool:
    return canonico(texto) in municipios_mt()


def separar_mt(df: pd.DataFrame, coluna: str = "municipio") -> tuple[pd.DataFrame, pd.DataFrame]:
    """(linhas de MT, demais linhas), ambas com o nome canônico."""
    out = df.copy()
    out[coluna] = out[coluna].map(canonico)
    mt = out[coluna].isin(municipios_mt())
    return out.loc[mt].copy(), out.loc[~mt].copy()


def sem_municipios_de_fora(df: pd.DataFrame, coluna: str = "municipio") -> pd.DataFrame:
    """Para exibição: retira só outros estados; preserva linhas agregadas."""
    if df is None or df.empty or coluna not in df.columns:
        return df
    nomes = df[coluna].map(canonico)
    agregado = nomes.isin(_AGREGADOS) | ~nomes.str.contains(r"[A-Z]", regex=True)
    manter = agregado | nomes.isin(municipios_mt())
    out = df.loc[manter].copy()
    out[coluna] = nomes[manter].where(~agregado[manter], out[coluna])
    return out
