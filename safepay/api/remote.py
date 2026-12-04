"""Presenter remote control: the laptop (/remote) rings the phone and turns simulated device signals on.

On a phone (or the installed app) the Pay page shows only the DemoPay UPI screen, so the Signal console's
device events can't be reached there. /remote sends them instead; the phone polls for commands and applies
them to the same hidden controls (incoming-call screen, call clock, screen sharing, ...). Every signal still
reaches the engine through POST /api/assess as a simulated device signal.

In memory (lost on restart). Carries no payment data and is never read by the risk engine.

   POST /api/remote/command   {"cmd": "...", "args": {...}}   (needs the monitor key) -> {"seq": n}
   GET  /api/remote/commands?after=n                           (phone)                 -> {"commands": [...], "last": n}
   POST /api/remote/state     {...phone state...}              (phone)
   GET  /api/remote/state                                      (needs the monitor key) -> last phone state
"""
import threading
import time

from flask import Blueprint, abort, jsonify, request

from safepay.access import require_monitor_key

bp = Blueprint("remote", __name__)

COMMANDS = {
    "ring": {"who": {"unknown", "international", "contact"}, "kind": {"voice", "video"}},
    "end_call": {},
    "signal": {"name": {"screen_share_active", "remote_access_app_installed_7d", "fd_or_loan_liquidated_7d",
                        "payee_in_contacts"}, "on": {True, False}},
    "speed": {"value": {1, 10, 60}},
    "reset": {},
}
STATE_KEYS = {"screen", "call", "call_min", "user", "lang", "signals"}
MAX_KEEP = 200
_lock = threading.Lock()
_cmds: list[dict] = []
_seq = 0
_state: dict = {}


@bp.post("/remote/command")
def push():
    global _seq
    require_monitor_key()
    b = request.get_json(silent=True)
    if not isinstance(b, dict) or b.get("cmd") not in COMMANDS:
        abort(400, description=f"cmd must be one of {sorted(COMMANDS)}")
    args = b.get("args") or {}
    if not isinstance(args, dict):
        abort(400, description="args must be an object")
    spec = COMMANDS[b["cmd"]]
    for k, allowed in spec.items():
        if args.get(k) not in allowed:
            abort(400, description=f"{b['cmd']}: {k} must be one of {sorted(allowed, key=str)}")
    args = {k: args[k] for k in spec}
    with _lock:
        _seq += 1
        _cmds.append({"seq": _seq, "cmd": b["cmd"], "args": args, "ts": time.time()})
        del _cmds[:-MAX_KEEP]
        return jsonify(seq=_seq)


@bp.get("/remote/commands")
def pull():
    after = request.args.get("after", default=0, type=int)
    with _lock:
        return jsonify(commands=[c for c in _cmds if c["seq"] > after], last=_seq)


@bp.post("/remote/state")
def put_state():
    b = request.get_json(silent=True)
    if not isinstance(b, dict):
        abort(400, description="JSON object body required")
    with _lock:
        _state.clear()
        _state.update({k: b[k] for k in STATE_KEYS if k in b})
        _state["reported_at"] = time.time()
    return jsonify(ok=True)


@bp.get("/remote/state")
def get_state():
    require_monitor_key()
    with _lock:
        s = dict(_state)
    s["age_sec"] = round(time.time() - s["reported_at"], 1) if "reported_at" in s else None
    return jsonify(s)
