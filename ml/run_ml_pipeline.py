# -*- coding: utf-8 -*-
"""Executa feature store + inferência e grava CSVs em saida_pipeline."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ml.backtest import tabela_avaliacao  # noqa: E402
from ml.features import build_panel_features, latest_week_snapshot  # noqa: E402
from ml.models import (  # noqa: E402
    detect_anomalias,
    forecast_demanda,
    score_risco_predito,
    score_silencio_predito,
)
from ml.pressao_rede import run_pressao_pipeline  # noqa: E402
from ml.train import STORE, treinar_risco  # noqa: E402


def _log(msg: str) -> None:
    print(msg, flush=True)


def _situacao(aval: dict) -> str:
    auc = f"AUC no teste {aval['auc']:.2f}" if aval.get("auc") is not None else "sem avaliação"
    return f"publicado ({auc})" if aval["publicado"] else f"NÃO publicado: {aval['motivo']} ({auc})"


def run_ml_pipeline(outdir: Path | str = "saida_pipeline", store: Path | str = STORE) -> dict[str, Path]:
    outdir = Path(outdir)
    weekly_path = outdir / "integrated_weekly_surveillance.csv"
    if not weekly_path.exists():
        raise FileNotFoundError(f"Não encontrado: {weekly_path}")

    _log(f"[ML] Lendo {weekly_path.name}...")
    weekly = pd.read_csv(weekly_path, low_memory=False)
    _log(f"[ML] Linhas semanais: {len(weekly):,}")

    _log("[ML] Montando painel semanal com calendário completo...")
    features = build_panel_features(weekly)
    snap = latest_week_snapshot(features)

    # Snapshot compacto da última observação por município-alvo
    feat_out = outdir / "ml_features_latest.csv"
    snap.to_csv(feat_out, index=False, encoding="utf-8-sig")
    _log(f"[ML] {feat_out.name}: {len(snap):,} linhas")

    _log("[ML] Forecast de demanda...")
    fc = forecast_demanda(weekly, horizon=4)
    fc_out = outdir / "ml_forecast_demanda.csv"
    fc.to_csv(fc_out, index=False, encoding="utf-8-sig")
    _log(f"[ML] {fc_out.name}: {len(fc):,} linhas")

    _log("[ML] Detecção de anomalias...")
    an = detect_anomalias(features)
    an_out = outdir / "ml_anomalias.csv"
    an.to_csv(an_out, index=False, encoding="utf-8-sig")
    _log(f"[ML] {an_out.name}: {len(an):,} linhas")

    _log("[ML] Risco predito...")
    bundle, aval = treinar_risco(features, store_dir=store)
    risco = score_risco_predito(features, bundle if aval["publicado"] else None)
    risco_out = outdir / "ml_risco_predito.csv"
    risco.to_csv(risco_out, index=False, encoding="utf-8-sig")
    _log(f"[ML] {risco_out.name}: {len(risco):,} linhas | {_situacao(aval)}")

    silencio = score_silencio_predito()
    silencio_out = outdir / "ml_silencio_predito.csv"
    silencio.to_csv(silencio_out, index=False, encoding="utf-8-sig")
    _log("[ML] Previsão de silêncio suspensa; o silêncio observado segue em municipios_silenciosos.csv")

    _log("[ML] Pressão de rede predita...")
    pr_paths, aval_pressao = run_pressao_pipeline(weekly, outdir, store_dir=store)
    pressao_out = pr_paths["pressao"]
    _log(f"[ML] {pressao_out.name}: {_situacao(aval_pressao)}")

    bt_out = outdir / "ml_backtest_summary.csv"
    pd.concat(
        [tabela_avaliacao("risco", aval), pd.read_csv(pr_paths["backtest"])], ignore_index=True
    ).to_csv(bt_out, index=False, encoding="utf-8-sig")

    # Também atualiza forecast estadual legado com método EWMA (compatível)
    if not fc.empty:
        legacy = fc.rename(columns={
            "forecast_tests": "forecast_tests",
            "forecast_positividade": "forecast_positividade",
            "forecast_notificacoes": "forecast_notificacoes",
        })
        legacy_cols = [
            "target", "forecast_step", "forecast_epi_year", "forecast_epi_week",
            "forecast_tests", "forecast_positividade", "forecast_notificacoes",
            "metodo", "modelo_versao",
        ]
        legacy[[c for c in legacy_cols if c in legacy.columns]].to_csv(
            outdir / "forecast_integrated_statewide.csv",
            index=False,
            encoding="utf-8-sig",
        )

    _log("[ML] Pipeline preditivo concluído.")
    try:
        from ml.mirror_dw import (
            append_alerta_historico,
            seed_alertas_retrospectivos,
            atualizar_desfechos,
            build_executive_summaries,
            mirror_to_dw,
        )
        append_alerta_historico(outdir, risco, silencio)
        seed_alertas_retrospectivos(outdir)
        atualizar_desfechos(outdir)
        build_executive_summaries(outdir)
        st = mirror_to_dw(outdir)
        _log(f"[ML] Histórico/espelho: dw_ok={st.get('dw_ok')} mirrored={len(st.get('mirrored') or [])}")
    except Exception as exc:
        _log(f"[ML][AVISO] Histórico/DW: {exc}")
    try:
        from gerar_indicadores_rede_lacen import build_indicadores_rede
        build_indicadores_rede(outdir=outdir)
    except Exception as exc:
        _log(f"[ML][AVISO] Indicadores rede: {exc}")
    try:
        from gerar_indicadores_emergencia import build_indicadores_emergencia
        build_indicadores_emergencia(outdir=outdir)
    except Exception as exc:
        _log(f"[ML][AVISO] Indicadores emergência: {exc}")
    try:
        from ml.canal_endemico_bortman import run_canal_endemico
        _log("[ML] Canal endêmico Bortman...")
        bt = run_canal_endemico(outdir)
        _log(
            f"[ML] Bortman SE {bt.get('ano')}-SE{int(bt.get('se') or 0):02d}: "
            f"{bt.get('n_combinacoes')} combinações | zonas={bt.get('zona_counts')}"
        )
    except Exception as exc:
        _log(f"[ML][AVISO] Canal endêmico Bortman pulado: {exc}")
    try:
        from gerar_confirmacao_emergencia import build_confirmacao_emergencia
        _log("[ML] Confirmação semanal de emergência...")
        build_confirmacao_emergencia(outdir=outdir)
        # Reconsolida cartão executivo com KPIs de confirmação + Predito
        from gerar_indicadores_emergencia import build_indicadores_emergencia
        build_indicadores_emergencia(outdir=outdir)
    except Exception as exc:
        _log(f"[ML][AVISO] Confirmação emergência: {exc}")
    try:
        from exportar_parquet_saida import export_outdir
        _log("[ML] Exportando parquet...")
        export_outdir(outdir)
    except Exception as exc:
        _log(f"[ML][AVISO] Parquet não gerado: {exc}")
    return {
        "features": feat_out,
        "forecast": fc_out,
        "anomalias": an_out,
        "risco": risco_out,
        "silencio": silencio_out,
        "pressao": pressao_out,
        "backtest": bt_out,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Pipeline ML baseline LACEN MT")
    ap.add_argument("--outdir", default="saida_pipeline")
    args = ap.parse_args()
    run_ml_pipeline(args.outdir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
