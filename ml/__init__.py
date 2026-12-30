"""
Capa de Machine Learning pragmático para estimación de precio/m2 y detección
de anomalías inmobiliarias con validación temporal estricta (sin data leakage).
"""

from ml.evaluate import AnomalyRecord, EvaluationReport, detect_price_anomalies, evaluate_temporal_models
from ml.features import CATEGORICAL_FEATURES, NUMERIC_FEATURES, build_feature_frame, prepare_ml_dataset
from ml.train_baseline import TabularLGBMModel, ZoneMedianBaseline, temporal_train_test_split

__all__ = [
    "AnomalyRecord",
    "CATEGORICAL_FEATURES",
    "EvaluationReport",
    "NUMERIC_FEATURES",
    "TabularLGBMModel",
    "ZoneMedianBaseline",
    "build_feature_frame",
    "detect_price_anomalies",
    "evaluate_temporal_models",
    "prepare_ml_dataset",
    "temporal_train_test_split",
]
