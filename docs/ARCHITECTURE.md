# SafePay Shield: Architecture

> Simulation only. No real UPI, NPCI or bank connection. Holds are always "simulated".
> Model results on synthetic data (FIH26, D5 Lite) show feasibility, not real-world accuracy.

## 1. System overview

```mermaid
flowchart LR
    subgraph UI["Payment console (Flask templates, plain JS)<br/>installable PWA: SafePay Shield"]
        PAY[Phone mockup: Pay to UPI ID / Scan QR]
        PAY --> SIM[Signal console<br/>live capture + emulated device events]
        PAY --> PAUSE[Pause questions<br/>+ victim checklist]
        PAY --> RA[Risk analysis<br/>Explanation / What-if / Inputs]
    end

    PAY -- "POST /api/assess" --> ASSESS

    subgraph API["Flask API (blueprints)"]
        ASSESS[assess] --> CTX[Context builder<br/>tags every input with its source]
    end

    CTX --> MULE
    CTX --> PCHK
    CTX --> BEH

    subgraph MULE["Receiver check: mule risk"]
        ML{UPI ID linked to a<br/>scored FIH26 account?} -- no --> INS[status: insufficient_history<br/>not checked]
        ML -- yes --> MS[predictor.py<br/>score from mule_v4.csv<br/>rank bands + approximate reasons]
    end

    subgraph PCHK["Payment check: scam-payment risk"]
        FF[fraud/features.py<br/>9 features from earlier debits] --> FM[fraud/model.py<br/>HGB + SHAP, rank bands]
        R[coercion/rules.py<br/>weighted warning signs] --> CS[coercion/scoring.py<br/>higher of the two bands]
        FM --> CS
        AC[answer_check.py<br/>contradictions] --> CS
    end

    subgraph BEH["Behaviour"]
        PR[profile.py<br/>deviation from usual]
        SP[splitting.py<br/>velocity / split / escalation]
    end

    MULE --> FUS
    PCHK --> FUS
    BEH --> FUS
    TRUST[(trusted beneficiaries<br/>planned payments)] --> FUS

    FUS[fusion/engine.py<br/>documented decision matrix] --> DEC{ALLOW / WARN + VERIFY /<br/>COOLING-OFF + SIMULATED HOLD}
    DEC --> DB[(SQLite: risk_assessments)]
    DEC -- "HOLD + consent" --> ALERT[Simulated trusted-contact alert<br/>alerts_log only]
    DEC --> MON[monitor.py<br/>terminal + /monitor]
    DEC --> UI
```

### Request flow for one payment

1. **First pass (before any questions).** The user taps Pay (or scans a QR, which fills in the UPI
   ID and amount). `/api/assess` runs with database-derived context, the fraud features from the
   payer's earlier debits, and any simulated device signals.
2. **Decision.**
   - ALLOW → green success screen.
   - WARN + VERIFY → pause questions and checklist shown.
   - HOLD → red cooling-off screen (questions still shown as optional context).
3. **Second pass (after the answers).** `/api/assess` runs again with `stage="post_pause"`. The
   warning rules add the answers, `answer_check.py` looks for contradictions, and the fusion engine
   re-decides. The final decision is the higher of the two passes.
4. `/api/payments/confirm` records the simulated outcome (proceeded or cancelled).
5. Each step is also recorded by `safepay/monitor.py`: printed in the server terminal and listed on
   `/monitor`.

## 2. Key design decisions

### 2.1 Receiver check: scores looked up, bands by rank

| Setting (`config.py`) | Value | Meaning |
|---|---|---|
| `MULE_MEDIUM` | `0.015523` | 95th percentile of `mule_v4.csv` (top 5%) |
| `MULE_HIGH` | `0.029169` | 99th percentile of `mule_v4.csv` (top 1%) |
| `MULE_REASON_RULES` | see `config.py` | Reason shown only if the value is present and high |

- Each made-up UPI ID in `data/fih26/payee_directory.csv` is linked to one FIH26 account. Its score
  is that account's score in `mule_v4.csv`; the mule model is loaded and its feature list checked,
  but the 19 features aren't recomputed in the app.
- The demo CSV's scores are older exports, so its `quick_out`, `night_share`, `age_days`, `senders`
  and `receivers` are used only as approximate reasons. The three medium payees were picked from
  `mule_v4.csv` by score alone; their reason reads "not available".
- A UPI ID with no linked account gives `status: "insufficient_history"` (not checked). A model that
  failed to load gives `unavailable`. With either, the decision rests on the payment check and the
  explanation says so.

### 2.2 Payment check: fraud model + warning rules

- **Fraud model** (`safepay/fraud/`). Label: payment made by a victim of fraud (scam or account
  takeover). Features from the paying account's earlier **successful** debits, excluding system
  entries: `amount, hr, vs_usual, vs_max, new_payee, gap (seconds), n_1h, n_24h, amt_1h`. Missing
  history is NaN, which HistGradientBoosting accepts.
- **Fraud bands by rank** over all 12,079,884 scored debits (`fraud_v3.csv` holds the top 1,000,000):
  medium = the score at rank 603,994 (top 5%, `0.012199`), high = the score at rank 120,799 (top 1%,
  `0.032726`).
- **Warning rules** (`safepay/coercion/rules.py`), unchanged: weighted indicators with evidence and a
  research source note. Severe signs: screen sharing, a remote-access app this week, the
  digital-arrest pattern, checklist items, admitting guidance during a call with an unknown number.
  Context signs (new payee, large amount, pasted UPI ID) count only with a pressure sign.
- **Combined band** = the higher of the rule band (`rule_score / RULE_SCORE_CAP[stage]` against
  `RULE_CUTOFFS[stage]`) and the fraud band. A severe sign forces high. An answer-vs-signal
  contradiction adds weight to the rules.
- The result keeps the key `coercion` in the API and database for compatibility; on screen it is
  "Does this payment look like a scam payment?" with Low / Some / Strong signs.
- **Risk level** (`safepay/risk_level.py`): a 0–100 display scale for the gauges, **not a
  percentage chance**. Below the medium cut-off maps to 0–10, medium to high to 10–40, high and above
  to 40–100. The payment level is the higher of the rule level and the fraud level (100 with a
  severe sign); the receiver level uses the mule cut-offs. Raw scores stay in the Inputs tab.
- **SHAP** `TreeExplainer` (log-odds) orders the fraud model's reasons; it never changes the score.

### 2.3 Where every input comes from

Every value sent to a model or rule is tagged with its source, and the tags are returned by
`/api/assess`. The app shows the person plain reasons only; a reason caused by a simulated device
signal is labelled "Simulated signal".

| Source tag | Inputs | Origin |
|---|---|---|
| `db_derived` | Payer profile, the fraud history features, `payee_is_new`, `payee_in_contacts`, 24h velocity, the payee's mule score | SQLite (fictional seed data, FIH26-linked payees) |
| `simulated_device_signal` | Call state, call duration, caller info, screen share, remote app, hesitation, typing, app switches, pasted VPA | Live capture measures what a browser can (time spent, typing pauses, leaving the tab, pasted UPI ID, time of day); call, screen share, remote app and savings signals are emulated in the Signal console |
| `user_answer` | `ans_*`, victim checklist | Pause screen |
| `user_entered` | Payee VPA, amount | Pay screen or scanned QR |

### 2.4 Fusion decision matrix (`fusion/engine.py`)

Rules are checked top to bottom and the first match wins. Afterwards, the split and trust
adjustments are applied. "Payment" is the payment check's band.

| # | Condition | Decision |
|---|---|---|
| R1 | Any severe warning sign | COOLING-OFF + SIMULATED HOLD |
| R2 | Payment `high` (any mule status) | HOLD |
| R3 | Mule `high` and payment ≥ `medium` | HOLD (WARN at the first pass, so the questions come first) |
| R4 | Strong contradiction and payment ≥ `medium` | HOLD |
| R5 | Payment `medium` | WARN + VERIFY |
| R6 | Mule `elevated`/`high` and payment `low` | WARN + VERIFY ("This account shows suspicious money movement") |
| R6b | New payee and amount ≥ 5× usual, payment `low` | WARN + VERIFY (unusual-payment check) |
| R7 | Otherwise | ALLOW |
| + | Splitting pattern detected | Raised to at least WARN + VERIFY |
| − | Trusted beneficiary or matching planned payment | Lowered by one level, **never** when a severe sign is present |
| L1 | Low value: amount below `LOW_VALUE_LIMIT_INR` (Rs 1,000, `config.py`) | ALLOW, no questions; still logged on `/monitor` as "Low value - allowed". A High-risk receiver gets a small warning banner only |

**L1 exceptions (normal check instead):** payments to the same payee or to new payees in the last
`LOW_VALUE_WINDOW_MIN` (60) minutes, this one included, add up to more than the limit; the payer is on a
(simulated) call or screen sharing is on; or a severe warning sign is present (for example a
remote-access app installed in the last 7 days). `/monitor` then shows why the normal check ran.
At or above the limit nothing changes.

### 2.5 Installable app, QR and live monitor

- **PWA.** `static/pwa/manifest.webmanifest` (name SafePay Shield, scope and start URL `/`,
  standalone, 192/512 and maskable icons drawn from the favicon shield by `scripts/make_app_icons.py`).
  The service worker is served from `/sw.js` with `Service-Worker-Allowed: /` and registered from
  `base.html` with scope `/`. It is network-first and never caches `/api/`, so a decision is always
  the server's.
- **QR.** `static/js/qr.js` reads `upi://pay?pa=&pn=&am=` with the browser's `BarcodeDetector` (camera
  or uploaded image). The **Scan QR** button beside the UPI ID field opens a scan screen inside the
  phone mockup and hands the UPI ID and amount to the existing flow. HTTPS is needed for the camera;
  a Cloudflare quick tunnel provides it for the phone.
- **Monitor.** `safepay/monitor.py` is called from `/api/assess` and `/api/payments/confirm` (inside
  try/except, so it can never break a payment). One entry per payment, keyed by its first
  assessment id, newest 200 kept in memory. The client is "phone" when the User-Agent is Android,
  iPhone or mobile, else "laptop". `/api/monitor` serves the list to `/monitor` (by URL only, not in
  the nav), which polls every 2 seconds.
- **Blind Test Lab (paused).** The nav item is hidden; `/api/lab/random` returns 503 until the lab is
  rebuilt on labelled held-out FIH26 rows. `/api/lab/what-if` runs on the FIH26 models.

### 2.6 Privacy

- Only derived indicators are stored, never raw call audio, screen content or contact lists.
- VPAs are masked in logs and on `/monitor` (`ra****@demobank`).
- Trusted-contact alerts are simulated, consent-gated and sent on HOLD only. The amount
  appears as a range only.
- A real SDK would need explicit consent under the DPDP Act, 2023.

## 3. Folder structure

```
safepay_sheild/
├── app.py  run_dev.py          # Flask app factory (loads both models once); dev server (PORT env)
├── config.py                   # every threshold, weight, path and cut-off, each with a comment
├── requirements.txt            # scikit-learn==1.6.1 pinned;  render.yaml (unchanged)
├── README.md  DATA_CARD.md
├── docs/                       # ARCHITECTURE.md (this file), DEMO_AND_JUDGE_QA.md
├── models/                     # mule_model.joblib, fraud_model.joblib (not in git)
├── data/fih26/                 # payee_directory.csv; demo CSVs, mule_v4.csv, fraud_v3.csv (not in git)
├── safepay/
│   ├── db.py  seed.py  validation.py  assess.py  ui_summary.py  scenarios.py  monitor.py
│   ├── risk_level.py  challenge.py (Lab, paused)
│   ├── mule/      loader.py  predictor.py
│   ├── fraud/     features.py  model.py
│   ├── coercion/  rules.py  answer_check.py  scoring.py
│   ├── behaviour/ profile.py  splitting.py
│   ├── fusion/    engine.py
│   ├── alerts/    trusted_contact.py
│   ├── i18n/      en.json  hi.json  mr.json
│   └── api/       assess payments payees metrics scenarios dashboard health lab ui ...
├── scripts/       build_payee_directory.py  make_test_qr.py  make_app_icons.py  run_scenarios.py
├── templates/     base pay dashboard evaluation settings lab monitor
├── static/        css/  js/ (pay, qr, monitor, sw, ...)  pwa/  qr/
├── reports/       fih26_eval.json, scenarios.json
└── tests/
```

## 4. Demo scenarios: design notes

| # | Note |
|---|---|
| 1 | **Ramesh, digital arrest.** The payee isn't linked to a scored account, so the receiver isn't checked. A mule-only system has nothing to flag and would ALLOW. SafePay Shield returns HOLD from the payer side alone: a severe digital-arrest pattern, plus the contradiction between "no one is guiding me" and a 2-hour video call with an unknown number. |
| 5 | **Romance scam.** Expected WARN or HOLD: the fraud model sees a large first payment to a new person late at night as high risk. |
| 10 | **Genuine payer, mule account.** Rs 4,000, so that the receiver check alone raises the WARN. |
| 12 | **Payee not checked.** An everyday, low-pressure payment to an unchecked payee: **ALLOW**, with the reason stated. This proves `insufficient_history` doesn't cause friction by itself. |
