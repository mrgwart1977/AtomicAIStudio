"""REHP-1C-II TEI evaluator regressions (Tier-2, 32 nodes).

Pure deterministic temporal evaluation over synthetic representation-layer
records. Historical incidents are represented as synthetic fixtures only —
no replay of actual executions, no real evidence, no filesystem or clock
access. Fixture timestamps are arbitrary constants.
"""

from __future__ import annotations

import copy

import pytest

from governance import tei

_H = "utc_wall:hostA"
_H2 = "utc_wall:hostB"


def _wall(v, dom=_H, prov="machine_observed", prec="second", unc=None):
    return {"value": v, "domain": dom, "provenance": prov,
            "precision": prec, "uncertainty_seconds": unc}


def _mono(v, dom="monotonic:proc1", unc=None):
    return {"value": v, "domain": dom, "provenance": "machine_observed",
            "precision": "float_second", "uncertainty_seconds": unc}


def _label(text):
    return {"value": text, "domain": "declared_label",
            "provenance": "authoring_label", "precision": "label_text",
            "uncertainty_seconds": None}


def _missing(reason="not retained"):
    return {"value": None, "domain": "missing", "provenance": "unknown",
            "precision": "none", "uncertainty_seconds": None,
            "missing_reason": reason}


def _epoch(v):
    return {"value": v, "domain": "git_epoch", "provenance": "recorded",
            "precision": "epoch_second", "uncertainty_seconds": None}


def _ev(eid, kind="occurrence", time=None, **kw):
    e = {"schema": tei.EVENT_SCHEMA, "event_id": eid, "kind": kind,
         "time": time if time is not None else _wall("2026-12-05T22:00:00Z")}
    e.update(kw)
    return e


def _edge(etype, frm, to, note=None):
    e = {"schema": tei.EDGE_SCHEMA, "type": etype, "from": frm, "to": to}
    if note is not None:
        e["note"] = note
    return e


def _inp(events, edges=(), elev=(), eval_id="e1"):
    return {"schema": tei.INPUT_SCHEMA, "eval_id": eval_id,
            "events": list(events), "causal_edges": list(edges),
            "elevation_claims": list(elev)}


def _codes(result):
    return [f["code"] for f in result["findings"]]


def _dims(result):
    return result["dimensions"]


# ---------------------------------------------------------------------------
def test_t01_valid_same_domain_chronology():
    inp = _inp(
        [
            _ev("fin", "evidence_finalization", _wall("2026-12-05T22:00:00Z")),
            _ev("pub", "publication", _wall("2026-12-05T22:00:05Z")),
            _ev("ver", "verification", _wall("2026-12-05T22:00:10Z")),
        ],
        [_edge("requires_before", "fin", "pub"),
         _edge("requires_before", "pub", "ver")],
    )
    r = tei.evaluate(inp)
    assert _dims(r)["temporal_consistency"] == "CONSISTENT"
    assert _dims(r)["causal_consistency"] == "CONSISTENT"
    assert _dims(r)["evaluation_completeness"] == "COMPLETE"
    assert r["findings"] == []


def test_t02_distinct_timestamp_provenance():
    inp = _inp(
        [
            _ev("a", "occurrence",
                _wall("2026-12-05T22:00:00Z", prov="machine_observed")),
            _ev("b", "occurrence",
                _wall("2026-12-05T22:00:05Z", prov="asserted")),
            _ev("c", "occurrence",
                _wall("2026-12-05T22:00:09Z", prov="recorded")),
        ],
        [_edge("requires_before", "a", "b"),
         _edge("requires_before", "b", "c")],
    )
    r = tei.evaluate(inp)
    assert _dims(r)["temporal_consistency"] == "CONSISTENT"
    norm = tei.validate_input(inp)
    provs = [e["time"]["provenance"] for e in norm["events"]]
    assert provs == ["machine_observed", "asserted", "recorded"]


def test_t03_invalid_timestamp_syntax_refused():
    for bad in [
        "2026-13-05T22:00:00Z",           # invalid month
        "2026-12-05 22:00:00",            # missing T + no zone
        "2026-12-05T22:00:00",            # naive, no UTC marker
        "22:00:00Z",                      # not a timestamp
        "2026-12-05T25:00:00Z",           # invalid hour
        "not-a-time",
    ]:
        ev = _ev("e1", "occurrence",
                 {"value": bad, "domain": _H, "provenance": "machine_observed",
                  "precision": "second", "uncertainty_seconds": None})
        with pytest.raises(tei.TEIRejected):
            tei.evaluate(_inp([ev]))


def test_t04_unsupported_or_fabricated_precision():
    # Declared nanosecond precision with no fractional digits: fabricated.
    ev = _ev("e1", "occurrence",
             {"value": "2026-12-05T22:00:00Z", "domain": _H,
              "provenance": "machine_observed", "precision": "nanosecond",
              "uncertainty_seconds": None})
    with pytest.raises(tei.TEIRejected):
        tei.evaluate(_inp([ev]))
    # Declared second precision with sub-second digits: mismatched.
    ev = _ev("e1", "occurrence",
             {"value": "2026-12-05T22:00:00.123Z", "domain": _H,
              "provenance": "machine_observed", "precision": "second",
              "uncertainty_seconds": None})
    with pytest.raises(tei.TEIRejected):
        tei.evaluate(_inp([ev]))
    # Honest millisecond value is accepted.
    ev = _ev("e1", "occurrence",
             {"value": "2026-12-05T22:00:00.123Z", "domain": _H,
              "provenance": "machine_observed", "precision": "millisecond",
              "uncertainty_seconds": None})
    r = tei.evaluate(_inp([ev]))
    assert _dims(r)["temporal_consistency"] == "CONSISTENT"


def test_t05_forward_dated_label_detected():
    # Synthetic REHP-0 forward-dated-label precedent (h04).
    inp = _inp(
        [
            _ev("lbl", "evidence_authoring",
                _label("2027-01-01T00:00:00Z")),
            _ev("obs", "observation", _wall("2026-12-05T22:00:00Z")),
        ],
        [_edge("label_of", "lbl", "obs")],
    )
    r = tei.evaluate(inp)
    assert _dims(r)["temporal_consistency"] == "LABEL_INCONSISTENCY"
    assert "LABEL_INCONSISTENCY" in _codes(r)


def test_t06_backdated_label_detected():
    inp = _inp(
        [
            _ev("lbl", "evidence_authoring",
                _label("2020-01-01T00:00:00Z")),
            _ev("obs", "observation", _wall("2026-12-05T22:00:00Z")),
        ],
        [_edge("label_of", "lbl", "obs")],
    )
    r = tei.evaluate(inp)
    assert _dims(r)["temporal_consistency"] == "LABEL_INCONSISTENCY"


def test_t07_authoring_label_not_event_observation():
    # An authoring-label kind can never satisfy an observed-event
    # prerequisite (authorization §19).
    inp = _inp(
        [
            _ev("auth", "evidence_authoring", _wall("2026-12-05T21:00:00Z")),
            _ev("pub", "publication", _wall("2026-12-05T22:00:00Z")),
        ],
        [_edge("prerequisite_of", "auth", "pub")],
    )
    r = tei.evaluate(inp)
    assert "MISLABELED_KIND" in _codes(r)
    inp2 = _inp(
        [
            _ev("lbl", "occurrence", _label("2026-12-05T21:00:00Z")),
            _ev("pub", "publication", _wall("2026-12-05T22:00:00Z")),
        ],
        [_edge("requires_before", "lbl", "pub")],
    )
    r2 = tei.evaluate(inp2)
    assert "MISLABELED_KIND" in _codes(r2)


def test_t08_monotonic_duration_valid_and_negative():
    ok = _inp(
        [_ev("s", "execution_start", _mono(100.0)),
         _ev("e", "execution_end", _mono(143.5))],
        [_edge("requires_before", "s", "e")],
    )
    r = tei.evaluate(ok)
    assert _dims(r)["temporal_consistency"] == "CONSISTENT"
    bad = _inp(
        [_ev("s", "execution_start", _mono(200.0)),
         _ev("e", "execution_end", _mono(143.5))],
        [_edge("requires_before", "s", "e")],
    )
    r2 = tei.evaluate(bad)
    assert _dims(r2)["temporal_consistency"] == "NEGATIVE_ELAPSED"


def test_t09_cross_domain_monotonic_noncomparable():
    inp = _inp(
        [_ev("a", "occurrence", _mono(10.0, "monotonic:proc1")),
         _ev("b", "occurrence", _mono(5.0, "monotonic:proc2"))],
        [_edge("requires_before", "a", "b")],
    )
    r = tei.evaluate(inp)
    assert _dims(r)["temporal_consistency"] == "NONCOMPARABLE_CLOCK"
    assert _dims(r)["temporal_uncertainty"] == "PRESENT"


def test_t10_uncertain_skew_no_violation():
    # Synthetic h05: cross-machine wall clocks, skew inside declared
    # uncertainty — no violation, uncertainty preserved.
    inp = _inp(
        [_ev("a", "publication",
             _wall("2026-12-05T22:00:10Z", dom=_H, unc=30.0)),
         _ev("b", "verification",
             _wall("2026-12-05T22:00:05Z", dom=_H2, unc=30.0))],
        [_edge("requires_before", "a", "b")],
    )
    r = tei.evaluate(inp)
    assert _dims(r)["temporal_consistency"] == "UNCERTAIN_SKEW"
    assert "CAUSAL_VIOLATION" not in _codes(r)


def test_t11_equal_timestamps_independent_causal_order():
    inp = _inp(
        [_ev("a", "occurrence", _wall("2026-12-05T22:00:00Z")),
         _ev("b", "occurrence", _wall("2026-12-05T22:00:00Z"))],
        [_edge("requires_before", "a", "b")],
    )
    r = tei.evaluate(inp)
    # Equal timestamps cannot establish the required strict ordering.
    assert _dims(r)["temporal_consistency"] == "UNCERTAIN_SKEW"


def test_t12_missing_temporal_evidence_uncertain():
    inp = _inp(
        [_ev("a", "occurrence", _missing()),
         _ev("b", "occurrence", _wall("2026-12-05T22:00:00Z"))],
        [_edge("requires_before", "a", "b")],
    )
    r = tei.evaluate(inp)
    assert _dims(r)["temporal_consistency"] == "MISSING_TEMPORAL_EVIDENCE"
    assert _dims(r)["temporal_uncertainty"] == "PRESENT"
    assert "CAUSAL_VIOLATION" not in _codes(r)


def test_t13_invalid_event_associations():
    inp = _inp(
        [_ev("a", "occurrence", _wall("2026-12-05T22:00:00Z"))],
        [_edge("requires_before", "a", "ghost"),
         _edge("requires_before", "ghost2", "a")],
    )
    r = tei.evaluate(inp)
    assert _dims(r)["causal_consistency"] == "INVALID_REFERENCE"
    assert _codes(r).count("INVALID_REFERENCE") == 2


def test_t14_causal_cycle_detected():
    inp = _inp(
        [_ev("a", "occurrence", _wall("2026-12-05T22:00:00Z")),
         _ev("b", "occurrence", _wall("2026-12-05T22:00:01Z")),
         _ev("c", "occurrence", _wall("2026-12-05T22:00:02Z"))],
        [_edge("requires_before", "a", "b"),
         _edge("requires_before", "b", "c"),
         _edge("requires_before", "c", "a")],
    )
    r = tei.evaluate(inp)
    assert _dims(r)["causal_consistency"] == "CYCLE"
    assert _dims(r)["evaluation_completeness"] == "COMPLETE"


def test_t15_self_dependency_detected():
    inp = _inp(
        [_ev("a", "occurrence", _wall("2026-12-05T22:00:00Z"))],
        [_edge("requires_before", "a", "a")],
    )
    r = tei.evaluate(inp)
    assert _dims(r)["causal_consistency"] == "SELF_DEPENDENCY"


def test_t16_contradictory_causal_ordering():
    # Synthetic n24: verified receipt before its terminal event on the
    # same domain — a proven contradiction.
    inp = _inp(
        [_ev("term", "execution_end", _wall("2026-12-05T22:00:30Z")),
         _ev("rcpt", "verification", _wall("2026-12-05T22:00:10Z"))],
        [_edge("requires_before", "term", "rcpt")],
    )
    r = tei.evaluate(inp)
    assert _dims(r)["temporal_consistency"] == "CAUSAL_VIOLATION"
    assert _dims(r)["causal_consistency"] == "CONTRADICTORY"


def test_t17_independent_unordered_events_no_implied_order():
    inp = _inp(
        [_ev("a", "occurrence", _wall("2026-12-05T22:00:00Z")),
         _ev("b", "occurrence", _wall("2026-11-01T22:00:00Z", dom=_H2))],
    )
    r = tei.evaluate(inp)
    assert _dims(r)["temporal_consistency"] == "CONSISTENT"
    assert r["findings"] == []


def test_t18_cross_attempt_association_chronology():
    inp = _inp(
        [_ev("a2", "occurrence",
             _wall("2026-12-05T23:00:00Z"),
             ci={"run": 1, "attempt": 2, "job": "backend-312"}),
         _ev("a1", "occurrence",
             _wall("2026-12-05T22:00:00Z"),
             ci={"run": 1, "attempt": 1, "job": "backend-312"})],
        [_edge("attempt_successor", "a2", "a1")],
    )
    r = tei.evaluate(inp)
    assert _dims(r)["temporal_consistency"] == "CONSISTENT"
    # Attempt association that does not advance is an error.
    bad = _inp(
        [_ev("a2", "occurrence", _wall("2026-12-05T23:00:00Z"),
             ci={"run": 1, "attempt": 1, "job": "backend-312"}),
         _ev("a1", "occurrence", _wall("2026-12-05T22:00:00Z"),
             ci={"run": 1, "attempt": 1, "job": "backend-312"})],
        [_edge("attempt_successor", "a2", "a1")],
    )
    r2 = tei.evaluate(bad)
    assert "ATTEMPT_ASSOCIATION_ERROR" in _codes(r2)


def test_t19_inherited_result_misrepresentation():
    # Synthetic h10: inherited CI result must carry its source attempt.
    child = _ev("c1", "occurrence", _wall("2026-12-05T23:00:00Z"),
                ci={"run": 9, "attempt": 2, "job": "backend-314"},
                disposition="EXECUTED_SUCCESS")
    src = _ev("s1", "occurrence", _wall("2026-12-05T22:00:00Z"),
              ci={"run": 9, "attempt": 1, "job": "backend-314"})
    r = tei.evaluate(_inp([child, src],
                          [_edge("inherited_from", "c1", "s1")]))
    assert _dims(r)["causal_consistency"] == "MISREPRESENTED_INHERITANCE"
    child["disposition"] = "INHERITED_FROM_ATTEMPT"
    r2 = tei.evaluate(_inp([child, src],
                           [_edge("inherited_from", "c1", "s1")]))
    assert _dims(r2)["causal_consistency"] == "CONSISTENT"
    assert r2["findings"] == []


def test_t20_recovery_authorization_chronology():
    orig = _ev("orig", "invocation", _wall("2026-12-05T20:00:00Z"),
               disposition="EXECUTED_FAILURE")
    auth = _ev("rauth", "recovery_authorization",
               _wall("2026-12-05T21:00:00Z"))
    rec = _ev("rec", "invocation", _wall("2026-12-05T21:30:00Z"),
              disposition="EXECUTED_SUCCESS")
    inp = _inp([orig, auth, rec],
               [_edge("requires_before", "orig", "rauth"),
                _edge("authorization_of", "rauth", "rec"),
                _edge("recovery_of", "rec", "orig")])
    r = tei.evaluate(inp)
    assert r["findings"] == []
    assert _dims(r)["temporal_consistency"] == "CONSISTENT"
    # Recovery represented as preceding its original: contradiction.
    rec2 = _ev("rec", "invocation", _wall("2026-12-05T19:00:00Z"))
    inp2 = _inp([orig, rec2], [_edge("recovery_of", "rec", "orig")])
    r2 = tei.evaluate(inp2)
    assert _dims(r2)["temporal_consistency"] == "CAUSAL_VIOLATION"


def test_t21_original_failed_execution_preserved():
    orig = _ev("orig", "invocation", _wall("2026-12-05T20:00:00Z"),
               disposition="EXECUTED_FAILURE")
    rec = _ev("rec", "invocation", _wall("2026-12-05T21:00:00Z"),
              disposition="EXECUTED_SUCCESS")
    inp = _inp([orig, rec], [_edge("recovery_of", "rec", "orig")])
    snapshot = copy.deepcopy(inp)
    r = tei.evaluate(inp)
    assert inp == snapshot  # evaluation never mutates supplied evidence
    assert _dims(r)["temporal_consistency"] == "CONSISTENT"
    # A recovery carrying a replacement claim escalates the limitation.
    bad = copy.deepcopy(inp)
    bad["events"][1]["replaces"] = "orig"
    r2 = tei.evaluate(bad)
    assert _dims(r2)["historical_limitations"] == "ESCALATION_DETECTED"


def test_t22_masked_historical_exit_preserved():
    orig = _ev("orig", "execution_end", _missing("process exit masked"),
               limitation="unknown_exit")
    inp = _inp([orig], [],
               [{"event": "orig", "claim": "observed_exit"}])
    r = tei.evaluate(inp)
    assert _dims(r)["historical_limitations"] == "ESCALATION_DETECTED"
    # A recovery must never supply the missing exit (TEI-R13).
    rec = _ev("rec", "invocation", _wall("2026-12-05T21:00:00Z"),
              supplies_missing_exit=True)
    r2 = tei.evaluate(_inp([orig, rec], [_edge("recovery_of", "rec", "orig")]))
    assert "LIMITATION_ESCALATION" in _codes(r2)
    # An honest unknown-exit record without elevation claims is preserved.
    r3 = tei.evaluate(_inp([orig]))
    assert _dims(r3)["historical_limitations"] == "PRESERVED"


def test_t23_delayed_mandatory_stop_chronology():
    trig = _ev("trig", "stop_trigger", _wall("2026-12-05T20:00:00Z"))
    inv2 = _ev("inv2", "invocation", _wall("2026-12-05T20:10:00Z"))
    stop = _ev("stop", "stop", _wall("2026-12-05T20:30:00Z"))
    rauth = _ev("rauth", "recovery_authorization",
                _wall("2026-12-05T21:00:00Z"))
    rec = _ev("rec", "invocation", _wall("2026-12-05T21:30:00Z"))
    inp = _inp([trig, inv2, stop, rauth, rec],
               [_edge("stop_trigger_of", "trig", "inv2"),
                _edge("requires_before", "trig", "stop"),
                _edge("requires_before", "stop", "rauth"),
                _edge("recovery_of", "rec", "inv2")])
    r = tei.evaluate(inp)
    assert "DELAYED_STOP" in _codes(r)
    # An eventual stop never retroactively satisfies immediate-stop timing;
    # when the trigger cannot be established, uncertainty is preserved.
    inp2 = _inp(
        [_ev("trig", "stop_trigger", _missing("first trigger unestablished")),
         _ev("inv2", "invocation", _wall("2026-12-05T20:10:00Z"))],
        [_edge("stop_trigger_of", "trig", "inv2")])
    r2 = tei.evaluate(inp2)
    assert _dims(r2)["temporal_consistency"] == "MISSING_TEMPORAL_EVIDENCE"
    assert "CAUSAL_VIOLATION" not in _codes(r2)


def test_t24_ratification_not_contemporaneous_authorization():
    rat = _ev("rat", "owner_ratification", _wall("2026-12-05T21:00:00Z"))
    inv = _ev("inv", "invocation", _wall("2026-12-05T20:00:00Z"))
    inp = _inp([rat, inv], [_edge("authorization_of", "rat", "inv")])
    r = tei.evaluate(inp)
    assert "MISLABELED_KIND" in _codes(r)
    assert _dims(r)["temporal_consistency"] == "CAUSAL_VIOLATION"
    # A ratification following its target is consistent.
    ok = _inp([rat, inv], [_edge("ratifies", "rat", "inv")])
    r2 = tei.evaluate(ok)
    assert r2["findings"] == []
    # A ratification that precedes its target is a violation.
    early = _ev("rat", "owner_ratification", _wall("2026-12-05T19:00:00Z"))
    r3 = tei.evaluate(_inp([early, inv], [_edge("ratifies", "rat", "inv")]))
    assert _dims(r3)["temporal_consistency"] == "CAUSAL_VIOLATION"


def test_t25_publication_prerequisite_ordering():
    fin = _ev("fin", "evidence_finalization", _wall("2026-12-05T22:00:00Z"))
    pub = _ev("pub", "publication", _wall("2026-12-05T22:05:00Z"))
    r = tei.evaluate(_inp([fin, pub],
                          [_edge("prerequisite_of", "fin", "pub")]))
    assert r["findings"] == []
    pub2 = _ev("pub", "publication", _wall("2026-12-05T21:00:00Z"))
    r2 = tei.evaluate(_inp([fin, pub2],
                           [_edge("prerequisite_of", "fin", "pub")]))
    assert _dims(r2)["temporal_consistency"] == "CAUSAL_VIOLATION"


def test_t26_promotion_prerequisite_ordering():
    ver = _ev("ver", "verification", _wall("2026-12-05T22:50:00Z"))
    pro = _ev("pro", "checkpoint_promotion", _wall("2026-12-05T22:57:00Z"))
    r = tei.evaluate(_inp([ver, pro],
                          [_edge("prerequisite_of", "ver", "pro")]))
    assert r["findings"] == []
    # Synthetic n26: premature promotion before its verified CI.
    pro2 = _ev("pro", "checkpoint_promotion", _wall("2026-12-05T22:40:00Z"))
    r2 = tei.evaluate(_inp([ver, pro2],
                           [_edge("prerequisite_of", "ver", "pro")]))
    assert _dims(r2)["temporal_consistency"] == "CAUSAL_VIOLATION"


def test_t27_completion_prerequisite_ordering():
    pro = _ev("pro", "checkpoint_promotion", _wall("2026-12-05T22:57:00Z"))
    done = _ev("done", "technical_completion", _wall("2026-12-05T23:05:00Z"))
    r = tei.evaluate(_inp([pro, done],
                          [_edge("prerequisite_of", "pro", "done")]))
    assert r["findings"] == []
    done2 = _ev("done", "technical_completion", _wall("2026-12-05T22:50:00Z"))
    r2 = tei.evaluate(_inp([pro, done2],
                           [_edge("prerequisite_of", "pro", "done")]))
    assert _dims(r2)["temporal_consistency"] == "CAUSAL_VIOLATION"


def test_t28_deterministic_finding_order():
    inp = _inp(
        [_ev("a", "occurrence", _wall("2026-12-05T22:00:30Z")),
         _ev("b", "occurrence", _wall("2026-12-05T22:00:10Z")),
         _ev("c", "occurrence", _missing("gone")),
         _ev("d", "occurrence", _mono(1.0, "monotonic:p2"))],
        [_edge("requires_before", "a", "b"),
         _edge("requires_before", "c", "a"),
         _edge("requires_before", "d", "b")],
    )
    r1 = tei.evaluate(inp)
    r2 = tei.evaluate(inp)
    assert tei.canonical_bytes(r1) == tei.canonical_bytes(r2)
    assert r1["result_digest"] == r2["result_digest"]
    keys = [(f["code"], f["event_refs"]) for f in r1["findings"]]
    assert keys == sorted(keys)
    assert len(r1["findings"]) == 3


def test_t29_resource_bound_exhaustion_refused(monkeypatch):
    monkeypatch.setitem(tei.BOUNDS, "events", 2)
    evs = [_ev(f"e{i}", "occurrence", _wall("2026-12-05T22:00:00Z"))
           for i in range(3)]
    with pytest.raises(tei.TEIRejected):
        tei.evaluate(_inp(evs))
    monkeypatch.setitem(tei.BOUNDS, "events", 8192)
    monkeypatch.setitem(tei.BOUNDS, "findings", 1)
    inp = _inp(
        [_ev("a", "occurrence", _wall("2026-12-05T22:00:30Z")),
         _ev("b", "occurrence", _wall("2026-12-05T22:00:10Z"))],
        [_edge("requires_before", "a", "b"),
         _edge("requires_before", "ghost", "a")],
    )
    r = tei.evaluate(inp)
    assert _dims(r)["evaluation_completeness"] == "REFUSED_LIMIT_EXCEEDED"
    assert "LIMIT_EXCEEDED" in _codes(r)


def test_t30_malformed_or_unsupported_input_refused():
    ev = _ev("e1")
    for bad in [
        {"eval_id": "e1", "events": [ev]},                       # no schema
        {"schema": "tei-input/v2", "eval_id": "e1", "events": [ev]},
        {"schema": tei.INPUT_SCHEMA, "events": [ev]},            # no eval_id
        {"schema": tei.INPUT_SCHEMA, "eval_id": "e1",
         "events": [ev], "acceptance": "yes"},                   # prohibited
        {"schema": tei.INPUT_SCHEMA, "eval_id": "e1",
         "events": [ev, ev]},                                    # dup id
        {"schema": tei.INPUT_SCHEMA, "eval_id": "e1",
         "events": [ev],
         "causal_edges": [_edge("requires_before", "e1", "e1"),
                          _edge("requires_before", "e1", "e1")]},  # dup edge
        {"schema": tei.INPUT_SCHEMA, "eval_id": "e1",
         "events": [ev],
         "causal_edges": [_edge("bogus_type", "e1", "e1")]},
        {"schema": tei.INPUT_SCHEMA, "eval_id": "e1",
         "events": [{"schema": "tei-event/v9", "event_id": "x",
                     "kind": "occurrence",
                     "time": _wall("2026-12-05T22:00:00Z")}]},
        {"schema": tei.INPUT_SCHEMA, "eval_id": "e1",
         "events": [{"schema": tei.EVENT_SCHEMA, "event_id": "x",
                     "kind": "bogus_kind",
                     "time": _wall("2026-12-05T22:00:00Z")}]},
        {"schema": tei.INPUT_SCHEMA, "eval_id": "e1",
         "events": [{"schema": tei.EVENT_SCHEMA, "event_id": "x",
                     "kind": "occurrence",
                     "time": {"domain": _H, "provenance": "bogus",
                              "precision": "second", "value": "v"}}]},
        "not-a-dict", 42,
    ]:
        with pytest.raises(tei.TEIRejected):
            tei.evaluate(bad)


def test_t31_historical_limitation_non_escalation():
    # Each limitation class forbids its prohibited claims (TEI-R18).
    table = {
        "unknown_exit": "observed_exit",
        "asserted_timestamp": "machine_observed_timestamp",
        "authoring_label": "event_observation",
        "recorded_identity_only": "byte_verification",
        "partial_evidence": "complete_evidence",
        "later_publication": "contemporaneous_publication",
        "ratification": "execution_compliance",
    }
    for lim, claim in table.items():
        ev = _ev("e1", "occurrence", _wall("2026-12-05T22:00:00Z"),
                 limitation=lim)
        r = tei.evaluate(_inp([ev], [], [{"event": "e1", "claim": claim}]))
        assert "LIMITATION_ESCALATION" in _codes(r), lim
    # A claim that is supported by the record is not an escalation.
    ev = _ev("e1", "occurrence", _wall("2026-12-05T22:00:00Z"))
    r = tei.evaluate(_inp([ev], [],
                          [{"event": "e1", "claim": "event_observation"}]))
    assert r["findings"] == []
    # A claim on unverifiable (unknown-provenance) evidence is unsupported.
    ev2 = _ev("e2", "occurrence", _missing("no record"))
    r2 = tei.evaluate(_inp([ev2], [],
                           [{"event": "e2", "claim": "byte_verification"}]))
    assert "UNSUPPORTED_CLAIM" in _codes(r2)


def test_t32_non_acceptance_and_non_activation_guarantees():
    inp = _inp(
        [_ev("fin", "evidence_finalization", _wall("2026-12-05T22:00:00Z")),
         _ev("ver", "verification", _wall("2026-12-05T22:50:00Z"))],
        [_edge("requires_before", "fin", "ver")],
    )
    r = tei.evaluate(inp)
    assert _dims(r) == {
        "input_structural_validity": "VALID",
        "evaluation_completeness": "COMPLETE",
        "temporal_consistency": "CONSISTENT",
        "temporal_uncertainty": "NONE",
        "causal_consistency": "CONSISTENT",
        "historical_limitations": "PRESERVED",
        "owner_acceptance": "NOT_EVALUATED",
    }
    # No acceptance-authority surface can be smuggled through the input.
    bad = _inp([_ev("e1")])
    bad["acceptance"] = {"accepted": True}
    with pytest.raises(tei.TEIRejected):
        tei.evaluate(bad)
    # A successful temporal evaluation never implies acceptance.
    assert r["dimensions"]["owner_acceptance"] == "NOT_EVALUATED"
