"""
Tests de rigor de la capa ML:
- Verifica partición estrictamente temporal sin data leakage.
- Verifica evaluación comparativa MAE/MAPE entre Mediana por Zona y LightGBM.
- Verifica detección de anomalías (gangas / errores de carga).
"""

from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd

from ml.evaluate import evaluate_temporal_models
from ml.features import prepare_ml_dataset
from ml.train_baseline import temporal_train_test_split


def _build_temporal_paraguay_dataset(n_samples: int = 80) -> pd.DataFrame:
    rng = np.random.default_rng(42)
    base_ts = datetime(2026, 12, 1, 3, 0, tzinfo=timezone.utc)

    zones = [
        ("Asunción", "Villa Morra", 10.5, 1350.0),
        ("Asunción", "Ycuá Satí", 9.8, 1280.0),
        ("Asunción", "Las Mercedes", 7.6, 1050.0),
        ("Asunción", "Mburucuyá", 8.5, 1180.0),
        ("Luque", "Zona Conmebol / Aeropuerto", 6.2, 820.0),
        ("Lambaré", "Canal 13 / Valle Apu'a", 5.4, 710.0),
    ]
    prop_types = ["Departamento", "Casa", "Dúplex"]
    portals = ["remax", "infocasas"]

    rows = []
    for i in range(n_samples):
        city, neigh, base_rent_m2, base_sale_m2 = zones[i % len(zones)]
        prop_type = prop_types[i % len(prop_types)]
        operation = "alquiler" if i % 3 != 0 else "venta"
        currency = "USD" if (operation == "venta" or i % 2 == 0) else "PYG"
        portal = portals[i % 2]

        area = float(rng.integers(45, 260))
        beds = max(1, min(5, int(round(area / 55))))
        baths = max(1, beds)

        base_usd_m2 = base_rent_m2 if operation == "alquiler" else base_sale_m2
        # Efecto no lineal realista por economía de escala en m2 y tipología
        size_factor = 1.15 if area < 70 else (0.88 if area > 180 else 1.0)
        type_factor = 1.06 if prop_type == "Departamento" else 0.95
        noise = float(rng.normal(1.0, 0.04))

        true_usd_m2 = base_usd_m2 * size_factor * type_factor * noise

        # Inyecta una anomalía clara (ganga -50%) en el bloque temporal de test
        if i == n_samples - 2:
            true_usd_m2 *= 0.45

        price_usd = true_usd_m2 * area
        price = round(price_usd, 2) if currency == "USD" else round(price_usd * 7800.0, 0)

        rows.append(
            {
                "listing_hash": f"hash_{i:04d}",
                "portal": portal,
                "url": f"https://www.{portal}.com.py/aviso/{i}",
                "city": city,
                "neighborhood": neigh,
                "property_type": prop_type,
                "operation_type": operation,
                "currency": currency,
                "price": price,
                "area_m2": area,
                "bedrooms": beds,
                "bathrooms": baths,
                "first_seen_at": (base_ts + timedelta(hours=i * 6)).isoformat(),
            }
        )

    return pd.DataFrame(rows)


def test_temporal_split_enforces_chronological_order_and_zero_overlap():
    df = prepare_ml_dataset(_build_temporal_paraguay_dataset(40))
    # Desordena intencionalmente para comprobar que el split ordena por tiempo y no al azar
    shuffled = df.sample(frac=1.0, random_state=99).reset_index(drop=True)

    train_df, test_df = temporal_train_test_split(shuffled, test_fraction=0.25)
    assert len(train_df) == 30
    assert len(test_df) == 10
    assert train_df["event_timestamp"].max() <= test_df["event_timestamp"].min()
    assert set(train_df["listing_hash"]).isdisjoint(set(test_df["listing_hash"]))


def test_evaluate_temporal_models_compares_lgbm_against_zone_median_and_flags_anomaly():
    raw_df = _build_temporal_paraguay_dataset(80)
    report = evaluate_temporal_models(raw_df, test_fraction=0.25)

    assert report.zero_leakage_verified is True
    assert report.train_size == 60
    assert report.test_size == 20
    assert "PYG" in report.by_currency_native_per_m2
    assert "USD" in report.by_currency_native_per_m2
    assert report.overall_usd_per_m2["lgbm_mape_pct"] < report.overall_usd_per_m2["baseline_mape_pct"]

    # Debe detectar la anomalía inyectada (hash_0078 con -55% de precio/m2)
    flagged_hashes = {a["listing_hash"] for a in report.anomalies_detected}
    assert "hash_0078" in flagged_hashes
