"""POST /api/payments/confirm  {"assessment_id": 12, "action": "proceed"|"cancel", "payee_vpa": "..."}

Records the SIMULATED outcome after an assessment. No money moves.
  * cancel  -> outcome 'cancelled'
  * proceed -> outcome 'proceeded' and a user_transactions row (status completed_simulated)
  * proceed on a HOLD is refused (409) until the cooling-off period has passed; a HOLD from either pass of
    the same payment counts, and a payment can be resolved only once
The payee VPA is re-sent because logs only keep it masked; it must match the masked value.
"""
from datetime import datetime, timedelta

from flask import Blueprint, abort, current_app, jsonify, request

import config
from safepay import db, monitor
from safepay.api import get_db
from safepay.validation import ValidationError, validate_enum, validate_vpa

bp = Blueprint("payments", __name__)


@bp.post("/payments/confirm")
def confirm():
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        abort(400, description="JSON object body required")
    try:
        action = validate_enum("action", body.get("action"), ("proceed", "cancel"))
        vpa = validate_vpa(body.get("payee_vpa"))
    except ValidationError as e:
        abort(400, description=str(e))
    aid = body.get("assessment_id")
    if isinstance(aid, bool) or not isinstance(aid, int):
        abort(400, description="assessment_id must be an integer")

    conn = get_db()
    a = conn.execute("SELECT * FROM risk_assessments WHERE id = ?", (aid,)).fetchone()
    if a is None:
        abort(404, description=f"assessment {aid} not found")
    if a["outcome"] is not None:
        abort(409, description=f"assessment {aid} already has an outcome: {a['outcome']}")
    if db.mask_vpa(vpa) != a["payee_vpa_masked"]:
        abort(400, description="payee_vpa does not match the assessed payment")

    # The two passes of one payment (before and after the questions) form a chain. The strictest decision
    # in the chain applies, whichever assessment the client confirms against, and a payment can be
    # resolved only once.
    root = a["pre_assessment_id"] or a["id"]
    chain = conn.execute("SELECT id, decision, created_at, outcome FROM risk_assessments "
                         "WHERE id = ? OR pre_assessment_id = ? ORDER BY id", (root, root)).fetchall()
    for row in chain:
        if row["outcome"] is not None:
            abort(409, description=f"this payment already has an outcome: {row['outcome']}")
    rank = {"ALLOW": 0, "WARN": 1, "HOLD": 2}
    effective = max((r["decision"] for r in chain), key=lambda d: rank[d])
    holds = [datetime.strptime(r["created_at"], "%Y-%m-%dT%H:%M:%S") for r in chain if r["decision"] == "HOLD"]
    if action == "proceed" and effective == "HOLD":
        hold_until = min(holds) + timedelta(minutes=config.COOLING_OFF_MINUTES)
        if datetime.now() < hold_until:
            abort(409, description=f"simulated cooling-off hold until {hold_until:%H:%M}; payment not allowed yet")

    outcome = "proceeded" if action == "proceed" else "cancelled"
    claimed = conn.execute("UPDATE risk_assessments SET outcome = ? WHERE id = ? AND outcome IS NULL", (outcome, aid))
    if claimed.rowcount == 0:                       # a second request got there first
        abort(409, description=f"assessment {aid} already has an outcome")
    txn_id = None
    if action == "proceed":
        ptype = conn.execute("SELECT payee_type FROM payees WHERE vpa = ?", (vpa,)).fetchone()
        cur = conn.execute(
            "INSERT INTO user_transactions (user_id, payee_vpa, payee_type, amount, ts, status, decision,"
            " assessment_id, source) VALUES (?,?,?,?,?, 'completed_simulated', ?, ?, 'app')",
            (a["user_id"], vpa, ptype["payee_type"] if ptype else "P2P", a["amount"],
             datetime.now().strftime("%Y-%m-%dT%H:%M:%S"), effective, aid))
        txn_id = cur.lastrowid
    conn.commit()
    try:        # laptop live output (terminal + /monitor)
        monitor.record_outcome(a, outcome)
    except Exception:  # noqa: BLE001
        current_app.logger.exception("monitor: could not record the outcome")
    return jsonify(assessment_id=aid, outcome=outcome, transaction_id=txn_id, simulated=True,
                   message="Simulated — no real money moved.")
