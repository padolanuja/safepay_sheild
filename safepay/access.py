"""Key check for the laptop-only pages (/monitor, /remote) and remote commands.

When MONITOR_KEY is set (Render: env var SAFEPAY_MONITOR_KEY), those requests must carry it as
?key=... or the X-Monitor-Key header; otherwise they get 403. Unset (local runs), they are open.
"""
import hmac

from flask import abort, current_app, request


def require_monitor_key() -> None:
    want = (current_app.config.get("MONITOR_KEY") or "").strip()
    if not want:
        return
    got = (request.args.get("key") or request.headers.get("X-Monitor-Key") or "").strip()
    if not hmac.compare_digest(got.encode(), want.encode()):
        abort(403, description="This page needs the monitor key: add ?key=... to the address.")
