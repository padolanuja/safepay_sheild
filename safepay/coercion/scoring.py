"""Payment check: the hand-written warning rules combined with the fraud model.

    rule_score_normalised = min(1, counted rule points / RULE_SCORE_CAP[stage])
    rule_band             = by RULE_CUTOFFS[stage] (medium / high)
    fraud_band            = by the fraud model's rank cut-offs (top 5% medium, top 1% high)
    band                  = the higher of rule_band and fraud_band
    Any counted severe indicator forces the band to "high".

Either side can raise the alarm on its own: the fraud model scores how the payment looks against
the account's own history, and the rules catch what the model cannot see (calls, screen sharing,
the answers to the pause questions, answer-vs-phone contradictions). Answers can therefore raise
the risk after the pause, never lower it (see assess.run_flow).
"""
from __future__ import annotations

import config
from safepay import risk_level

RANK = {"low": 0, "medium": 1, "high": 2}
ORDER = ["low", "medium", "high"]


def band_for(score: float, cutoffs: dict) -> str:
    if score >= cutoffs["high"]:
        return "high"
    if score >= cutoffs["medium"]:
        return "medium"
    return "low"


def combine(points: float, fraud: dict, severe: bool, stage: str) -> dict:
    cap, cut = config.RULE_SCORE_CAP[stage], config.RULE_CUTOFFS[stage]
    rule_norm = min(1.0, points / cap)
    rule_band = band_for(rule_norm, cut)
    fraud_ok = fraud.get("status") == "ok"
    fraud_band = fraud["band"] if fraud_ok else None
    band = ORDER[max(RANK[rule_band], RANK[fraud_band] if fraud_band else 0)]
    if fraud_band and RANK[fraud_band] and RANK[fraud_band] >= RANK[rule_band]:
        driver = "both" if RANK[rule_band] and rule_band == fraud_band else "fraud_model"
    else:
        driver = "rules" if RANK[rule_band] else "none"
    # Risk level (0-100 display scale): the higher of the two sides; a severe sign shows the top.
    rule_level = risk_level.level(rule_norm, cut["medium"], cut["high"])
    fraud_level = risk_level.level(fraud.get("probability"), config.FRAUD_MEDIUM, config.FRAUD_HIGH)         if fraud_ok else None
    level = 100.0 if severe else max(rule_level, fraud_level or 0.0)
    return {
        "band": "high" if severe else band,
        "risk_level": level,
        "rule_risk_level": rule_level,
        "fraud_risk_level": fraud_level,
        "forced_high_by_severe": severe and band != "high",
        "score_driver": driver,
        "rule_points": points,
        "rule_score_normalised": round(rule_norm, 4),
        "rule_band": rule_band,
        "rule_cutoffs": cut,
        "rule_score_cap": cap,
        "fraud_probability": fraud.get("probability") if fraud_ok else None,
        "fraud_band": fraud_band,
        "ml_used": fraud_ok,
    }
