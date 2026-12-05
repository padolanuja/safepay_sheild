"""Plain-language summary of one assessment for the UI (the `ui` block of POST /api/assess).

Nothing here makes a decision. It only restates what the mule model, the coercion assessment and the
fusion engine already returned, in the same words for every payment:

    receiver  - Module A (mule model score), reduced to a level and up to 3 approximate plain reasons
    payer     - Module B (warning rules + fraud model + answer check), a level and up to 3 plain reasons
    fusion    - the fusion engine's decision, and which side drove it

Raw feature values, scores, cut-offs, rule weights and rule IDs are never copied into this block. Every
text is a translation key (the frontend translates it), so nothing is hard-coded per scenario.

Signal origin (payer reasons): "simulated" (a presenter-supplied demo signal), "browser" (measured on the
page), "database" (the demo account's history), "answer" (the user's own answers) or "device" (reported by
the calling client; the prototype's browser cannot measure these).
"""
from __future__ import annotations

LEVEL_OF_DECISION = {"ALLOW": "low", "WARN": "medium", "HOLD": "high"}
RECEIVER_LEVEL = {"low": "low", "elevated": "medium", "high": "high"}
MAX_REASONS = 3

# Fraud-model features grouped into plain reasons. A group is shown only when its SHAP contribution
# raises the risk AND the feature value itself supports the sentence.
FRAUD_REASON_GROUP = {
    "amount": "amount", "vs_usual": "amount", "vs_max": "amount",
    "new_payee": "new_payee",
    "n_1h": "many_recent", "amt_1h": "many_recent", "n_24h": "many_recent", "gap": "many_recent",
    "hr": "time",
}


def _fraud_reason_supported(group: str, f: dict) -> bool:
    v = lambda k: f.get(k)  # noqa: E731
    if group == "amount":
        return (v("vs_usual") or 0) >= 3 or (v("vs_max") or 0) > 1
    if group == "new_payee":
        return v("new_payee") == 1
    if group == "many_recent":
        return (v("n_1h") or 0) >= 1 or (v("n_24h") or 0) >= 3 or (v("gap") is not None and v("gap") < 3600)
    if group == "time":
        return v("hr") in (23, 0, 1, 2, 3, 4, 5)
    return False


# Which request inputs each rule depends on (to say where a reason's evidence came from).
ANSWER_RULES = {"govt_verification_purpose", "authority_claim", "secrecy_request", "asked_to_install_app",
                "guided_by_unknown_caller", "guided_by_known_contact", "guided_no_call",
                "contradiction_guidance", "contradiction_know_payee"}
RULE_SIGNALS = {
    "digital_arrest_pattern": ["on_video_call", "caller_in_contacts", "call_duration_min"],
    "international_caller": ["on_voice_call", "on_video_call", "caller_is_international"],
    "unknown_caller_during_payment": ["on_voice_call", "on_video_call", "caller_in_contacts"],
    "night_payment": ["hour_of_day"],
    "high_hesitation": ["hesitation_events"],
    "segmented_typing": ["segmented_typing"],
    "screen_sharing_active": ["screen_share_active"],
    "remote_app_recent": ["remote_access_app_installed_7d"],
    "repeated_new_payee_payments": ["new_payee_txns_24h"],
    "high_new_payee_volume": ["amount_sent_new_payees_24h"],
    "savings_liquidated": ["fd_or_loan_liquidated_7d"],
    "vpa_pasted": ["vpa_pasted"],
    "frequent_app_switching": ["app_switches"],
    "unknown_call_and_new_payee": ["on_voice_call", "on_video_call", "caller_in_contacts", "payee_is_new"],
    "new_payee_large_amount": ["payee_is_new", "amount_to_avg_ratio"],
    "large_share_of_balance": ["amount_pct_of_balance"],
    "contradiction_guidance": ["on_voice_call", "on_video_call", "call_duration_min", "screen_share_active"],
}


def _origin(rule_id: str, inputs: dict, evidence: str = "") -> str:
    sources = [inputs[k]["source"] for k in RULE_SIGNALS.get(rule_id, []) if k in inputs]
    if "simulated_demo" in sources:
        return "simulated"
    if evidence.startswith("checklist") or (rule_id in ANSWER_RULES and rule_id != "contradiction_guidance"):
        return "answer"
    if "client_reported" in sources:
        return "device"
    if any(s in ("browser_observed", "clock") for s in sources):
        return "browser"
    return "answer" if rule_id in ANSWER_RULES else "database"


def receiver_summary(mule: dict) -> dict:
    status = mule.get("status")
    if status == "ok":
        level = RECEIVER_LEVEL[mule["band"]]
        reasons = []
        if level != "low":
            ids = mule.get("reason_ids")
            if ids is None:                         # score-only account: no reason features
                reasons = [{"key": "recv.reason.not_available", "params": {}}]
            else:
                reasons = [{"key": f"recv.reason.{r}", "params": {}} for r in ids[:MAX_REASONS]]
        return {"state": "scored", "level": level, "band": mule["band"], "headline_key": f"ui.recv.{level}",
                "reasons": reasons}
    if status == "insufficient_history":
        return {"state": "no_history", "level": None, "band": None, "headline_key": "ui.recv.no_history",
                "reasons": [{"key": "recv.reason.no_history", "params": {}}]}
    return {"state": "unavailable", "level": None, "band": None, "headline_key": "ui.recv.unavailable",
            "reasons": [{"key": "recv.reason.unavailable", "params": {}}]}


def payer_summary(coercion: dict, inputs: dict) -> dict:
    level = coercion["band"]
    inds = [i for i in coercion["indicators"] if i["counted"]]
    inds.sort(key=lambda i: (i["severity"] != "severe", i["kind"] == "context", -i["weight"]))
    reasons, seen = [], set()
    for i in inds:
        if i["id"] in seen:
            continue
        seen.add(i["id"])
        reasons.append({"key": f"rule.{i['id']}", "params": {}, "origin": _origin(i["id"], inputs, i["evidence"])})
        if len(reasons) == MAX_REASONS:
            break
    fr = coercion.get("ml") or {}
    if level != "low" and fr.get("status") == "ok" and fr["band"] != "low" and len(reasons) < MAX_REASONS:
        groups = []
        for f in fr["risk_raising_factors"]:            # ranked by SHAP contribution
            g = FRAUD_REASON_GROUP.get(f["feature"])
            if g and g not in groups and _fraud_reason_supported(g, fr["features"]):
                groups.append(g)
        if "rule.night_payment" in {r["key"] for r in reasons} and "time" in groups:
            groups.remove("time")
        if not groups:
            groups = ["pattern"]
        for g in groups[:MAX_REASONS - len(reasons)]:
            reasons.append({"key": f"payer.reason.{g}", "params": {}, "origin": "database"})
    return {"level": level, "headline_key": f"ui.payer.{level}", "reasons": reasons}


def fusion_summary(decision: str, receiver: dict, payer: dict, trust: dict) -> dict:
    recv_hit = receiver["level"] in ("medium", "high")
    payer_hit = payer["level"] in ("medium", "high")
    trusted = bool(trust.get("trusted_beneficiary") or trust.get("planned_payment_match"))
    if decision == "ALLOW":
        driver = "trusted" if (recv_hit or payer_hit) and trusted else "neither"
    elif recv_hit and payer_hit:
        driver = "both"
    elif payer_hit:
        driver = "payer_clean" if receiver["level"] == "low" else "payer"
    elif recv_hit:
        driver = "receiver"
    else:
        driver = "pattern"          # R6b unusual payment, or splitting: neither check alone
    return {"decision": decision, "level": LEVEL_OF_DECISION[decision], "driver": driver,
            "headline_key": f"ui.driver.{driver}"}


def _pattern_notes(behaviour: dict) -> list[dict]:
    """Why a payment was flagged for its pattern (large first payment, splitting). Context, not a verdict."""
    notes = []
    if behaviour.get("splitting", {}).get("detected"):
        notes.append({"key": "note.split", "params": {}})
    for d in behaviour.get("deviations", []):
        if d["id"] in ("amount_vs_usual", "new_payee", "largest_ever"):
            notes.append({"key": d["text_key"], "params": d.get("params", {})})
    return notes[:MAX_REASONS]


def build_ui(result: dict) -> dict:
    """`result` is the dict assess() builds (decision, mule, coercion, behaviour, trust, inputs)."""
    receiver = receiver_summary(result["mule"])
    payer = payer_summary(result["coercion"], result["inputs"])
    fusion = fusion_summary(result["decision"], receiver, payer, result["trust"])
    fusion["notes"] = _pattern_notes(result["behaviour"]) if fusion["driver"] == "pattern" else []
    simulated = sorted(k for k, v in result["inputs"].items() if v["source"] == "simulated_demo")
    lv = result.get("low_value") or {}
    low = {"applied": bool(lv.get("applied")), "receiver_warning": bool(lv.get("applied") and lv.get("receiver_warning"))}
    return {"receiver": receiver, "payer": payer, "fusion": fusion, "simulated_signals": simulated, "low_value": low}
