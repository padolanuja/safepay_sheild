from datetime import datetime

from flask import Blueprint, abort, jsonify, request

from safepay.behaviour import profile as prof

from safepay.api import get_db
from safepay.validation import ValidationError, validate_vpa

bp = Blueprint("payees", __name__)


@bp.get("/payees/<path:vpa>")
def lookup(vpa: str):
    try:
        vpa = validate_vpa(vpa)
    except ValidationError as e:
        abort(400, description=str(e))
    conn = get_db()
    row = conn.execute("SELECT * FROM payees WHERE vpa = ?", (vpa,)).fetchone()
    if row is None:
        abort(404, description="payee not found in the demo directory")
    out = {
        "vpa": row["vpa"], "display_name": row["display_name"], "payee_type": row["payee_type"],
        "vpa_age_days": row["vpa_age_days"], "history_available": bool(row["history_available"]),
        "history_source": row["history_source"],
    }
    # Optional: tell the UI whether this payee is new for the given payer.
    user_id = request.args.get("user_id", type=int)
    if user_id is not None:
        # Same definition the assessment uses (never paid, or first paid under NEW_PAYEE_DAYS ago).
        now = datetime.now().replace(microsecond=0)
        out["new_for_user"] = prof.payee_is_new(prof.load_history(conn, user_id, now), vpa, now)
    return jsonify(out)
