"""Page routes for the frontend, translations and generated report images."""
from pathlib import Path

from flask import Blueprint, abort, current_app, jsonify, render_template, send_from_directory

import config
from safepay.i18n import strings

bp = Blueprint("ui", __name__)        # registered without the /api prefix
api_bp = Blueprint("i18n", __name__)  # registered under /api

PAGES = {"pay": "pay.html", "dashboard": "dashboard.html", "evaluation": "evaluation.html", "settings": "settings.html", "lab": "lab.html"}


@bp.get("/")
def pay():
    return render_template("pay.html", page="pay")


@bp.get("/sw.js")
def service_worker():
    """Service worker for the installable app. Served from the site root so its scope can be "/"."""
    resp = send_from_directory(Path(current_app.static_folder) / "js", "sw.js", mimetype="text/javascript")
    resp.headers["Cache-Control"] = "no-cache"
    resp.headers["Service-Worker-Allowed"] = "/"
    return resp


@bp.get("/monitor")
def monitor_page():
    """Laptop live view of every payment the server checks (opened by URL; not in the sidebar)."""
    return render_template("monitor.html", page="monitor")


@api_bp.get("/monitor")
def monitor_feed():
    from safepay import monitor
    return jsonify(monitor.snapshot())


@bp.get("/<page>")
def page(page):
    if page not in PAGES or page == "pay":
        abort(404, description="page not found")
    return render_template(PAGES[page], page=page)


@bp.get("/reports/<name>")
def report_file(name):
    """Serve generated chart images only (no JSON/CSV, no paths)."""
    if not name.endswith(".png") or "/" in name or "\\" in name or ".." in name:
        abort(404, description="not found")
    return send_from_directory(config.REPORTS_DIR, name)


@api_bp.get("/i18n/<lang>")
def i18n(lang):
    if lang not in config.SUPPORTED_LANGUAGES:
        abort(404, description=f"language must be one of {list(config.SUPPORTED_LANGUAGES)}")
    return jsonify(strings(lang))
