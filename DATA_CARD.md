# SafePay Shield: Data card (FIH26)

> ⚠️ All data here is **synthetic** (FIH26, D5 Lite sample). It is not real transaction data. Model
> results on it show the design is feasible; they are not real-world performance. Every UPI ID in the
> app is made up, and every payer is fictional.

## What is used

| File | What it is | How the app uses it |
|---|---|---|
| `models/mule_model.joblib` | Dict `{"model", "features"}`: a HistGradientBoosting classifier over 19 account features. Label: mule account. scikit-learn 1.6.1. | Loaded and checked at start-up (feature list, version). Scores come from `mule_v4.csv`. |
| `models/fraud_model.joblib` | Dict `{"model", "features"}`: a HistGradientBoosting classifier over 9 payment features. Label: **payment made by a victim of fraud (scam or account takeover)**. scikit-learn 1.6.1. | Scores every payment live, from the paying account's earlier debits. |
| `data/fih26/mule_v4.csv` | Mule score for every scored account. | Mule cut-offs (95th and 99th percentiles) and each demo payee's score. Not in git (6 MB). |
| `data/fih26/fraud_v3.csv` | The top 1,000,000 of 12,079,884 scored debits, by fraud score. | Fraud cut-offs: the scores at rank 603,994 (overall top 5%) and rank 120,799 (overall top 1%). Not in git (39 MB). |
| `data/fih26/demo_payees.csv` | 20 demo accounts with `quick_out`, `night_share`, `age_days`, `senders`, `receivers`. | Approximate receiver reasons only. Its `mule_score` column is an older export and is **not** used. |
| `data/fih26/demo_payments.csv` | 20 demo debits with the 9 fraud features. | Reference only. Its `fraud_score` column is an older export and is not used. |
| `data/fih26/payee_directory.csv` | 23 made-up UPI IDs, each linked to one FIH26 account. | The payees in the demo database. Built by `scripts/build_payee_directory.py`. |

## Cut-offs

| Model | Medium (WARN level) | High (HOLD level) | Source |
|---|---|---|---|
| Mule | 0.015523 (95th percentile, top 5%) | 0.029169 (99th percentile, top 1%) | `mule_v4.csv` |
| Fraud | 0.012199 (rank 603,994 of 12,079,884, top 5%) | 0.032726 (rank 120,799, top 1%) | `fraud_v3.csv`, sorted high to low |

The values are in `config.py`. `scripts/build_payee_directory.py` and the tests re-check them
against the files when the files are present.

## Payee directory

| Level | Count | How they were chosen |
|---|---|---|
| High | 10 | Demo accounts whose `mule_v4.csv` score is in the top 1%. |
| Medium | 3 | Picked from `mule_v4.csv` in the top 5% but not the top 1% (score only; reasons "not available"). |
| Low | 10 | Demo accounts below the top 5%: family, landlord, shops, bills. |

Receiver reasons (`MULE_REASON_RULES` in `config.py`) are shown only if the value is present and
high: `quick_out` ≥ 0.40, `senders` ≥ 10, `receivers` ≥ 15, `age_days` ≤ 180, `night_share` ≥ 0.30.
Because the demo CSV comes from an older export, these reasons are approximate.

## Fraud features (computed in the app)

From the paying account's earlier **successful** debits, excluding system entries
(`safepay/fraud/features.py`): `amount`, `hr` (hour), `vs_usual` (amount ÷ average earlier debit),
`vs_max` (amount ÷ largest earlier debit), `new_payee` (first debit to this payee), `gap` (seconds
since the previous debit), `n_1h` and `n_24h` (other debits in the past 1 h / 24 h) and `amt_1h`
(total of other debits in the past 1 h). With no earlier debits, the history features are missing
(NaN), which the model accepts.

## Our test results

Our own tests on FIH26 synthetic data (D5 Lite). Average precision, next to random guessing (the
share of positive cases):

| Model | Test | Average precision | Random |
|---|---|---|---|
| Mule | Cross-validation | 0.117 | 0.0066 |
| Mule | Later period, newly flagged accounts | 0.179 | 0.0028 |
| Mule | Before flagging only | 0.015 | 0.0013 |
| Fraud | Later period, estimated from a sample | 0.016 | 0.00023 |

## Research behind the warning rules

The hand-written warning rules (`safepay/coercion/rules.py`) catch what a payment model can't see.
Each rule carries a source note that points here.

| Signal | Evidence | How the rules use it |
|---|---|---|
| On a call, caller unknown, call length | About 1 in 4 APP scams involve a live call; active-call detection raised in-progress APP detection by 120% in UK bank trials (LexisNexis). Telco "scam signal" from live calls (FICO + JT). | A call with an unknown number is a pressure sign. A video call of 60 minutes or more with an unknown number is the digital-arrest pattern (severe). |
| Hesitation, segmented typing, time on the payment, app switching | Coaching shows up as segmented typing, dead time and hesitation (BioCatch, Transmit Security, Ping Identity). Manipulated users type at unusual speeds and hesitate more (ITM Conf. 2026). | Pressure signs. |
| Screen sharing, remote-access app installed this week | Remote-access tools and screen overlays are coercion signs (LexisNexis ThreatMetrix, industry analyses). | Severe: always paused. |
| New payee, amount far above usual | Coached victims send money to a new payee (Mastercard/NuData). Manipulated payments look legitimate from the transaction side (BioCatch, OneSpan). | Context only: counted only when a pressure sign is also present. |
| Savings or FD broken this week, repeated payments | Digital arrest victims are pushed to liquidate savings over repeated transfers (I4C/MHA case reporting). | Pressure sign; splitting and escalation raise the decision to at least WARN. |
| Answers to the pause questions | Victims are coached to lie when the bank intervenes (scam-warning practice). Only a minority admit someone is guiding them. | Answers can raise the risk, never lower it. Contradictions between answers and signals raise it. |
| Scam mix, ages, amounts | India: digital arrest cases rose to 1,23,672 in 2024 (₹1,918 cr) and fell to 17,264 in 2025 (I4C via ThePrint). Seniors are prime targets. Investment scams lead losses (UK Finance; I4C). | Shapes the demo scenarios. |

## Limitations

1. Synthetic data: results show feasibility, not real-world accuracy.
2. Mule scores are looked up from `mule_v4.csv`, not recomputed; the receiver reasons are approximate.
3. The fraud model sees only the payment and the account's own history. Call, screen-sharing and
   other device signals are **simulated** in this prototype; a real SDK needs consent under the
   DPDP Act, 2023.
4. The fraud model treats late-night payments as riskier, so demo results depend on the time of day.

## Sources
- LexisNexis Risk Solutions: active call detection and APP fraud (via The Scotsman); ThreatMetrix scam signals
- FICO and JT telco scam signal (Finextra)
- BioCatch: vishing and coaching detection; Transmit Security and Ping Identity behavioural-biometrics glossaries
- Yuvaraja P. & Sathyanarayanan R., "Social Engineering Detection Using Behavioral Data and Form-Usage Patterns," ITM Web of Conferences, 2026, doi:10.1051/itmconf/20268502001
- Mastercard (NuData): behavioural biometrics against coached social-engineering scams
- I4C/MHA digital arrest statistics (ThePrint, 2026); UK Finance Annual Fraud Reports 2024–2026
