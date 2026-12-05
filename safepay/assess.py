"""End-to-end assessment of one payment attempt (the service behind POST /api/assess).

    context (every input tagged with its source)
      -> Module A: mule risk (receiver side)
      -> Module B: payment check = warning rules + fraud model + answer check
      -> behaviour profile + splitting detection
      -> fusion engine (documented decision matrix)
      -> explanation (ranked factors from rules, SHAP and behaviour; plain-language reason)

Two-stage flow (run_flow): the first pass runs before any questions (pre_pause). If it
isn't ALLOW, the pause questions are asked and a post_pause pass runs. The final
decision is the HIGHER of the two: answers can raise risk (contradictions, admitted
guidance) but never lower it, because coerced victims are coached to lie (DATA_CARD).
A WARN that the answers don't escalate lets the user proceed after verifying.
"""
from __future__ import annotations

import json
import time
from datetime import datetime, timedelta

import config
from safepay import db
from safepay.behaviour import profile as prof
from safepay.behaviour.splitting import detect as detect_splitting
from safepay.coercion.answer_check import check_answers
from safepay.coercion.rules import CATEGORIES, CHECKLIST_ITEMS, evaluate_rules, has_severe, rule_points
from safepay.coercion.scoring import combine
from safepay.fraud import features as fraud_features
from safepay.fusion.engine import LEVEL, ORDER, decide
from safepay.ui_summary import build_ui
from safepay.validation import (ValidationError, validate_amount, validate_bool, validate_enum,
                                validate_vpa)

SITUATION_BOOL = ["on_voice_call", "on_video_call", "caller_in_contacts", "caller_is_international",
                  "screen_share_active", "remote_access_app_installed_7d", "segmented_typing", "vpa_pasted",
                  "fd_or_loan_liquidated_7d", "payee_in_contacts"]
SITUATION_NUM = {"call_duration_min": (0, 900), "session_duration_sec": (1, 3600), "hesitation_events": (0, 50),
                 "app_switches": (0, 50)}

# Where each situation input comes from. A browser can measure only the first group; the second group
# (calls, screen sharing, remote-access apps, savings, stop-start typing) cannot be seen by a web page, so
# those values are tagged "simulated_demo" when the caller lists them in demo_signals, and
# "client_reported" otherwise (an SDK or other client vouches for them).
BROWSER_OBSERVED = {"session_duration_sec", "hesitation_events", "app_switches", "vpa_pasted"}
SITUATION_KEYS = set(SITUATION_BOOL) | set(SITUATION_NUM)


def validate_demo_signals(v) -> frozenset:
    if v is None:
        return frozenset()
    allowed = SITUATION_KEYS | {"hour_of_day"}       # a scripted hour is a simulated signal too
    if not isinstance(v, list) or any(not isinstance(k, str) or k not in allowed for k in v):
        raise ValidationError(f"demo_signals must be a list of situation field names from {sorted(allowed)}")
    return frozenset(v)


def simulated_signal_keys(situation: dict) -> list[str]:
    """For a scripted demo scenario: every non-zero situation value (plus the scripted hour). None of it
    was measured by a browser, so the whole scenario's signals are labelled simulated."""
    keys = {k for k, v in situation.items() if k in SITUATION_KEYS and v not in (0, 0.0, None, False)}
    if situation.get("hour_of_day") is not None:
        keys.add("hour_of_day")
    return sorted(keys)


def _situation_source(key: str, demo: frozenset) -> str:
    if key in demo:
        return "simulated_demo"
    return "browser_observed" if key in BROWSER_OBSERVED else "client_reported"


REASONS = {
    "R1": "Serious warning signs: {severe}. For your safety this payment is on a simulated hold.",
    "R2": "Several strong signs that someone may be pressuring you to pay.",
    "R3": "This account shows suspicious money movement, and there are signs this payment may not be your free choice.",
    "R4": "Your answers don't match what your phone shows, and there are signs of pressure.",
    "R5": "Some signs that this payment may not be your own free choice. Please check before you pay.",
    "R6": "This account shows suspicious money movement.",
    "R6b": ("This payment is much larger than usual and goes to someone you haven't paid before. "
            "Please check the details before paying. This alone is not a sign of a scam."),
    "R7": "No warning signs found.",
    "L1": "Small payment: allowed without questions.",
    "L1w": ("Small payment allowed. This receiver's account shows suspicious money movement: "
            "don't send more if someone is asking you to."),
}
ACTIONS = {
    "ALLOW": "Payment can go ahead (simulated).",
    "WARN": "Pause and answer a few questions. Check the payee with someone you trust before paying.",
    "HOLD": (f"Cooling-off: wait {config.COOLING_OFF_MINUTES} minutes (simulated hold). Hang up on anyone "
             f"guiding you. Call the cybercrime helpline {config.HELPLINE_NUMBER} or visit {config.HELPLINE_URL}."),
}


class NotFound(LookupError):
    pass


class ModelUnavailable(RuntimeError):
    """The fraud model is missing or invalid: refuse to score (API -> 503)."""


def score_coercion(ctx: dict, fraud: dict, stage: str) -> dict:
    """Module B for one payment: answer check, warning rules and the fraud model, combined.

    `fraud` is FraudModel.predict() output. The key name "coercion" is kept in results and the
    database for compatibility; it now holds the payment check (rules + fraud model).
    """
    contradictions = check_answers(ctx)
    ctx = {**ctx, "contradictions": contradictions}
    indicators = evaluate_rules(ctx)
    points, severe = rule_points(indicators), has_severe(indicators)
    score = combine(points, fraud, severe, stage)
    pressure = any(i["kind"] == "pressure" and i["counted"] for i in indicators)
    return {**score, "severe": severe, "indicators": indicators, "contradictions": contradictions,
            "strong_contradiction": any(c["strength"] == "strong" for c in contradictions), "ml": fraud,
            "pressure_present": pressure}


# --------------------------------------------------------------------- validation
def validate_situation(s) -> dict:
    if not isinstance(s, dict):
        raise ValidationError("situation must be an object")
    out = {}
    missing = [k for k in SITUATION_BOOL + list(SITUATION_NUM) if k not in s]
    if missing:
        raise ValidationError(f"situation is missing: {missing}")
    for k in SITUATION_BOOL:
        out[k] = validate_bool(k, s[k])
    for k, (lo, hi) in SITUATION_NUM.items():
        v = s[k]
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not lo <= v <= hi:
            raise ValidationError(f"{k} must be a number between {lo} and {hi}")
        out[k] = float(v)
    if not (out["on_voice_call"] or out["on_video_call"]) and out["call_duration_min"] > 0:
        raise ValidationError("call_duration_min must be 0 when not on a call")
    for k in ("hour_of_day", "simulated_day_of_month"):
        if s.get(k) is not None:
            lim = 23 if k == "hour_of_day" else 31
            if isinstance(s[k], bool) or not isinstance(s[k], int) or not (0 if lim == 23 else 1) <= s[k] <= lim:
                raise ValidationError(f"{k} out of range")
            out[k] = s[k]
    return out


def validate_answers(a) -> dict:
    if not isinstance(a, dict):
        raise ValidationError("answers must be an object for the post_pause stage")
    out = {k: validate_enum(k, a.get(k), CATEGORIES[k]) for k in CATEGORIES}
    checklist = a.get("checklist", [])
    if not isinstance(checklist, list) or any(c not in CHECKLIST_ITEMS for c in checklist):
        raise ValidationError(f"checklist items must be from {sorted(CHECKLIST_ITEMS)}")
    out["checklist"] = list(dict.fromkeys(checklist))
    return out


# ------------------------------------------------------------------------ helpers
def _tag(ctx_sources: dict, key, value, source):
    ctx_sources[key] = {"value": value, "source": source}
    return value


def _planned_match(conn, user_id, vpa, amount, day) -> dict | None:
    for p in conn.execute("SELECT * FROM planned_payments WHERE user_id = ? AND payee_vpa = ?", (user_id, vpa)):
        amt_ok = abs(amount - p["amount"]) <= p["amount"] * p["amount_tolerance_pct"] / 100
        day_ok = p["day_of_month"] is None or abs(day - p["day_of_month"]) <= p["day_window"]
        if amt_ok and day_ok:
            return {"id": p["id"], "purpose": p["purpose"], "amount": p["amount"], "day_of_month": p["day_of_month"]}
    return None


# ---------------------------------------------------------------- low-value rule
LOW_VALUE_EXCEPTION_TEXT = {
    "recent_total": "payments to this or new payees in the last {window} min add up to more than Rs {limit:,}",
    "on_call": "on a call (simulated)",
    "screen_share": "screen sharing on (simulated)",
    "serious_sign": "a serious warning sign is present",
}


def low_value_check(hist, vpa: str, amount: float, now: datetime, new_payees: set, sit: dict,
                    severe: bool, mule: dict) -> dict:
    """Fusion step L1. Below config.LOW_VALUE_LIMIT_INR the payment is allowed without questions unless an
    exception applies; a High-risk receiver then gets a small warning banner only."""
    limit, window = config.LOW_VALUE_LIMIT_INR, config.LOW_VALUE_WINDOW_MIN
    out = {"limit": limit, "window_min": window, "eligible": amount < limit, "applies": False,
           "exceptions": [], "exception_text": [], "recent_total": None, "receiver_warning": False}
    if not out["eligible"]:
        return out
    recent = hist[(hist.ts >= now - timedelta(minutes=window)) & hist.payee_vpa.isin(new_payees | {vpa})]
    total = round(float(recent.amount.sum()) + amount, 2)
    exceptions = []
    if total > limit:
        exceptions.append("recent_total")
    if sit.get("on_voice_call") or sit.get("on_video_call"):
        exceptions.append("on_call")
    if sit.get("screen_share_active"):
        exceptions.append("screen_share")
    if severe:
        exceptions.append("serious_sign")
    out.update(recent_total=total, exceptions=exceptions, applies=not exceptions,
               exception_text=[LOW_VALUE_EXCEPTION_TEXT[e].format(window=window, limit=limit) for e in exceptions],
               receiver_warning=not exceptions and mule.get("status") == "ok" and mule.get("band") == "high")
    return out


# --------------------------------------------------------------------- assessment
def assess(conn, mule_predictor, fraud_model, *, user_id, payee_vpa, amount, situation,
           stage="pre_pause", answers=None, now: datetime | None = None, payee_type=None,
           demo_signals=None) -> dict:
    t0 = time.perf_counter()
    now = now or datetime.now().replace(microsecond=0)
    vpa = validate_vpa(payee_vpa)
    amount = validate_amount(amount)
    validate_enum("stage", stage, ("pre_pause", "post_pause"))
    sit = validate_situation(situation)
    demo = validate_demo_signals(demo_signals)
    ans = validate_answers(answers) if stage == "post_pause" else None

    user = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    if user is None:
        raise NotFound(f"user {user_id} not found")
    payee = conn.execute("SELECT * FROM payees WHERE vpa = ?", (vpa,)).fetchone()
    if payee is None and payee_type is None:
        raise ValidationError("payee is not in the demo directory; payee_type (P2P/P2M) is required")
    ptype = payee["payee_type"] if payee else validate_enum("payee_type", payee_type, ("P2P", "P2M"))

    # ---- context, each input tagged with where it came from
    src = {}
    hist = prof.load_history(conn, user_id, now)
    profile = prof.build_profile(hist)
    hour = sit.get("hour_of_day", now.hour)
    day = sit.get("simulated_day_of_month", now.day)
    is_new = prof.payee_is_new(hist, vpa, now)
    vel = prof.velocity(hist, now)
    avg = float(user["avg_txn_amount_90d"])
    bal = float(user["balance_inr"])
    ctx = {"stage": stage}
    ctx["amount_inr"] = _tag(src, "amount_inr", amount, "user_entered")
    ctx["payee_type"] = _tag(src, "payee_type", ptype, "db_derived")
    for k in ("user_age", "account_tenure_months"):
        col = "age" if k == "user_age" else k
        ctx[k] = _tag(src, k, int(user[col]), "db_derived")
    ctx["avg_txn_amount_90d"] = _tag(src, "avg_txn_amount_90d", avg, "db_derived")
    ctx["balance_before_txn"] = _tag(src, "balance_before_txn", bal, "db_derived")
    ctx["amount_to_avg_ratio"] = _tag(src, "amount_to_avg_ratio", round(amount / avg, 2), "db_derived")
    ctx["amount_pct_of_balance"] = _tag(src, "amount_pct_of_balance", round(100 * amount / bal, 2), "db_derived")
    ctx["payee_is_new"] = _tag(src, "payee_is_new", int(is_new), "db_derived")
    for k, v in vel.items():
        ctx[k] = _tag(src, k, v, "db_derived")
    ctx["hour_of_day"] = _tag(src, "hour_of_day", hour,
                              "simulated_demo" if "hour_of_day" in demo
                              else "browser_observed" if "hour_of_day" in sit else "clock")
    for k in SITUATION_BOOL + list(SITUATION_NUM):
        ctx[k] = _tag(src, k, sit[k], _situation_source(k, demo))
    if ans:
        for k, v in ans.items():
            ctx[k] = _tag(src, k, v, "user_answer")

    # ---- Module B: payment check (warning rules + fraud model)
    if not fraud_model.available:
        raise ModelUnavailable(fraud_model.error or "fraud model unavailable")
    ffeat = fraud_features.compute(fraud_features.earlier_debits(conn, user_id, now), vpa, amount, now, hour)
    for k, v in ffeat.items():
        source = {"amount": "user_entered", "hr": src["hour_of_day"]["source"]}.get(k, "db_derived")
        _tag(src, f"fraud.{k}", None if v != v else v, source)          # NaN -> null in JSON
    fraud = fraud_model.predict(ffeat)
    coercion = score_coercion(ctx, fraud, stage)
    cap = coercion["rule_score_cap"]

    # ---- Module A: mule
    mule = mule_predictor.predict_for_payee(conn, vpa) if payee else {
        "vpa": vpa, "status": "insufficient_history", "model_called": False, "reason_key": "mule.insufficient_history",
        "reason": "This UPI ID has no history with us. The decision rests on the payment check only."}

    # ---- behaviour
    new_payees = {v for v in hist.payee_vpa.unique() if prof.payee_is_new(hist, v, now)}
    split = detect_splitting(hist, vpa, amount, now, avg, new_payees)
    devs = prof.deviations(profile, amount, hour, vpa, avg, is_new)

    # ---- trust
    tb = conn.execute("SELECT label FROM trusted_beneficiaries WHERE user_id = ? AND payee_vpa = ?",
                      (user_id, vpa)).fetchone()
    planned = _planned_match(conn, user_id, vpa, amount, day)
    trust = {"trusted_beneficiary": tb is not None, "trusted_label": tb["label"] if tb else None,
             "planned_payment_match": planned is not None, "planned_payment": planned}

    # ---- fusion
    unusual = {"detected": bool(is_new and amount / avg >= config.LARGE_AMOUNT_RATIO),
               "ratio": round(amount / avg, 1), "source": "behaviour_profile"}
    low_value = low_value_check(hist, vpa, amount, now, new_payees, sit, coercion["severe"], mule)
    fusion = decide(mule, coercion, split, trust, unusual, stage, low_value)
    explanation = explain(fusion, mule, coercion, split, devs, trust, cap, low_value)

    result = {
        "simulated": True,
        "stage": stage,
        "decision": fusion["decision"],
        "fusion": fusion,
        "mule": mule,
        "coercion": coercion,
        "behaviour": {"profile": profile, "deviations": devs, "splitting": split},
        "trust": trust,
        "low_value": {**low_value, "applied": fusion["low_value"]},
        "explanation": explanation,
        "recommended_action": ACTIONS[fusion["decision"]],
        "response": {"cooling_off_minutes": config.COOLING_OFF_MINUTES, "helpline": config.HELPLINE_NUMBER,
                     "helpline_url": config.HELPLINE_URL},
        "language": user["language"],
        "inputs": src,
        "payee": {"vpa": vpa, "masked": db.mask_vpa(vpa), "display_name": payee["display_name"] if payee else None,
                  "payee_type": ptype, "new_for_user": is_new},
        "user_id": user_id,
        "amount": amount,
        "latency_ms": round((time.perf_counter() - t0) * 1000, 1),
    }
    result["ui"] = build_ui(result)
    return result


FRAUD_FEATURE_TEXT = {
    "amount": "Amount", "hr": "Time of day", "vs_usual": "Amount compared with the usual payment",
    "vs_max": "Amount compared with the largest earlier payment", "new_payee": "First payment to this payee",
    "gap": "Time since the previous payment", "n_1h": "Payments in the past hour",
    "amt_1h": "Amount paid in the past hour", "n_24h": "Payments in the past 24 hours",
}


def explain(fusion, mule, coercion, split, devs, trust, cap, low_value=None) -> dict:
    # impact: rules = share of the rule-score cap; fraud factors = SHAP (log-odds), ordered only.
    factors = []
    for i in coercion["indicators"]:
        if i["counted"]:
            factors.append({"source": "rule", "id": i["id"], "text": i["evidence"], "severity": i["severity"],
                            "impact": round(min(1.0, i["weight"] / cap), 4), "text_key": i["text_key"]})
    fr = coercion["ml"]
    if fr.get("status") == "ok" and fr["band"] != "low":
        for f in fr["risk_raising_factors"][:5]:
            factors.append({"source": "model_prediction:fraud", "id": f["feature"],
                            "text": f"{FRAUD_FEATURE_TEXT[f['feature']]} raises the risk", "value": f["value"],
                            "impact": None, "shap_value": f["contribution"], "text_key": f"feat.fraud.{f['feature']}"})
    if mule.get("status") == "ok" and mule.get("band") != "low":
        for rid in mule.get("reason_ids") or []:
            factors.append({"source": "model_score:mule", "id": rid, "text": rid.replace("_", " "),
                            "impact": None, "text_key": f"recv.reason.{rid}", "approximate": True})
    for p in split["patterns"]:
        factors.append({"source": "rule:splitting", "id": p["id"], "text": p["text"], "impact": None,
                        "text_key": f"split.{p['id']}"})
    factors.sort(key=lambda f: (f.get("severity") != "severe", -(f["impact"] or 0)))

    severe_text = "; ".join(i["evidence"] for i in coercion["indicators"] if i["severity"] == "severe" and i["counted"])
    reason_id = fusion["matrix_row"]
    if fusion.get("low_value"):         # step L1: the low-value rule set the decision
        reason_id = "L1w" if (low_value or {}).get("receiver_warning") else "L1"
    reason = REASONS[reason_id].format(severe=severe_text)
    notes = []
    if fusion["coercion_only"]:
        notes.append(mule.get("reason") or "The payee account could not be checked.")
    if split["detected"]:
        notes.append("Several payments in a short time: " + "; ".join(p["text"] for p in split["patterns"]) + ".")
    for step in fusion["trail"]:
        if step["step"] == "A2":
            notes.append(step["note"].capitalize() + ".")
    return {
        "reason": reason,
        "reason_key": f"reason.{reason_id}",
        "notes": notes,
        "factors": factors,
        "context": [d["text"] for d in devs],      # behaviour deviations: context, not evidence
        "contradictions": [c["gentle_message"] for c in coercion["contradictions"]],
        "decided_on_coercion_only": fusion["coercion_only"],
        "disclaimer": "Simulated — no real money moved. Model results come from FIH26 synthetic data "
                      "and show feasibility, not real-world accuracy.",
    }


def run_flow(conn, mule_predictor, fraud_model, *, answers, **req) -> dict:
    """Pre-pause pass, then (if not ALLOW) the post-pause pass with answers. Final = the higher."""
    pre = assess(conn, mule_predictor, fraud_model, stage="pre_pause", **req)
    if pre["decision"] == "ALLOW":
        return {"pre": pre, "post": None, "final_decision": "ALLOW", "asked_questions": False}
    post = assess(conn, mule_predictor, fraud_model, stage="post_pause", answers=answers, **req)
    final = ORDER[max(LEVEL[pre["decision"]], LEVEL[post["decision"]])]
    return {"pre": pre, "post": post, "final_decision": final, "asked_questions": True,
            "answers_raised_decision": LEVEL[post["decision"]] > LEVEL[pre["decision"]]}


def save_assessment(conn, result: dict, scenario_id=None, pre_assessment_id=None, final_decision=None) -> int:
    cur = conn.execute(
        "INSERT INTO risk_assessments (created_at, user_id, payee_vpa_masked, amount, stage, inputs_json, mule_json,"
        " coercion_json, behaviour_json, decision, explanation_json, language, latency_ms, scenario_id,"
        " pre_assessment_id, final_decision)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (datetime.now().strftime("%Y-%m-%dT%H:%M:%S"), result["user_id"], result["payee"]["masked"],
         result["amount"], result["stage"], db.dumps(result["inputs"]), db.dumps(result["mule"]),
         db.dumps({k: v for k, v in result["coercion"].items()}), db.dumps(result["behaviour"]),
         result["decision"], db.dumps(result["explanation"]), result["language"], result["latency_ms"], scenario_id,
         pre_assessment_id, final_decision or result["decision"]))
    return cur.lastrowid
