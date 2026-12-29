# -*- coding: utf-8 -*-
"""Até que semana o SINAN está carregado, por agravo.

Sem carga, a ausência de notificação não diz nada: não pode virar "exame sem
notificação" nem cobrança ao município.
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional, Tuple

import pandas as pd

from etl.epi_week import format_se, inicio_se

SE = Tuple[int, int]


def _dias(se: SE) -> int:
    return inicio_se(*se).toordinal()


def map_lacen_target_to_sinan(target: object) -> str:
    """Alinha alvo laboratorial LACEN ao agravo SINAN (ex.: tuberculose_lf_lam → tuberculose)."""
    t = str(target or "").casefold().strip()
    if not t or t in {"nan", "none"}:
        return ""
    rules = (
        ("dengue", "dengue"),
        ("zika", "zika"),
        ("chikungunya", "chikungunya"),
        ("oropouche", "oropouche"),
        ("febre_amarela", "febre_amarela"),
        ("hantavirus", "hantavirus"),
        ("leptosp", "leptospirose"),
        ("rubeola", "rubeola"),
        ("sarampo", "sarampo"),
        ("meningite", "meningite"),
        ("tuberculose", "tuberculose"),
        ("baciloscopia", "tuberculose"),
        ("rifampicina", "tuberculose"),
        ("hansen", "hanseniase"),
        ("leishman", "leishmaniose"),
        ("chagas", "chagas"),
        ("malaria", "malaria"),
        ("hiv", "hiv"),
        ("sifilis", "sifilis"),
        ("hepatite", "hepatite"),
        ("influenza", "influenza"),
        ("sars_cov", "covid19"),
        ("covid", "covid19"),
    )
    for needle, agravo in rules:
        if needle in t:
            return agravo
    return ""


def agravo_sinan(alvo: object) -> str:
    """Nome único do agravo, venha ele do SINAN, do SIM ou do GAL."""
    return map_lacen_target_to_sinan(alvo) or str(alvo or "").strip().casefold()


class Cobertura:
    """Última SE carregada de cada agravo.

    Um agravo raro passa semanas sem caso com a base em dia; por isso ele só é
    dado como não carregado quando o silêncio supera o maior intervalo que já
    teve entre dois registros nos dois anos anteriores ao último.
    """

    def __init__(self, sinan: Optional[pd.DataFrame]):
        self.ultima: Optional[SE] = None
        self.por_agravo: dict[str, SE] = {}
        if sinan is None or sinan.empty:
            return
        col = "notificacoes_sinan" if "notificacoes_sinan" in sinan.columns else "notificacoes"
        s = pd.DataFrame({
            "agravo": sinan["target"].map(agravo_sinan),
            "y": pd.to_numeric(sinan["epi_year"], errors="coerce"),
            "w": pd.to_numeric(sinan["epi_week"], errors="coerce"),
            "n": pd.to_numeric(sinan[col], errors="coerce"),
        })
        s = s[s["n"] > 0].dropna().drop_duplicates(["agravo", "y", "w"]).sort_values(["y", "w"])
        if s.empty:
            return
        self.ultima = (int(s["y"].iloc[-1]), int(s["w"].iloc[-1]))
        fim = _dias(self.ultima)
        for agravo, g in s.groupby("agravo"):
            dias = [_dias((int(y), int(w))) for y, w in zip(g["y"], g["w"])]
            recentes = [d for d in dias if d >= dias[-1] - 104 * 7]
            maior = max((b - a for a, b in zip(recentes, recentes[1:])), default=0)
            propria = (int(g["y"].iloc[-1]), int(g["w"].iloc[-1]))
            self.por_agravo[agravo] = self.ultima if fim - dias[-1] <= maior else propria

    @classmethod
    def do_arquivo(cls, outdir: Path | str) -> "Cobertura":
        p = Path(outdir) / "sinan_weekly_municipio.csv"
        return cls(pd.read_csv(p, low_memory=False, encoding="utf-8-sig") if p.exists() else None)

    def ate(self, agravo: str) -> Optional[SE]:
        return self.por_agravo.get(agravo_sinan(agravo))

    def disponivel(self, agravo: str, ano: int, semana: int) -> bool:
        ate = self.ate(agravo)
        return ate is not None and (int(ano), int(semana)) <= ate


# Agravos com exame no LACEN e ficha própria no SINAN.
_PRINCIPAIS = {
    "dengue": "dengue", "chikungunya": "chikungunya", "zika": "zika",
    "tuberculose": "tuberculose", "hepatite": "hepatites virais", "meningite": "meningite",
}


def aviso(cobertura: Cobertura, ano: int, semana: int) -> str:
    """Texto para os relatórios; vazio quando tudo está carregado na SE."""
    fim = "O cruzamento exame × notificação não foi feito e não há cobrança aos municípios."
    if cobertura.ultima is None:
        return f"SINAN indisponível nesta base. {fim}"
    if (ano, semana) > cobertura.ultima:
        return (
            f"SINAN indisponível para a {format_se(ano, semana)}: última semana carregada é a "
            f"{format_se(*cobertura.ultima)}. {fim}"
        )
    faltam = [n for a, n in _PRINCIPAIS.items() if not cobertura.disponivel(a, ano, semana)]
    if not faltam:
        return ""
    return (
        f"SINAN indisponível para {', '.join(faltam)} na {format_se(ano, semana)}. "
        "Nesses agravos o cruzamento exame × notificação não foi feito."
    )


def linha_tem_sinan(linha: dict) -> bool:
    """Lê `sinan_disponivel` de uma linha de CSV; sem a coluna, assume que não há."""
    return str(linha.get("sinan_disponivel", "")).strip().casefold() in {"true", "1", "1.0"}
