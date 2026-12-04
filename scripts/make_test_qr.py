"""Make the two test UPI QR codes:  python scripts/make_test_qr.py

    static/qr/qr_low_risk.png   Fresh Mart Grocery, Rs 640   low-risk receiver, an everyday amount -> allowed
    static/qr/qr_high_risk.png  Parcel Customs Fee, Rs 35,000 high-risk receiver (top 1% mule score) ->
                                questions first, then paused

Both UPI IDs are made up and mapped to FIH26 demo accounts (data/fih26/payee_directory.csv). The codes
use the standard UPI format (upi://pay?pa=...&pn=...&am=...&cu=INR), so a real UPI app would read them
too; the IDs don't exist, so nothing could ever be paid. Each image has a label under the code.
Needs: pip install segno (Pillow is already installed with matplotlib).
"""
from __future__ import annotations

import io
from pathlib import Path
from urllib.parse import quote

import segno
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "static" / "qr"
CODES = [
    ("qr_low_risk.png", "freshmart.grocery@demomerchant", "Fresh Mart Grocery", 640, "LOW-RISK TEST QR", (21, 128, 61)),
    ("qr_high_risk.png", "parcel.customs.fee@demoupi", "Parcel Customs Fee", 35000, "HIGH-RISK TEST QR", (192, 57, 43)),
]


def font(size: int, bold: bool = False):
    for name in (("arialbd.ttf", "DejaVuSans-Bold.ttf") if bold else ("arial.ttf", "DejaVuSans.ttf")):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def make(fname, vpa, name, amount, label, colour) -> str:
    uri = f"upi://pay?pa={vpa}&pn={quote(name)}&am={amount}&cu=INR"
    buf = io.BytesIO()
    segno.make(uri, error="m").save(buf, kind="png", scale=12, border=4)
    qr = Image.open(buf).convert("RGB")
    w = qr.width
    card = Image.new("RGB", (w, w + 150), "white")
    card.paste(qr, (0, 0))
    d = ImageDraw.Draw(card)
    lines = [(label, font(34, True), colour), (f"{name}  ·  Rs {amount:,}", font(28), (17, 24, 39)),
             (f"{vpa}  ·  SafePay Shield demo", font(19), (107, 114, 128))]
    y = w - 6
    for text, f, c in lines:
        tw = d.textlength(text, font=f)
        d.text(((w - tw) / 2, y), text, font=f, fill=c)
        y += 46
    OUT.mkdir(parents=True, exist_ok=True)
    card.save(OUT / fname)
    return uri


if __name__ == "__main__":
    for c in CODES:
        print(f"{c[0]:<18} {make(*c)}")
