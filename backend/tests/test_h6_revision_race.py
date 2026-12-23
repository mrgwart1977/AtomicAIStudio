"""H6 — concurrent command commits must not duplicate project revisions.

Reproduces the .h5-data audit finding: two `scene.move` commits 51 ms
apart both passed `expected_revision=25264` and BOTH committed —
two `project_revisions` rows at 25265, two identical
`command_transactions (25264→25265)`. Root cause: the revision check
compared a hydrated ORM attribute and the bump was a blind writeback
(`project.revision += 1`). The guarded UPDATE makes the database the
arbiter: exactly one writer advances the revision; the loser rolls back
completely.
"""

from __future__ import annotations

import threading

import pytest
from sqlalchemy import func, select

from app.db.models import (
    CommandTransaction,
    CreativeCommand,
    GenerationJob,
    Project,
    ProjectRevision,
)
from app.domain import commands as cmd
from app.domain.commands import CommandError
from tests.conftest import make_project


def _commit_body(command_type="prompt.set_text", payload=None,
                 expected_revision=0, key="k1"):
    return {
        "command_type": command_type,
        "payload": payload if payload is not None else {"text": "x"},
        "scope": "project",
        "origin": "ui",
        "expected_revision": expected_revision,
        "idempotency_key": key,
    }


def _revision_row_count(sf, pid, revision):
    with sf() as s:
        return s.execute(
            select(func.count()).select_from(ProjectRevision)
            .where(ProjectRevision.project_id == pid,
                   ProjectRevision.revision == revision)
        ).scalar_one()


def test_stale_hydrated_commit_loses_and_rolls_back(client):
    """Deterministic core case: session B hydrates Project at rev R before
    session A commits R→R+1 (the raced get_project dependency). B's commit
    with expected=R must lose with 409 and leave no trace."""
    p = make_project(client)
    pid = p["id"]
    sf = client.app.state.session_factory

    # B hydrates the project while it is still at revision 0 — mirrors
    # get_project loading before a competing commit lands.
    session_b = sf()
    project_b = session_b.get(Project, pid)
    assert project_b.revision == 0

    # A wins: real commit through the same code path.
    r = client.post(f"/api/projects/{pid}/commands/commit",
                    json=_commit_body(payload={"text": "winner"},
                                      expected_revision=0, key="h6-key-a01"))
    assert r.status_code == 200, r.text

    # B's stale-hydrated project still passes the Python check —
    # the guarded UPDATE is what must catch it.
    with pytest.raises(CommandError) as ei:
        cmd.commit(session_b, project_b, command_type="prompt.set_text",
                   payload={"text": "stale"}, scope="project", origin="ui",
                   target_type=None, target_id=None, expected_revision=0,
                   idempotency_key="h6-key-b01")
    assert ei.value.status_code == 409
    session_b.rollback()
    session_b.close()

    # Complete rollback: exactly one command row, one revision row at 1,
    # one transaction record, draft holds the winner's text.
    with sf() as s:
        assert s.execute(select(func.count()).select_from(CreativeCommand)
                         .where(CreativeCommand.project_id == pid)).scalar_one() == 1
        assert s.execute(select(func.count()).select_from(ProjectRevision)
                         .where(ProjectRevision.project_id == pid)).scalar_one() == 1
        assert s.execute(select(func.count()).select_from(CommandTransaction)).scalar_one() == 1
        assert s.get(Project, pid).revision == 1
    assert client.get(f"/api/projects/{pid}/prompt-draft").json()["text"] == "winner"
    assert _revision_row_count(sf, pid, 1) == 1


def test_losing_job_command_leaves_no_job(client):
    """A loser whose command type enqueues a durable job must roll the
    job row back too — no orphaned GenerationJob, no dispatch."""
    p = make_project(client)
    pid = p["id"]
    sf = client.app.state.session_factory

    session_b = sf()
    project_b = session_b.get(Project, pid)
    r = client.post(f"/api/projects/{pid}/commands/commit",
                    json=_commit_body(command_type="assets.verify",
                                      payload={}, expected_revision=0, key="h6-verify-01"))
    assert r.status_code == 200, r.text

    with pytest.raises(CommandError) as ei:
        cmd.commit(session_b, project_b, command_type="assets.verify",
                   payload={}, scope="project", origin="ui",
                   target_type=None, target_id=None, expected_revision=0,
                   idempotency_key="h6-verify-02",
                   job_engine=client.app.state.job_engine)
    assert ei.value.status_code == 409
    session_b.rollback()
    session_b.close()

    with sf() as s:
        jobs = s.execute(select(GenerationJob)).scalars().all()
    assert len(jobs) == 1  # only the winner's verify job survives


def test_concurrent_same_revision_exactly_one_wins(client):
    """Exactly-once under real concurrency: N threads fire the same
    command pinned to the same expected_revision — exactly one commits,
    the rest get 409, and the revision trail stays unique."""
    p = make_project(client)
    pid = p["id"]
    results: list[tuple[int, str]] = []

    def fire(i: int) -> None:
        r = client.post(
            f"/api/projects/{pid}/commands/commit",
            json=_commit_body(payload={"text": f"t{i}"},
                              expected_revision=0, key=f"h6-thread-{i:02d}"))
        results.append((r.status_code, r.text))

    threads = [threading.Thread(target=fire, args=(i,)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert sorted(code for code, _ in results) == [200, 409, 409, 409]
    sf = client.app.state.session_factory
    with sf() as s:
        assert s.get(Project, pid).revision == 1
        assert s.execute(
            select(func.count()).select_from(ProjectRevision)
            .where(ProjectRevision.project_id == pid)).scalar_one() == 1
        # no duplicate revision values anywhere
        dups = s.execute(
            select(ProjectRevision.revision, func.count())
            .where(ProjectRevision.project_id == pid)
            .group_by(ProjectRevision.revision)
            .having(func.count() > 1)).all()
        assert dups == []


def test_idempotent_replay_unaffected_by_guard(client):
    """Same idempotency_key replayed returns the existing command —
    the guarded bump must not turn replay into a conflict."""
    p = make_project(client)
    req = _commit_body(payload={"text": "once"}, key="h6-idem-0001")
    r1 = client.post(f"/api/projects/{p['id']}/commands/commit", json=req)
    r2 = client.post(f"/api/projects/{p['id']}/commands/commit", json=req)
    assert r1.status_code == r2.status_code == 200
    assert len(client.get(f"/api/projects/{p['id']}/commands").json()) == 1
