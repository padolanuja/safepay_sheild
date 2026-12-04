"""GET /api/metrics: our own test results on FIH26 synthetic data (reports/fih26_eval.json),
plus the demo-scenario results (reports/scenarios.json).

Nothing is computed on the fly. A missing report shows status "not_generated".
"""
import json

from flask import Blueprint, jsonify

import config

bp = Blueprint("metrics", __name__)


@bp.get("/metrics")
def metrics():
    p = config.EVAL_REPORT
    report = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {"status": "not_generated"}
    s = config.REPORTS_DIR / "scenarios.json"           # written by scripts/run_scenarios.py
    scenarios = json.loads(s.read_text(encoding="utf-8")) if s.exists() else {"status": "not_generated"}
    return jsonify(report=report, scenarios=scenarios,
                   banner="Our own tests on FIH26 synthetic data (D5 Lite): feasibility only, not real-world accuracy.")
