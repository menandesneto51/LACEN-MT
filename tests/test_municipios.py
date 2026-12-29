import pandas as pd
import pytest

from lacen_municipios import canonico, eh_mt, municipios_mt, separar_mt


@pytest.mark.parametrize("texto,nome", [
    ("Conquista D''Oeste", "CONQUISTA D'OESTE"),
    ("CONQUISTA D OESTE", "CONQUISTA D'OESTE"),
    ("Mirassol D’Oeste", "MIRASSOL D'OESTE"),
    ("GLORIA DOESTE", "GLORIA D'OESTE"),
    ("Poxoréo", "POXOREU"),
    ("  Várzea   Grande ", "VARZEA GRANDE"),
    ("510340 - Cuiabá", "CUIABA"),
    ("Cuiabá/MT", "CUIABA"),
    ("Santo Antônio de Leverger", "SANTO ANTONIO DO LEVERGER"),
    ("Santo Antônio do Leste", "SANTO ANTONIO DO LESTE"),
    ("Município de Sinop", "SINOP"),
    ("VILA BELA DA S TRINDADE", "VILA BELA DA SANTISSIMA TRINDADE"),
])
def test_nome_canonico(texto, nome):
    assert canonico(texto) == nome and eh_mt(texto)


def test_fora_de_mt():
    for m in ("CAMPO GRANDE", "MACHADINHO D''OESTE", "Rio de Janeiro", "", None, float("nan"), "**"):
        assert not eh_mt(m)
    assert canonico("MACHADINHO D''OESTE") == "MACHADINHO D'OESTE"


def test_uf_explicita_de_outro_estado_nao_vira_mt():
    assert not eh_mt("CANARANA/BA") and eh_mt("CANARANA")


def test_lista_tem_os_142_municipios():
    assert len(municipios_mt()) == 142 and "BOA ESPERANCA DO NORTE" in municipios_mt()


def test_nomes_canonicos_casam_com_a_tabela_mestre():
    from pathlib import Path

    p = Path(__file__).resolve().parents[1] / "saida_pipeline" / "municipal_master.csv"
    mestre = pd.read_csv(p)["municipio"]
    assert [m for m in mestre if canonico(m) != m or not eh_mt(m)] == []


def test_separar():
    df = pd.DataFrame({"municipio": ["Cuiabá", "GOIANIA", "GLORIA D''OESTE"], "tests": [1, 2, 3]})
    mt, fora = separar_mt(df)
    assert mt["municipio"].tolist() == ["CUIABA", "GLORIA D'OESTE"] and fora["tests"].tolist() == [2]
