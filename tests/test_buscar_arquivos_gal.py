"""Busca de arquivos do GAL: reconhece pelas colunas e não expõe conteúdo."""
import gzip
import sqlite3
import sys
import zipfile
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import buscar_arquivos_gal as B  # noqa: E402

COLS = ["Paciente", "Municipio_Residencia_Paciente", "Exame", "Metodologia", "Data_Solicitacao", "Campo_Resultado_1"]


def _df(n=3):
    return pd.DataFrame([["MARIA SIGILO", "SINOP", "Dengue", "ELISA", f"{i % 28 + 1:02d}/05/2026", "Reagente"]
                         for i in range(n)], columns=COLS)


@pytest.fixture
def pasta(tmp_path):
    d = _df()
    d.to_csv(tmp_path / "relatorio.csv", sep=";", index=False, encoding="latin-1")
    d.to_csv(tmp_path / "utf16.txt", sep="\t", index=False, encoding="utf-16")
    d.to_parquet(tmp_path / "base.parquet")
    with gzip.open(tmp_path / "x.csv.gz", "wt", encoding="utf-8") as f:
        d.to_csv(f, index=False)
    with zipfile.ZipFile(tmp_path / "pacote.zip", "w") as z:
        z.writestr("a.csv", d.to_csv(index=False))
    with sqlite3.connect(tmp_path / "local #1.db") as c:
        d.to_sql("exames", c, index=False)
    c.close()
    with zipfile.ZipFile(tmp_path / "plan.xlsx", "w") as z:
        z.writestr("xl/sharedStrings.xml", "<sst>" + "".join(f"<si><t>{x}</t></si>" for x in COLS) + "</sst>")
    (tmp_path / "vendas.csv").write_text("produto;exame;valor;data\n1;2;3;4\n")
    (tmp_path / "galeria.csv").write_text("a;b;c;d\n1;2;3;4\n")
    (tmp_path / "LACEN_2024.csv").write_text("a;b;c;d\n1;2;3;4\n")
    (tmp_path / "gal_quebrado.xlsx").write_bytes(b"nada")
    (tmp_path / "node_modules").mkdir()
    d.to_csv(tmp_path / "node_modules" / "gal.csv", index=False)
    return tmp_path


def test_reconhece_formatos_pelas_colunas(pasta):
    achados, _ = B.buscar([pasta])
    nomes = lambda c: {Path(a["caminho"]).name for a in achados if a["classe"] == c}
    assert nomes(B.COMPLETO) == {
        "relatorio.csv", "utf16.txt", "base.parquet", "x.csv.gz", "pacote.zip", "local #1.db", "plan.xlsx"}
    assert nomes(B.NOME) == {"LACEN_2024.csv", "gal_quebrado.xlsx"}


def test_periodo_usa_comeco_e_fim(tmp_path):
    d = _df(20000)
    d.loc[0, "Data_Solicitacao"], d.loc[19999, "Data_Solicitacao"] = "02/01/2024", "30/06/2026"
    d.to_csv(tmp_path / "g.csv", sep=";", index=False)
    assert B.buscar([tmp_path])[0][0]["periodo"] == "02/01/2024 a 30/06/2026"


def test_nao_mostra_dado_de_paciente(pasta, tmp_path_factory, monkeypatch, capsys):
    saida = tmp_path_factory.mktemp("s") / "lista.csv"
    monkeypatch.setattr(sys, "argv", ["x", "--pasta", str(pasta), "--saida", str(saida)])
    assert B.main() == 0
    assert "SIGILO" not in capsys.readouterr().out + saida.read_text(encoding="utf-8-sig")
