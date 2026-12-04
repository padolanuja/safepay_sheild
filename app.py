"""SafePay Shield: Flask app factory.

Run:  flask run        (after `python -m safepay.seed`)

Models load once at startup. If the mule model fails validation, the app still
starts, but the mule module reports status "unavailable" with the reason. It is
never silently replaced. The fraud model (payment check) works the same way.
"""
from __future__ import annotations

from pathlib import Path

from flask import Flask, jsonify
from werkzeug.exceptions import HTTPException

import config
from safepay import db, model_files
from safepay.api import register_blueprints
from safepay.assess import ModelUnavailable, NotFound
from safepay.fraud.model import FraudModel
from safepay.mule.loader import MuleModelError, load_mule_model
from safepay.mule.predictor import MulePredictor
from safepay.validation import ValidationError


def create_app(db_path=None) -> Flask:
    app = Flask(__name__)
    app.config["DB_PATH"] = str(db_path or config.DB_PATH)
    app.json.ensure_ascii = False      # Hindi and Marathi text in responses
    app.config["MONITOR_KEY"] = config.MONITOR_KEY  # laptop-only pages need ?key= when set
    if Path(app.config["DB_PATH"]).exists():
        with db.session(app.config["DB_PATH"]) as _c:
            db.migrate(_c)             # add new columns to an older database

    # ---- models (loaded once). On Render they are restored from a Secret File first.
    model_files.restore()
    try:
        app.config["MULE_MODEL"] = load_mule_model()
        app.config["MULE_MODEL_ERROR"] = None
    except MuleModelError as e:
        app.config["MULE_MODEL"] = None
        app.config["MULE_MODEL_ERROR"] = str(e)
    app.config["MULE_PREDICTOR"] = MulePredictor(app.config["MULE_MODEL"], app.config["MULE_MODEL_ERROR"])
    app.config["FRAUD_MODEL"] = FraudModel()         # status "unavailable" if missing/invalid

    register_blueprints(app)

    @app.errorhandler(ValidationError)
    def _bad_input(e):
        return jsonify(error="Bad Request", message=str(e), status=400), 400

    @app.errorhandler(NotFound)
    def _not_found(e):
        return jsonify(error="Not Found", message=str(e), status=404), 404

    @app.errorhandler(ModelUnavailable)
    def _unavailable(e):
        return jsonify(error="Service Unavailable", message=str(e), status=503), 503

    @app.errorhandler(HTTPException)
    def _http_error(e: HTTPException):
        return jsonify(error=e.name, message=e.description, status=e.code), e.code

    @app.errorhandler(Exception)
    def _unexpected(e: Exception):
        app.logger.exception("unhandled error")
        return jsonify(error="Internal Server Error", message=str(e), status=500), 500

    return app


app = create_app()

# Render free plan: ping ourselves so the service doesn't sleep (no-op locally).
from safepay import keepalive  # noqa: E402
keepalive.start()
