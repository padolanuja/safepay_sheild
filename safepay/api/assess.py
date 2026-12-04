"""POST /api/assess            main endpoint: full combined decision (saved to risk_assessments)
   POST /api/coercion/assess   payment check only: warning rules + fraud model (same pipeline, nothing saved)

Body:
  {"user_id": 1, "payee_vpa": "name@handle", "amount": 5000,
   "situation": {...simulated device signals...},
   "stage": "pre_pause" | "post_pause",              (default pre_pause)
   "answers": {...} (post_pause only), "payee_type": "P2P"|"P2M" (only for payees not in the directory)}
Errors: 400 invalid input, 404 unknown user, 503 model unavailable.
"""
from flask import Blueprint, abort, current_app, jsonify, request

from safepay import monitor
from safepay.api import get_db
from safepay.assess import assess as run_assess
from safepay.assess import save_assessment

bp = Blueprint("assess", __name__)
ALLOWED = {"user_id", "payee_vpa", "amount", "situation", "stage", "answers", "payee_type", "pre_assessment_id",
           "demo_signals"}
ORDER = ["ALLOW", "WARN", "HOLD"]


def _body() -> dict:
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        abort(400, description="JSON object body required")
    unknown = set(body) - ALLOWED
    if unknown:
        abort(400, description=f"unknown fields: {sorted(unknown)}")
    if isinstance(body.get("user_id"), bool) or not isinstance(body.get("user_id"), int):
        abort(400, description="user_id must be an integer")
    return body


def _run(body):
    cfg = current_app.config
    return run_assess(get_db(), cfg["MULE_PREDICTOR"], cfg["FRAUD_MODEL"],
                      user_id=body["user_id"], payee_vpa=body.get("payee_vpa"), amount=body.get("amount"),
                      situation=body.get("situation"), stage=body.get("stage", "pre_pause"),
                      answers=body.get("answers"), payee_type=body.get("payee_type"),
                      demo_signals=body.get("demo_signals"))


@bp.post("/assess")
def assess():
    """For stage post_pause, pass pre_assessment_id: the response's final_decision is then the
    HIGHER of the two passes (answers can raise a decision, never lower it)."""
    body = _body()
    conn = get_db()
    pre = None
    if body.get("stage") == "post_pause":
        pid = body.get("pre_assessment_id")
        if isinstance(pid, bool) or not isinstance(pid, int):
            abort(400, description="pre_assessment_id (integer) is required for the post_pause stage")
        pre = conn.execute("SELECT decision, user_id, stage, payee_vpa_masked, amount FROM risk_assessments "
                           "WHERE id = ?", (pid,)).fetchone()
        if pre is None or pre["user_id"] != body["user_id"] or pre["stage"] != "pre_pause":
            abort(404, description=f"pre-pause assessment {pid} not found for this user")
    result = _run(body)
    if pre is not None and (pre["payee_vpa_masked"] != result["payee"]["masked"] or pre["amount"] != result["amount"]):
        abort(404, description=f"pre-pause assessment {pid} is for a different payment")
    final = ORDER[max(ORDER.index(result["decision"]), ORDER.index(pre["decision"]) if pre else 0)]
    # The two passes are linked in the database, so the server (not just the browser) knows the final decision.
    result["assessment_id"] = save_assessment(conn, result, pre_assessment_id=pid if pre else None,
                                              final_decision=final)
    if pre:
        conn.execute("UPDATE risk_assessments SET final_decision = ? WHERE id = ?", (final, pid))
    conn.commit()
    result["pre_decision"] = pre["decision"] if pre else None
    result["final_decision"] = final
    result["answers_raised_decision"] = bool(pre) and ORDER.index(result["decision"]) > ORDER.index(pre["decision"])
    try:        # laptop live output (terminal + /monitor); never allowed to break a payment
        monitor.record_check(conn, result, assessment_id=result["assessment_id"],
                             pre_assessment_id=pid if pre else None, final_decision=final,
                             answers=body.get("answers"), user_agent=request.headers.get("User-Agent"))
    except Exception:  # noqa: BLE001
        current_app.logger.exception("monitor: could not record the check")
    return jsonify(result)


@bp.post("/coercion/assess")
def coercion_assess():
    r = _run(_body())
    return jsonify({"simulated": True, "stage": r["stage"], "coercion": r["coercion"],
                    "behaviour": r["behaviour"], "inputs": r["inputs"], "latency_ms": r["latency_ms"]})
