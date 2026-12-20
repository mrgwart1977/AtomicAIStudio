"""Bounded temporal envelope helpers (REHP-1B-H3-II).

Every governed CI record carries an explicit temporal envelope rather
than an implicit bare timestamp. Unknown event times are recorded as
null, never guessed; declared uncertainty above the representation
ceiling is preserved exactly with an overflow marker instead of being
clamped. Cross-domain comparison (e.g. wall-clock vs monotonic) and
comparison against records lacking known uncertainty are refused by the
comparability predicate — an ordering claim without comparable clocks
is not made.
"""

from __future__ import annotations

import math
import time

CLOCK_DOMAINS = ("system", "monotonic", "external")
UNCERTAINTY_CEILING_S = 300.0


class TemporalError(Exception):
    """Invalid temporal envelope input; refuse rather than degrade."""


def _finite_number(value) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


def represent_uncertainty(value) -> dict:
    """Represent a declared uncertainty value. Values above the ceiling
    are preserved exactly and marked overflow; they are never clamped.
    None, negative, non-finite or non-numeric values are refused."""
    if value is None:
        return {"uncertainty_s": None, "uncertainty_overflow": False}
    if not _finite_number(value) or value < 0:
        raise TemporalError("invalid uncertainty_s")
    return {
        "uncertainty_s": float(value),
        "uncertainty_overflow": bool(value > UNCERTAINTY_CEILING_S),
    }


def envelope(
    event_utc=None,
    declared_utc=None,
    uncertainty_s=None,
    precision_ms=None,
    clock_domain: str = "system",
) -> dict:
    """Build a temporal envelope for a governed record.

    observed_utc and published_utc are machine-observed commit times taken
    at call time. event_utc may legitimately be None (unknown event time
    stays null). declared_utc passes through the caller's declared time
    when the event time itself is not directly observable.
    """
    if clock_domain not in CLOCK_DOMAINS:
        raise TemporalError(f"invalid clock_domain {clock_domain!r}")
    if event_utc is not None and not _finite_number(event_utc):
        raise TemporalError("invalid event_utc")
    if declared_utc is not None and not _finite_number(declared_utc):
        raise TemporalError("invalid declared_utc")
    if precision_ms is not None and (
        not _finite_number(precision_ms) or precision_ms < 0
    ):
        raise TemporalError("invalid precision_ms")
    unc = represent_uncertainty(uncertainty_s)
    now = time.time()
    return {
        "event_utc": event_utc,
        "observed_utc": now,
        "declared_utc": declared_utc,
        "published_utc": now,
        "uncertainty_s": unc["uncertainty_s"],
        "uncertainty_overflow": unc["uncertainty_overflow"],
        "precision_ms": precision_ms,
        "clock_domain": clock_domain,
    }


def comparable(a: dict, b: dict) -> bool:
    """True only when two envelopes may legitimately be ordered against
    each other: same clock domain, known (non-null) uncertainty on both
    sides and no uncertainty overflow on either side."""
    if a.get("clock_domain") != b.get("clock_domain"):
        return False
    if a.get("uncertainty_overflow") or b.get("uncertainty_overflow"):
        return False
    if a.get("uncertainty_s") is None or b.get("uncertainty_s") is None:
        return False
    return True
