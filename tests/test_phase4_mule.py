"""Phase 4: receiver-side mule check on the FIH26 model: rank bands, payee directory, reasons and the API."""
import json

import pandas as pd
import pytest

import config
from safepay import db
from safepay.mule.loader import load_mule_model
from safepay.mule.predictor import MulePredictor, band_for, reason_ids


@pytest.fixture(scope="module")
def predictor():
    return MulePredictor(load_mule_model())


@pytest.fixture()
def conn(seeded_db):
    c = db.connect(seeded_db[0])
    yield c
    c.close()


# ------------------------------------------------------------------------------ bands
@pytest.mark.parametrize("p,band", [(0.0, "low"), (config.MULE_MEDIUM - 1e-9, "low"), (config.MULE_MEDIUM, "elevated"),
                                    (config.MULE_HIGH - 1e-9, "elevated"), (config.MULE_HIGH, "high"), (1.0, "high")])
def test_band_boundaries(p, band):
    assert band_for(p) == band


@pytest.mark.skipif(not config.MULE_SCORES_CSV.exists(), reason="large score file not present")
def test_mule_cutoffs_are_the_95th_and_99th_percentiles():
    s = pd.read_csv(config.MULE_SCORES_CSV)["score"]
    assert config.MULE_MEDIUM == pytest.approx(s.quantile(0.95), abs=1e-12)
    assert config.MULE_HIGH == pytest.approx(s.quantile(0.99), abs=1e-12)


@pytest.mark.skipif(not config.FRAUD_SCORES_CSV.exists(), reason="large score file not present")
def test_fraud_cutoffs_are_the_scores_at_the_overall_top_5_and_1_percent_ranks():
    s = pd.read_csv(config.FRAUD_SCORES_CSV)["score"].sort_values(ascending=False).reset_index(drop=True)
    assert config.FRAUD_MEDIUM == s.iloc[config.FRAUD_RANK_MEDIUM - 1]
    assert config.FRAUD_HIGH == s.iloc[config.FRAUD_RANK_HIGH - 1]


# ------------------------------------------------------------------------- directory
def test_directory_levels_and_score_source():
    d = pd.read_csv(config.PAYEE_DIRECTORY_CSV)
    levels = d.mule_score.map(band_for)
    assert (levels == "high").sum() == 10 and (levels == "low").sum() == 10 and (levels == "elevated").sum() == 3
    medium = d[levels == "elevated"]
    assert medium[["quick_out", "night_share", "age_days", "senders", "receivers"]].isna().all().all()
    demo = pd.read_csv(config.DEMO_PAYEES_CSV)
    assert set(demo.account_id) <= set(d.account_id)
    if config.MULE_SCORES_CSV.exists():                     # scores are the current model's (mule_v4.csv)
        v4 = pd.read_csv(config.MULE_SCORES_CSV).set_index("account_id")["score"]
        assert (d.set_index("account_id").mule_score - v4.reindex(d.account_id)).abs().max() < 1e-12


# --------------------------------------------------------------------------- reasons
def test_reasons_only_for_present_and_high_values():
    assert reason_ids({"quick_out": 0.64, "night_share": 0.2, "age_days": 98, "senders": 8, "receivers": 12}) \
        == ["quick_out", "new_account"]
    assert reason_ids({"quick_out": float("nan"), "senders": 30}) == ["many_senders"]
    assert reason_ids({}) == []


def test_scenario_payees_have_expected_mule_status(conn, predictor):
    status = {sid: predictor.predict_for_payee(conn, vpa) for sid, vpa in
              conn.execute("SELECT id, payee_vpa FROM scenarios")}
    assert status[1]["status"] == "insufficient_history"          # Ramesh: key differentiator
    assert status[12]["status"] == "insufficient_history"
    assert status[3]["band"] == "high" and status[10]["band"] == "high"
    assert status[5]["band"] == "elevated" and status[5]["reason_ids"] is None    # score only
    for sid in (7, 8, 9, 11, 13):
        assert status[sid]["band"] == "low", sid


def test_receiver_summary_reasons(client):
    def recv(vpa, amount=500):
        body = {"user_id": 3, "payee_vpa": vpa, "amount": amount, "situation": {
            "on_voice_call": 0, "on_video_call": 0, "call_duration_min": 0, "caller_in_contacts": 0,
            "caller_is_international": 0, "screen_share_active": 0, "remote_access_app_installed_7d": 0,
            "session_duration_sec": 30, "hesitation_events": 0, "segmented_typing": 0, "app_switches": 0,
            "vpa_pasted": 0, "fd_or_loan_liquidated_7d": 0, "payee_in_contacts": 0}}
        return client.post("/api/assess", json=body).get_json()["ui"]["receiver"]
    high = recv("alpha.growth.desk@demoupi")
    assert high["level"] == "high" and {r["key"] for r in high["reasons"]} == {"recv.reason.quick_out",
                                                                               "recv.reason.new_account"}
    assert recv("mehta.enterprises@demoupi")["reasons"] == [{"key": "recv.reason.not_available", "params": {}}]
    assert recv("cafe.brew@demomerchant")["reasons"] == []          # low: never lists concerns


# --------------------------------------------------------------------------------- API
def test_api_mule_predict_ok(client):
    r = client.post("/api/mule/predict", json={"vpa": "alpha.growth.desk@demoupi"})
    body = r.get_json()
    assert r.status_code == 200 and body["status"] == "ok" and body["band"] == "high"
    assert body["account_id"] == "ACCT_H74TPHHWHH" and body["source"].startswith("model_score:")


def test_api_mule_predict_insufficient_history(client):
    body = client.post("/api/mule/predict", json={"vpa": "verify.desk.2291@demoupi"}).get_json()
    assert body["status"] == "insufficient_history" and body["model_called"] is False
    assert "payment check only" in body["reason"]


@pytest.mark.parametrize("payload,code", [
    (None, 400), ({}, 400), ({"vpa": "no-handle"}, 400), ({"vpa": 42}, 400),
    ({"vpa": "nobody@demoupi"}, 404)])
def test_api_mule_predict_errors(client, payload, code):
    r = client.post("/api/mule/predict", json=payload) if payload is not None else \
        client.post("/api/mule/predict", data="not json", content_type="text/plain")
    assert r.status_code == code and r.get_json()["status"] == code


def test_api_mule_unavailable_returns_503(seeded_db):
    from app import create_app
    app = create_app(db_path=seeded_db[0])
    app.config["MULE_PREDICTOR"] = MulePredictor(None, load_error="validation failed")
    r = app.test_client().post("/api/mule/predict", json={"vpa": "alpha.growth.desk@demoupi"})
    assert r.status_code == 503 and r.get_json()["status"] == "unavailable"


def test_payee_reason_json_is_valid(conn):
    for (j,) in conn.execute("SELECT mule_reasons_json FROM payees WHERE mule_reasons_json IS NOT NULL"):
        assert set(json.loads(j)) <= {"quick_out", "night_share", "age_days", "senders", "receivers"}
