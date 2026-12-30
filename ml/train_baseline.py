"""
Entrenamiento comparativo con partición temporal estricta (Time-based split):
1. `ZoneMedianBaseline`: Heurística jerárquica de mediana de precio/m2 por zona y tipo.
2. `TabularLGBMModel`: Modelo tabular LightGBM sobre features de ubicación, m2 y tipología.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from lightgbm import LGBMRegressor

from ml.features import CATEGORICAL_FEATURES, build_feature_frame


def temporal_train_test_split(
    df: pd.DataFrame,
    test_fraction: float = 0.25,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """
    Realiza una partición estrictamente temporal (SIN `train_test_split` aleatorio):
    - Ordena por `(event_timestamp, listing_hash)`.
    - Deduplica por `listing_hash` conservando su primera aparición para impedir que un
      mismo inmueble aparezca simultáneamente en `train` y en `test`.
    - Verifica explícitamente que `max(train.event_timestamp) <= min(test.event_timestamp)`.
    """
    if not (0.05 <= test_fraction <= 0.5):
        raise ValueError("`test_fraction` debe estar entre 0.05 y 0.50.")

    ordered = (
        df.sort_values(["event_timestamp", "listing_hash"], ascending=[True, True])
        .drop_duplicates(subset=["listing_hash"], keep="first")
        .reset_index(drop=True)
    )

    n_total = len(ordered)
    if n_total < 8:
        raise ValueError(f"Se requieren al menos 8 anuncios únicos para split temporal (recibidos: {n_total}).")

    n_test = max(2, int(round(n_total * test_fraction)))
    split_idx = n_total - n_test

    train_df = ordered.iloc[:split_idx].copy().reset_index(drop=True)
    test_df = ordered.iloc[split_idx:].copy().reset_index(drop=True)

    if train_df["event_timestamp"].max() > test_df["event_timestamp"].min():
        raise RuntimeError("Violación de orden temporal detectada entre train y test.")

    overlap = set(train_df["listing_hash"]) & set(test_df["listing_hash"])
    if overlap:
        raise RuntimeError(f"Data leakage detectado: {len(overlap)} hashes repetidos entre train y test.")

    return train_df, test_df


class ZoneMedianBaseline:
    """
    Baseline heurístico defendible:
    Estima `price_per_m2_usd` mediante mediana jerárquica calculada solo en `train`:
      Nivel 1: (operation_type, city, neighborhood, property_type)
      Nivel 2: (operation_type, city, property_type)
      Nivel 3: (operation_type, property_type)
      Nivel 4: (operation_type,)
      Nivel 5: mediana global de entrenamiento
    """

    def __init__(self) -> None:
        self._levels: list[tuple[list[str], dict[tuple[str, ...], float]]] = []
        self._global_median: float = 0.0

    def fit(self, train_df: pd.DataFrame) -> "ZoneMedianBaseline":
        target_col = "price_per_m2_usd"
        self._global_median = float(train_df[target_col].median())

        hierarchies = [
            ["operation_type", "city", "neighborhood", "property_type"],
            ["operation_type", "city", "property_type"],
            ["operation_type", "property_type"],
            ["operation_type"],
        ]
        self._levels = []
        for cols in hierarchies:
            grouped = train_df.groupby(cols, observed=True)[target_col].median()
            lookup: dict[tuple[str, ...], float] = {}
            for key, val in grouped.items():
                norm_key = (str(key),) if not isinstance(key, tuple) else tuple(str(k) for k in key)
                lookup[norm_key] = float(val)
            self._levels.append((cols, lookup))
        return self

    def predict_usd_per_m2(self, df: pd.DataFrame) -> np.ndarray:
        preds = np.empty(len(df), dtype=float)
        for idx, (_, row) in enumerate(df.iterrows()):
            pred_val: float | None = None
            for cols, lookup in self._levels:
                key = tuple(str(row[c]) for c in cols)
                if key in lookup:
                    pred_val = lookup[key]
                    break
            preds[idx] = pred_val if pred_val is not None else self._global_median
        return preds


class TabularLGBMModel:
    """
    Modelo tabular LightGBM entrenado sobre `log(price_per_m2_usd)` con pérdida L1
    para equilibrar errores porcentuales entre alquileres y ventas sin leakage.
    """

    def __init__(
        self,
        n_estimators: int = 120,
        learning_rate: float = 0.06,
        num_leaves: int = 15,
        min_child_samples: int = 3,
        random_state: int = 42,
    ) -> None:
        self.model = LGBMRegressor(
            objective="regression_l1",
            n_estimators=n_estimators,
            learning_rate=learning_rate,
            num_leaves=num_leaves,
            min_child_samples=min_child_samples,
            subsample=0.9,
            colsample_bytree=0.9,
            random_state=random_state,
            verbose=-1,
        )
        self._vocab: dict[str, list[str]] | None = None
        self._medians: dict[str, float] | None = None

    def fit(self, train_df: pd.DataFrame) -> "TabularLGBMModel":
        X_train, self._vocab, self._medians = build_feature_frame(train_df)
        y_log = np.log(np.clip(train_df["price_per_m2_usd"].to_numpy(dtype=float), 1e-3, None))
        self.model.fit(
            X_train,
            y_log,
            categorical_feature=CATEGORICAL_FEATURES,
        )
        return self

    def predict_usd_per_m2(self, df: pd.DataFrame) -> np.ndarray:
        if self._vocab is None or self._medians is None:
            raise RuntimeError("El modelo TabularLGBMModel debe entrenarse con `fit` antes de predecir.")
        X_eval, _, _ = build_feature_frame(df, category_vocab=self._vocab, medians=self._medians)
        pred_log = self.model.predict(X_eval)
        return np.exp(pred_log)
