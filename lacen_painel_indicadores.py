# -*- coding: utf-8 -*-
"""Módulo "Indicadores" do painel: só apresentação; os cálculos ficam em lacen_indicadores."""
from __future__ import annotations

from typing import Callable

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import lacen_indicadores as ind
from etl.epi_week import shift_se
from theme.tokens import BORDER, PRIMARY, TEXT, TEXT_MUTED

VISOES = ["Agravos", "Municípios", "Exames × notificações", "Canal endêmico", "Completude das bases"]
_CONFIG = {"displayModeBar": False}


def _se(se) -> str:
    return f"SE {se[1]:02d}/{se[0]}"


def _int(v) -> str:
    return "—" if pd.isna(v) else f"{int(round(v)):,}".replace(",", ".")


def _dec(v, casas: int = 1) -> str:
    return "—" if pd.isna(v) else f"{v:,.{casas}f}".translate(str.maketrans(",.", ".,"))


def _pct(v, casas: int = 0, sinal: bool = False) -> str:
    return "—" if pd.isna(v) else f"{v * 100:{'+' if sinal else ''}.{casas}f}%".replace(".", ",")


def _grafico(fig: go.Figure, titulo: str, altura: int, chave: str) -> None:
    fig.update_layout(
        title=dict(text=titulo, font=dict(size=16, color=TEXT)), height=altura, separators=",.",
        margin=dict(l=8, r=48, t=48, b=8), plot_bgcolor="white", paper_bgcolor="white",
        font=dict(color=TEXT_MUTED), bargap=0.35, hoverlabel=dict(bgcolor="white", font_color=TEXT),
    )
    fig.update_xaxes(gridcolor="#E7E7E7", zeroline=False)
    fig.update_yaxes(gridcolor="#E7E7E7", zeroline=False)
    st.plotly_chart(fig, width="stretch", config=_CONFIG, key=chave)


def _barras(rotulos, valores, textos, titulo: str, dica: str, chave: str) -> None:
    fig = go.Figure(go.Bar(
        x=valores, y=rotulos, orientation="h", marker=dict(color=PRIMARY, cornerradius=4),
        text=textos, textposition="outside", textfont_color=TEXT, cliponaxis=False,
        hovertemplate="%{y}<br>" + dica + ": %{text}<extra></extra>",
    ))
    fig.update_yaxes(autorange="reversed", showgrid=False)
    fig.update_xaxes(showticklabels=False, showgrid=False)
    _grafico(fig, titulo, 90 + 30 * len(rotulos), chave)


def _tabela(df: pd.DataFrame, nome: str, chave: str) -> None:
    numeros = {c: st.column_config.NumberColumn(format="localized") for c in df.select_dtypes("number").columns}
    st.dataframe(df, width="stretch", hide_index=True, column_config=numeros)
    st.download_button("Baixar em CSV", df.to_csv(index=False, sep=";", decimal=",").encode("utf-8-sig"), f"{nome}.csv",
                       "text/csv", key=f"dl_{chave}")


def _agravos(weekly, pop, fim, comparar) -> None:
    t = ind.indicadores_agravo(weekly, pop, fim, comparar)
    if t.empty:
        st.info("Sem exames na janela.")
        return
    c1, c2, c3 = st.columns(3)
    c1.metric("Exames em 52 semanas", _int(t["exames"].sum()))
    c2.metric("Exames por 100 mil hab.", _dec(t["exames_100k"].sum(), 0))
    c3.metric("Agravos com exame", _int(t["agravo"].ne("Outros exames").sum()))
    topo = t[t["agravo"].ne("Outros exames")].head(12)
    _barras(topo["agravo"], topo["exames_100k"], [_dec(v) for v in topo["exames_100k"]],
            "Exames por 100 mil habitantes, por agravo", "Exames por 100 mil", "ind_agravos")
    referencia = set(t["periodo_positividade"]) - {"", "52 semanas"}
    if referencia:
        st.caption(
            "A positividade recente não é mostrada porque os resultados dessas semanas não foram lidos corretamente. "
            "A tabela traz o último ano com leitura confiável."
        )
    visao = pd.DataFrame({
        "Agravo": t["agravo"], "Exames": t["exames"].astype(int),
        "Por 100 mil hab.": t["exames_100k"].round(1),
        "8 semanas × 8 anteriores": t["variacao_8s"].map(lambda v: _pct(v, sinal=True)),
        "Municípios": t["municipios"],
        "Positividade": t["positividade"].map(lambda v: _pct(v, 1)),
        "IC 95%": [f"{_pct(a, 1)} a {_pct(b, 1)}" if pd.notna(a) else "—"
                   for a, b in zip(t["ic_inferior"], t["ic_superior"])],
        "Período da positividade": t["periodo_positividade"].replace("", "—"),
    })
    if comparar:
        visao.insert(4, "52 semanas × ano anterior", t["variacao"].map(lambda v: _pct(v, sinal=True)))
    _tabela(visao, "indicadores_agravo", "agravos")


def _municipios(weekly, pop, fim, comparar) -> None:
    t = ind.indicadores_municipio(weekly, pop, fim, comparar)
    n = t["situacao"].value_counts().reindex(ind.REGULARIDADE).fillna(0).astype(int)
    for c, (s, legenda) in zip(st.columns(4), {
        "Regular": "80% das semanas ou mais", "Intermitente": "de 50% a 79%",
        "Irregular": "menos de 50%", "Sem envio": "nenhum exame em 52 semanas",
    }.items()):
        c.metric(s, _int(n[s]), help=f"Municípios com exame registrado em {legenda}.")
    st.caption("Regularidade é a parcela das 52 semanas em que houve ao menos um exame de residente do município.")
    situacoes = st.multiselect("Situação", ind.REGULARIDADE, default=["Sem envio", "Irregular"], key="ind_situacao")
    f = t[t["situacao"].isin(situacoes or ind.REGULARIDADE)].sort_values(["regularidade", "populacao"], ascending=[True, False])
    visao = pd.DataFrame({
        "Município": f["municipio"], "Situação": f["situacao"],
        "Semanas com exame (de 52)": f["semanas_com_envio"], "Semanas desde o último exame": f["semanas_sem_exame"],
        "Exames": f["exames"].astype(int), "Por 100 mil hab.": f["exames_100k"].round(1),
        "8 semanas × 8 anteriores": f["variacao_8s"].map(lambda v: _pct(v, sinal=True)),
        "Agravos testados": f["agravos_testados"], "População": f["populacao"].astype("Float64").round().astype("Int64"),
    })
    if comparar:
        visao.insert(7, "52 semanas × ano anterior", f["variacao"].map(lambda v: _pct(v, sinal=True)))
    _tabela(visao, "indicadores_municipio", "municipios")


def _exames_notificacoes(weekly, sinan) -> None:
    a, m, fim = ind.exames_por_notificacao(weekly, sinan)
    if a.empty:
        st.info("GAL e SINAN não têm período em comum nesta base.")
        return
    st.caption(
        f"52 semanas até a {_se(fim)}, período em que GAL e SINAN estão carregados. Só entram agravos com "
        "notificação carregada até lá. Um paciente pode ter vários exames, e parte deles é feita fora do LACEN."
    )
    com = a[a["exames_por_notificacao"].notna()].sort_values("exames_por_notificacao")
    _barras(com["agravo"], com["exames_por_notificacao"], [_dec(v) for v in com["exames_por_notificacao"]],
            "Exames no LACEN por notificação", "Exames por notificação", "ind_razao")
    _tabela(pd.DataFrame({
        "Agravo": a["agravo"], "Notificações": a["notificacoes"].astype(int), "Exames": a["exames"].astype(int),
        "Exames por notificação": a["exames_por_notificacao"].map(_dec),
        "Municípios que notificaram": a["municipios_com_notificacao"],
        "Desses, sem nenhum exame": a["municipios_sem_exame"].astype(int),
    }), "exames_por_notificacao", "razao")
    st.markdown("#### Municípios que notificaram e não têm exame no LACEN")
    s = m[m["sem_exame"]]
    _tabela(pd.DataFrame({
        "Município": s["municipio"], "Agravo": s["agravo"], "Notificações": s["notificacoes"].astype(int),
    }), "notificados_sem_exame", "sem_exame")


def _canal(sinan) -> None:
    opcoes = ind.agravos_com_canal(sinan)
    if not opcoes:
        st.info("Nenhum agravo tem notificações suficientes e atualizadas no SINAN para montar o canal.")
        return
    agravo = st.selectbox("Agravo", opcoes, format_func=lambda a: ind.NOMES_SINAN[a], key="ind_canal")
    c = ind.canal_endemico(sinan, agravo)
    ano, ult = int(c["ano"].iloc[0]), c[c["consolidada"]]
    fig = go.Figure()
    fig.add_scatter(x=c["semana"], y=c["q3"], mode="lines", line=dict(width=0), showlegend=False, hoverinfo="skip")
    fig.add_scatter(x=c["semana"], y=c["q1"], mode="lines", line=dict(width=0), fill="tonexty",
                    fillcolor="#E4E7EC", name=f"Faixa habitual ({ano - 5}–{ano - 1})", hoverinfo="skip")
    fig.add_scatter(x=c["semana"], y=c["mediana"], mode="lines", line=dict(color="#98A2B3", width=2), name="Mediana",
                    hovertemplate="Mediana: %{y:.1f}<extra></extra>")
    fig.add_scatter(x=ult["semana"], y=ult["notificacoes"], mode="lines+markers", name=str(ano),
                    line=dict(color=PRIMARY, width=2), marker=dict(size=8, line=dict(color="white", width=2)),
                    customdata=ult["zona"], hovertemplate=f"{ano}: %{{y:.0f}} (%{{customdata}})<extra></extra>")
    fig.update_layout(hovermode="x unified", legend=dict(orientation="h", y=-0.2))
    fig.update_xaxes(title="Semana epidemiológica", showgrid=False, showspikes=True, spikecolor=BORDER, spikethickness=1)
    fig.update_yaxes(title="Notificações", rangemode="tozero")
    _grafico(fig, f"{ind.NOMES_SINAN[agravo]}: notificações em MT por semana, {ano}", 420, "ind_canal_fig")
    if not ult.empty:
        u = ult.iloc[-1]
        acima = int((ult["zona"] == "Acima do canal").sum())
        st.markdown(
            f"Na SE {int(u['semana']):02d}/{ano}, última consolidada: **{_int(u['notificacoes'])} notificações, "
            f"zona: {u['zona'].lower()}** (faixa habitual de {_dec(u['q1'])} a {_dec(u['q3'])}). "
            f"No ano, {acima} de {len(ult)} semanas ficaram acima do canal."
        )
    st.caption(
        "Zonas pelos quartis dos 5 anos anteriores, na mesma semana e nas vizinhas: até o 1º quartil, sucesso; até a "
        "mediana, segurança; até o 3º quartil, alerta; além dele, acima do canal. As 4 últimas semanas do SINAN ficam "
        "de fora porque ainda recebem notificações. Estar acima do canal não confirma surto."
    )
    with st.expander("Ver dados do canal"):
        _tabela(ult.drop(columns=["consolidada"]).rename(columns={
            "ano": "Ano", "semana": "SE", "notificacoes": "Notificações", "q1": "1º quartil", "mediana": "Mediana",
            "q3": "3º quartil", "zona": "Zona",
        }), f"canal_{agravo}", "canal")


def _completude(weekly, sinan, sim) -> None:
    t = ind.completude({"GAL (exames)": weekly, "SINAN (notificações)": sinan, "SIM (óbitos)": sim})
    if t.empty:
        st.info("Sem bases carregadas.")
        return
    st.caption(
        "Parcela das semanas de cada ano com algum registro. No ano mais recente, conta até a última semana da base "
        "mais atualizada. Mede presença de carga; não garante que cada semana esteja completa."
    )
    visao = t.pivot(index="base", columns="ano", values="completude").map(_pct)
    visao.columns = [str(c) for c in visao.columns]
    visao.insert(0, "Última semana", t.drop_duplicates("base").set_index("base")["ultima_semana"])
    _tabela(visao.rename_axis("Base").reset_index(), "completude_bases", "completude")


def render(weekly: pd.DataFrame, comparar: bool, carregar: Callable[[str], pd.DataFrame]) -> None:
    """`carregar(chave)` devolve a tabela opcional do painel; `comparar` libera o ano anterior."""
    visao = st.radio("Subvisão", VISOES, horizontal=True, key="sub_indicadores")
    st.subheader(f"Indicadores: {visao}")
    fim = ind.ultima_consolidada(weekly)
    if fim is None:
        st.info("Sem exames na base semanal.")
        return
    if visao in VISOES[:2]:
        st.caption(
            f"Estado inteiro, 52 semanas da {_se(shift_se(*fim, 1 - ind.JANELA))} à {_se(fim)}. "
            "Os filtros da barra lateral não se aplicam a este módulo."
        )
        st.caption(
            "Queda em vários agravos ao mesmo tempo nas últimas 8 semanas pode ser atraso ou falha de carga, "
            "e não menos demanda."
        )
        if not comparar:
            st.caption(
                "A comparação com o ano anterior aparece depois que o ETL reler 2024 em diante: hoje os dois períodos "
                "vêm de extrações diferentes e a diferença entre eles não é real."
            )
        (_agravos if visao == VISOES[0] else _municipios)(weekly, carregar("population"), fim, comparar)
    elif visao == VISOES[2]:
        _exames_notificacoes(weekly, carregar("sinan_weekly"))
    elif visao == VISOES[3]:
        _canal(carregar("sinan_weekly"))
    else:
        _completude(weekly, carregar("sinan_weekly"), carregar("sim_weekly"))
