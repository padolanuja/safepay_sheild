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


# ------------------------------------------------- Render: models from a Secret File
def test_models_restore_from_secret_file(tmp_path, monkeypatch):
    import hashlib
    import config
    from safepay import model_files
    secret = tmp_path / "fih26_models.txt"
    secret.write_text("\n".join(model_files.encode(p) for p in (config.MULE_MODEL_PATH, config.FRAUD_MODEL_PATH)) + "\n",
                      encoding="ascii")
    assert secret.stat().st_size < 1_000_000                     # Render: 1 MB for all secret files
    monkeypatch.setenv("SAFEPAY_MODELS_SECRET", str(secret))
    monkeypatch.setattr(config, "MULE_MODEL_PATH", tmp_path / "m" / "mule_model.joblib")
    monkeypatch.setattr(config, "FRAUD_MODEL_PATH", tmp_path / "m" / "fraud_model.joblib")
    assert sorted(model_files.restore()) == ["fraud_model.joblib", "mule_model.joblib"]
    for p in (config.MULE_MODEL_PATH, config.FRAUD_MODEL_PATH):
        assert hashlib.sha256(p.read_bytes()).hexdigest() == config.MODEL_SHA256[p.name]
    assert model_files.restore() == []                             # already present: nothing to do


def test_tampered_secret_file_is_refused(tmp_path, monkeypatch):
    import config
    from safepay import model_files
    name, sha, packed = model_files.encode(config.MULE_MODEL_PATH).split()
    (tmp_path / "s.txt").write_text(f"{name} {'0' * 64} {packed}\n", encoding="ascii")
    monkeypatch.setenv("SAFEPAY_MODELS_SECRET", str(tmp_path / "s.txt"))
    monkeypatch.setattr(config, "MULE_MODEL_PATH", tmp_path / "mule_model.joblib")
    assert model_files.restore() == [] and not config.MULE_MODEL_PATH.exists()


def test_render_config_has_branch_and_no_secrets():
    text = (ROOT / "render.yaml").read_text(encoding="utf-8")
    assert "branch: feature/fih26-qr-pwa-monitor" in text and "SAFEPAY_MONITOR_KEY" in text and "sync: false" in text
    ignore = (ROOT / ".gitignore").read_text(encoding="utf-8")
    assert "render_secrets/" in ignore and "fih26_models.txt" in ignore and "*.joblib" in ignore


# ------------------------------------------------------ monitor key and the remote
@pytest.fixture(scope="module")
def keyed(tmp_path_factory):
    from app import create_app
    from safepay import seed
    path = tmp_path_factory.mktemp("keyed") / "k.db"
    seed.build(path)
    app = create_app(db_path=path)
    app.config.update(TESTING=True, MONITOR_KEY="s3cret")
    return app.test_client()


def test_laptop_pages_need_the_key_when_set(keyed):
    for url in ("/monitor", "/remote", "/api/monitor", "/api/remote/state"):
        assert keyed.get(url).status_code == 403, url
        assert keyed.get(url + "?key=wrong").status_code == 403, url
        assert keyed.get(url + "?key=s3cret").status_code == 200, url
    assert keyed.get("/").status_code == 200                                  # the app itself stays open
    assert keyed.get("/api/remote/commands?after=0").status_code == 200        # the phone polls without a key
    body = {"cmd": "ring", "args": {"who": "unknown", "kind": "video"}}
    assert keyed.post("/api/remote/command", json=body).status_code == 403    # strangers can't ring the phone
    assert keyed.post("/api/remote/command", json=body, headers={"X-Monitor-Key": "s3cret"}).status_code == 200


def test_remote_commands_are_validated_and_relayed(mon):
    last = mon.get("/api/remote/commands?after=0").get_json()["last"]
    assert mon.post("/api/remote/command", json={"cmd": "explode"}).status_code == 400
    assert mon.post("/api/remote/command", json={"cmd": "ring", "args": {"who": "boss", "kind": "voice"}}).status_code == 400
    assert mon.post("/api/remote/command", json={"cmd": "signal", "args": {"name": "screen_share_active", "on": True}}).status_code == 200
    got = mon.get(f"/api/remote/commands?after={last}").get_json()["commands"]
    assert [c["cmd"] for c in got] == ["signal"] and got[0]["args"] == {"name": "screen_share_active", "on": True}
    mon.post("/api/remote/state", json={"screen": "form", "call": "video", "call_min": 3, "secret": "x"})
    s = mon.get("/api/remote/state").get_json()
    assert s["call"] == "video" and "secret" not in s and s["age_sec"] < 5
    html = mon.get("/").get_data(as_text=True)
    assert 'href="/remote"' not in html                                       # by URL only


def test_monitor_shows_simulated_call_and_signals(mon, capsys):
    body = {"user_id": 3, "payee_vpa": "parcel.customs.fee@demoupi", "amount": 500, "demo_signals": ["on_video_call"],
            "situation": {**CALM, "on_video_call": 1, "call_duration_min": 34, "screen_share_active": 1}}
    pre = mon.post("/api/assess", json=body, headers={"User-Agent": ANDROID}).get_json()
    out = capsys.readouterr().out
    assert "Device    video call, unknown number, 34 min; screen sharing on (simulated)" in out
    p = next(x for x in mon.get("/api/monitor").get_json()["payments"] if x["id"] == pre["assessment_id"])
    assert p["client"] == "phone" and p["device"]["on_call"] and "screen sharing on" in p["device"]["signals"]
    mon.post("/api/scenarios/cleanup", json={"user_id": 3})


def test_assetlinks_served_only_when_present(mon):
    path = ROOT / "static/well-known/assetlinks.json"
    r = mon.get("/.well-known/assetlinks.json")
    if path.exists():
        assert r.status_code == 200 and r.is_json and r.get_json()[0]["target"]["namespace"] == "android_app"
    else:
        assert r.status_code == 404


def test_secret_file_survives_wrapped_paste(tmp_path, monkeypatch):
    """A web form may wrap the long lines or add CRLF and blank lines: the models must still restore."""
    import config
    from safepay import model_files
    text = "\n".join(model_files.encode(p) for p in (config.MULE_MODEL_PATH, config.FRAUD_MODEL_PATH))
    wrapped = "﻿" + "\r\n".join(text[i:i + 76] for i in range(0, len(text), 76)) + "\r\n\r\n"
    (tmp_path / "s.txt").write_text(wrapped, encoding="utf-8")
    monkeypatch.setenv("SAFEPAY_MODELS_SECRET", str(tmp_path / "s.txt"))
    monkeypatch.setattr(config, "MULE_MODEL_PATH", tmp_path / "mule_model.joblib")
    monkeypatch.setattr(config, "FRAUD_MODEL_PATH", tmp_path / "fraud_model.joblib")
    assert sorted(model_files.restore()) == ["fraud_model.joblib", "mule_model.joblib"]
    assert model_files.STATUS["errors"] == []


def test_monitor_key_ignores_surrounding_spaces(keyed):
    assert keyed.get("/monitor?key=%20s3cret%20").status_code == 200


def test_secret_file_found_under_another_name(tmp_path, monkeypatch):
    import config
    from safepay import model_files
    (tmp_path / "fih26_models").write_text(model_files.encode(config.MULE_MODEL_PATH) + "\n", encoding="ascii")
    monkeypatch.delenv("SAFEPAY_MODELS_SECRET", raising=False)
    monkeypatch.setattr(model_files, "SECRETS_DIR", tmp_path)
    monkeypatch.setattr(model_files, "_candidates", lambda: [tmp_path / "missing.txt"])
    monkeypatch.setattr(config, "MULE_MODEL_PATH", tmp_path / "out" / "mule_model.joblib")
    monkeypatch.setattr(config, "FRAUD_MODEL_PATH", tmp_path / "out" / "fraud_model.joblib")
    assert model_files.restore() == ["mule_model.joblib"]
    assert model_files.STATUS["errors"] == ["fraud_model.joblib: not in fih26_models.txt"]


def test_monitor_page_has_the_remote_panel(keyed):
    for url in ("/monitor?key=s3cret", "/remote?key=s3cret"):
        html = keyed.get(url).get_data(as_text=True)
        for el in ('id="rRing"', 'id="rEnd"', 'id="rWho"', 'id="rKind"', 'data-signal="screen_share_active"',
                   'id="remStatus"', "js/remote.js"):
            assert el in html, (url, el)
    assert "js/monitor.js" in keyed.get("/monitor?key=s3cret").get_data(as_text=True)
