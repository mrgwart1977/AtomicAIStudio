"""Batch-3 Program C corrections — regression coverage.

Every test is fully offline: no network, no credentials, no live
provider, no billable path. The defects were inside the mock/simulated
Program C surface itself (cloud planning, spend intent provenance,
bridge prompt preparation, cost estimation).
"""
from __future__ import annotations

import asyncio
from datetime import date, timedelta

import pytest
from sqlalchemy.orm import Session

from app.db.models import SpendBudget
from tests.conftest import make_project


def _enable(client, key):
    r = client.put(f"/api/providers/{key}/config", json={"enabled": True})
    assert r.status_code == 200, r.text


# ---------- 1. cloudplan.reserved_micro must book the bound -----------

def _plan(client, pid, **kw):
    from app.db.models import Project
    from app.domain import cloudplan as _cp
    with Session(client.app.state.engine) as s:
        project = s.get(Project, pid)
        return _cp.resolved_plan(s, project, vault=None, **kw)


def test_plan_reserved_micro_books_max_not_min(client):
    """est=0.01, max=0.05: admission reserves ceiling(max) — the plan
    must headroom the same amount, not min(est,max) which understates
    the real hold and can report headroom admission later refuses."""
    pid = make_project(client)["id"]
    _enable(client, "rytr")
    res = _plan(client, pid, provider_key="rytr", task="text",
                est_cost_usd=0.01, max_cost_usd=0.05)
    assert res["reserved_micro"] == 50_000  # 0.05 USD, not 0.01

    # No bound at all → falls back to the estimate.
    res2 = _plan(client, pid, provider_key="rytr", task="text",
                 est_cost_usd=0.01)
    assert res2["reserved_micro"] == 10_000


def test_plan_budget_headroom_uses_the_bound(client):
    """A day budget between est and max: the bound (what admission
    actually books) exceeds it — would_exceed must be honest."""
    pid = make_project(client)["id"]
    _enable(client, "rytr")
    with Session(client.app.state.engine) as s:
        s.add(SpendBudget(scope="day", project_id=None,
                          limit_micro=30_000, label="t"))
        s.commit()
    res = _plan(client, pid, provider_key="rytr", task="text",
                est_cost_usd=0.01, max_cost_usd=0.05)
    day = next(b for b in res["budgets"] if b["scope"] == "day")
    assert day["would_exceed"] is True
    assert "day" in res["over_budget"]
    # availability may already be blocked (needs_key without a vault);
    # the honest signal is the over_budget ledger entry itself.


# ---------- 2. credential.unreadable reflects vault readability -------

class _UnreadableVault:
    def status(self, key):
        return {"configured": True, "fields": ["api_key"],
                "readable": False, "unreadable_reason": "dpapi denied"}


class _ReadableVault:
    def status(self, key):
        return {"configured": True, "fields": ["api_key"],
                "readable": True, "unreadable_reason": None}


def test_plan_credential_unreadable_is_honest(client):
    """vault.status has no 'unreadable' key — the plan must derive it
    (configured + not readable), matching registry.compute_status."""
    pid = make_project(client)["id"]
    _enable(client, "rytr")
    from app.db.models import Project
    from app.domain import cloudplan as _cp

    with Session(client.app.state.engine) as s:
        project = s.get(Project, pid)
        res = _cp.resolved_plan(s, project, provider_key="rytr",
                                task="text", vault=_UnreadableVault())
        assert res["credential"]["unreadable"] is True
        res2 = _cp.resolved_plan(s, project, provider_key="rytr",
                                 task="text", vault=_ReadableVault())
        assert res2["credential"]["unreadable"] is False


# ---------- 3. {negative_prompt} placeholder never leaks --------------

def test_prepare_prompt_negative_placeholder_cleared():
    """A template carrying {negative_prompt} with an empty negative
    must not leave the literal placeholder in the pasted text."""
    from app.domain import bridge
    provider = {"key": "p", "label": "P"}
    strat = {"strategy_id": "s", "method": "assisted_workflow"}
    text, _ = bridge.prepare_prompt(provider, strat, {
        "prompt": "hello",
        "provider_settings": {"prompt_template":
                              "P: {prompt}\nN: {negative_prompt}"}})
    assert "{negative_prompt}" not in text
    assert text == "P: hello\nN: "

    text2, _ = bridge.prepare_prompt(provider, strat, {
        "prompt": "hello", "negative_prompt": "blurry",
        "provider_settings": {"prompt_template":
                              "P: {prompt}\nN: {negative_prompt}"}})
    assert text2 == "P: hello\nN: blurry"

    # Negative with no placeholder still appends under the old contract.
    text3, _ = bridge.prepare_prompt(provider, strat, {
        "prompt": "hello", "negative_prompt": "blurry",
        "provider_settings": {"prompt_template": "P: {prompt}"}})
    assert text3 == "P: hello\n\nNegative: blurry"


# ---------- 4. text pricing evidence obeys the same staleness gate ----

def _model(checked):
    return {"id": "m", "capability": "text.generate",
            "cost_table": {"input_per_mtok": 1.0,
                           "output_per_mtok": 2.0,
                           "checked": checked}}


def test_text_estimate_fails_closed_on_stale_pricing():
    """estimate_image_cost refuses stale pricing evidence — the text
    path quoted whatever rates it found. Same gate now applies."""
    from app.domain import cloud_cost as cc
    stale = (date.today() - timedelta(days=91)).isoformat()
    fresh = (date.today() - timedelta(days=30)).isoformat()

    est = cc.estimate_text_cost(_model(stale), "hello")
    assert est["est_cost_usd"] is None and est["price_fresh"] is False

    est = cc.estimate_text_cost(_model(fresh), "hello")
    assert est["est_cost_usd"] is not None and est["price_fresh"] is True

    # Malformed / missing evidence also fails closed.
    assert cc.estimate_text_cost(_model("not-a-date"),
                                 "hi")["est_cost_usd"] is None
    assert cc.estimate_text_cost(_model(None), "hi")["est_cost_usd"] is None


# ---------- 5. SubmissionIntent keeps the real exposure bound ---------

def _drive_first_event(adapter, handle):
    async def _first():
        async for ev in adapter.run(handle):
            return ev
        return None
    return asyncio.run(_first())


@pytest.mark.parametrize("adapter_id", ["cloud.text.mock", "cloud.image.sim"])
def test_submission_intent_keeps_max_cost_usd(client, tmp_path, monkeypatch,
                                              adapter_id):
    """The durable intent recorded the estimate as the bound — an intent
    claiming max==est misstates exposure. It must carry max_cost_usd."""
    from app.adapters.base import JobHandle
    adapter = client.app.state.adapter_registry.get(adapter_id)
    module = __import__(adapter.__module__, fromlist=["SubmissionIntent"])
    real = module.SubmissionIntent
    captured = {}

    def spy(**kw):
        captured.update(kw)
        return real(**kw)

    monkeypatch.setattr(module, "SubmissionIntent", spy)
    provider_key = (min(adapter.providers)
                    if adapter_id != "cloud.text.mock" else "rytr")
    handle = JobHandle(
        job_id="intent-job", project_id="p",
        request={"provider_key": provider_key,
                 "job_idempotency_key": "k1",
                 "prompt": "hi",
                 "est_cost_usd": 0.01,
                 "max_cost_usd": 0.05},
        work_dir=str(tmp_path))
    ev = _drive_first_event(adapter, handle)
    assert ev is not None
    assert captured["max_cost_usd"] == 0.05
    assert captured["est_cost_usd"] == 0.01


def test_submission_intent_rest_adapter_keeps_bound(client, tmp_path,
                                                    monkeypatch):
    from app.adapters import cloud_rest
    from app.adapters.base import JobHandle
    adapter = client.app.state.adapter_registry.get("cloud.text.rest")
    provider_key = min(adapter.providers)
    real = cloud_rest.SubmissionIntent
    captured = {}

    def spy(**kw):
        captured.update(kw)
        return real(**kw)

    monkeypatch.setattr(cloud_rest, "SubmissionIntent", spy)
    handle = JobHandle(
        job_id="intent-rest", project_id="p",
        request={"provider_key": provider_key,
                 "job_idempotency_key": "k2",
                 "prompt": "hi",
                 "est_cost_usd": 0.01,
                 "max_cost_usd": 0.05},
        work_dir=str(tmp_path))
    ev = _drive_first_event(adapter, handle)
    assert ev is not None
    assert captured["max_cost_usd"] == 0.05
