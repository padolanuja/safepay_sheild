from pathlib import Path

from flask import Blueprint, current_app, jsonify

bp = Blueprint("health", __name__)


@bp.get("/health")
def health():
    cfg = current_app.config
    mule_ok = cfg.get("MULE_MODEL") is not None
    fm = cfg.get("FRAUD_MODEL")
    fraud_ok = fm is not None and fm.available
    return jsonify(
        status="ok" if mule_ok and fraud_ok else "degraded",
        database=Path(cfg["DB_PATH"]).exists(),
        models={
            "mule": {"loaded": mule_ok, "error": cfg.get("MULE_MODEL_ERROR")},
            "fraud": {"loaded": fraud_ok, "error": None if fraud_ok else (fm.error if fm else "not configured")},
        },
        simulation=True,
    )
