"""Fraud model at runtime: probability, rank band and SHAP factors for one payment.

Bands, by rank over the 12,079,884 scored debits (config):
    low < FRAUD_MEDIUM (top 5%) <= medium < FRAUD_HIGH (top 1%) <= high
SHAP values are in log-odds (HistGradientBoosting); only their sign and order are used, to pick
which plain reasons to show. If shap is not installed, reasons come from the feature values alone.
"""
from __future__ import annotations

import math
import time

import numpy as np
import pandas as pd

import config
from safepay.mule.loader import ModelError, load_bundle

try:  # pragma: no cover
    import shap
    SHAP_AVAILABLE = True
except Exception:  # noqa: BLE001
    SHAP_AVAILABLE = False

SOURCE = "model_prediction:fraud_model (FIH26 synthetic data, D5 Lite)"


def band_for(p: float) -> str:
    if p >= config.FRAUD_HIGH:
        return "high"
    if p >= config.FRAUD_MEDIUM:
        return "medium"
    return "low"


def _clean(v):
    return None if isinstance(v, float) and math.isnan(v) else v


class FraudModel:
    def __init__(self, path=None):
        self.bundle, self.error, self._ex = None, None, None
        try:
            self.bundle = load_bundle(path or config.FRAUD_MODEL_PATH, config.FRAUD_FEATURES)
            if SHAP_AVAILABLE:
                self._ex = shap.TreeExplainer(self.bundle["model"])
        except ModelError as e:
            self.error = f"fraud model not available: {e}"

    @property
    def available(self) -> bool:
        return self.bundle is not None

    def predict(self, features: dict) -> dict:
        t0 = time.perf_counter()
        if not self.available:
            return {"status": "unavailable", "reason": self.error}
        X = pd.DataFrame([features])[config.FRAUD_FEATURES].astype(float)
        p = float(self.bundle["model"].predict_proba(X)[0, 1])
        raising = []
        if self._ex is not None:
            sv = np.asarray(self._ex.shap_values(X))
            sv = sv[0] if sv.ndim == 2 else sv[0, :, 1]
            order = np.argsort(-sv)
            raising = [{"feature": config.FRAUD_FEATURES[j], "value": _clean(float(X.iloc[0, j])),
                        "contribution": round(float(sv[j]), 4)} for j in order if sv[j] > 0]
        return {
            "status": "ok", "source": SOURCE,
            "probability": round(p, 6),
            "band": band_for(p),
            "cutoffs": {"medium": config.FRAUD_MEDIUM, "high": config.FRAUD_HIGH},
            "features": {k: _clean(v) for k, v in features.items()},
            "explanation_method": "shap_tree_explainer (log-odds)" if self._ex is not None else "feature values",
            "risk_raising_factors": raising,
            "latency_ms": round((time.perf_counter() - t0) * 1000, 1),
        }
