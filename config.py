"""SafePay Shield configuration.

Every threshold, weight and path lives here, with the reason for its value.
Nothing in this file is tuned on a test set. Values that later phases will set
from a validation split are left as None until then, and code that needs them
refuses to run while they are None.
"""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent

# --------------------------------------------------------------------------- paths
MODELS_DIR = BASE_DIR / "models"
DATA_DIR = BASE_DIR / "data"
REPORTS_DIR = BASE_DIR / "reports"
DB_PATH = Path(os.environ.get("SAFEPAY_DB_PATH", DATA_DIR / "safepay.db"))

# FIH26 synthetic data (D5 Lite sample). The two models are joblib dicts {"model", "features"},
# saved with scikit-learn 1.6.1. The large score files stay out of git (see .gitignore); the app
# itself needs only the small payee directory built from them (scripts/build_payee_directory.py).
MULE_MODEL_PATH = MODELS_DIR / "mule_model.joblib"        # receiver: is this a mule account?
FRAUD_MODEL_PATH = MODELS_DIR / "fraud_model.joblib"      # payment: made by a victim of fraud?
# SHA-256 of the exact model files. On Render the models come from a Secret File
# (safepay/model_files.py) and are written only if they match these fingerprints.
MODEL_SHA256 = {
    "mule_model.joblib": "cc727d677b31ebbc6fc1d54bbbc221096720d76c9892517626f645fc23e0d353",
    "fraud_model.joblib": "dbaf0d2e082abf9666c07c645bdb6b1eaacd416df8a1993a423de03fbad9637c",
}
# Laptop-only pages (/monitor, /remote) and remote commands need ?key=<MONITOR_KEY> when this is set
# (set it in Render's dashboard). Unset locally, so they stay open on localhost.
MONITOR_KEY = os.environ.get("SAFEPAY_MONITOR_KEY", "").strip()   # pasted values may carry spaces
FIH26_DIR = DATA_DIR / "fih26"
MULE_SCORES_CSV = FIH26_DIR / "mule_v4.csv"               # account_id, score (all 172,260 accounts)
FRAUD_SCORES_CSV = FIH26_DIR / "fraud_v3.csv"             # txn_id, score (top 1,000,000 of 12,079,884 debits)
DEMO_PAYEES_CSV = FIH26_DIR / "demo_payees.csv"           # 20 demo accounts with a few reason features
DEMO_PAYMENTS_CSV = FIH26_DIR / "demo_payments.csv"       # 20 demo debits with the 9 fraud features
PAYEE_DIRECTORY_CSV = FIH26_DIR / "payee_directory.csv"   # made-up UPI ID -> demo account + score (tracked)
EVAL_REPORT = REPORTS_DIR / "fih26_eval.json"             # our own test results (Model performance page)

# ------------------------------------------------------------------ mule model (A)
# Feature order of mule_model.joblib, checked at startup against the stored list and
# model.feature_names_in_. The demo CSV holds only 5 of these features, so the model is not
# re-run in the app: each demo account's score is read from mule_v4.csv (the model's own scores).
MULE_FEATURES = [
    "n", "money_in", "money_out", "senders", "receivers", "avg_amt", "max_amt", "quick_out", "out_10m",
    "quick_count", "max_in_24h", "out_vs_in_24h", "night_share", "round_share", "active_days",
    "avg_balance", "out_in_ratio", "senders_per_txn", "age_days",
]
# Cut-offs by rank over all 172,260 accounts in mule_v4.csv:
#   medium = 95th percentile (top 5%), high = 99th percentile (top 1%).
MULE_MEDIUM = 0.015523181387643333
MULE_HIGH = 0.02916901009938602

# Approximate receiver reasons. demo_payees.csv comes from an older model export, so these values
# are used only to word a reason, never to score. A reason is shown only if its value is present
# and high (hand-set levels below).
MULE_REASON_RULES = [            # (reason id, column, test)
    ("quick_out", "quick_out", lambda v: v >= 0.40),          # 40%+ of money in leaves again quickly
    ("many_senders", "senders", lambda v: v >= 10),
    ("many_receivers", "receivers", lambda v: v >= 15),
    ("new_account", "age_days", lambda v: v <= 180),
    ("night", "night_share", lambda v: v >= 0.30),
]

# ------------------------------------------------------------------ fraud model (payment)
# Label: "payment made by a victim of fraud (scam or account takeover)". Features are built from the
# paying account's earlier successful debits (see safepay/fraud/features.py). Missing values are NaN.
FRAUD_FEATURES = ["amount", "hr", "vs_usual", "new_payee", "gap", "n_1h", "amt_1h", "n_24h", "vs_max"]
# Cut-offs by rank. fraud_v3.csv holds only the top 1,000,000 of 12,079,884 scored debits, sorted high
# to low. Overall top 5% = rank 603,994 and top 1% = rank 120,799 in that file; the scores there are:
FRAUD_MEDIUM = 0.012198965039965105
FRAUD_HIGH = 0.0327260991429693
FRAUD_SCORED_DEBITS = 12_079_884
FRAUD_RANK_MEDIUM = 603_994
FRAUD_RANK_HIGH = 120_799

# ------------------------------------------------------------- coercion rules (B)
# Weights are set by hand from the DATA_CARD evidence, before seeing any results:
#   1 = weak sign on its own, 2 = clear sign, 3 = strong sign, severe = forces HOLD.
RULE_SEVERE_WEIGHT = 5
RULE_WEIGHTS = {
    "govt_verification_purpose": 3,     # authority impersonation purpose (digital arrest, courier)
    "authority_claim": 3,               # victim checklist
    "international_caller": 2,
    "unknown_caller_during_payment": 2, # baseline rule "new payee + unknown call": precision 0.85
    "night_payment": 1,
    "high_hesitation": 1,
    "segmented_typing": 1,
    "repeated_new_payee_payments": 2,
    "high_new_payee_volume": 1,
    "savings_liquidated": 2,
    "guided_by_known_contact": 1,       # families helping honestly say yes ~45% (DATA_CARD)
    "guided_no_call": 1,                # revision v2: validation precision 0.22 with no call active
    # context: counted only when at least one pressure indicator fired
    "vpa_pasted": 1,
    "frequent_app_switching": 1,
    "unknown_call_and_new_payee": 2,
    "new_payee_large_amount": 2,        # baseline "new + 5x amount" alone: 47% false alarms on hard negatives
    "large_share_of_balance": 1,
}
CONTRADICTION_WEIGHT = 2              # strong answer-vs-signal contradiction (answer_check.py)
CONTRADICTION_SOFT_WEIGHT = 1         # soft contradiction (revision v2, validation precision 0.24)

DIGITAL_ARREST_VIDEO_MIN = 60         # video call with an unknown number at least this long
NIGHT_HOURS = (23, 0, 1, 2, 3, 4, 5)
HIGH_HESITATION_EVENTS = 4
FREQUENT_APP_SWITCHES = 4
REPEAT_NEW_PAYEE_TXNS_24H = 2
HIGH_NEW_PAYEE_VOLUME_24H = 50_000
LARGE_AMOUNT_RATIO = 5                # same 5x used by the DATA_CARD baseline rule
HIGH_PCT_OF_BALANCE = 50
NEW_PAYEE_DAYS = 7                   # payee is "new" if the first payment to it was < 7 days ago

# ------------------------------------------------------------- warning-rule cut-offs
# The hand-written warning rules are scored as min(1, points / RULE_SCORE_CAP) and banded with these
# cut-offs. Both were chosen on a validation split of the earlier synthetic coercion data and are kept
# unchanged; the coercion ML model itself has been replaced by the fraud model.
RULE_SCORE_CAP = {"pre_pause": 30, "post_pause": 27}
RULE_CUTOFFS = {"pre_pause": {"medium": 0.1701, "high": 0.699},
                "post_pause": {"medium": 0.307, "high": 0.7777}}

# --------------------------------------------------- behaviour profile / splitting
UNUSUAL_AMOUNT_RATIO = 3              # deviation note when amount >= 3x the usual average
SPLIT_WINDOW_MIN = 30                 # rolling window for rapid repeats / near-limit splits
SPLIT_MIN_TXNS = 3                    # including the current payment
ESCALATION_WINDOW_H = 24
ROUND_LIMITS = (10_000, 20_000, 50_000, 100_000)
NEAR_LIMIT_PCT = 2                    # "just under": within 2% below a round limit (e.g. 9,999)

# ------------------------------------------------------------------- fusion
DECISIONS = ("ALLOW", "WARN", "HOLD")

# Low-value payments (fusion step L1): below this amount a payment is allowed without the safety
# questions, so small everyday payments are not slowed down. It is still checked and logged on /monitor.
# The normal check applies instead when, within LOW_VALUE_WINDOW_MIN, payments to the same payee or to
# new payees (this one included) add up to more than the limit; when the payer is on a call or sharing
# the screen; or when a serious warning sign is present. A High-risk receiver gets a small warning
# banner only.
LOW_VALUE_LIMIT_INR = 1_000
LOW_VALUE_WINDOW_MIN = 60

# --------------------------------------------------------------- payment limits
AMOUNT_MIN_INR = 1
AMOUNT_MAX_INR = 100_000    # UPI P2P per-transaction limit

# ------------------------------------------------------------------- response
COOLING_OFF_MINUTES = 30
HELPLINE_NUMBER = "1930"
HELPLINE_URL = "https://cybercrime.gov.in"
SUPPORTED_LANGUAGES = ("en", "hi", "mr")
DEFAULT_LANGUAGE = "en"

# The account the web app is signed in as (one fictional account; there is no account picker).
APP_ACCOUNT_ID = 3

# Every random choice in seeding and evaluation uses this.
RANDOM_SEED = 42
