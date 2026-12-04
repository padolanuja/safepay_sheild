# Demo script and answers for judges

## The critique we are answering

> "This flow is too simple. Judges see a simulated phone, preset values and a dropdown of
> scenarios. It looks like we fed in values that give the answer we wanted."

That was a fair reading of the old demo: the scenario dropdown even printed the expected
decision next to each scenario. The engine behind it is real (the FIH26 mule and fraud models,
hand-written warning rules and a fusion matrix), and the demo now lets judges see that.

The demo has **three independent ways to show the results aren't scripted**, plus two live extras.

| # | What the judge sees | Why it can't be scripted |
|---|---|---|
| 1 | **Live capture** on the Pay screen | Behaviour signals are *measured* from how the judge types: pauses, bursts, paste, tab switches, clock. We don't know them in advance. |
| 2 | **What-if** tab | The real pipeline (fraud model + rules + fusion) re-runs with one signal removed at a time. A lookup table can't answer "what if the caller were a saved contact?" |
| 3 | **Inputs & sources** tab | Every value with its source, plus the raw mule score, fraud score and warning-rule score next to their cut-offs. |
| 4 | **Scan QR** on a real Android phone | The judge scans a printed QR; the phone and the laptop `/monitor` show the same server decision. |
| 5 | **/monitor** on the laptop | Every check, answer and outcome appears as it happens, from any device. |

The **Blind Test Lab is paused** (nav item hidden) until it is rebuilt on labelled held-out FIH26
rows; the old held-out rows came from the earlier synthetic coercion dataset, which is no longer used.

## 5-minute demo script (best between 09:00 and 21:59)

1. **Re-seed** (`python -m safepay.seed`), start the server and open `/monitor` on the laptop.
2. **Open the Pay screen (Live capture is on by default).** Say: *"Nothing here is preset. The
   left panel shows what the phone measures while you use it."*
3. **Ring the phone:** Device events → Unknown caller → **Ring phone** → Accept on the phone.
4. **Hand the keyboard to a judge.** Ask them to type any UPI ID (try `verify.desk.2291@demoupi`)
   and an amount. The **Event log** shows each measured event live.
5. **Pay.** The decision comes back. The gauges show a **risk level (0–100, not a percentage
   chance)**: below 10 is low, 10–40 medium, 40 and above high.
6. **Open What-if.** *"Each row is the same models re-run with one signal removed."* The amount
   sweep shows a continuous response.
7. **Open Inputs & sources.** Every value with its source, and the raw model scores with their
   rank cut-offs.
8. **Scan QR on the phone** (Android Chrome over the HTTPS tunnel): the low-risk QR is allowed, the
   high-risk QR asks the questions and then pauses. Point at `/monitor` as each one appears.

Guided scenarios are still there (Signal console → Guided scenarios) for a scripted story, but the
expected outcome is **hidden until the engine decides**.

## Likely questions and honest answers

**"Isn't the phone call fake?"**
Yes, in the browser. A web page can't read call state, screen sharing or installed apps, so
those are *emulated* and labelled everywhere. In a bank's Android SDK they come from
`TelephonyManager` (call state), `ContactsContract` (is the caller saved), `MediaProjection` /
display listeners (screen share) and `PackageManager.firstInstallTime` (remote-access apps
installed recently). Behaviour signals (typing, pauses, paste, app switches, time on screen, clock)
are *measured for real*, because a web page can see them.

**"Your models were trained on synthetic data."**
Yes, and we say so on every screen. Both models come from FIH26 synthetic data (D5 Lite). Our own
tests, as average precision next to random guessing: mule cross-validation 0.117 (random 0.0066),
mule later period on newly flagged accounts 0.179 (random 0.0028), mule before flagging only 0.015
(random 0.0013), fraud later period estimated from a sample 0.016 (random 0.00023). That shows the
approach is feasible, not real-world accuracy.

**"Is the risk level a probability?"**
No. It is a 0–100 display scale tied to the rank cut-offs (top 5% → 10, top 1% → 40). The raw
scores are in the Inputs tab.

**"Is the mule score computed live?"**
No. Each made-up UPI ID is linked to a FIH26 account, and its score is looked up from `mule_v4.csv`.
The model is loaded and its feature list checked at start-up. The fraud model is scored live from
the payer's earlier debits.

**"Why does the time of day change the result?"**
The fraud model learned that late-night payments are riskier (`hr` is one of its 9 features).

**"What-if says something counter-intuitive. Why?"**
That's the models' honest output, not a script. Tree models learn interactions, so a single
feature can push the "wrong" way in a particular context. It's also why the decision isn't the ML
score alone: severe rules (R1) and the fusion matrix sit on top.

## What changed (engineering summary)

- FIH26 models: `safepay/fraud/` (9 features from earlier debits, rank cut-offs from `fraud_v3.csv`)
  and `safepay/mule/` (scores from `mule_v4.csv`, rank cut-offs at the 95th/99th percentiles). The old
  coercion models, the old demo payees and their reports were removed.
- `safepay/risk_level.py`: the 0–100 display scale for the gauges (never a percentage).
- Scan QR (`static/js/qr.js`), installable PWA (`static/pwa/`, `/sw.js`), live monitor
  (`safepay/monitor.py`, `/monitor`, terminal log).
- Blind Test Lab paused: nav hidden, `/api/lab/random` returns 503; What-if runs on the FIH26 models.
- `tests/test_fih26_qr_pwa_monitor.py`: manifest, service worker, QR payees, risk level, monitor.
