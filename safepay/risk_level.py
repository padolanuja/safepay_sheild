"""Risk level: a 0-100 display scale for the gauges, the What-if tab and the dashboard.

The FIH26 models' cut-offs are small probabilities (about 0.012-0.033), so a 0-1 gauge would barely
move. Each score is mapped piecewise onto one common scale, with the cut-offs at fixed points:

    below Medium        ->  0 - 10
    Medium to High      -> 10 - 40
    High and above      -> 40 - 100   (a score of 1.0 is 100)

It is a ranking position, NOT a percentage chance: show it as "Risk level", never with a % sign.
The raw model scores stay in the response (and in the Inputs tab).
"""
from __future__ import annotations

MEDIUM_AT, HIGH_AT = 10.0, 40.0


def level(score: float | None, medium: float, high: float) -> float | None:
    if score is None:
        return None
    s = max(0.0, min(1.0, float(score)))
    if s < medium:
        v = MEDIUM_AT * s / medium
    elif s < high:
        v = MEDIUM_AT + (HIGH_AT - MEDIUM_AT) * (s - medium) / (high - medium)
    else:
        v = HIGH_AT + (100.0 - HIGH_AT) * ((s - high) / (1.0 - high) if high < 1 else 1.0)
    return round(v, 1)
