"""
Evaluación temporal reproducible (MAE y MAPE global, por moneda y por zona)
y detección de anomalías de precio (posibles gangas o errores de carga).
Ejecutable vía CLI: `python -m ml.evaluate`
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from sqlalchemy import create_engine, text

from ml.features import REFERENCE_FX_PYG_PER_USD, prepare_ml_dataset
from ml.train_baseline import TabularLGBMModel, ZoneMedianBaseline, temporal_train_test_split


@dataclass
class MetricPair:
    samples: int
    baseline_mae: float
    lgbm_mae: float
    baseline_mape_pct: float
    lgbm_mape_pct: float
    mape_improvement_pct: float


@dataclass
class AnomalyRecord:
    listing_hash: str
    portal: str
    city: str
    neighborhood: str
    property_type: str
    operation_type: str
    currency: str
    actual_price_per_m2: float
    expected_price_per_m2: float
    deviation_pct: float
    anomaly_type: str
    url: str


@dataclass
class EvaluationReport:
    train_size: int
    test_size: int
    train_start: str
    train_end: str
    test_start: str
    test_end: str
    zero_leakage_verified: bool
    reference_fx_pyg_per_usd: float
    overall_usd_per_m2: dict[str, Any]
    by_currency_native_per_m2: dict[str, dict[str, Any]]
    by_zone_usd_per_m2: dict[str, dict[str, Any]]
    by_operation_usd_per_m2: dict[str, dict[str, Any]]
    anomalies_detected: list[dict[str, Any]]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def compute_mae(y_true: np.ndarray, y_pred: np.ndarray) -> float:
    return float(np.mean(np.abs(y_true - y_pred)))


def compute_mape_pct(y_true: np.ndarray, y_pred: np.ndarray) -> float:
    denom = np.clip(np.abs(y_true), 1e-6, None)
    return float(np.mean(np.abs((y_true - y_pred) / denom)) * 100.0)


def _summarize_pair(y_true: np.ndarray, pred_base: np.ndarray, pred_lgbm: np.ndarray) -> dict[str, Any]:
    base_mae = round(compute_mae(y_true, pred_base), 2)
    lgbm_mae = round(compute_mae(y_true, pred_lgbm), 2)
    base_mape = round(compute_mape_pct(y_true, pred_base), 2)
    lgbm_mape = round(compute_mape_pct(y_true, pred_lgbm), 2)
    rel_gain = round(((base_mape - lgbm_mape) / base_mape) * 100.0, 2) if base_mape > 0 else 0.0
    return asdict(
        MetricPair(
            samples=int(len(y_true)),
            baseline_mae=base_mae,
            lgbm_mae=lgbm_mae,
            baseline_mape_pct=base_mape,
            lgbm_mape_pct=lgbm_mape,
            mape_improvement_pct=rel_gain,
        )
    )


def detect_price_anomalies(
    eval_df: pd.DataFrame,
    predicted_usd_per_m2: np.ndarray,
    bargain_threshold: float = -0.30,
    overprice_threshold: float = 0.55,
) -> list[AnomalyRecord]:
    """
    Detecta anuncios cuyo precio/m2 observado difiere fuertemente de la estimación tabular:
    - `deviation <= bargain_threshold` (-30%): posible oportunidad/ganga o subvaluación.
    - `deviation >= overprice_threshold` (+55%): posible sobreprecio o error de carga.
    """
    anomalies: list[AnomalyRecord] = []
    work = eval_df.reset_index(drop=True)

    for idx, row in work.iterrows():
        pred_usd = float(predicted_usd_per_m2[idx])
        if pred_usd <= 0:
            continue
        actual_usd = float(row["price_per_m2_usd"])
        deviation = (actual_usd - pred_usd) / pred_usd

        if deviation <= bargain_threshold:
            label = "POSIBLE_GANGA_O_SUBVALUADO"
        elif deviation >= overprice_threshold:
            label = "POSIBLE_SOBREPRECIO_O_ERROR_CARGA"
        else:
            continue

        fx = float(row.get("fx_pyg_per_usd", REFERENCE_FX_PYG_PER_USD))
        is_usd = str(row["currency"]).upper() == "USD"
        actual_native = actual_usd if is_usd else actual_usd * fx
        expected_native = pred_usd if is_usd else pred_usd * fx

        anomalies.append(
            AnomalyRecord(
                listing_hash=str(row["listing_hash"]),
                portal=str(row["portal"]),
                city=str(row["city"]),
                neighborhood=str(row["neighborhood"]),
                property_type=str(row["property_type"]),
                operation_type=str(row["operation_type"]),
                currency=str(row["currency"]),
                actual_price_per_m2=round(actual_native, 2),
                expected_price_per_m2=round(expected_native, 2),
                deviation_pct=round(deviation * 100.0, 2),
                anomaly_type=label,
                url=str(row.get("url", "")),
            )
        )

    anomalies.sort(key=lambda a: abs(a.deviation_pct), reverse=True)
    return anomalies


def evaluate_temporal_models(
    raw_df: pd.DataFrame,
    test_fraction: float = 0.25,
    fx_pyg_per_usd: float = REFERENCE_FX_PYG_PER_USD,
) -> EvaluationReport:
    """
    Ejecuta el flujo completo de validación temporal sin leakage y compara
    `ZoneMedianBaseline` vs `TabularLGBMModel`.
    """
    clean_df = prepare_ml_dataset(raw_df, fx_pyg_per_usd=fx_pyg_per_usd)
    train_df, test_df = temporal_train_test_split(clean_df, test_fraction=test_fraction)

    baseline = ZoneMedianBaseline().fit(train_df)
    lgbm = TabularLGBMModel().fit(train_df)

    pred_base_usd = baseline.predict_usd_per_m2(test_df)
    pred_lgbm_usd = lgbm.predict_usd_per_m2(test_df)
    y_test_usd = test_df["price_per_m2_usd"].to_numpy(dtype=float)

    overall_metrics = _summarize_pair(y_test_usd, pred_base_usd, pred_lgbm_usd)

    # Desglose por moneda original (en unidades nativas PYG/m2 y USD/m2)
    by_currency: dict[str, dict[str, Any]] = {}
    for curr, grp in test_df.groupby("currency", observed=True):
        mask = (test_df["currency"] == curr).to_numpy()
        scale = 1.0 if str(curr).upper() == "USD" else fx_pyg_per_usd
        by_currency[str(curr)] = _summarize_pair(
            y_test_usd[mask] * scale,
            pred_base_usd[mask] * scale,
            pred_lgbm_usd[mask] * scale,
        )

    # Desglose por zona (Ciudad - Barrio en USD/m2 referencial)
    by_zone: dict[str, dict[str, Any]] = {}
    zone_series = test_df["city"].astype(str) + " | " + test_df["neighborhood"].astype(str)
    for zone_key in sorted(zone_series.unique()):
        mask = (zone_series == zone_key).to_numpy()
        by_zone[zone_key] = _summarize_pair(
            y_test_usd[mask],
            pred_base_usd[mask],
            pred_lgbm_usd[mask],
        )

    # Desglose por tipo de operación (alquiler vs venta)
    by_operation: dict[str, dict[str, Any]] = {}
    for op_key in sorted(test_df["operation_type"].unique()):
        mask = (test_df["operation_type"] == op_key).to_numpy()
        by_operation[str(op_key)] = _summarize_pair(
            y_test_usd[mask],
            pred_base_usd[mask],
            pred_lgbm_usd[mask],
        )

    anomalies = detect_price_anomalies(test_df, pred_lgbm_usd)

    return EvaluationReport(
        train_size=len(train_df),
        test_size=len(test_df),
        train_start=train_df["event_timestamp"].min().isoformat(),
        train_end=train_df["event_timestamp"].max().isoformat(),
        test_start=test_df["event_timestamp"].min().isoformat(),
        test_end=test_df["event_timestamp"].max().isoformat(),
        zero_leakage_verified=bool(
            train_df["event_timestamp"].max() <= test_df["event_timestamp"].min()
            and set(train_df["listing_hash"]).isdisjoint(set(test_df["listing_hash"]))
        ),
        reference_fx_pyg_per_usd=fx_pyg_per_usd,
        overall_usd_per_m2=overall_metrics,
        by_currency_native_per_m2=by_currency,
        by_zone_usd_per_m2=by_zone,
        by_operation_usd_per_m2=by_operation,
        anomalies_detected=[asdict(a) for a in anomalies[:10]],
    )


def load_listings_from_db(database_url: str) -> pd.DataFrame:
    """Lee `listings_current` desde PostgreSQL (Supabase) o SQLite para evaluación ML."""
    db_url = database_url
    if db_url.startswith("postgres://"):
        db_url = db_url.replace("postgres://", "postgresql://", 1)

    engine = create_engine(db_url)
    query = text(
        """
        SELECT
            listing_hash,
            portal,
            url,
            property_type,
            operation_type,
            city,
            neighborhood,
            currency,
            CAST(price AS FLOAT) AS price,
            CAST(area_m2 AS FLOAT) AS area_m2,
            bedrooms,
            bathrooms,
            first_seen_at,
            last_seen_at
        FROM listings_current
        WHERE is_active = TRUE
          AND area_m2 IS NOT NULL
          AND area_m2 > 0
          AND price > 0
        """
    )
    with engine.connect() as conn:
        rows = conn.execute(query).mappings().all()
    return pd.DataFrame([dict(r) for r in rows])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Evalúa baseline de mediana por zona vs LightGBM con partición temporal."
    )
    parser.add_argument(
        "--database-url",
        default=os.environ.get("DATABASE_URL"),
        help="URI de PostgreSQL/Supabase o SQLite (por defecto usa DATABASE_URL).",
    )
    parser.add_argument(
        "--csv",
        default=None,
        help="Ruta opcional a CSV de anuncios si se evalúa offline sin base de datos.",
    )
    parser.add_argument(
        "--test-fraction",
        type=float,
        default=0.25,
        help="Proporción del bloque temporal final reservada para evaluación (default: 0.25).",
    )
    parser.add_argument(
        "--output-json",
        default=None,
        help="Ruta opcional donde guardar el reporte JSON reproducible.",
    )
    args = parser.parse_args(argv)

    if args.csv:
        df = pd.read_csv(args.csv)
    elif args.database_url:
        df = load_listings_from_db(args.database_url)
    else:
        default_sqlite = Path(__file__).resolve().parent.parent / "backend" / "inmuebles_py.db"
        df = load_listings_from_db(f"sqlite:///{default_sqlite}")

    report = evaluate_temporal_models(df, test_fraction=args.test_fraction)
    payload = json.dumps(report.to_dict(), indent=2, ensure_ascii=False)
    print(payload)

    if args.output_json:
        out_path = Path(args.output_json)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(payload, encoding="utf-8")

    return 0


if __name__ == "__main__":
    sys.exit(main())
