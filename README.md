# SafePay Shield

Detects **coerced UPI payments**: payments the real account holder makes because a scammer is
pressuring or coaching them. It combines a receiver-side **mule model** with a payer-side **fraud
model** and hand-written warning rules. Built for the FinTech Innovation Hackathon 2026 (FIH26).

> ⚠️ **Simulation only.** It never connects to real UPI, NPCI or bank systems. No money moves, holds
> are always simulated, every payer is fictional and every UPI ID is made up. Model results on
> synthetic data (FIH26, D5 Lite) show **feasibility, not real-world accuracy**.

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the design, [DATA_CARD.md](DATA_CARD.md) for
the data, and [docs/DEMO_AND_JUDGE_QA.md](docs/DEMO_AND_JUDGE_QA.md) for the demo script.

## Setup (Windows PowerShell)

The model and data files are **not in git** (large; supplied separately). Put them here first:

| File | Location |
|---|---|
| `mule_model.joblib`, `fraud_model.joblib` | `models/` |
| `mule_v4.csv`, `fraud_v3.csv`, `demo_payees.csv`, `demo_payments.csv` | `data/fih26/` |

```powershell
python -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt
.\.venv\Scripts\python -m safepay.seed                 # fictional demo DB (re-run before a demo)
.\.venv\Scripts\python scripts\run_scenarios.py        # 13 demo scenarios vs expected decisions
.\.venv\Scripts\python -m pytest -q
$env:PORT = "5080"; .\.venv\Scripts\python run_dev.py  # http://localhost:5080
```

Optional, run once (outputs are committed): `scripts\build_payee_directory.py` (needs
`mule_v4.csv`), `scripts\make_test_qr.py` (needs `segno`), `scripts\make_app_icons.py`.

`scikit-learn` is pinned to **1.6.1**, the version both FIH26 models were saved with. The loader
refuses a model that raises a version warning, or whose feature list doesn't match `config.py`.

**Time of day matters.** The fraud model learned that late-night payments are riskier. Between
**09:00 and 21:59** the demo examples behave as described; from 22:00 to 08:59 medium-risk payments
are paused straight away.

## Models and cut-offs

| Check | Model | Score | Medium (WARN) | High (HOLD) |
|---|---|---|---|---|
| Receiver: mule risk | `mule_model.joblib` (19 features) | Looked up from `mule_v4.csv` for the payee's linked FIH26 account | 0.015523 (95th percentile) | 0.029169 (99th percentile) |
| Payment: scam-payment risk | `fraud_model.joblib` (9 features) | Scored live from the payer's earlier debits | 0.012199 (rank 603,994 of `fraud_v3.csv`, top 5%) | 0.032726 (rank 120,799, top 1%) |

- **Fraud features**, from the paying account's earlier **successful** debits (system entries
  excluded): `amount`, `hr`, `vs_usual`, `vs_max`, `new_payee`, `gap` (seconds since the previous
  debit), `n_1h`, `n_24h`, `amt_1h`. With no history they are missing (NaN), which the model accepts.
- **Warning rules** ([safepay/coercion/rules.py](safepay/coercion/rules.py)) are kept: calls, screen
  sharing, remote-access apps, hesitation, the pause questions and answer-vs-signal contradictions.
  The payment band is the higher of the rule band and the fraud band; a severe sign forces high.
- **Receiver reasons** come from the demo CSV (`quick_out`, `night_share`, `age_days`, `senders`,
  `receivers`) and are shown only when present and high. They are approximate. Three medium payees
  were picked from `mule_v4.csv` by score alone; their reasons read "not available". A UPI ID not
  linked to a scored account is **not checked**, and the explanation says so.
- **Risk level (0–100).** The gauges show a display scale, **not a percentage chance**: below the
  medium cut-off maps to 0–10, medium to high maps to 10–40, high and above maps to 40–100. The raw
  model scores and their cut-offs are in the **Inputs** tab.

## Model performance (`/evaluation`)

Our own tests on FIH26 synthetic data (D5 Lite). Average precision, next to random guessing:

| Model | Test | Average precision | Random |
|---|---|---|---|
| Mule | Cross-validation | 0.117 | 0.0066 |
| Mule | Later period, newly flagged accounts | 0.179 | 0.0028 |
| Mule | Before flagging only | 0.015 | 0.0013 |
| Fraud | Later period, estimated from a sample | 0.016 | 0.00023 |

## Screens

- **Pay (Payment console)**: the simulated UPI phone, the **Signal console** (live capture,
  emulated device events, manual override, guided scenarios) and the **Risk analysis** panel
  (Explanation, What-if, Inputs & sources). **Scan QR** sits beside the UPI ID field.
- **Dashboard**, **Evaluation** and **Settings** as before.
- **Blind Test Lab** is **paused**: its nav item is hidden and `/api/lab/random` returns 503 until it
  is rebuilt on labelled held-out FIH26 rows. The page and code stay in place.
- **Live monitor** (`/monitor`, by URL only): every payment the server checks.

## Scan QR

Reads a standard UPI QR (`upi://pay?pa=…&pn=…&am=…`) with the camera or an uploaded image and fills
in the UPI ID and amount. Decoding uses the browser's `BarcodeDetector`, which **Android Chrome**
has; it needs HTTPS (or localhost). Browsers without it say so and offer manual entry.

| File | Payee | Amount | Expected (09:00–21:59) |
|---|---|---|---|
| [static/qr/qr_low_risk.png](static/qr/qr_low_risk.png) | freshmart.grocery@demomerchant | Rs 640 | Allowed |
| [static/qr/qr_high_risk.png](static/qr/qr_high_risk.png) | parcel.customs.fee@demoupi | Rs 35,000 | Questions first, then paused |

## Install on an Android phone (PWA) over HTTPS

The app is installable as **SafePay Shield**: `static/pwa/manifest.webmanifest` (scope `/`,
standalone, 192/512 and maskable icons) and a service worker at `/sw.js` (network-first; `/api/` is
never cached, so every decision is the server's). The phone needs HTTPS to install the app and use
the camera. A Cloudflare quick tunnel provides it:

```powershell
cloudflared tunnel --url http://localhost:5080
```

Open the printed `https://….trycloudflare.com` address in Android Chrome, then ⋮ → **Add to Home
screen** (or **Install app**). The address changes each time, and **anyone with it can open the
app while the tunnel runs**: stop it with Ctrl + C afterwards.

**Phone mode.** On a phone browser (Android or iPhone user agent) or in the installed app, the Pay
page shows only the DemoPay UPI screen, full screen, with the "Simulated — no real money moved"
label at the bottom; payer, language and theme are in the ☰ menu. The sidebar, header, phone frame,
Signal console and Risk analysis panel are hidden there. Desktop browsers are unchanged. Add
`?view=phone` or `?view=desktop` to force either view.

## Laptop live output

Every payment checked by the server (phone or laptop) is printed in the server's terminal (payer,
payee with masked UPI ID, amount, receiver risk, payment risk, action, answers, outcome) and listed
on <http://localhost:5080/monitor>, which refreshes every 2 seconds. It keeps the newest 200 in
memory only. Each entry says whether it came from a **phone** or a **laptop** browser, and lists the
simulated **device signals** sent with it (call type, caller, call length, screen sharing, …).

## Laptop remote: ring the phone (`/remote`)

In phone view the Signal console is hidden, so the laptop drives it: open `/remote` (by URL only) to
ring the phone (unknown / international / saved contact, voice or video), set the call-clock speed,
end the call, and turn on screen sharing, a remote-access app, a broken FD or "payee in contacts".
The phone checks for commands every 1.5 s and uses the existing incoming-call screen and call clock;
the green call pill shows during the call. Every signal reaches the engine as a simulated signal.

When `SAFEPAY_MONITOR_KEY` is set (on Render), `/monitor` and `/remote` open only as
`/monitor?key=…` and `/remote?key=…`, and only the key holder can send commands to the phone.

## Deploy to Render (permanent HTTPS link)

`render.yaml` deploys the `feature/fih26-qr-pwa-monitor` branch: one gunicorn worker (so `/monitor`
and `/remote` see every phone), the demo database seeded at build time from fictional data only.

- **Models (not in git).** Run `.\.venv\Scripts\python scripts\make_render_secrets.py`. It writes
  `render_secrets\fih26_models.txt` (about 220 KB, git-ignored): both `.joblib` files compressed and
  base64-encoded, each with its SHA-256. In Render: the service → Environment → **Secret Files** →
  file name `fih26_models.txt`, paste the contents. At start-up `safepay/model_files.py` restores the
  models and refuses any whose fingerprint doesn't match `config.MODEL_SHA256`. Render allows 1 MB of
  secret files per service.
- **Monitor key.** Environment → `SAFEPAY_MONITOR_KEY` = a long random value (never in git).
- `payee_directory.csv` and the cut-offs are in git; `mule_v4.csv`, `fraud_v3.csv` and the demo CSVs
  are not needed by the running app and are not uploaded.
- Free plan: the service sleeps after 15 minutes without visits (the keep-alive pinger helps); a
  restart or redeploy resets the demo data and empties `/monitor`.

## Android app (APK)

Made from the Render link with PWABuilder (Trusted Web Activity): name SafePay Shield, the shield
icon, full screen. The app opens without a browser bar only when
`/.well-known/assetlinks.json` (from `static/well-known/assetlinks.json`) lists the app's package
name and the SHA-256 fingerprint of its signing key. Keep the signing key safe and out of git.

## Languages and privacy

Every label is in `safepay/i18n/{en,hi,mr}.json`. **The Hindi and Marathi text was machine-written
and should be reviewed by a native speaker.** Only fictional demo users; no UPI PINs, OTPs,
passwords, call audio, screen content or contact lists are stored; UPI IDs are masked in logs and
on `/monitor`. A real SDK would need consent under the DPDP Act, 2023.

## Limitations

1. Synthetic data: results show feasibility, not real-world accuracy.
2. Mule scores are looked up from `mule_v4.csv`, not recomputed; receiver reasons are approximate.
3. A browser can't read calls, screen sharing or installed apps: those signals are emulated and
   labelled as such.
4. The fraud model treats late-night payments as riskier, so results depend on the time of day.
5. QR decoding needs `BarcodeDetector` (Android Chrome over HTTPS).
6. The Render deployment needs the model files, which are not in git.
