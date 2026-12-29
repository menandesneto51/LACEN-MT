import pytest

from lacen_resultado import classificar_resultado as c


@pytest.mark.parametrize("campos,esperado", [
    (["Detectável"], "positivo"),
    (["DETECTADO"], "positivo"),
    (["Reagente"], "positivo"),
    (["Positiva"], "positivo"),
    (["Presença de BAAR"], "positivo"),
    (["Não Detectável"], "negativo"),
    (["NÃO DETECTADO"], "negativo"),
    (["Nao Reagente"], "negativo"),
    (["Não-reagente"], "negativo"),
    (["Indetectável"], "negativo"),
    (["Not detected"], "negativo"),
    (["Non-reactive"], "negativo"),
    (["Amostra não positiva"], "negativo"),
    (["Não foi detectado"], "negativo"),
    (["Ausência de BAAR"], "negativo"),
    (["Negativo"], "negativo"),
    # tuberculose: a resistência não muda a leitura da MTB
    (["MTB detectado, rifampicina não detectada"], "positivo"),
    (["MTB DETECTADO", "RIFAMPICINA NÃO DETECTADA"], "positivo"),
    (["MTB DETECTADO E RESISTÊNCIA À RIFAMPICINA NÃO DETECTADA"], "positivo"),
    (["MTB detectado e não resistente à rifampicina"], "positivo"),
    (["MTB Detectado; Resistência à Rifampicina: Detectada"], "positivo"),
    (["MTB não detectado"], "negativo"),
    (["MTB não detectado", "Resistência à rifampicina detectada"], "negativo"),
    (["Rifampicina resistente"], "indeterminado"),
    (["MTB detectado traços"], "positivo"),
    # painel: qualquer agente detectado
    (["Influenza A: não detectável", "SARS-CoV-2: detectável"], "positivo"),
    (["Não detectável", "Não detectável"], "negativo"),
    (["Não Detectável para Zika e Detectável para Dengue"], "positivo"),
    # sem conclusão
    (["Inconclusivo"], "indeterminado"),
    (["Indeterminado", "Não reagente"], "indeterminado"),
    (["Não reagente", "Resultado inválido"], "indeterminado"),
    (["Aguardando resultado"], "indeterminado"),
    (["32,5"], "indeterminado"),
    ([None, "", float("nan")], "indeterminado"),
    ([], "indeterminado"),
])
def test_leitura(campos, esperado):
    assert c(campos) == esperado


def test_html_do_gal():
    assert c(["<b>N&atilde;o Detect&aacute;vel</b>"]) == "negativo"


def test_marcador_usa_a_mesma_regra():
    from lacen_agente_marcadores import _resultado_binario

    assert _resultado_binario(["MTB DETECTADO", "Rifampicina não detectada"]) == "positivo"
