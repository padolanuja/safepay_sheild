"""Build data/fih26/payee_directory.csv:  python scripts/build_payee_directory.py

Maps made-up UPI IDs to FIH26 demo accounts (D5 Lite sample) and copies in what the app needs:
    mule_score   from mule_v4.csv (the current mule model's own scores)
    reason cols  quick_out, night_share, age_days, senders, receivers from demo_payees.csv
                 (an older export: used only to word approximate reasons, never to score).
                 Empty for the MEDIUM accounts, which come from mule_v4.csv alone.

It also checks the rank cut-offs in config.py against the score files and stops if they differ.
The output is small and tracked in git, so the app runs without the large score files.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import config  # noqa: E402

# (upi id, display name, P2P/P2M, account id, demo role). Every UPI ID here is made up.
DIRECTORY = [
    # HIGH: the 10 high-scoring accounts in demo_payees.csv
    ("alpha.growth.desk@demoupi", "Alpha Growth Desk", "P2P", "ACCT_H74TPHHWHH", "mule_high_a"),
    ("phone.resale.hub@demoupi", "Phone Resale Hub", "P2P", "ACCT_DG0A8K6T6C", "mule_high_b"),
    ("crypto.double.returns@demoupi", "Crypto Double Returns", "P2P", "ACCT_RQZ8X75KTV", "mule_high"),
    ("parcel.customs.fee@demoupi", "Parcel Customs Fee", "P2P", "ACCT_74X629B0WQ", "mule_high"),
    ("lucky.draw.prize@demoupi", "Lucky Draw Prize", "P2P", "ACCT_K45EZWN553", "mule_high"),
    ("easy.loan.desk@demoupi", "Easy Loan Desk", "P2P", "ACCT_HVNE4N98ZW", "mule_high"),
    ("work.from.home.pay@demoupi", "Work From Home Pay", "P2P", "ACCT_9G1AN64FC4", "mule_high"),
    ("refund.helpdesk@demoupi", "Refund Helpdesk", "P2P", "ACCT_NTAHHG7T7F", "mule_high"),
    ("gift.card.trader@demoupi", "Gift Card Trader", "P2P", "ACCT_S99EQ9PYSE", "mule_high"),
    ("share.tips.vip@demoupi", "Share Tips VIP", "P2P", "ACCT_SHAB35SX7V", "mule_high"),
    # MEDIUM: picked from mule_v4.csv between the 95th and 99th percentile (score only)
    ("daniel.m.uk@demoupi", "Daniel M", "P2P", "ACCT_EK8Y88KYPA", "mule_medium"),
    ("mehta.enterprises@demoupi", "Mehta Enterprises", "P2P", "ACCT_6DZYG53NFB", "mule_medium"),
    ("sunil.mobiles@demomerchant", "Sunil Mobiles", "P2M", "ACCT_EVGERCQRNA", "mule_medium"),
    # LOW: the 10 low-scoring accounts in demo_payees.csv
    ("lata.deshmukh@demobank", "Lata Deshmukh (mother)", "P2P", "ACCT_7B3E2VJJF1", "clean_p2p_family"),
    ("suresh.landlord@demobank", "Suresh Pillai (landlord)", "P2P", "ACCT_VQH6WRXQ05", "clean_p2p_rent"),
    ("nikhil.kulkarni@demobank", "Nikhil Kulkarni (nephew)", "P2P", "ACCT_73ZC9A0SFN", "clean_p2p_misc"),
    ("citycare.hospital@demomerchant", "City Care Hospital", "P2M", "ACCT_390BFEAQHJ", "clean_merchant_a"),
    ("freshmart.grocery@demomerchant", "Fresh Mart Grocery", "P2M", "ACCT_4561G87YYD", "clean_merchant_b"),
    ("milk.dairy@demomerchant", "Gokul Dairy", "P2M", "ACCT_5WC0AMYERR", "clean"),
    ("power.bill@demomerchant", "State Power Bill", "P2M", "ACCT_CNSSNV3PNB", "clean"),
    ("medplus.pharma@demomerchant", "MedPlus Pharmacy", "P2M", "ACCT_PMD3T9QWPK", "clean"),
    ("metro.card@demomerchant", "Metro Card Recharge", "P2M", "ACCT_5MCH8B7968", "clean"),
    ("cafe.brew@demomerchant", "Brew Cafe", "P2M", "ACCT_G8ES85KQNG", "clean"),
]
REASON_COLS = ["quick_out", "night_share", "age_days", "senders", "receivers"]


def check_cutoffs(mule: pd.Series, fraud: pd.Series) -> None:
    got = {
        "MULE_MEDIUM": float(mule.quantile(0.95)), "MULE_HIGH": float(mule.quantile(0.99)),
        "FRAUD_MEDIUM": float(fraud.iloc[config.FRAUD_RANK_MEDIUM - 1]),
        "FRAUD_HIGH": float(fraud.iloc[config.FRAUD_RANK_HIGH - 1]),
    }
    for k, v in got.items():
        if abs(getattr(config, k) - v) > 1e-12:
            raise SystemExit(f"config.{k} = {getattr(config, k)} but the score file gives {v}")
        print(f"  {k:<13} {v:.6f}  ok")


def main() -> None:
    mule = pd.read_csv(config.MULE_SCORES_CSV).set_index("account_id")["score"]
    fraud = pd.read_csv(config.FRAUD_SCORES_CSV)["score"].sort_values(ascending=False).reset_index(drop=True)
    check_cutoffs(mule, fraud)
    demo = pd.read_csv(config.DEMO_PAYEES_CSV).set_index("account_id")

    rows = []
    for vpa, name, ptype, acct, role in DIRECTORY:
        if acct not in mule.index:
            raise SystemExit(f"{acct} is not in {config.MULE_SCORES_CSV.name}")
        r = {"vpa": vpa, "display_name": name, "payee_type": ptype, "account_id": acct, "demo_role": role,
             "mule_score": float(mule[acct])}
        for c in REASON_COLS:
            r[c] = demo.at[acct, c] if acct in demo.index else None
        rows.append(r)
    out = pd.DataFrame(rows)
    out["level"] = pd.cut(out.mule_score, [-1, config.MULE_MEDIUM, config.MULE_HIGH, 2],
                          labels=["low", "medium", "high"], right=False)
    expect = out.demo_role.map(lambda r: "high" if r.startswith("mule_high") else
                               "medium" if r == "mule_medium" else "low")
    bad = out[out.level.astype(str) != expect]
    if len(bad):
        raise SystemExit(f"accounts not at their intended level:\n{bad}")
    out.drop(columns="level").to_csv(config.PAYEE_DIRECTORY_CSV, index=False)
    print(f"wrote {config.PAYEE_DIRECTORY_CSV} ({len(out)} payees)")
    print(out.groupby("level", observed=True).size().to_string())


if __name__ == "__main__":
    main()
