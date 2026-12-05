"""Phase 5: warning rules, fraud model, answer check, profiling, splitting, fusion and scenarios."""
import json
from datetime import datetime, timedelta

import numpy as np
import pandas as pd
import pytest

import config
from safepay import db
from safepay.assess import assess, run_flow
from safepay.behaviour import profile as prof
from safepay.behaviour.splitting import detect
from safepay.coercion.answer_check import check_answers
from safepay.coercion.rules import evaluate_rules, has_severe, rule_points
from safepay.coercion.scoring import combine
from safepay.fraud import features as ff
from safepay.fraud.model import FraudModel, band_for
from safepay.fusion.engine import decide
from safepay.mule.loader import load_mule_model
from safepay.mule.predictor import MulePredictor
from safepay.scenarios import run_scenario
from safepay.validation import ValidationError

CALM = {"on_voice_call": 0, "on_video_call": 0, "call_duration_min": 0, "caller_in_contacts": 0,
        "caller_is_international": 0, "screen_share_active": 0, "remote_access_app_installed_7d": 0,
        "session_duration_sec": 40, "hesitation_events": 0, "segmented_typing": 0, "app_switches": 0,
        "vpa_pasted": 0, "fd_or_loan_liquidated_7d": 0, "payee_in_contacts": 0, "hour_of_day": 14}


@pytest.fixture(scope="module")
def models():
    return MulePredictor(load_mule_model()), FraudModel()


@pytest.fixture()
def conn(seeded_db):
    c = db.connect(seeded_db[0])
    yield c
    c.close()


def ctx(**kw):
    base = {**CALM, "stage": "pre_pause", "payee_is_new": 0, "amount_to_avg_ratio": 1.0,
            "amount_pct_of_balance": 1.0, "new_payee_txns_24h": 0, "amount_sent_new_payees_24h": 0}
    base.update(kw)
    return base


def ids(indicators, counted_only=True):
    return {i["id"] for i in indicators if i["counted"] or not counted_only}


# ------------------------------------------------------------------------------ rules
@pytest.mark.parametrize("kw,expected,severe", [
    (dict(on_video_call=1, call_duration_min=90), "digital_arrest_pattern", True),
    (dict(screen_share_active=1), "screen_sharing_active", True),
    (dict(remote_access_app_installed_7d=1), "remote_app_recent", True),
    (dict(on_voice_call=1, call_duration_min=5), "unknown_caller_during_payment", False),
    (dict(on_voice_call=1, caller_is_international=1, call_duration_min=3), "international_caller", False),
    (dict(hour_of_day=1), "night_payment", False),
    (dict(hesitation_events=6), "high_hesitation", False),
    (dict(segmented_typing=1), "segmented_typing", False),
    (dict(new_payee_txns_24h=3), "repeated_new_payee_payments", False),
    (dict(amount_sent_new_payees_24h=80_000), "high_new_payee_volume", False),
    (dict(fd_or_loan_liquidated_7d=1), "savings_liquidated", False),
])
def test_each_rule_fires(kw, expected, severe):
    ind = evaluate_rules(ctx(**kw))
    assert expected in ids(ind)
    assert has_severe(ind) is severe


@pytest.mark.parametrize("item,expected", [("under_arrest", "digital_arrest_pattern"),
                                           ("told_not_to_tell", "secrecy_request"),
                                           ("asked_to_install_app", "asked_to_install_app")])
def test_checklist_items_are_severe_post_pause_only(item, expected):
    answers = {"ans_know_payee": "yes", "ans_someone_guiding": "no", "ans_purpose": "other"}
    post = evaluate_rules(ctx(stage="post_pause", checklist=[item], **answers))
    assert expected in ids(post) and has_severe(post)
    assert not has_severe(evaluate_rules(ctx(stage="pre_pause", checklist=[item])))


def test_guided_answer_severity_depends_on_the_call():
    a = {"stage": "post_pause", "ans_know_payee": "yes", "ans_someone_guiding": "yes", "ans_purpose": "family"}
    assert has_severe(evaluate_rules(ctx(on_voice_call=1, call_duration_min=8, **a)))          # unknown caller
    assert not has_severe(evaluate_rules(ctx(on_voice_call=1, caller_in_contacts=1, call_duration_min=8, **a)))
    assert not has_severe(evaluate_rules(ctx(**a)))                                           # no call


# -------------------------------------------- key check: unknown payee / high amount alone
def test_unknown_payee_and_high_amount_alone_never_count_in_rules():
    ind = evaluate_rules(ctx(payee_is_new=1, amount_to_avg_ratio=80, amount_pct_of_balance=90, vpa_pasted=1,
                             app_switches=6))
    assert ind, "context indicators should still be reported"
    assert all(not i["counted"] for i in ind)
    assert rule_points(ind) == 0 and not has_severe(ind)


def test_context_counts_once_pressure_is_present():
    ind = evaluate_rules(ctx(payee_is_new=1, amount_to_avg_ratio=80, on_voice_call=1, call_duration_min=20))
    assert {"new_payee_large_amount", "unknown_call_and_new_payee"} <= ids(ind)


@pytest.mark.parametrize("amount", [20_000, 60_000, 100_000])
def test_unknown_payee_high_amount_alone_pipeline(conn, models, amount):
    """Brand-new payee, huge amount, no pressure signals: the warning rules stay low (payee and amount
    never count on their own); any concern comes from the fraud model, which scores exactly that."""
    mp, fm = models
    for stage, answers in (("pre_pause", None),
                           ("post_pause", {"ans_know_payee": "yes", "ans_someone_guiding": "no",
                                           "ans_purpose": "bills_shopping", "checklist": []})):
        r = assess(conn, mp, fm, user_id=2, payee_vpa="rohan.friend@demobank", amount=amount,
                   situation=CALM, stage=stage, answers=answers)
        c = r["coercion"]
        assert c["rule_band"] == "low" and not c["severe"], (stage, c)
        assert c["band"] == c["fraud_band"]


# -------------------------------------------------------------------- answer check
def test_guidance_contradiction_is_strong_and_gentle():
    c = ctx(stage="post_pause", on_video_call=1, call_duration_min=40, ans_someone_guiding="no",
            ans_know_payee="yes", ans_purpose="other")
    con = check_answers(c)
    assert [x["id"] for x in con] == ["guidance"] and con[0]["strength"] == "strong"
    assert "it is okay to stop" in con[0]["gentle_message"]


def test_know_payee_contradiction_is_soft():
    c = ctx(stage="post_pause", payee_is_new=1, vpa_pasted=1, ans_someone_guiding="no",
            ans_know_payee="yes", ans_purpose="family")
    con = check_answers(c)
    assert [x["id"] for x in con] == ["know_payee"] and con[0]["strength"] == "soft"


def test_no_contradictions_before_the_pause():
    assert check_answers(ctx(on_video_call=1, call_duration_min=40, ans_someone_guiding="no")) == []


# ------------------------------------------------------------------------- scoring
FRAUD_OK = {"status": "ok", "probability": 0.001, "band": "low"}


def test_severe_forces_high_band():
    s = combine(points=0, fraud=FRAUD_OK, severe=True, stage="pre_pause")
    assert s["band"] == "high" and s["forced_high_by_severe"]


def test_band_is_the_higher_of_rules_and_fraud():
    s = combine(points=15, fraud=FRAUD_OK, severe=False, stage="pre_pause")       # 15/30 = 0.5 -> medium
    assert s["rule_band"] == "medium" and s["band"] == "medium" and s["score_driver"] == "rules"
    s = combine(points=0, fraud={**FRAUD_OK, "probability": 0.05, "band": "high"}, severe=False, stage="pre_pause")
    assert s["band"] == "high" and s["score_driver"] == "fraud_model"


def test_fraud_unavailable_leaves_rules_alone():
    s = combine(points=0, fraud={"status": "unavailable"}, severe=False, stage="post_pause")
    assert s["band"] == "low" and s["ml_used"] is False and s["fraud_band"] is None


# --------------------------------------------------------------------- fraud model
def test_fraud_model_contract_and_cutoffs():
    fm = FraudModel()
    assert fm.available, fm.error
    assert list(fm.bundle["model"].feature_names_in_) == config.FRAUD_FEATURES
    assert config.FRAUD_MEDIUM < config.FRAUD_HIGH
    assert band_for(config.FRAUD_HIGH) == "high" and band_for(config.FRAUD_MEDIUM) == "medium"
    assert band_for(config.FRAUD_MEDIUM - 1e-9) == "low"


def test_fraud_features_from_earlier_debits():
    now = datetime(2026, 11, 20, 12)
    h = pd.DataFrame([{"payee_vpa": v, "amount": a, "ts": now - timedelta(minutes=m)}
                      for v, a, m in [("a@x", 100, 30), ("b@x", 300, 120), ("a@x", 200, 60 * 30)]])
    f = ff.compute(h, "c@x", 600, now, 12)
    assert list(f) == config.FRAUD_FEATURES
    assert f["vs_usual"] == pytest.approx(3.0) and f["vs_max"] == pytest.approx(2.0)
    assert f["new_payee"] == 1 and f["gap"] == 30 * 60
    assert (f["n_1h"], f["amt_1h"], f["n_24h"]) == (1, 100.0, 2)
    assert ff.compute(h, "a@x", 100, now, 12)["new_payee"] == 0


def test_fraud_features_missing_values_are_nan():
    f = ff.compute(pd.DataFrame(columns=["payee_vpa", "amount", "ts"]).astype({"ts": "datetime64[ns]"}),
                   "a@x", 500, datetime(2026, 11, 20, 12), 12)
    assert all(np.isnan(f[k]) for k in ("vs_usual", "vs_max", "gap"))
    assert f["new_payee"] == 1 and f["n_1h"] == 0
    assert FraudModel().predict(f)["status"] == "ok"           # the model accepts NaN, as in training


def test_fraud_shap_is_additive_in_log_odds(models):
    _, fm = models
    X = pd.read_csv(config.DEMO_PAYMENTS_CSV)[config.FRAUD_FEATURES].head(10)
    p = fm.bundle["model"].predict_proba(X)[:, 1]
    sv = np.asarray(fm._ex.shap_values(X))
    total = np.atleast_1d(fm._ex.expected_value)[0] + sv.sum(axis=1)
    assert np.allclose(1 / (1 + np.exp(-total)), p, atol=1e-4)


# ------------------------------------------------------------ profile & splitting
def _hist(rows, now):
    return pd.DataFrame([{"payee_vpa": v, "payee_type": "P2P", "amount": a, "ts": now - timedelta(minutes=m),
                          "source": "t"} for v, a, m in rows])


def test_velocity_counts_new_payees_in_24h():
    now = datetime(2026, 11, 20, 12)
    h = _hist([("old@x", 100, 60 * 24 * 30), ("old@x", 100, 30), ("new@x", 5000, 60), ("new2@x", 2000, 120),
               ("new@x", 900, 60 * 30)], now)
    v = prof.velocity(h, now)
    assert v == {"new_payee_txns_24h": 2, "amount_sent_new_payees_24h": 7000.0}
    assert prof.payee_is_new(h, "new@x", now) and not prof.payee_is_new(h, "old@x", now)


def test_splitting_near_limit_and_rapid_repeat():
    now = datetime(2026, 11, 20, 12)
    h = _hist([("s@x", 19_999, m) for m in (20, 15, 10, 5)], now)
    r = detect(h, "s@x", 19_999, now, 500, {"s@x"})
    assert {p["id"] for p in r["patterns"]} == {"near_limit_split", "rapid_repeat"}
    assert r["transactions"] == 5 and r["total_amount"] == 99_995


def test_splitting_escalation():
    now = datetime(2026, 11, 20, 12)
    h = _hist([("j@x", 200, 180), ("j@x", 500, 120), ("j@x", 1500, 60)], now)
    assert [p["id"] for p in detect(h, "j@x", 3000, now, 500, set())["patterns"]] == ["escalation"]


def test_splitting_quiet_for_normal_spending():
    now = datetime(2026, 11, 20, 12)
    h = _hist([("g@x", 600, 60 * 24 * 3), ("m@x", 55, 60 * 5)], now)
    assert not detect(h, "g@x", 640, now, 500, set())["detected"]


# ---------------------------------------------------------------- fusion matrix
MULE_LOW = {"status": "ok", "band": "low"}
MULE_HIGH = {"status": "ok", "band": "high"}
MULE_ELEV = {"status": "ok", "band": "elevated"}
MULE_NONE = {"status": "insufficient_history"}
NO_SPLIT = {"detected": False}
NO_TRUST = {"trusted_beneficiary": False, "planned_payment_match": False}
TRUSTED = {"trusted_beneficiary": True, "planned_payment_match": False}


def C(band="low", severe=False, contra=False):
    return {"band": band, "severe": severe, "strong_contradiction": contra}


@pytest.mark.parametrize("mule,coer,split,unusual,stage,row,decision", [
    (MULE_LOW, C("low", severe=True), NO_SPLIT, None, "post_pause", "R1", "HOLD"),
    (MULE_LOW, C("high"), NO_SPLIT, None, "post_pause", "R2", "HOLD"),
    (MULE_NONE, C("high"), NO_SPLIT, None, "pre_pause", "R2", "HOLD"),
    (MULE_HIGH, C("medium"), NO_SPLIT, None, "post_pause", "R3", "HOLD"),
    (MULE_HIGH, C("medium"), NO_SPLIT, None, "pre_pause", "R3", "WARN"),   # questions first
    (MULE_LOW, C("medium", contra=True), NO_SPLIT, None, "post_pause", "R4", "HOLD"),
    (MULE_LOW, C("medium"), NO_SPLIT, None, "post_pause", "R5", "WARN"),
    (MULE_ELEV, C("low"), NO_SPLIT, None, "post_pause", "R6", "WARN"),
    (MULE_HIGH, C("low"), NO_SPLIT, None, "post_pause", "R6", "WARN"),
    (MULE_LOW, C("low"), NO_SPLIT, {"detected": True}, "post_pause", "R6b", "WARN"),
    (MULE_LOW, C("low"), NO_SPLIT, None, "post_pause", "R7", "ALLOW"),
    (MULE_LOW, C("low"), {"detected": True}, None, "post_pause", "R7", "WARN"),   # A1
])
def test_fusion_matrix_rows(mule, coer, split, unusual, stage, row, decision):
    r = decide(mule, coer, split, NO_TRUST, unusual, stage)
    assert (r["matrix_row"], r["decision"]) == (row, decision)


def test_insufficient_history_disables_mule_rows():
    r = decide(MULE_NONE, C("medium"), NO_SPLIT, NO_TRUST)
    assert r["matrix_row"] == "R5" and r["coercion_only"] and not r["mule_considered"]
    assert decide(MULE_NONE, C("low"), NO_SPLIT, NO_TRUST)["decision"] == "ALLOW"


def test_trust_lowers_one_level():
    assert decide(MULE_LOW, C("medium"), NO_SPLIT, TRUSTED)["decision"] == "ALLOW"
    assert decide(MULE_LOW, C("high"), NO_SPLIT, TRUSTED)["decision"] == "WARN"
    planned = {"trusted_beneficiary": False, "planned_payment_match": True}
    assert decide(MULE_ELEV, C("low"), NO_SPLIT, planned)["decision"] == "ALLOW"


@pytest.mark.parametrize("trust", [TRUSTED, {"trusted_beneficiary": False, "planned_payment_match": True},
                                   {"trusted_beneficiary": True, "planned_payment_match": True}])
def test_trust_never_overrides_severe(trust):
    r = decide(MULE_LOW, C("high", severe=True), NO_SPLIT, trust)
    assert r["decision"] == "HOLD" and not r["trust_applied"]
    assert any("NOT applied" in s.get("note", "") for s in r["trail"])


# ------------------------------------------------------------------- pipeline
def test_assess_validates_inputs(conn, models):
    mp, cm = models
    base = dict(user_id=1, payee_vpa="freshmart.grocery@demomerchant", amount=500, situation=CALM)
    with pytest.raises(ValidationError):
        assess(conn, mp, cm, **{**base, "amount": 200_000})
    with pytest.raises(ValidationError):
        assess(conn, mp, cm, **{**base, "situation": {k: v for k, v in CALM.items() if k != "vpa_pasted"}})
    with pytest.raises(ValidationError):
        assess(conn, mp, cm, **{**base, "situation": {**CALM, "screen_share_active": "yes"}})
    with pytest.raises(ValidationError):
        assess(conn, mp, cm, **base, stage="post_pause", answers={"ans_know_payee": "maybe"})


def test_every_input_is_source_tagged(conn, models):
    mp, cm = models
    r = assess(conn, mp, cm, user_id=1, payee_vpa="freshmart.grocery@demomerchant", amount=500, situation=CALM)
    sources = {v["source"] for v in r["inputs"].values()}
    assert sources <= {"user_entered", "db_derived", "browser_observed", "client_reported", "simulated_demo",
                       "clock", "user_answer"}
    # A web page cannot see screen sharing: unless the caller says it is simulated, it is only "client_reported".
    assert r["inputs"]["screen_share_active"]["source"] == "client_reported"
    assert r["inputs"]["hesitation_events"]["source"] == "browser_observed"
    assert r["simulated"] is True and "no real money moved" in r["explanation"]["disclaimer"]


# ------------------------------------------------------------------- scenarios
@pytest.fixture(scope="module")
def scenario_results(seeded_db, models):
    mp, cm = models
    c = db.connect(seeded_db[0])
    # The fraud model's score depends on the hour (night and early morning rate higher), so the scenarios
    # always run at 14:00 today: the result must not depend on when the tests are run.
    now = datetime.now().replace(hour=14, minute=0, second=0, microsecond=0)
    out = {sid: run_scenario(c, mp, cm, sid, now) for sid in range(1, 14)}
    c.close()
    return out


@pytest.mark.parametrize("sid", range(1, 14))
def test_scenarios_match_expected(scenario_results, sid):
    r = scenario_results[sid]
    assert r["passed"], f"scenario {sid}: expected {r['expected']}, got {r['actual']}"


@pytest.mark.parametrize("purpose", ["job_task_fee", "other"])
def test_scenario_4_at_least_warn_without_the_artefact(seeded_db, models, purpose):
    """Scenario 4 must stay at least WARN whatever purpose is given, and the escalation (splitting)
    floor must hold on its own."""
    mp, cm = models
    c = db.connect(seeded_db[0])
    orig = c.execute("SELECT answers_json FROM scenarios WHERE id = 4").fetchone()[0]
    try:
        c.execute("UPDATE scenarios SET answers_json = ? WHERE id = 4",
                  (json.dumps({**json.loads(orig), "ans_purpose": purpose}),))
        r = run_scenario(c, mp, cm, 4)
    finally:
        c.execute("UPDATE scenarios SET answers_json = ? WHERE id = 4", (orig,))
        c.commit()
        c.close()
    assert r["actual"] in ("WARN", "HOLD")
    for x in (r["flow"]["pre"], r["flow"]["post"]):
        assert "escalation" in [p["id"] for p in x["behaviour"]["splitting"]["patterns"]]
        floor = decide(x["mule"], C("low"), x["behaviour"]["splitting"], x["trust"], None, "post_pause")
        assert floor["decision"] == "WARN" and floor["trail"][-1]["step"] == "A1"


def test_scenario_1_hold_on_coercion_alone(scenario_results):
    f = scenario_results[1]["flow"]
    assert scenario_results[1]["actual"] == "HOLD"
    for x in (f["pre"], f["post"]):
        assert x["mule"]["status"] == "insufficient_history" and x["mule"]["model_called"] is False
        assert x["explanation"]["decided_on_coercion_only"] is True
        assert "payment check only" in " ".join(x["explanation"]["notes"])
    assert f["pre"]["decision"] == "HOLD"                     # caught before any question
    assert "guidance" in [c["id"] for c in f["post"]["coercion"]["contradictions"]]


def test_scenario_7_hospital_warn_not_hold(scenario_results):
    f = scenario_results[7]["flow"]
    assert scenario_results[7]["actual"] == "WARN"
    for x in (f["pre"], f["post"]):
        assert x["decision"] == "WARN" and x["coercion"]["band"] == "low"


def test_scenario_13_trust_does_not_override_screen_share(scenario_results):
    pre = scenario_results[13]["flow"]["pre"]
    assert pre["trust"]["trusted_beneficiary"] and pre["decision"] == "HOLD"
    assert pre["fusion"]["matrix_row"] == "R1" and not pre["fusion"]["trust_applied"]


def test_answers_never_lower_a_decision(scenario_results):
    for r in scenario_results.values():
        f = r["flow"]
        if f["post"]:
            order = ["ALLOW", "WARN", "HOLD"]
            assert order.index(f["final_decision"]) >= order.index(f["pre"]["decision"])
