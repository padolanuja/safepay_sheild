"""Phase 3: model contracts, seed data and the API skeleton."""
import pytest

import config
from safepay import db
from safepay.fraud.model import FraudModel
from safepay.mule import loader
from safepay.mule.loader import load_mule_model


# ------------------------------------------------------------------ model contracts
def test_mule_model_contract():
    b = load_mule_model()
    assert list(b["model"].feature_names_in_) == config.MULE_FEATURES
    assert list(b["model"].classes_) == [0, 1]


def test_fraud_model_contract():
    fm = FraudModel()
    assert fm.available and list(fm.bundle["model"].feature_names_in_) == config.FRAUD_FEATURES


def test_loader_rejects_wrong_feature_order(monkeypatch):
    monkeypatch.setattr(config, "MULE_FEATURES", list(reversed(config.MULE_FEATURES)))
    with pytest.raises(loader.MuleModelError):
        loader.load_mule_model()


def test_loader_rejects_missing_file(tmp_path):
    with pytest.raises(loader.ModelError):
        loader.load_bundle(tmp_path / "nope.joblib", config.FRAUD_FEATURES)


# ------------------------------------------------------------------------------- seed
def test_seed_counts(seeded_db):
    _, counts = seeded_db
    assert counts["users"] == 4
    assert counts["scenarios"] == 13
    assert counts["payees"] == 30          # 23 directory payees + 5 new + 2 everyday without a score


def test_new_payees_have_no_score(seeded_db):
    conn = db.connect(seeded_db[0])
    rows = conn.execute("SELECT vpa, account_id, mule_score FROM payees WHERE history_source = 'none'").fetchall()
    conn.close()
    assert rows and all(r["account_id"] is None and r["mule_score"] is None for r in rows)


def test_scenario_1_uses_unscored_payee(seeded_db):
    conn = db.connect(seeded_db[0])
    s = conn.execute("SELECT * FROM scenarios WHERE id = 1").fetchone()
    p = conn.execute("SELECT * FROM payees WHERE vpa = ?", (s["payee_vpa"],)).fetchone()
    conn.close()
    assert p["mule_score"] is None and s["expected_decisions"] == '["HOLD"]'


def test_no_secrets_columns_in_schema(seeded_db):
    path, _ = seeded_db
    conn = db.connect(path)
    cols = {c[1].lower() for t in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
            for c in conn.execute(f"PRAGMA table_info({t[0]})")}
    conn.close()
    assert not any(w in c for c in cols for w in ("pin", "otp", "password", "cvv"))


def test_mask_vpa():
    assert db.mask_vpa("ramesh.k@demobank") == "ra****@demobank"


# -------------------------------------------------------------------------------- API
def test_health(client):
    r = client.get("/api/health").get_json()
    assert r["models"]["mule"]["loaded"] is True
    assert r["models"]["fraud"]["loaded"] is True
    assert r["status"] == "ok"
    assert r["simulation"] is True


def test_users_and_404(client):
    assert len(client.get("/api/users").get_json()["users"]) == 4
    r = client.get("/api/users/999")
    assert r.status_code == 404 and r.get_json()["status"] == 404


def test_language_validation(client):
    assert client.put("/api/users/1/language", json={"language": "fr"}).status_code == 400
    assert client.put("/api/users/1/language", json={"language": "mr"}).get_json()["language"] == "mr"


def test_payee_lookup(client):
    r = client.get("/api/payees/verify.desk.2291@demoupi?user_id=1").get_json()
    assert r["history_available"] is False and r["new_for_user"] is True
    assert client.get("/api/payees/not-a-vpa").status_code == 400
    assert client.get("/api/payees/nobody@demoupi").status_code == 404
