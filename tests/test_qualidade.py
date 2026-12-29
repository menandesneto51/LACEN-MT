import sys
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from etl.calendario import registrar
from lacen_qualidade import avaliar

HOJE = date(2026, 9, 14)  # última SE completa: 2026-SE36
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))


def _base(outdir, pos_recente=20, ate=36, oficial=True):
    linhas = [(a, s, "dengue", "CUIABA", 100, 20) for a in (2024, 2025) for s in range(1, 53)]
    linhas += [(2026, s, "dengue", "CUIABA", 100, 20 if s <= ate - 8 else pos_recente) for s in range(1, ate + 1)]
    pd.DataFrame(linhas, columns=["epi_year", "epi_week", "target", "municipio", "tests", "positives"]).to_csv(
        outdir / "integrated_weekly_surveillance.csv", index=False)
    if oficial:
        registrar(outdir, "integrated_weekly_surveillance.csv")


def test_base_boa_e_liberada_mas_avisa_sinan(tmp_path):
    _base(tmp_path)
    q = avaliar(tmp_path, HOJE)
    assert not q.bloqueado and any("SINAN" in a for a in q.avisos)


@pytest.mark.parametrize("kw,trecho", [
    (dict(pos_recente=0), "Positividade"),
    (dict(ate=30), "atrasado"),
    (dict(oficial=False), "antes da correção"),
])
def test_bloqueios(tmp_path, kw, trecho):
    _base(tmp_path, **kw)
    q = avaliar(tmp_path, HOJE)
    assert q.bloqueado and trecho in " ".join(q.motivos)


def test_sem_base_bloqueia(tmp_path):
    assert avaliar(tmp_path, HOJE).bloqueado


def test_script_de_envio_nao_dispara_com_base_bloqueada(tmp_path, monkeypatch):
    import enviar_relatorio_cievs as env

    def proibido(*a, **k):
        raise AssertionError("não podia enviar")

    for nome in ("send_telegram", "send_email_smtp", "montar_relatorio", "load_relatorio_sources"):
        monkeypatch.setattr(env, nome, proibido)
    assert env.main(["--outdir", str(tmp_path), "--no-dw"]) == 4
