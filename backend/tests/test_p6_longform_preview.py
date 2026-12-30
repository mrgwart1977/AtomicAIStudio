"""P-6 — sustained long-form interactive preview regressions.

Covers the adaptive preparation contract surface (strategies,
directions, bounded back margin and the published limit keys), the
pure preparation-window / obsolete-request / direction-aware plan
rules mirrored EXACTLY by `hybridCoverage.ts`, and the scheduler's
preview-vs-export lane isolation (final-export work is never starved
by saturated preview preparation).

Window/plan vectors restate the canonical inputs independently — each
test names exactly what the rule must produce.
"""
from types import SimpleNamespace

from app.domain import hybrid_preview as hpd
from app.domain import preview as pvd


# ── preparation window — the strategy × direction matrix ────────────

def test_preparation_window_matrix():
    p = 1000
    lo, hi = hpd.PREFETCH_LOOKAHEAD_FRAMES, hpd.PREFETCH_BACK_MARGIN_FRAMES
    assert hpd.preparation_window(p, direction=+1) == (p, p + lo)
    assert hpd.preparation_window(p, direction=-1) == (p - lo, p)
    assert hpd.preparation_window(p, direction=0) == (p - hi, p + lo)
    # 'fixed' is the P-5 forward-only window under every direction.
    for d in (-1, 0, +1):
        assert hpd.preparation_window(p, direction=d,
                                      strategy="fixed") == (p, p + lo)
    # 'off' covers nothing.
    for d in (-1, 0, +1):
        assert hpd.preparation_window(p, direction=d,
                                      strategy="off") is None


def test_preparation_limits_are_bounded_and_coherent():
    assert 0 < hpd.PREFETCH_BACK_MARGIN_FRAMES < hpd.PREFETCH_LOOKAHEAD_FRAMES
    assert hpd.PREFETCH_LOOKAHEAD_FRAMES == pvd.MAX_SEGMENT_FRAMES
    assert hpd.PREFETCH_STRATEGIES == ("adaptive", "fixed", "off")
    assert hpd.DEFAULT_PREP_STRATEGY == "adaptive"
    assert hpd.PREP_DIRECTIONS == ("forward", "reverse", "paused")


# ── obsolete-request detection (reprioritized, never left running) ──

def _req(s, e):
    return {"start_frame": s, "end_frame": e}


def test_obsolete_requests_keeps_window_overlap():
    issued = [_req(0, 512), _req(512, 1024), _req(4000, 4512)]
    # paused window at 600: [472, 1112] — the far-future request is
    # wholly outside; the other two intersect.
    obs = hpd.obsolete_requests(issued, 600, direction=0)
    assert obs == [_req(4000, 4512)]


def test_obsolete_requests_direction_reversal():
    issued = [_req(1200, 1712)]          # prepared ahead while playing
    # now scrubbing backwards from 1200 → window [688, 1200): the
    # forward request ends AT the window edge (half-open) — obsolete.
    assert hpd.obsolete_requests(issued, 1200, direction=-1) == issued
    # …while a request intersecting the window survives.
    assert hpd.obsolete_requests([_req(1100, 1400)], 1200,
                                 direction=-1) == []


def test_obsolete_requests_off_makes_everything_obsolete():
    issued = [_req(0, 100), _req(2000, 2100)]
    assert hpd.obsolete_requests(issued, 500, direction=+1,
                                 strategy="off") == issued


def test_obsolete_requests_boundary_touch_is_not_obsolete():
    # half-open windows: an issued request ending exactly at the
    # window's low edge is obsolete; one covering the edge is not.
    issued = [_req(0, 872), _req(872, 900)]
    obs = hpd.obsolete_requests(issued, 1000, direction=0)
    assert obs == [_req(0, 872)]


# ── direction-aware bounded plan ─────────────────────────────────────

def _iv(**kw) -> dict:
    d = {"start": 0, "end": 24, "requires_rendered": True,
         "reasons": ["cam"], "original": "ineligible", "proxy": "n/a",
         "rendered": "missing", "visual_clips": 1}
    d.update(kw)
    return d


def test_plan_reverse_direction_orders_and_slices_at_window_high_end():
    ivs = [_iv(start=0, end=100), _iv(start=100, end=200),
           _iv(start=200, end=300)]
    reqs = hpd.plan_prefetch("auto", ivs, 150, direction=-1)
    # playhead interval first, then DESCENDING end order; reverse
    # slices anchor at each interval's window-clamped high end.
    assert reqs[0] == {"start_frame": 100, "end_frame": 150}
    assert reqs[1] == {"start_frame": 0, "end_frame": 100}
    # a reverse slice of a window-spanning interval takes the high end.
    big = [_iv(start=0, end=2000)]
    reqs2 = hpd.plan_prefetch("auto", big, 1500, direction=-1)
    assert reqs2 == [{"start_frame": 1500 - pvd.MAX_SEGMENT_FRAMES,
                      "end_frame": 1500}]


def test_plan_paused_covers_back_margin_and_forward():
    ivs = [_iv(start=0, end=2000)]
    reqs = hpd.plan_prefetch("auto", ivs, 1000, direction=0)
    s = 1000 - hpd.PREFETCH_BACK_MARGIN_FRAMES
    assert reqs == [{"start_frame": s,
                     "end_frame": s + pvd.MAX_SEGMENT_FRAMES}]


def test_plan_forward_equals_fixed_window():
    ivs = [_iv(start=0, end=2000)]
    fwd = hpd.plan_prefetch("auto", ivs, 1000, direction=+1)
    fix = hpd.plan_prefetch("auto", ivs, 1000, strategy="fixed")
    assert fwd == fix == [{"start_frame": 1000, "end_frame": 1512}]


def test_plan_off_strategy_never_requests():
    ivs = [_iv(start=0, end=2000)]
    for d in (-1, 0, +1):
        assert hpd.plan_prefetch("auto", ivs, 500, direction=d,
                                 strategy="off") == []


def test_plan_bounds_survive_direction_and_strategy():
    ivs = [_iv(start=s, end=s + 100)
           for s in (0, 100, 200, 300, 400)]
    for d in (-1, 0, +1):
        for st in hpd.PREFETCH_STRATEGIES:
            reqs = hpd.plan_prefetch("auto", ivs, 250,
                                     direction=d, strategy=st)
            assert len(reqs) <= hpd.MAX_AUTO_REQUESTS
            for r in reqs:
                assert 0 < r["end_frame"] - r["start_frame"] \
                    <= pvd.MAX_SEGMENT_FRAMES
    # outstanding in-flight frames still subtract from the budget.
    assert hpd.plan_prefetch("auto", [_iv(start=0, end=2000)], 0,
                             outstanding_frames=hpd.PREFETCH_LOOKAHEAD_FRAMES
                             ) == []


# ── coverage doc: the P-6 limit surface ──────────────────────────────

from tests.conftest import make_project
from tests.test_c5a_timeline import _tl


def test_coverage_doc_publishes_preparation_limits(client):
    pid = make_project(client)["id"]
    t = _tl(client, pid, "Cut", fps_num=24, fps_den=1)
    doc = client.get(f"/api/projects/{pid}/timelines/{t['id']}"
                     "/preview-coverage").json()
    lim = doc["limits"]
    assert lim["prefetch_strategies"] == ["adaptive", "fixed", "off"]
    assert lim["default_preparation_strategy"] == "adaptive"
    assert lim["prefetch_back_margin_frames"] \
        == hpd.PREFETCH_BACK_MARGIN_FRAMES
    assert lim["preparation_directions"] == \
        ["forward", "reverse", "paused"]
    # the P-5 envelope is preserved unchanged.
    assert lim["prefetch_lookahead_frames"] \
        == hpd.PREFETCH_LOOKAHEAD_FRAMES
    assert lim["max_auto_requests"] == hpd.MAX_AUTO_REQUESTS
    assert lim["max_segment_frames"] == pvd.MAX_SEGMENT_FRAMES


# ── scheduling isolation: preview never starves final export ─────────

def _stub(adapter_id, lane):
    return SimpleNamespace(profile=SimpleNamespace(
        adapter_id=adapter_id, lane=lane, needs_gpu=False,
        execution_scope="local"))


def test_saturated_preview_lane_never_starves_export(settings):
    """Bounded competing workloads: with the preview lane at capacity
    the claim scan passes the blocked preview job and still claims the
    queued export — preview preparation cannot starve final-export
    work (final-export scheduling isolation, bounded synthetic jobs)."""
    from sqlalchemy import select

    from app.adapters.registry import AdapterRegistry
    from app.db.models import GenerationJob, Project
    from app.db.session import create_engine_for, session_factory
    from app.domain.events import EventBus
    from app.domain.jobs import JobEngine
    from app.main import run_migrations

    run_migrations(settings.db_url)
    engine = create_engine_for(settings.db_url)
    sf = session_factory(engine)
    reg = AdapterRegistry()
    reg.register(_stub("ops.preview.render", "preview"))
    reg.register(_stub("ops.timeline.export", "ops"))
    je = JobEngine(sf, reg, EventBus(), settings.data_dir)
    with sf() as s:
        s.add(Project(id="p", name="P"))
        s.flush()
        je.enqueue(s, project_id="p", adapter_id="ops.preview.render",
                   kind="preview", request={"x": 1},
                   idempotency_key="k-prev")
        je.enqueue(s, project_id="p", adapter_id="ops.timeline.export",
                   kind="export", request={"x": 2},
                   idempotency_key="k-exp")
        s.commit()
        # Saturate the preview lane — the queued preview job cannot
        # claim, and the scan must continue past it to the export.
        je._lane_busy["preview"] = 1
        got = je._claim_next()
        assert got is not None and got[1] == "ops"
        claimed = s.get(GenerationJob, got[0])
        assert claimed.adapter_id == "ops.timeline.export"
        rows = {j.adapter_id: j.status for j in s.execute(
            select(GenerationJob)).scalars()}
        assert rows["ops.preview.render"] == "queued"   # honestly held
        assert rows["ops.timeline.export"] == "running"


def test_preview_and_export_lanes_claim_independently(settings):
    """Both lanes free: a queued preview job and a queued export job
    each claim on their own lane — no cross-lane blocking."""
    from app.adapters.registry import AdapterRegistry
    from app.db.models import GenerationJob, Project
    from app.db.session import create_engine_for, session_factory
    from app.domain.events import EventBus
    from app.domain.jobs import JobEngine
    from app.main import run_migrations

    run_migrations(settings.db_url)
    engine = create_engine_for(settings.db_url)
    sf = session_factory(engine)
    reg = AdapterRegistry()
    reg.register(_stub("ops.preview.render", "preview"))
    reg.register(_stub("ops.timeline.export", "ops"))
    je = JobEngine(sf, reg, EventBus(), settings.data_dir)
    with sf() as s:
        s.add(Project(id="p", name="P"))
        s.flush()
        j_prev = je.enqueue(s, project_id="p",
                            adapter_id="ops.preview.render",
                            kind="preview", request={},
                            idempotency_key="k-p2")
        j_exp = je.enqueue(s, project_id="p",
                           adapter_id="ops.timeline.export",
                           kind="export", request={},
                           idempotency_key="k-e2")
        s.commit()
        first = je._claim_next()
        second = je._claim_next()
        assert {first[0], second[0]} == {j_prev.id, j_exp.id}
        assert {first[1], second[1]} == {"preview", "ops"}


# ── cache lifecycle: bounded eviction + authoritative protection ────

def _seg_row(pid, tid, start, end, size=100, fp=None, status="ready",
             sha=None, last_used=None):
    from app.db.models import PreviewSegment, new_id
    return PreviewSegment(
        id=new_id(), project_id=pid, timeline_id=tid,
        timeline_revision=1, edl_sha256="a" * 64,
        start_frame=start, end_frame=end, fps_num=24, fps_den=1,
        profile="p720", fingerprint=fp or f"fp-{start}-{end}",
        status=status, segment_sha256=sha, byte_size=size,
        last_used_at=last_used)


def test_segment_lru_eviction_is_bounded_and_never_authoritative(
        client):
    """Bounded cache pressure: evict_lru frees only READY preview
    rows oldest-first; 'generating' rows, other projects and every
    original asset blob are untouched."""
    from sqlalchemy import select

    from app.db.models import AssetVersion, PreviewSegment

    pid = make_project(client)["id"]
    t = _tl(client, pid, "Cut", fps_num=24, fps_den=1)
    pid2 = make_project(client, "P2")["id"]
    t2 = _tl(client, pid2, "Cut2", fps_num=24, fps_den=1)
    import datetime as _dt
    old = _dt.datetime(2020, 1, 1, tzinfo=_dt.timezone.utc)
    new = _dt.datetime(2026, 1, 1, tzinfo=_dt.timezone.utc)
    with client.app.state.session_factory() as s:
        r_old = _seg_row(pid, t["id"], 0, 96, size=100, last_used=old)
        r_mid = _seg_row(pid, t["id"], 96, 192, size=100, last_used=new)
        s.add_all([r_old, r_mid,
                   _seg_row(pid, t["id"], 192, 288, size=100,
                            status="generating"),
                   _seg_row(pid2, t2["id"], 0, 96, size=100)])
        s.commit()
        out = pvd.evict_lru(s, None, pid, 100)
        s.commit()
        assert out["evicted"] == [r_old.id]   # oldest first, bounded
        left = {r.start_frame for r in s.execute(
            select(PreviewSegment).where(
                PreviewSegment.project_id == pid)).scalars()}
        assert left == {96, 192}              # mid + generating stay
        # the other project's rows are never candidates
        assert s.execute(select(PreviewSegment).where(
            PreviewSegment.project_id == pid2)).scalars().all()
        # authoritative original media untouched — the timeline row,
        # its asset version + blobs are not preview rows at all.
        assert s.execute(select(AssetVersion)).scalars().all() == []
    rows = client.get(f"/api/projects/{pid}/timelines/{t['id']}"
                      "/preview-segments").json()["segments"]
    assert {r["start_frame"] for r in rows} == {96, 192}


def test_segment_blob_deletion_honors_cross_row_refcount(client):
    """An evicted row whose CAS blob is still referenced by another
    segment row unlinks the row but keeps the blob — verified content-
    addressed serving survives bounded eviction."""
    from app.db.models import AssetFile, PreviewSegment, StorageLocation

    pid = make_project(client)["id"]
    t = _tl(client, pid, "Cut", fps_num=24, fps_den=1)
    shared = "ef" * 32
    with client.app.state.session_factory() as s:
        loc = s.query(StorageLocation).first()
        s.add(AssetFile(sha256=shared,
                        storage_location_id=loc.id if loc else None,
                        rel_path=f"blobs/{shared[:2]}/{shared}",
                        byte_size=64, status="ready"))
        r1 = _seg_row(pid, t["id"], 0, 96, sha=shared)
        r2 = _seg_row(pid, t["id"], 96, 192, sha=shared)
        s.add_all([r1, r2])
        s.commit()
        pvd.delete_row(s, None, r1)
        s.commit()
        # blob survives — r2 still references the shared address
        assert s.get(AssetFile, shared) is not None
        pvd.delete_row(s, None, r2)
        s.commit()
        assert s.get(AssetFile, shared) is None   # last ref unlinked


def test_restart_safe_segment_metadata_and_orphan_honesty(client):
    """Interrupted-job recovery: a 'generating' row orphaned by a
    terminal job reconciles to honest failed — never 'ready' — and a
    re-queued job's row stays generating (restart-safe metadata)."""
    from sqlalchemy import select

    from app.db.models import GenerationJob, PreviewSegment, new_id

    pid = make_project(client)["id"]
    t = _tl(client, pid, "Cut", fps_num=24, fps_den=1)
    with client.app.state.session_factory() as s:
        s.add(GenerationJob(
            id="j-gone", project_id=pid, adapter_id="ops.preview.render",
            kind="preview", request_json={}, status="failed",
            error="killed", idempotency_key="k-gone"))
        s.add(GenerationJob(
            id="j-back", project_id=pid, adapter_id="ops.preview.render",
            kind="preview", request_json={}, status="queued",
            idempotency_key="k-back"))
        s.add_all([
            PreviewSegment(
                id=new_id(), project_id=pid, timeline_id=t["id"],
                timeline_revision=1, edl_sha256="a" * 64,
                start_frame=0, end_frame=48, fps_num=24, fps_den=1,
                profile="p720", fingerprint="f-orphan",
                status="generating", job_id="j-gone"),
            PreviewSegment(
                id=new_id(), project_id=pid, timeline_id=t["id"],
                timeline_revision=1, edl_sha256="a" * 64,
                start_frame=48, end_frame=96, fps_num=24, fps_den=1,
                profile="p720", fingerprint="f-req",
                status="generating", job_id="j-back")])
        s.commit()
        n = pvd.reconcile_orphans(s)
        s.commit()
        assert n == 1
        rows = {r.fingerprint: r.status for r in s.execute(
            select(PreviewSegment)).scalars()}
        assert rows == {"f-orphan": "failed", "f-req": "generating"}
