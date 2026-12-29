# -*- coding: utf-8 -*-
"""Condições mínimas para enviar um alerta.

Uso: python lacen_qualidade.py [--outdir saida_pipeline]   (sai com 4 se bloqueado)
"""
from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Optional

import pandas as pd

from etl.calendario import converter_iso, eh_oficial
from etl.epi_week import atraso_semanas, format_se, inicio_se, semana_completa_mais_recente
from lacen_sinan import Cobertura, aviso as aviso_sinan

ATRASO_MAX_SE = 2
JANELA_SE = 8
QUEDA_MAX = 0.10  # positividade recente abaixo de 10% da habitual = leitura quebrada
MIN_EXAMES = 200
MIN_EXAMES_AGRAVO = 100


@dataclass
class Qualidade:
    motivos: list[str] = field(default_factory=list)
    avisos: list[str] = field(default_factory=list)
    atualizacao: list[str] = field(default_factory=list)  # motivos que são só base desatualizada

    @property
    def bloqueado(self) -> bool:
        return bool(self.motivos)

    def texto(self) -> str:
        linhas = ["ENVIO BLOQUEADO" if self.bloqueado else "Dados aptos para envio"]
        linhas += [f"- {m}" for m in self.motivos] + [f"- Aviso: {a}" for a in self.avisos]
        return "\n".join(linhas)


def _habitual(df: pd.DataFrame) -> Optional[float]:
    """Mediana da positividade anual; ignora anos com poucos exames."""
    anual = df.groupby("epi_year")[["tests", "positives"]].sum()
    anual = anual[anual["tests"] >= 1000]
    return float((anual["positives"] / anual["tests"]).median()) if len(anual) else None


def avaliar(outdir: Path | str, hoje: Optional[date] = None) -> Qualidade:
    outdir, q = Path(outdir), Qualidade()
    p = outdir / "integrated_weekly_surveillance.csv"
    if not p.exists():
        q.motivos.append("A base semanal não existe. Rode o ETL.")
        return q
    if not eh_oficial(outdir):
        q.motivos.append(
            "A base foi gerada antes da correção (semana ISO e leitura antiga de positivos). Rode o ETL."
        )
        q.atualizacao.append(q.motivos[-1])

    colunas = ["epi_year", "epi_week", "target", "tests", "positives"]
    df = pd.read_csv(p, usecols=colunas, low_memory=False, encoding="utf-8-sig")
    if not eh_oficial(outdir):
        df = converter_iso(df)
    for c in ("epi_year", "epi_week", "tests", "positives"):
        df[c] = pd.to_numeric(df[c], errors="coerce")
    df = df.dropna(subset=["epi_year", "epi_week"])
    df = df[df["tests"] > 0].astype({"epi_year": int, "epi_week": int})
    esperada = semana_completa_mais_recente(hoje)
    ses = sorted({se for se in zip(df["epi_year"], df["epi_week"]) if se <= esperada})
    if not ses:
        q.motivos.append("Não há exames na base semanal.")
        return q

    ultima = ses[-1]
    atraso = atraso_semanas(esperada, ultima)
    if atraso > ATRASO_MAX_SE:
        q.motivos.append(
            f"GAL atrasado: última semana com exames é a {format_se(*ultima)}, "
            f"{atraso} semanas antes da esperada ({format_se(*esperada)})."
        )
        q.atualizacao.append(q.motivos[-1])

    corte = inicio_se(*ultima).toordinal() - 7 * (JANELA_SE - 1)
    dias = {se: inicio_se(*se).toordinal() for se in ses}
    dia = pd.Series([dias.get(se) for se in zip(df["epi_year"], df["epi_week"])], index=df.index)
    recente, antes = df[dia >= corte], df[dia < corte]

    habitual = _habitual(antes)
    exames, positivos = recente["tests"].sum(), recente["positives"].sum()
    if habitual and exames >= MIN_EXAMES and positivos / exames < habitual * QUEDA_MAX:
        q.motivos.append(
            f"Positividade de {positivos / exames:.1%} nas últimas {JANELA_SE} semanas, contra "
            f"{habitual:.1%} habitual: provável falha na leitura dos resultados."
        )

    soma = recente.groupby("target")[["tests", "positives"]].sum()
    for alvo in soma.index[(soma["tests"] >= MIN_EXAMES_AGRAVO) & (soma["positives"] == 0)]:
        ref = _habitual(antes[antes["target"] == alvo])
        if ref and ref >= 0.05:
            q.avisos.append(
                f"{alvo}: {int(soma.loc[alvo, 'tests'])} exames e nenhum positivo em "
                f"{JANELA_SE} semanas (habitual {ref:.0%}). Conferir a leitura."
            )

    texto = aviso_sinan(Cobertura.do_arquivo(outdir), *ultima)
    if texto:
        q.avisos.append(texto)
    return q


def liberar_envio(outdir: Path | str, forcar: bool = False, hoje: Optional[date] = None) -> bool:
    """Imprime o diagnóstico e diz se o alerta pode sair."""
    q = avaliar(outdir, hoje)
    print(f"[Qualidade] {q.texto()}")
    if q.bloqueado and forcar:
        print("[Qualidade] Envio liberado manualmente por --forcar-envio.")
    elif q.bloqueado:
        print("[Qualidade] Nada foi enviado. Corrija a base ou, se conferiu os números, use --forcar-envio.")
    return forcar or not q.bloqueado


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Verifica se a base está apta para envio de alerta")
    ap.add_argument("--outdir", default="saida_pipeline")
    q = avaliar(ap.parse_args(argv).outdir)
    print(q.texto())
    return 4 if q.bloqueado else 0


if __name__ == "__main__":
    sys.exit(main())
