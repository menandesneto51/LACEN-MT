# -*- coding: utf-8 -*-
"""Indicadores da rede calculados sobre a última semana consolidada da própria base.

Nada aqui depende da data de hoje: cada tabela usa a janela que os dados permitem.
"""
from __future__ import annotations

import re
from typing import Iterable, Optional, Tuple

import numpy as np
import pandas as pd

from etl.epi_week import inicio_se, semanas_no_ano, shift_se
from lacen_municipios import municipios_mt
from lacen_sinan import Cobertura, agravo_sinan

SE = Tuple[int, int]
JANELA = 52
MIN_CANAL = 3             # notificações por semana, em média, para montar o canal
MIN_POSITIVIDADE = 30     # exames mínimos para mostrar positividade
MIN_NOTIFICACOES = 10     # notificações mínimas para a razão exame/notificação
CONSOLIDAR_SINAN = 4      # últimas semanas do SINAN ainda recebem notificações
QUEDA_LEITURA = 0.10      # ano com positividade abaixo de 10% da habitual não foi lido direito

_GRUPOS = [
    (r"dengue", "Dengue"), (r"chikung", "Chikungunya"), (r"zika", "Zika"),
    (r"oropouche", "Oropouche"), (r"mayaro", "Mayaro"), (r"nilo_ocidental", "Febre do Nilo Ocidental"),
    (r"saint_louis", "Encefalite de Saint Louis"), (r"febre_amarela", "Febre amarela"),
    (r"sars_cov|covid", "Covid-19"), (r"influenza", "Influenza"),
    (r"hepatite_b|hbv|hbsag|anti_hb", "Hepatite B"), (r"hepatite_c|hcv", "Hepatite C"),
    (r"hepatite_a", "Hepatite A"), (r"hepatite", "Hepatites (sem tipo)"),
    (r"tubercul|baciloscopia|rifampicina|\bmtb", "Tuberculose"),
    (r"mening", "Meningites"), (r"leptosp", "Leptospirose"), (r"hantav", "Hantavirose"),
    (r"leishman", "Leishmanioses"), (r"hansen", "Hanseníase"), (r"chagas", "Doença de Chagas"),
    (r"toxoplasm", "Toxoplasmose"), (r"brucel", "Brucelose"), (r"sarampo|rub_?ola|rubeola", "Sarampo e rubéola"),
    (r"raiva", "Raiva"), (r"hiv", "HIV"), (r"s_?filis", "Sífilis"),
    (r"sexualmente|ist$|gonorrh|chlamydia|trichomon|mycoplasma_gen", "Outras IST"),
    (r"var_?ola|monkeypox|mpox", "Mpox e varíola"), (r"mal_?ria", "Malária"),
]

NOMES_SINAN = {
    "tuberculose": "Tuberculose", "zika": "Zika", "meningite": "Meningites",
    "hantavirus": "Hantavirose", "leptospirose": "Leptospirose", "dengue": "Dengue",
    "chikungunya": "Chikungunya", "oropouche": "Oropouche", "hepatite": "Hepatites virais",
    "hiv": "HIV", "sifilis": "Sífilis", "hanseniase": "Hanseníase", "malaria": "Malária",
    "febre_amarela": "Febre amarela", "sarampo": "Sarampo", "rubeola": "Rubéola",
    "influenza": "Influenza", "covid19": "Covid-19", "leishmaniose": "Leishmanioses", "chagas": "Doença de Chagas",
}


def grupo_agravo(alvo: object) -> str:
    """Nome legível que junta os exames de uma mesma doença."""
    t = str(alvo or "").casefold()
    return next((nome for padrao, nome in _GRUPOS if re.search(padrao, t)), "Outros exames")


# --- Correções aplicadas à base semanal --------------------------------------

def completar_populacao(pop: pd.DataFrame, anos: Iterable[int]) -> pd.DataFrame:
    """Repete a última população conhecida nos anos seguintes que ainda não têm estimativa."""
    base = pop[["municipio", "ano", "populacao"]].copy()
    base["ano"] = pd.to_numeric(base["ano"], errors="coerce")
    base["populacao"] = pd.to_numeric(base["populacao"], errors="coerce")
    base = base[base["populacao"] > 0].dropna().astype({"ano": int})
    base = base.drop_duplicates(["municipio", "ano"])
    if base.empty:
        return base
    ultimo = int(base["ano"].max())
    partes = [base] + [
        base[base["ano"] == ultimo].assign(ano=int(a)) for a in sorted(set(anos)) if a > ultimo
    ]
    return pd.concat(partes, ignore_index=True)


def preencher_taxas(weekly: pd.DataFrame, pop: Optional[pd.DataFrame]) -> pd.DataFrame:
    """Completa a população que falta e calcula as taxas por 100 mil dessas linhas."""
    if pop is None or pop.empty or not {"municipio", "epi_year", "populacao"} <= set(weekly.columns):
        return weekly
    out = weekly.copy()
    falta = pd.to_numeric(out["populacao"], errors="coerce").isna() & out["epi_year"].notna()
    if not falta.any():
        return out
    anos = out.loc[falta, "epi_year"].astype(int)
    mapa = completar_populacao(pop, anos.unique()).set_index(["municipio", "ano"])["populacao"]
    achada = mapa.reindex(pd.MultiIndex.from_arrays([out.loc[falta, "municipio"], anos])).to_numpy()
    out["populacao"] = pd.to_numeric(out["populacao"], errors="coerce").astype(float)
    out.loc[falta, "populacao"] = achada
    for taxa, numerador in {
        "solicitacoes_100k": "tests", "incidencia_100k": "positives",
        "notificacoes_100k": "notificacoes", "mortalidade_100k": "obitos_sim",
    }.items():
        if taxa in out.columns and numerador in out.columns:
            valor = pd.to_numeric(out.loc[falta, numerador], errors="coerce") / out.loc[falta, "populacao"] * 1e5
            out[taxa] = pd.to_numeric(out[taxa], errors="coerce").astype(float)
            out.loc[falta, taxa] = valor
    return out


def sem_repetir_notificacao(weekly: pd.DataFrame) -> pd.DataFrame:
    """Deixa cada notificação e óbito em uma linha só.

    O SINAN tem um agravo ("tuberculose") e o GAL vários exames dele (cultura, baciloscopia…).
    A notificação fica no exame mais pedido da semana; nos demais, passa a não informada.
    """
    if "agravo_sinan" not in weekly.columns:
        return weekly
    out = weekly.reset_index(drop=True).copy()
    agravo = out["agravo_sinan"].fillna("").astype(str).str.strip()
    com = out[agravo.ne("")].assign(_t=lambda d: pd.to_numeric(d["tests"], errors="coerce").fillna(0))
    com = com.sort_values(["_t", "target"], ascending=[False, True], kind="stable")
    repetida = com.index[com.duplicated(["epi_year", "epi_week", "municipio", "agravo_sinan"])]
    if "notificacoes" in out.columns:
        out["notificacoes"] = pd.to_numeric(out["notificacoes"], errors="coerce").astype(float)
        out.loc[repetida, "notificacoes"] = np.nan
    if "notificacoes_100k" in out.columns:
        out.loc[repetida, "notificacoes_100k"] = np.nan
    if "sinan_disponivel" in out.columns:
        out["sinan_disponivel"] = out["sinan_disponivel"].fillna(False).astype(bool)
        out.loc[repetida, "sinan_disponivel"] = False
    for c in ("obitos_sim", "obitos_sinan", "encerrados_sinan", "mortalidade_100k"):
        if c in out.columns:
            out.loc[repetida, c] = 0
    return out


def limitar_risco_sem_evidencia(risco: pd.DataFrame) -> pd.DataFrame:
    """Sem nenhum positivo e nenhuma notificação na janela, o município não passa de Moderado.

    A faixa por percentil sempre elege 10% do estado como "Crítico", mesmo sem doença detectada.
    """
    if not {"positives_8sem", "notificacoes_8sem", "banda_risco"} <= set(risco.columns):
        return risco
    out = risco.copy()
    sinais = sum(pd.to_numeric(out[c], errors="coerce").fillna(0) for c in ("positives_8sem", "notificacoes_8sem"))
    for coluna, altos, teto in (
        ("banda_risco", ("Alto", "Crítico"), "Moderado"), ("faixa_risco", ("alerta", "alto_alerta"), "atencao"),
    ):
        if coluna in out.columns:
            valores = out[coluna].astype(str)
            limitar = sinais.eq(0) & valores.isin(altos)
            out[coluna] = valores.where(~limitar, teto)
            if coluna == "banda_risco" and "criterio_banda" in out.columns:
                out["criterio_banda"] = out["criterio_banda"].astype(str).where(~limitar, "sem positivo nem notificação")
    return out


# --- Apoio -------------------------------------------------------------------

def _dias(df: pd.DataFrame) -> pd.Series:
    """Domingo de cada semana, como ordinal; semana inválida vira NaN."""
    mapa = {}
    for y, w in df[["epi_year", "epi_week"]].dropna().drop_duplicates().itertuples(index=False):
        try:
            mapa[(y, w)] = inicio_se(int(y), int(w)).toordinal()
        except ValueError:
            continue
    return pd.Series([mapa.get(k, np.nan) for k in zip(df["epi_year"], df["epi_week"])], index=df.index, dtype=float)


def _dia(se: SE) -> int:
    return inicio_se(*se).toordinal()


def _janela(df: pd.DataFrame, fim: SE, semanas: int = JANELA, recuo: int = 0) -> pd.DataFrame:
    """Linhas das `semanas` que terminam `recuo` semanas antes de `fim`."""
    d, ate = _dias(df), _dia(fim) - 7 * recuo
    return df[(d <= ate) & (d > ate - 7 * semanas)]


def ultima_consolidada(weekly: pd.DataFrame) -> Optional[SE]:
    """Última semana com volume de pelo menos metade da mediana das 8 anteriores."""
    g = weekly.groupby(["epi_year", "epi_week"])["tests"].sum()
    g = g[g > 0].sort_index()
    for i in range(len(g) - 1, -1, -1):
        antes = g.iloc[max(0, i - 8):i]
        if antes.empty or g.iloc[i] >= antes.median() * 0.5:
            return int(g.index[i][0]), int(g.index[i][1])
    return None


def anos_com_leitura(weekly: pd.DataFrame) -> set[int]:
    """Anos em que a positividade é plausível (a leitura dos resultados funcionou)."""
    g = weekly.groupby("epi_year")[["tests", "positives"]].sum()
    g = g[g["tests"] >= 200]
    p = g["positives"] / g["tests"]
    return {int(a) for a in p.index[p >= p.quantile(0.75) * QUEDA_LEITURA]} if len(p) else set()


def _wilson(pos: float, n: float, z: float = 1.96) -> tuple[float, float]:
    if not n:
        return np.nan, np.nan
    p, d = pos / n, 1 + z * z / n
    meio = z * np.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    centro = (p + z * z / (2 * n)) / d
    return max(0.0, centro - meio), min(1.0, centro + meio)


def _variacao(atual: pd.Series, antes: pd.Series, minimo: int = 10) -> pd.Series:
    return ((atual - antes) / antes).where(antes >= minimo)


def _variacao_curta(df: pd.DataFrame, fim: SE, por: str) -> pd.Series:
    """Últimas 8 semanas contra as 8 anteriores."""
    a, b = (_janela(df, fim, 8, r).groupby(por)["tests"].sum() for r in (0, 8))
    return _variacao(a.reindex(b.index).fillna(0), b)


def populacao_estado(pop: pd.DataFrame, ano: int) -> float:
    p = completar_populacao(pop, [ano])
    return float(p.loc[p["ano"] == ano, "populacao"].sum()) or np.nan


# --- Indicadores -------------------------------------------------------------

def resumo_anual(weekly: pd.DataFrame, pop: pd.DataFrame) -> pd.DataFrame:
    """Ano × exame, com a população do estado contada uma vez."""
    ano = "epi_year" if "epi_year" in weekly.columns else "ano"
    g = weekly.groupby([ano, "target"], dropna=False).agg(
        testes=("tests", "sum"), positivos=("positives", "sum"), notificacoes=("notificacoes", "sum"),
        obitos=("obitos_sim", "sum"), risco_max=("risco_composto", "max"),
    ).reset_index().rename(columns={ano: "ano"})
    g["populacao"] = g["ano"].map({a: populacao_estado(pop, int(a)) for a in g["ano"].dropna().unique()})
    g["leitura_confiavel"] = g["ano"].isin(anos_com_leitura(weekly))
    g["positividade_media"] = (g["positivos"] / g["testes"].where(g["testes"] > 0)).where(g["leitura_confiavel"])
    g["incidencia_100k"] = (g["positivos"] / g["populacao"] * 1e5).where(g["leitura_confiavel"])
    g["mortalidade_100k"] = g["obitos"] / g["populacao"] * 1e5
    return g


def indicadores_agravo(weekly: pd.DataFrame, pop: pd.DataFrame, fim: SE, comparar: bool = True) -> pd.DataFrame:
    """Uma linha por agravo nas 52 semanas até `fim`; `comparar` libera a variação sobre as 52 anteriores."""
    w = weekly.assign(agravo=weekly["target"].map(grupo_agravo))
    atual, antes = _janela(w, fim), _janela(w, fim, recuo=JANELA)
    com = atual[atual["tests"] > 0]
    g = com.groupby("agravo").agg(
        exames=("tests", "sum"), positivos=("positives", "sum"), municipios=("municipio", "nunique"),
    )
    g["exames_100k"] = g["exames"] / populacao_estado(pop, fim[0]) * 1e5
    g["exames_antes"] = antes.groupby("agravo")["tests"].sum().reindex(g.index).fillna(0)
    g["variacao"] = _variacao(g["exames"], g["exames_antes"]) if comparar else np.nan
    g["variacao_8s"] = _variacao_curta(w, fim, "agravo").reindex(g.index)

    lidos = anos_com_leitura(w)
    janela_lida = set(atual["epi_year"].dropna().astype(int)) <= lidos
    anual = w[w["epi_year"].isin(lidos)].groupby(["agravo", "epi_year"])[["tests", "positives"]].sum()
    linhas = {}
    for agravo in g.index:
        n, p, periodo = g.at[agravo, "exames"], g.at[agravo, "positivos"], "52 semanas"
        if not janela_lida:
            hist = anual.loc[agravo] if agravo in anual.index.get_level_values(0) else anual.iloc[:0]
            hist = hist[hist["tests"] >= MIN_POSITIVIDADE]
            n, p, periodo = (hist["tests"].iloc[-1], hist["positives"].iloc[-1], str(int(hist.index[-1]))) if len(hist) else (0, 0, "")
        if n >= MIN_POSITIVIDADE:
            linhas[agravo] = (p / n, *_wilson(p, n), periodo)
        else:
            linhas[agravo] = (np.nan, np.nan, np.nan, "")
    g[["positividade", "ic_inferior", "ic_superior", "periodo_positividade"]] = pd.DataFrame(
        [linhas[a] for a in g.index], index=g.index
    )
    if not janela_lida:
        g["positivos"] = np.nan
    return g.reset_index().sort_values("exames", ascending=False, ignore_index=True)


REGULARIDADE = ["Sem envio", "Irregular", "Intermitente", "Regular"]


def indicadores_municipio(weekly: pd.DataFrame, pop: pd.DataFrame, fim: SE, comparar: bool = True) -> pd.DataFrame:
    """Os 142 municípios: volume, taxa, regularidade do envio e semanas sem exame."""
    com = weekly[weekly["tests"] > 0]
    atual, antes = _janela(com, fim), _janela(com, fim, recuo=JANELA)
    g = pd.DataFrame(index=pd.Index(sorted(municipios_mt()), name="municipio"))
    por = atual.assign(agravo=atual["target"].map(grupo_agravo)).groupby("municipio")
    g["exames"] = por["tests"].sum().reindex(g.index).fillna(0)
    g["agravos_testados"] = por["agravo"].nunique().reindex(g.index).fillna(0).astype(int)
    semanas = atual.drop_duplicates(["municipio", "epi_year", "epi_week"]).groupby("municipio").size()
    g["semanas_com_envio"] = semanas.reindex(g.index).fillna(0).astype(int)
    g["regularidade"] = g["semanas_com_envio"] / JANELA
    p = completar_populacao(pop, [fim[0]])
    g["populacao"] = p[p["ano"] == fim[0]].set_index("municipio")["populacao"].reindex(g.index)
    g["exames_100k"] = g["exames"] / g["populacao"] * 1e5
    g["exames_antes"] = antes.groupby("municipio")["tests"].sum().reindex(g.index).fillna(0)
    g["variacao"] = _variacao(g["exames"], g["exames_antes"]) if comparar else np.nan
    g["variacao_8s"] = _variacao_curta(com, fim, "municipio").reindex(g.index)
    dias = _dias(com)
    ultimo = dias[dias <= _dia(fim)].groupby(com["municipio"]).max().reindex(g.index)
    g["semanas_sem_exame"] = ((_dia(fim) - ultimo) / 7).astype("Float64").astype("Int64")
    g["situacao"] = pd.cut(g["regularidade"], [-1, 0, 0.5, 0.8, 1.01], labels=REGULARIDADE, right=False).astype(str)
    g.loc[g["regularidade"].eq(0), "situacao"] = "Sem envio"
    return g.reset_index()


def exames_por_notificacao(
    weekly: pd.DataFrame, sinan: pd.DataFrame,
) -> tuple[pd.DataFrame, pd.DataFrame, Optional[SE]]:
    """(por agravo, por município × agravo, última semana usada).

    Usa as 52 semanas em que as duas bases têm carga, sem as últimas ainda em consolidação.
    """
    cob = Cobertura(sinan)
    vazio = pd.DataFrame()
    ate_gal = ultima_consolidada(weekly)
    if cob.ultima is None or ate_gal is None:
        return vazio, vazio, None
    fim = min(shift_se(*cob.ultima, -CONSOLIDAR_SINAN), ate_gal)
    col = "notificacoes_sinan" if "notificacoes_sinan" in sinan.columns else "notificacoes"
    n = _janela(sinan, fim).assign(agravo=lambda d: d["target"].map(agravo_sinan))
    n = n[[a in NOMES_SINAN and cob.disponivel(a, *fim) for a in n["agravo"]]]
    e = _janela(weekly, fim).assign(agravo=lambda d: d["target"].map(agravo_sinan))
    chave = ["agravo", "municipio"]
    m = pd.concat([
        n.groupby(chave)[col].sum().rename("notificacoes"), e.groupby(chave)["tests"].sum().rename("exames"),
    ], axis=1).fillna(0).reset_index()
    m = m[m["agravo"].isin(set(n["agravo"])) & m["municipio"].isin(municipios_mt())].copy()
    if m.empty:
        return vazio, vazio, fim
    m["sem_exame"] = (m["notificacoes"] > 0) & (m["exames"] == 0)
    m["agravo"] = m["agravo"].map(NOMES_SINAN)
    m["exames_por_notificacao"] = (m["exames"] / m["notificacoes"]).where(m["notificacoes"] >= MIN_NOTIFICACOES)
    a = m.groupby("agravo").agg(
        notificacoes=("notificacoes", "sum"), exames=("exames", "sum"),
        municipios_com_notificacao=("notificacoes", lambda s: int((s > 0).sum())),
        municipios_sem_exame=("sem_exame", "sum"),
    ).reset_index()
    a["exames_por_notificacao"] = (a["exames"] / a["notificacoes"]).where(a["notificacoes"] >= MIN_NOTIFICACOES)
    a = a.sort_values("notificacoes", ascending=False, ignore_index=True)
    return a, m.sort_values(["sem_exame", "notificacoes"], ascending=False, ignore_index=True), fim


def agravos_com_canal(sinan: pd.DataFrame) -> list[str]:
    """Agravos com notificação carregada até o fim da base e volume que sustenta quartis."""
    cob = Cobertura(sinan)
    if cob.ultima is None:
        return []
    col = "notificacoes_sinan" if "notificacoes_sinan" in sinan.columns else "notificacoes"
    s = sinan.assign(agravo=sinan["target"].map(agravo_sinan))
    recente = s[s["epi_year"].between(cob.ultima[0] - 5, cob.ultima[0] - 1)].groupby("agravo")[col].sum()
    return [a for a in recente.sort_values(ascending=False).index
            if a in NOMES_SINAN and recente[a] >= MIN_CANAL * 5 * 52 and cob.disponivel(a, *cob.ultima)]


def canal_endemico(sinan: pd.DataFrame, agravo: str, anos: int = 5) -> pd.DataFrame:
    """Notificações de MT no ano corrente contra os quartis dos `anos` anteriores.

    Cada semana é comparada com ela mesma e as vizinhas (±1) nos anos de base. Semana
    carregada sem notificação vale zero; as últimas ainda em consolidação não são classificadas.
    """
    cob = Cobertura(sinan)
    if cob.ultima is None or not cob.disponivel(agravo, *cob.ultima):
        return pd.DataFrame()
    col = "notificacoes_sinan" if "notificacoes_sinan" in sinan.columns else "notificacoes"
    s = sinan[sinan["target"].map(agravo_sinan).eq(agravo)]
    casos = {(int(y), int(w)): float(n) for (y, w), n in s.groupby(["epi_year", "epi_week"])[col].sum().items()}
    ano, consolidada = cob.ultima[0], shift_se(*cob.ultima, -CONSOLIDAR_SINAN)
    linhas = []
    for semana in range(1, semanas_no_ano(ano) + 1):
        base = []
        for a in range(ano - anos, ano):
            centro = (a, min(semana, semanas_no_ano(a)))
            base += [casos.get(shift_se(*centro, d), 0.0) for d in (-1, 0, 1)]
        q1, q2, q3 = np.percentile(base, [25, 50, 75])
        n = casos.get((ano, semana), 0.0) if (ano, semana) <= cob.ultima else np.nan
        fechada = (ano, semana) <= consolidada
        zona = ""
        if fechada:
            zona = ("Acima do canal" if n > q3 else "Alerta" if n > q2 else "Segurança" if n > q1 else "Sucesso")
        linhas.append((ano, semana, n, q1, q2, q3, fechada, zona))
    return pd.DataFrame(linhas, columns=[
        "ano", "semana", "notificacoes", "q1", "mediana", "q3", "consolidada", "zona",
    ])


def completude(bases: dict[str, pd.DataFrame], anos: int = 7) -> pd.DataFrame:
    """Parcela das semanas de cada ano com registro na base (0 a 1).

    No ano corrente, o denominador vai até a última semana da base mais atualizada.
    """
    pares = {
        nome: {(int(y), int(w)) for y, w in df[["epi_year", "epi_week"]].dropna().drop_duplicates().to_numpy()}
        for nome, df in bases.items() if df is not None and not df.empty
    }
    if not pares:
        return pd.DataFrame()
    ref = max(max(p) for p in pares.values())
    linhas = []
    for nome, p in pares.items():
        for a in range(ref[0] - anos + 1, ref[0] + 1):
            esperadas = ref[1] if a == ref[0] else semanas_no_ano(a)
            linhas.append((nome, a, sum(1 for y, _ in p if y == a), esperadas, max(p)))
    out = pd.DataFrame(linhas, columns=["base", "ano", "semanas_com_registro", "semanas_esperadas", "_ult"])
    out["completude"] = (out["semanas_com_registro"] / out["semanas_esperadas"]).clip(upper=1)
    out["ultima_semana"] = [f"{y}-SE{w:02d}" for y, w in out.pop("_ult")]
    return out
