"""Laptop live output: every payment checked by the server, printed in the terminal and kept for /monitor.

Fed by the existing endpoints, so the phone screens need no change:
    POST /api/assess            -> record_check()    (first check, and again after the safety questions)
    POST /api/payments/confirm  -> record_outcome()  (paid or cancelled)
One entry per payment (keyed by its first assessment id); later steps update it. In memory only (lost on
restart, newest 200 kept). The terminal text is plain ASCII so any Windows console can print it.
"""
from __future__ import annotations

import sys
import threading
from collections import OrderedDict
from datetime import datetime

import config

MAX_KEEP = 200
_lock = threading.Lock()
_payments: "OrderedDict[int, dict]" = OrderedDict()
_seq = 0

ACTION = {"ALLOW": "Allowed", "WARN": "Verify first (safety questions)", "HOLD": "Paused (cooling-off hold)"}
OUTCOME = {"proceeded": "Paid (simulated)", "cancelled": "Cancelled"}
ANSWER_TEXT = {
    "ans_know_payee": "knows payee", "ans_someone_guiding": "someone guiding", "ans_purpose": "purpose",
}


def _client(user_agent: str | None) -> str:
    """"phone" for a phone browser or the installed app on a phone (Android / iPhone user agent), else "laptop"."""
    ua = (user_agent or "").lower()
    return "phone" if any(k in ua for k in ("android", "iphone", "mobile")) else "laptop"


def _rank_note(level: str | None) -> str:
    return {"high": "top 1%", "medium": "top 5%", "low": "below top 5%"}.get(level or "", "")


def _receiver(result: dict) -> dict:
    m, u = result["mule"], result["ui"]["receiver"]
    if m.get("status") != "ok":
        return {"level": None, "text": "Not checked" if m.get("status") == "insufficient_history" else "Unavailable",
                "score": None}
    return {"level": u["level"], "score": m["mule_probability"],
            "text": f"{u['level'].upper()} (mule score {m['mule_probability']:.4f}, {_rank_note(u['level'])})"}


def _payment(result: dict) -> dict:
    c = result["coercion"]
    fp, fb = c.get("fraud_probability"), c.get("fraud_band")
    parts = [f"fraud score {fp:.4f} ({fb}, {_rank_note(fb)})" if fp is not None else "fraud model n/a",
             f"warning rules {c['rule_band']}"]
    if c.get("severe"):
        parts.append("serious warning sign")
    return {"level": c["band"], "fraud_score": fp, "fraud_band": fb, "rule_band": c["rule_band"],
            "text": f"{c['band'].upper()} ({'; '.join(parts)})"}


def _device(result: dict) -> dict:
    """The simulated device signals sent with this check (call, screen sharing, ...), as plain text."""
    v = {k: (x or {}).get("value") for k, x in (result.get("inputs") or {}).items()}
    parts, on_call = [], bool(v.get("on_video_call") or v.get("on_voice_call"))
    if on_call:
        who = ("saved contact" if v.get("caller_in_contacts") else
               "international number" if v.get("caller_is_international") else "unknown number")
        parts.append(f"{'video' if v.get('on_video_call') else 'voice'} call, {who}, {int(v.get('call_duration_min') or 0)} min")
    for k, label in (("screen_share_active", "screen sharing on"), ("remote_access_app_installed_7d", "remote-access app installed"),
                     ("fd_or_loan_liquidated_7d", "FD broken / loan taken"), ("payee_in_contacts", "payee saved in contacts")):
        if v.get(k):
            parts.append(label)
    return {"on_call": on_call, "signals": parts,
            "text": ("; ".join(parts) + " (simulated)") if parts else "no call, no device signals"}


def _low_value(result: dict) -> dict:
    """The low-value rule (fusion step L1) as monitor text: why a small payment skipped, or kept, the questions."""
    lv = result.get("low_value") or {}
    if lv.get("applied"):
        return {"applied": True, "receiver_warning": bool(lv.get("receiver_warning")),
                "text": "Low value - allowed" + (" (receiver warning shown)" if lv.get("receiver_warning") else "")}
    if lv.get("eligible"):
        return {"applied": False, "receiver_warning": False,
                "text": f"Under Rs {lv['limit']:,} but normal check: " + "; ".join(lv.get("exception_text") or [])}
    return {"applied": False, "receiver_warning": False, "text": ""}


def _answers(answers: dict | None) -> dict | None:
    if not answers:
        return None
    out = {ANSWER_TEXT[k]: answers.get(k) for k in ANSWER_TEXT if answers.get(k) is not None}
    out["checklist"] = list(answers.get("checklist") or [])
    return out


def _answers_text(a: dict | None) -> str:
    if not a:
        return "(no questions asked)"
    s = " | ".join(f"{k}: {v}" for k, v in a.items() if k != "checklist")
    return s + " | checklist: " + (", ".join(a["checklist"]) if a.get("checklist") else "none")


def _print(p: dict, step: str) -> None:
    lines = [
        "",
        f"=== SafePay Shield | payment #{p['id']} | {p['time']} | {p['client']} | {step} ===",
        f"  Payer     {p['payer']}",
        f"  Payee     {p['payee']}  ({p['payee_masked']})",
        f"  Amount    Rs {p['amount']:,.0f}",
        f"  Receiver  {p['receiver']['text']}",
        f"  Payment   {p['payment']['text']}",
        f"  Device    {p['device']['text']}",
        f"  Action    {p['action']}" + (" -- the answers raised it" if p.get("answers_raised") else ""),
    ]
    if p.get("low_value_note"):
        lines.append(f"  Low value {p['low_value_note']}")
    lines += [
        f"  Answers   {_answers_text(p['answers'])}",
    ]
    if p.get("outcome"):
        lines.append(f"  Outcome   {p['outcome']}")
    text = "\n".join(lines)
    try:
        print(text, flush=True)
    except UnicodeEncodeError:  # a console that can't print a payee name: fall back to ASCII
        print(text.encode("ascii", "replace").decode("ascii"), flush=True)
    sys.stdout.flush()


def _store(pid: int, p: dict) -> None:
    global _seq
    _seq += 1
    p["seq"] = _seq
    _payments[pid] = p
    _payments.move_to_end(pid)
    while len(_payments) > MAX_KEEP:
        _payments.popitem(last=False)


def record_check(conn, result: dict, *, assessment_id: int, pre_assessment_id: int | None, final_decision: str,
                 answers: dict | None, user_agent: str | None) -> None:
    pid = pre_assessment_id or assessment_id
    low = _low_value(result)
    user = conn.execute("SELECT name FROM users WHERE id = ?", (result["user_id"],)).fetchone()
    with _lock:
        prev = _payments.get(pid, {})
        p = {
            "id": pid,
            "time": prev.get("time") or datetime.now().strftime("%H:%M:%S"),
            "updated": datetime.now().strftime("%H:%M:%S"),
            "client": prev.get("client") or _client(user_agent),
            "payer": user["name"] if user else f"user {result['user_id']}",
            "payee": result["payee"]["display_name"] or "(not in directory)",
            "payee_masked": result["payee"]["masked"],
            "amount": result["amount"],
            "receiver": _receiver(result),
            "payment": _payment(result),
            "decision": final_decision,
            "action": low["text"] if low["applied"] and final_decision == "ALLOW" else ACTION[final_decision],
            "low_value": low["applied"] and final_decision == "ALLOW",
            "low_value_note": "" if low["applied"] else low["text"],
            "answers_raised": bool(pre_assessment_id) and final_decision != prev.get("decision", final_decision),
            "answers": _answers(answers) if result["stage"] == "post_pause" else prev.get("answers"),
            "stage": result["stage"],
            "outcome": prev.get("outcome"),
            "simulated_signals": result["ui"].get("simulated_signals", []),
            "device": _device(result),
        }
        _store(pid, p)
    _print(p, "first check" if result["stage"] == "pre_pause" else "after the safety questions")


def record_outcome(assessment_row, outcome: str) -> None:
    pid = assessment_row["pre_assessment_id"] or assessment_row["id"]
    with _lock:
        p = _payments.get(pid)
        if p is None:
            return          # checked before this server started: nothing to update
        p = {**p, "outcome": OUTCOME.get(outcome, outcome), "updated": datetime.now().strftime("%H:%M:%S")}
        _store(pid, p)
    _print(p, "outcome")


def snapshot() -> dict:
    with _lock:
        return {"seq": _seq, "payments": list(reversed(list(_payments.values()))),
                "cooling_off_minutes": config.COOLING_OFF_MINUTES}
