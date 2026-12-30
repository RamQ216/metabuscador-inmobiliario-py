"""
Extracción determinística de features tabulares sin fuga de variable objetivo (`price`).
"""

from __future__ import annotations

import numpy as np
import pandas as pd

REFERENCE_FX_PYG_PER_USD = 7800.0

CATEGORICAL_FEATURES: list[str] = [
    "city",
    "neighborhood",
    "property_type",
    "operation_type",
    "portal",
    "currency",
]

NUMERIC_FEATURES: list[str] = [
    "area_m2",
    "log_area_m2",
    "bedrooms_filled",
    "bathrooms_filled",
    "rooms_total",
    "bath_per_bed_ratio",
    "m2_per_bedroom",
    "bedrooms_missing",
    "bathrooms_missing",
]

ALL_MODEL_FEATURES: list[str] = CATEGORICAL_FEATURES + NUMERIC_FEATURES


def prepare_ml_dataset(
    df: pd.DataFrame,
    fx_pyg_per_usd: float = REFERENCE_FX_PYG_PER_USD,
) -> pd.DataFrame:
    """
    Filtra anuncios con `price > 0` y `area_m2 > 0`, estandariza timestamps y calcula
    el target `price_per_m2_usd` y `price_per_m2_native` sin contaminar features.
    """
    required_cols = {"listing_hash", "portal", "currency", "price", "area_m2"}
    missing = required_cols - set(df.columns)
    if missing:
        raise ValueError(f"Faltan columnas requeridas para ML: {sorted(missing)}")

    clean = df.copy()
    clean["price"] = pd.to_numeric(clean["price"], errors="coerce")
    clean["area_m2"] = pd.to_numeric(clean["area_m2"], errors="coerce")

    clean = clean[
        clean["price"].notna()
        & (clean["price"] > 0)
        & clean["area_m2"].notna()
        & (clean["area_m2"] > 0)
    ].copy()

    if clean.empty:
        raise ValueError("El dataset filtrado para ML no contiene registros válidos con area_m2 > 0.")

    time_col = "first_seen_at" if "first_seen_at" in clean.columns else "captured_at"
    if time_col not in clean.columns:
        raise ValueError("Se requiere columna temporal ('first_seen_at' o 'captured_at') para partición sin leakage.")

    clean["event_timestamp"] = pd.to_datetime(clean[time_col], utc=True, errors="coerce")
    if clean["event_timestamp"].isna().any():
        raise ValueError("Existen registros con timestamp inválido; no se puede garantizar split temporal.")

    for cat_col in ("city", "neighborhood", "property_type", "operation_type", "portal", "currency"):
        if cat_col not in clean.columns:
            clean[cat_col] = "UNKNOWN"
        clean[cat_col] = (
            clean[cat_col]
            .fillna("UNKNOWN")
            .astype(str)
            .str.strip()
            .replace("", "UNKNOWN")
        )

    clean["price_per_m2_native"] = clean["price"] / clean["area_m2"]
    clean["price_per_m2_usd"] = np.where(
        clean["currency"].str.upper() == "USD",
        clean["price_per_m2_native"],
        clean["price_per_m2_native"] / fx_pyg_per_usd,
    )
    clean["fx_pyg_per_usd"] = fx_pyg_per_usd

    return clean


def build_feature_frame(
    df: pd.DataFrame,
    category_vocab: dict[str, list[str]] | None = None,
    medians: dict[str, float] | None = None,
) -> tuple[pd.DataFrame, dict[str, list[str]], dict[str, float]]:
    """
    Construye la matriz `X` de features tabulares.
    - En entrenamiento (`category_vocab=None, medians=None`): aprende medianas de imputación
      y vocabulario categórico exclusivamente sobre `train`.
    - En inferencia/test: reutiliza `category_vocab` y `medians` de `train` (0 data leakage).
    """
    work = df.copy()

    beds_raw = pd.to_numeric(work.get("bedrooms"), errors="coerce")
    baths_raw = pd.to_numeric(work.get("bathrooms"), errors="coerce")

    if medians is None:
        bed_med = float(beds_raw.median()) if beds_raw.notna().any() else 2.0
        bath_med = float(baths_raw.median()) if baths_raw.notna().any() else 1.0
        fitted_medians = {"bedrooms": bed_med, "bathrooms": bath_med}
    else:
        fitted_medians = medians

    work["bedrooms_missing"] = beds_raw.isna().astype(float)
    work["bathrooms_missing"] = baths_raw.isna().astype(float)
    work["bedrooms_filled"] = beds_raw.fillna(fitted_medians["bedrooms"]).clip(lower=0.0)
    work["bathrooms_filled"] = baths_raw.fillna(fitted_medians["bathrooms"]).clip(lower=0.0)

    work["area_m2"] = pd.to_numeric(work["area_m2"], errors="coerce").clip(lower=1.0)
    work["log_area_m2"] = np.log1p(work["area_m2"])
    work["rooms_total"] = work["bedrooms_filled"] + work["bathrooms_filled"]
    work["bath_per_bed_ratio"] = work["bathrooms_filled"] / np.maximum(work["bedrooms_filled"], 1.0)
    work["m2_per_bedroom"] = work["area_m2"] / np.maximum(work["bedrooms_filled"], 1.0)

    fitted_vocab: dict[str, list[str]] = {} if category_vocab is None else category_vocab
    for col in CATEGORICAL_FEATURES:
        series_str = work[col].fillna("UNKNOWN").astype(str).str.strip().replace("", "UNKNOWN")
        if category_vocab is None:
            cats = sorted(set(series_str.tolist()) | {"UNKNOWN"})
            fitted_vocab[col] = cats
        else:
            cats = fitted_vocab[col]
            series_str = series_str.where(series_str.isin(cats), other="UNKNOWN")
        work[col] = pd.Categorical(series_str, categories=cats)

    feature_df = work[ALL_MODEL_FEATURES].copy()
    return feature_df, fitted_vocab, fitted_medians
