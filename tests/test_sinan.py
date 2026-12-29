import pandas as pd

from lacen_sinan import Cobertura, aviso


def _sinan():
    linhas = [(2026, s, "tuberculose", "CUIABA", 5) for s in range(1, 20)]
    linhas += [(2014, s, "dengue", "CUIABA", 9) for s in range(30, 53)]
    linhas += [(2025, s, "hantavirus", "SINOP", 1) for s in (5, 20, 40)] + [(2026, 10, "hantavirus", "SINOP", 1)]
    return pd.DataFrame(linhas, columns=["epi_year", "epi_week", "target", "municipio", "notificacoes_sinan"])


def test_disponibilidade_por_agravo():
    c = Cobertura(_sinan())
    assert c.disponivel("tuberculose", 2026, 19) and not c.disponivel("tuberculose", 2026, 20)
    assert not c.disponivel("dengue", 2026, 10)          # base sem dengue desde 2014
    assert c.disponivel("hantavirus", 2026, 18)          # raro: semana sem caso não é falta de carga
    assert not c.disponivel("hepatite", 2026, 10)        # agravo nunca carregado
    assert not c.disponivel("", 2026, 10)


def test_aviso():
    t = aviso(Cobertura(_sinan()), 2026, 36)
    assert "SINAN indisponível" in t and "2026-SE19" in t
    assert aviso(Cobertura(_sinan().iloc[:0]), 2026, 36).startswith("SINAN indisponível")
    assert "dengue" in aviso(Cobertura(_sinan()), 2026, 19)


def test_exame_sem_notificacao_so_vira_lacuna_com_sinan_carregado():
    from lacen_briefing_epi import gal_sinan_divergencia

    linha = dict(epi_year="2026", epi_week="36", municipio="CUIABA", target="tuberculose",
                 agravo_sinan="tuberculose", tests="40", positives="3", notificacoes="")
    assert gal_sinan_divergencia([{**linha, "sinan_disponivel": "False"}], (2026, 36)) == []
    assert gal_sinan_divergencia([linha], (2026, 36)) == []  # arquivo antigo, sem a coluna
    r = gal_sinan_divergencia([{**linha, "sinan_disponivel": "True", "notificacoes": "0"}], (2026, 36))
    assert [x["flag"] for x in r] == ["gal_sem_sinan"]


def test_indicador_de_emergencia_respeita_a_disponibilidade():
    from gerar_indicadores_emergencia import _divergencia_gal_notif

    w = pd.DataFrame([dict(epi_year=2026, epi_week=36, municipio="CUIABA", tests=50, notificacoes=None, sinan_disponivel=False)])
    assert _divergencia_gal_notif(w, None).empty
    w["sinan_disponivel"], w["notificacoes"] = True, 0
    assert _divergencia_gal_notif(w, None)["tipo_divergencia"].tolist() == ["exame_sem_notif_semana"]
