"""Load and validate a provided model (read-only; never retrained).

Each model file is a joblib dict {"model", "features"} saved with scikit-learn 1.6.1. We refuse to
use it unless:
  * a scikit-learn version mismatch warning is NOT raised while loading,
  * the model is a fitted classifier with classes [0, 1], and
  * the stored feature list and model.feature_names_in_ both equal the expected list, in order.
Used for both the mule model and the fraud model.
"""
from __future__ import annotations

import warnings
from pathlib import Path

import joblib

import config


class MuleModelError(RuntimeError):
    """Raised when a model file is missing or doesn't match the expected contract."""


ModelError = MuleModelError


def load_bundle(path: Path, expected_features: list[str]) -> dict:
    path = Path(path)
    if not path.exists():
        raise ModelError(f"model not found: {path}")
    with warnings.catch_warnings():
        # A version mismatch must stop us, not just print a warning.
        warnings.simplefilter("error", category=UserWarning)
        try:
            bundle = joblib.load(path)
        except UserWarning as w:  # sklearn InconsistentVersionWarning subclasses UserWarning
            raise ModelError(f"scikit-learn version mismatch while loading {path.name}: {w}") from w

    if not isinstance(bundle, dict) or not {"model", "features"} <= set(bundle):
        raise ModelError(f"{path.name} must be a dict with keys model, features")
    model, feats = bundle["model"], list(bundle["features"])
    names_in = list(getattr(model, "feature_names_in_", []))
    if feats != expected_features:
        raise ModelError(f"{path.name}: stored feature list {feats} != expected {expected_features}")
    if names_in != expected_features:
        raise ModelError(f"{path.name}: model.feature_names_in_ {names_in} != expected (order matters)")
    if list(getattr(model, "classes_", [])) != [0, 1]:
        raise ModelError(f"{path.name}: expected classes [0, 1], got {getattr(model, 'classes_', None)}")
    return {"model": model, "features": feats, "path": path.name}


def load_mule_model(path: Path | None = None) -> dict:
    return load_bundle(path or config.MULE_MODEL_PATH, config.MULE_FEATURES)
