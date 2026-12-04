"""Receiver-side mule risk for one payee (FIH26 mule model).

Each demo payee is a made-up UPI ID mapped to a FIH26 demo account (data/fih26/payee_directory.csv,
copied into the payees table by the seed). The score is the mule model's own score for that account
from mule_v4.csv. The model is loaded and validated at startup, but it is not re-run here: the demo
data does not hold all 19 of its features.

Result statuses:
    ok                    the account has a score; band and approximate reasons returned
    insufficient_history  the UPI ID is not linked to a scored account (nothing to check)
    unavailable           the model failed to load or validate; nothing is guessed

Bands, by rank over all 172,260 scored accounts (config):
    low < MULE_MEDIUM (95th percentile) <= elevated < MULE_HIGH (99th percentile) <= high
"""
from __future__ import annotations

import json
import time

import config
from safepay import risk_level

SOURCE = "model_score:mule_model (FIH26 synthetic data, D5 Lite; mule_v4.csv)"


def band_for(score: float) -> str:
    if score >= config.MULE_HIGH:
        return "high"
    if score >= config.MULE_MEDIUM:
        return "elevated"
    return "low"


def reason_ids(values: dict) -> list[str]:
    """Approximate reasons from the demo account's features: only values that are present and high."""
    out = []
    for rid, col, test in config.MULE_REASON_RULES:
        v = values.get(col)
        if v is not None and v == v and test(float(v)):      # v == v drops NaN
            out.append(rid)
    return out


class MulePredictor:
    """Holds the validated model. Build once at app start."""

    def __init__(self, bundle: dict | None, load_error: str | None = None):
        self.bundle = bundle
        self.load_error = load_error

    @property
    def available(self) -> bool:
        return self.bundle is not None

    def predict_for_payee(self, conn, vpa: str) -> dict:
        t0 = time.perf_counter()
        base = {"vpa": vpa, "source": SOURCE, "model_called": False}
        if not self.available:
            return {**base, "status": "unavailable", "reason": f"Mule model not available: {self.load_error}",
                    "reason_key": "mule.unavailable"}
        row = conn.execute("SELECT account_id, mule_score, mule_reasons_json FROM payees WHERE vpa = ?",
                           (vpa,)).fetchone()
        if row is None or row["account_id"] is None or row["mule_score"] is None:
            return {**base, "status": "insufficient_history",
                    "reason": ("This UPI ID is not linked to an account with a mule score, so the receiving "
                               "account could not be checked. The decision rests on the payment check only."),
                    "reason_key": "mule.insufficient_history"}
        score = float(row["mule_score"])
        details = json.loads(row["mule_reasons_json"] or "null")
        return {
            **base,
            "status": "ok",
            "account_id": row["account_id"],
            "mule_probability": round(score, 4),
            "cutoffs": {"medium": config.MULE_MEDIUM, "high": config.MULE_HIGH},
            "band": band_for(score),
            "risk_level": risk_level.level(score, config.MULE_MEDIUM, config.MULE_HIGH),   # 0-100 display scale
            # None = no reason features for this account (score-only); [] = none of them is high.
            "reason_ids": None if details is None else reason_ids(details),
            "reason_values": details,
            "latency_ms": round((time.perf_counter() - t0) * 1000, 1),
        }
