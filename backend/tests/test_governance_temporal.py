"""Bounded temporal-envelope regressions (H3-II; NT-01..05 + 2 positive)."""

from __future__ import annotations

import pytest

from governance import temporal


def test_envelope_positive_fields():
    env = temporal.envelope(
        event_utc=100.0, uncertainty_s=0.5, precision_ms=1.0
    )
    assert env["event_utc"] == 100.0
    assert env["observed_utc"] == env["published_utc"]
    assert env["uncertainty_s"] == 0.5
    assert env["uncertainty_overflow"] is False
    assert env["precision_ms"] == 1.0
    assert env["clock_domain"] == "system"


def test_nt01_unknown_event_time_is_null():
    env = temporal.envelope(event_utc=None, declared_utc=42.0)
    assert env["event_utc"] is None
    assert env["declared_utc"] == 42.0
    assert env["observed_utc"] is not None


def test_nt02_overflow_uncertainty_preserved_not_clamped():
    big = temporal.UNCERTAINTY_CEILING_S + 1.0
    env = temporal.envelope(uncertainty_s=big)
    assert env["uncertainty_s"] == big
    assert env["uncertainty_overflow"] is True


def test_nt03_invalid_uncertainty_refused():
    for bad in (-1.0, float("nan"), float("inf"), "0.5", True):
        with pytest.raises(temporal.TemporalError):
            temporal.envelope(uncertainty_s=bad)


def test_nt04_cross_domain_not_comparable():
    a = temporal.envelope(uncertainty_s=0.1, clock_domain="system")
    b = temporal.envelope(uncertainty_s=0.1, clock_domain="monotonic")
    assert temporal.comparable(a, b) is False


def test_nt05_comparison_requires_known_nonoverflow_uncertainty():
    a = temporal.envelope(uncertainty_s=0.1)
    b = temporal.envelope(uncertainty_s=0.2)
    assert temporal.comparable(a, b) is True
    unknown = temporal.envelope()
    assert temporal.comparable(a, unknown) is False
    overflow = temporal.envelope(
        uncertainty_s=temporal.UNCERTAINTY_CEILING_S + 1
    )
    assert temporal.comparable(a, overflow) is False


def test_envelope_invalid_domains_and_fields_refused():
    with pytest.raises(temporal.TemporalError):
        temporal.envelope(clock_domain="bogus")
    with pytest.raises(temporal.TemporalError):
        temporal.envelope(event_utc="now")
    with pytest.raises(temporal.TemporalError):
        temporal.envelope(precision_ms=-1)
