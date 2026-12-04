"""The paying account's history -> the 9 fraud-model features, in training order.

All values come from the account's EARLIER successful debits (user_transactions rows with a
completed status, before this payment). The demo database holds no system entries (charges,
reversals), so there is nothing else to exclude. Missing values are NaN, as in training
(for example vs_usual, vs_max and gap when there are no earlier debits).

    amount     this payment's amount (INR)
    hr         hour of the payment (0-23)
    vs_usual   amount / average of earlier debits
    vs_max     amount / largest earlier debit
    new_payee  1 if there is no earlier debit to this payee, else 0
    gap        SECONDS since the previous debit
    n_1h       number of other debits in the past 1 hour
    amt_1h     total of other debits in the past 1 hour
    n_24h      number of other debits in the past 24 hours
"""
from __future__ import annotations

from datetime import datetime, timedelta

import numpy as np
import pandas as pd

import config


def earlier_debits(conn, user_id: int, before: datetime) -> pd.DataFrame:
    df = pd.read_sql("SELECT payee_vpa, amount, ts FROM user_transactions WHERE user_id = ? AND ts < ? "
                     "AND status LIKE 'completed%' ORDER BY ts", conn,
                     params=(user_id, before.strftime("%Y-%m-%dT%H:%M:%S")))
    df["ts"] = pd.to_datetime(df["ts"], format="ISO8601")
    return df


def compute(debits: pd.DataFrame, payee_vpa: str, amount: float, now: datetime, hour: int) -> dict:
    n = len(debits)
    last_1h = debits[debits.ts >= now - timedelta(hours=1)]
    f = {
        "amount": float(amount),
        "hr": int(hour),
        "vs_usual": float(amount / debits.amount.mean()) if n else np.nan,
        "new_payee": int(not (debits.payee_vpa == payee_vpa).any()),
        "gap": float((now - debits.ts.max()).total_seconds()) if n else np.nan,
        "n_1h": int(len(last_1h)),
        "amt_1h": float(last_1h.amount.sum()),
        "n_24h": int((debits.ts >= now - timedelta(hours=24)).sum()),
        "vs_max": float(amount / debits.amount.max()) if n else np.nan,
    }
    return {k: f[k] for k in config.FRAUD_FEATURES}
