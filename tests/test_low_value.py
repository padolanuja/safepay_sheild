"""Low-value rule (fusion step L1): small payments are allowed without the safety questions.

Below config.LOW_VALUE_LIMIT_INR a payment is ALLOWED with no questions and still logged on /monitor,
unless: payments to the same / new payees in the last hour add up to more than the limit, the payer is on a
(simulated) call or sharing the screen, or a serious warning sign is present. A High-risk receiver gets a
small warning banner only. At or above the limit nothing changes.
"""
import json
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd
import pytest

import config
from safepay import monitor
from safepay.assess import low_value_check
from safepay.fusion.engine import decide

ROOT = Path(__file__).resolve().parents[1]
HIGH_RISK = "parcel.customs.fee@demoupi"          # receiver rated High by the mule model
GROCERY = "freshmart.grocery@demomerchant"        # receiver rated Low
CALM = {"on_voice_call": 0, "on_video_call": 0, "call_duration_min": 0, "caller_in_contacts": 0,
        "caller_is_international": 0, "screen_share_active": 0, "remote_access_app_installed_7d": 0,
        "session_duration_sec": 30, "hesitation_events": 0, "segmented_typing": 0, "app_switches": 0,
        "vpa_pasted": 0, "fd_or_loan_liquidated_7d": 0, "payee_in_contacts": 0, "hour_of_day": 14}
NOW = datetime(2026, 12, 5, 14, 0, 0)
EMPTY = pd.DataFrame({"payee_vpa": pd.Series(dtype=str), "amount": pd.Series(dtype=float),
                      "ts": pd.Series(dtype="datetime64[ns]")})
HIGH_MULE = {"status": "ok", "band": "high"}


# ------------------------------------------------------------------ unit: the check
def test_limit_is_a_setting():
    assert config.LOW_VALUE_LIMIT_INR == 1_000 and config.LOW_VALUE_WINDOW_MIN == 60


def test_small_payment_applies_and_warns_for_high_receiver():
    lv = low_value_check(EMPTY, HIGH_RISK, 50, NOW, set(), CALM, False, HIGH_MULE)
    assert lv["eligible"] and lv["applies"] and lv["receiver_warning"] and lv["exceptions"] == []
    lv = low_value_check(EMPTY, GROCERY, 50, NOW, set(), CALM, False, {"status": "ok", "band": "elevated"})
    assert lv["applies"] and not lv["receiver_warning"]        # only High gets the banner


def test_at_or_above_the_limit_is_not_low_value():
    for amount in (1_000, 1_001, 35_000):
        lv = low_value_check(EMPTY, HIGH_RISK, amount, NOW, set(), CALM, False, HIGH_MULE)
        assert not lv["eligible"] and not lv["applies"]


@pytest.mark.parametrize("sit,severe,exc", [
    ({**CALM, "on_voice_call": 1, "call_duration_min": 5}, False, "on_call"),
    ({**CALM, "on_video_call": 1, "call_duration_min": 5}, False, "on_call"),
    ({**CALM, "screen_share_active": 1}, False, "screen_share"),
    (CALM, True, "serious_sign"),
])
def test_call_screen_share_or_serious_sign_keeps_normal_check(sit, severe, exc):
    lv = low_value_check(EMPTY, HIGH_RISK, 50, NOW, set(), sit, severe, HIGH_MULE)
    assert lv["eligible"] and not lv["applies"] and exc in lv["exceptions"] and not lv["receiver_warning"]


def test_last_hour_total_to_same_or_new_payees():
    def hist(rows):
        return pd.DataFrame(rows, columns=["payee_vpa", "amount", "ts"])
    # same payee: 600 twenty minutes ago + 450 now = 1,050 > 1,000
    lv = low_value_check(hist([(HIGH_RISK, 600, NOW - timedelta(minutes=20))]), HIGH_RISK, 450, NOW, set(),
                         CALM, False, HIGH_MULE)
    assert not lv["applies"] and lv["exceptions"] == ["recent_total"] and lv["recent_total"] == 1_050
    # a different NEW payee counts too
    lv = low_value_check(hist([("other.new@demoupi", 700, NOW - timedelta(minutes=5))]), GROCERY, 400, NOW,
                         {"other.new@demoupi"}, CALM, False, HIGH_MULE)
    assert lv["exceptions"] == ["recent_total"]
    # an old, familiar payee does not; nor does a payment more than an hour ago; exactly the limit is fine
    lv = low_value_check(hist([("rent.owner@demoupi", 5_000, NOW - timedelta(minutes=5)),
                               (HIGH_RISK, 900, NOW - timedelta(minutes=61)),
                               (HIGH_RISK, 500, NOW - timedelta(minutes=10))]), HIGH_RISK, 500, NOW, set(),
                         CALM, False, HIGH_MULE)
    assert lv["applies"] and lv["recent_total"] == 1_000


# ----------------------------------------------------------------- unit: fusion L1
def _decide(mule_band, coercion_band, severe=False, low=True):
    return decide({"status": "ok", "band": mule_band},
                  {"band": coercion_band, "severe": severe, "strong_contradiction": False},
                  {"detected": False}, {}, None, "pre_pause", {"applies": low})


def test_fusion_l1_allows_and_records_the_step():
    f = _decide("high", "low")
    assert f["decision"] == "ALLOW" and f["matrix_row"] == "R6" and f["low_value"]
    assert [s["step"] for s in f["trail"]] == ["R6", "L1"]
    assert _decide("high", "low", low=False)["decision"] == "WARN"      # above the limit: unchanged
    f = _decide("low", "high", severe=True)                             # never over a serious sign
    assert f["decision"] == "HOLD" and not f["low_value"]


# ------------------------------------------------------------- API + /monitor
@pytest.fixture(scope="module")
def app_db(tmp_path_factory):
    from app import create_app
    from safepay import seed
    path = tmp_path_factory.mktemp("low") / "low.db"
    seed.build(path)
    app = create_app(db_path=path)
    app.config["TESTING"] = True
    return app.test_client(), path


def _assess(client, vpa, amount, sit=CALM, user=3):
    r = client.post("/api/assess", json={"user_id": user, "payee_vpa": vpa, "amount": amount, "situation": sit})
    assert r.status_code == 200, r.get_data(as_text=True)
    return r.get_json()


def _monitor(pid):
    return next(p for p in monitor.snapshot()["payments"] if p["id"] == pid)


def test_rs50_to_high_risk_receiver_is_allowed_with_banner(app_db, capsys):
    client, _ = app_db
    j = _assess(client, HIGH_RISK, 50)
    assert j["decision"] == "ALLOW" and j["final_decision"] == "ALLOW"
    assert j["mule"]["band"] == "high"                                  # still checked
    assert j["ui"]["low_value"] == {"applied": True, "receiver_warning": True}
    assert j["explanation"]["reason_key"] == "reason.L1w"
    p = _monitor(j["assessment_id"])
    assert p["action"] == "Low value - allowed (receiver warning shown)" and p["decision"] == "ALLOW"
    assert p["receiver"]["level"] == "high"
    assert "Low value - allowed" in capsys.readouterr().out             # terminal log too


def test_rs50_to_low_risk_receiver(app_db):
    j = _assess(app_db[0], GROCERY, 50)
    assert j["decision"] == "ALLOW" and j["ui"]["low_value"] == {"applied": True, "receiver_warning": False}
    assert j["explanation"]["reason_key"] == "reason.L1"
    assert _monitor(j["assessment_id"])["action"] == "Low value - allowed"


def test_rs50_on_a_simulated_call_gets_the_normal_check(app_db):
    sit = {**CALM, "on_video_call": 1, "call_duration_min": 34}
    j = _assess(app_db[0], HIGH_RISK, 50, sit)
    assert j["decision"] in ("WARN", "HOLD") and not j["ui"]["low_value"]["applied"]
    p = _monitor(j["assessment_id"])
    assert p["action"] != "Low value - allowed" and "normal check" in p["low_value_note"]
    assert "on a call" in p["low_value_note"]


def test_rs50_with_screen_sharing_gets_the_normal_check(app_db):
    j = _assess(app_db[0], GROCERY, 50, {**CALM, "screen_share_active": 1})
    assert j["decision"] != "ALLOW" and "screen sharing" in _monitor(j["assessment_id"])["low_value_note"]


def test_above_the_limit_keeps_current_behaviour(app_db):
    j = _assess(app_db[0], HIGH_RISK, 1_000)
    assert j["decision"] == "WARN" and j["fusion"]["matrix_row"] == "R6" and not j["ui"]["low_value"]["applied"]
    p = _monitor(j["assessment_id"])
    assert p["action"] == monitor.ACTION["WARN"] and p["low_value_note"] == ""


def test_small_payments_adding_up_in_the_last_hour(app_db):
    client, path = app_db
    conn = sqlite3.connect(path)
    ts = (datetime.now() - timedelta(minutes=15)).strftime("%Y-%m-%dT%H:%M:%S")
    conn.execute("INSERT INTO user_transactions (user_id, payee_vpa, payee_type, amount, ts, status, decision,"
                 " source) VALUES (2, ?, 'P2P', 800, ?, 'completed_simulated', 'ALLOW', 'app')", (HIGH_RISK, ts))
    conn.commit()
    conn.close()
    j = _assess(client, HIGH_RISK, 300, user=2)                         # 800 + 300 > 1,000
    assert j["decision"] == "WARN" and j["low_value"]["exceptions"] == ["recent_total"]
    assert "add up to more than Rs 1,000" in _monitor(j["assessment_id"])["low_value_note"]
    assert _assess(client, HIGH_RISK, 150, user=2)["decision"] == "ALLOW"   # 800 + 150 is still under


def test_limit_follows_the_config_setting(app_db, monkeypatch):
    monkeypatch.setattr(config, "LOW_VALUE_LIMIT_INR", 100)
    assert _assess(app_db[0], HIGH_RISK, 500)["decision"] == "WARN"
    assert _assess(app_db[0], HIGH_RISK, 50)["decision"] == "ALLOW"


# --------------------------------------------------------------- texts and UI
@pytest.mark.parametrize("lang", ["en", "hi", "mr"])
def test_low_value_texts_in_every_language(lang):
    t = json.loads((ROOT / f"safepay/i18n/{lang}.json").read_text(encoding="utf-8"))
    assert all(t.get(k) for k in ("reason.L1", "reason.L1w", "lowvalue.title"))


def test_phone_shows_a_small_banner_not_questions():
    js = (ROOT / "static/js/pay.js").read_text(encoding="utf-8")
    assert "lowValueBanner" in js and "res.ui.low_value.receiver_warning" in js
    assert "low_value_note" in (ROOT / "static/js/monitor.js").read_text(encoding="utf-8")
