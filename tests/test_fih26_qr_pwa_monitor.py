"""Installable app (manifest, service worker), Scan QR, the laptop live monitor and the 0-100 risk level."""
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CALM = {"on_voice_call": 0, "on_video_call": 0, "call_duration_min": 0, "caller_in_contacts": 0,
        "caller_is_international": 0, "screen_share_active": 0, "remote_access_app_installed_7d": 0,
        "session_duration_sec": 30, "hesitation_events": 0, "segmented_typing": 0, "app_switches": 0,
        "vpa_pasted": 0, "fd_or_loan_liquidated_7d": 0, "payee_in_contacts": 0}
ANDROID = "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Mobile Safari/537.36"


@pytest.fixture(scope="module")
def mon(tmp_path_factory):
    from app import create_app
    from safepay import seed
    path = tmp_path_factory.mktemp("mon") / "mon.db"
    seed.build(path)
    app = create_app(db_path=path)
    app.config["TESTING"] = True
    return app.test_client()


# --------------------------------------------------------------------------- PWA
def test_manifest_is_safepay_shield_and_installable():
    m = json.loads((ROOT / "static/pwa/manifest.webmanifest").read_text(encoding="utf-8"))
    assert m["name"] == "SafePay Shield" and m["short_name"] == "SafePay Shield"
    assert m["start_url"] == "/" and m["scope"] == "/" and m["display"] in ("standalone", "fullscreen")
    sizes = {i["sizes"] for i in m["icons"] if i["type"] == "image/png"}
    assert {"192x192", "512x512"} <= sizes and any(i.get("purpose") == "maskable" for i in m["icons"])
    for i in m["icons"]:
        assert (ROOT / i["src"].lstrip("/")).exists(), i["src"]


def test_service_worker_served_from_root(mon):
    r = mon.get("/sw.js")
    assert r.status_code == 200 and "javascript" in r.content_type
    assert r.headers["Service-Worker-Allowed"] == "/" and "no-cache" in r.headers["Cache-Control"]
    assert b"/api/" in r.data                       # API calls are never cached


def test_pay_page_registers_worker_and_loads_qr(mon):
    html = mon.get("/").get_data(as_text=True)
    assert "pwa/manifest.webmanifest" in html and 'content="SafePay Shield"' in html
    assert 'serviceWorker.register("/sw.js"' in html and "js/qr.js" in html


# ---------------------------------------------------------------------------- QR
@pytest.mark.parametrize("name", ["qr_low_risk.png", "qr_high_risk.png"])
def test_test_qr_images_exist(name):
    assert (ROOT / "static/qr" / name).stat().st_size > 1000


def test_qr_payees_are_low_and_high_risk(mon):
    for vpa, amount, level in (("freshmart.grocery@demomerchant", 640, "low"),
                               ("parcel.customs.fee@demoupi", 35_000, "high")):
        j = mon.post("/api/assess", json={"user_id": 3, "payee_vpa": vpa, "amount": amount,
                                          "situation": CALM}).get_json()
        assert j["ui"]["receiver"]["level"] == level
    mon.post("/api/scenarios/cleanup", json={"user_id": 3})


# --------------------------------------------------------------------- risk level
def test_risk_level_scale():
    import config
    from safepay import risk_level
    assert risk_level.level(0.0, config.FRAUD_MEDIUM, config.FRAUD_HIGH) == 0.0
    assert risk_level.level(config.FRAUD_MEDIUM, config.FRAUD_MEDIUM, config.FRAUD_HIGH) == 10.0
    assert risk_level.level(config.FRAUD_HIGH, config.FRAUD_MEDIUM, config.FRAUD_HIGH) == 40.0
    assert risk_level.level(1.0, config.FRAUD_MEDIUM, config.FRAUD_HIGH) == 100.0
    assert risk_level.level(None, config.FRAUD_MEDIUM, config.FRAUD_HIGH) is None


def test_risk_level_returned_and_never_called_a_percentage(mon):
    j = mon.post("/api/assess", json={"user_id": 3, "payee_vpa": "parcel.customs.fee@demoupi", "amount": 35_000,
                                      "situation": CALM}).get_json()
    assert 0 <= j["coercion"]["risk_level"] <= 100 and 0 <= j["mule"]["risk_level"] <= 100
    mon.post("/api/scenarios/cleanup", json={"user_id": 3})
    for lang in ("en", "hi", "mr"):
        s = json.loads((ROOT / f"safepay/i18n/{lang}.json").read_text(encoding="utf-8"))["why.risk_level"]
        assert "0–100" in s and "%" not in s
    js = (ROOT / "static/js/pay.js").read_text(encoding="utf-8")
    assert "why.risk_level" in js and "not a percentage" in js


# ------------------------------------------------------------------------ monitor
def test_monitor_records_check_answers_and_outcome(mon, capsys):
    body = {"user_id": 3, "payee_vpa": "parcel.customs.fee@demoupi", "amount": 35_000, "situation": CALM}
    pre = mon.post("/api/assess", json=body, headers={"User-Agent": ANDROID}).get_json()
    answers = {"ans_know_payee": "no", "ans_someone_guiding": "yes", "ans_purpose": "other", "checklist": []}
    post = mon.post("/api/assess", json={**body, "stage": "post_pause", "answers": answers,
                                         "pre_assessment_id": pre["assessment_id"]},
                    headers={"User-Agent": ANDROID}).get_json()
    mon.post("/api/payments/confirm", json={"assessment_id": post["assessment_id"], "action": "cancel",
                                            "payee_vpa": body["payee_vpa"]})
    out = capsys.readouterr().out
    assert "payment #%d" % pre["assessment_id"] in out and "Rs 35,000" in out
    assert "Receiver  HIGH" in out and "someone guiding: yes" in out and "Outcome   Cancelled" in out
    snap = mon.get("/api/monitor").get_json()
    p = next(x for x in snap["payments"] if x["id"] == pre["assessment_id"])
    assert p["client"] == "phone" and p["receiver"]["level"] == "high" and p["payment"]["level"] in ("medium", "high")
    assert p["answers"]["someone guiding"] == "yes" and p["outcome"] == "Cancelled" and p["decision"] == "HOLD"
    assert "@" not in json.dumps(p).replace("****@", "")          # UPI IDs stay masked
    mon.post("/api/scenarios/cleanup", json={"user_id": 3})


def test_laptop_client_label():
    from safepay import monitor
    assert monitor._client("Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/131.0 Safari/537.36") == "laptop"
    assert monitor._client(ANDROID) == "phone"


def test_monitor_page_by_url_only(mon):
    r = mon.get("/monitor")
    assert r.status_code == 200 and "js/monitor.js" in r.get_data(as_text=True)
    assert 'href="/monitor"' not in mon.get("/").get_data(as_text=True)     # not in the nav


# --------------------------------------------------------------------- phone mode
def test_phone_mode_is_phone_or_installed_app_only(mon):
    html = mon.get("/").get_data(as_text=True)
    assert 'classList.add("phone-mode")' in html and "display-mode: standalone" in html
    assert "Android|iPhone|iPod|Mobile" in html and 'id="phoneMenuBtn"' in html
    assert 'id="topbarControls"' in html and 'id="userPicker"' in html      # payer + language stay, in the menu
    css = (ROOT / "static/css/app.css").read_text(encoding="utf-8")
    assert ".phone-menu-btn { display: none; }" in css                       # desktop: no menu button
    rules = [ln for ln in css.splitlines() if "phone-mode" in ln and "{" in ln and not ln.startswith("/*")]
    assert rules and all(ln.startswith('.phone-mode body[data-page="pay"]') for ln in rules)   # Pay page only
    assert ".phone-foot" in css.split("Phone mode")[1] and "phone-foot { display: none" not in css  # label stays
