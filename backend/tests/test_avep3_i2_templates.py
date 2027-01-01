"""AVEP-3-I2 — durable spatialtemplate/v1 lifecycle (I2-R01).

The editor's user-captured templates are durable project entities —
governed create/update/duplicate/delete with revision pinning, project
+ shared ownership, backup round-trip, project-duplication copy and
declared-lossy downgrade — not localStorage presentation metadata.
Built-in recipes remain frontend code, never rows.
"""

import json
import zipfile
from pathlib import Path

import pytest

from tests.conftest import make_project, wait_for_job
from tests.test_c4b_shot_generate import _commit, _preview


def _tpl(nodes_n=4, cubic=True):
    nodes = [{"x": i / max(nodes_n - 1, 1), "y": 0.25 * (i % 2)}
             for i in range(nodes_n)]
    segs = [{"kind": "cubic" if cubic else "linear",
             **({"c1": [0.1, 0.9], "c2": [0.9, 0.9]} if cubic else {})}
            for _ in range(nodes_n - 1)]
    return {"version": 1, "closed": False, "nodes": nodes,
            "segments": segs}


def _create(client, pid, name="T", expect=200, **kw):
    payload = {"name": name, "template": kw.pop("template", _tpl()),
               **kw}
    return _commit(client, pid, "spatial.template.create", payload,
                   expect=expect)


def _list(client, pid):
    r = client.get(f"/api/projects/{pid}/spatial-templates")
    assert r.status_code == 200, r.text
    return r.json()


def _tid(client, pid, name="T"):
    return next(t["id"] for t in _list(client, pid) if t["name"] == name)


def test_template_create_list_get(client):
    pid = make_project(client)["id"]
    _create(client, pid, "entrance copy")
    tid = _tid(client, pid, "entrance copy")
    row = _list(client, pid)[0]
    assert row["id"] == tid and row["scope"] == "project"
    assert row["contract"] == "spatialtemplate/v1"
    assert row["template"]["nodes"][0] == {"x": 0.0, "y": 0.0}
    r = client.get(f"/api/projects/{pid}/spatial-templates/{tid}")
    assert r.status_code == 200 and r.json()["name"] == "entrance copy"
    r = client.get(f"/api/projects/{pid}/spatial-templates/nope")
    assert r.status_code == 404


def test_template_update_revision_pin(client):
    pid = make_project(client)["id"]
    _create(client, pid, "T")
    tid = _tid(client, pid, "T")
    bad = _commit(client, pid, "spatial.template.update",
                  {"template_id": tid, "name": "T2",
                   "expected_template_revision": 99}, expect=422)
    assert "revision conflict" in bad.text
    _commit(client, pid, "spatial.template.update",
            {"template_id": tid, "name": "T2", "description": "d",
             "expected_template_revision": 1})
    row = _list(client, pid)[0]
    assert row["name"] == "T2" and row["revision"] == 2
    # a different recipe under update is governed the same way
    _commit(client, pid, "spatial.template.update",
            {"template_id": tid, "template": _tpl(nodes_n=5),
             "expected_template_revision": 2})
    assert len(_list(client, pid)[0]["template"]["nodes"]) == 5


def test_template_duplicate_delete(client):
    pid = make_project(client)["id"]
    _create(client, pid, "T")
    tid = _tid(client, pid, "T")
    _commit(client, pid, "spatial.template.duplicate",
            {"template_id": tid, "name": "T copy"})
    dup = _list(client, pid)
    assert len(dup) == 2
    copy = next(t for t in dup if t["name"] == "T copy")
    assert copy["id"] != tid and copy["scope"] == "project"
    assert copy["provenance"]["duplicated_from"] == tid
    _commit(client, pid, "spatial.template.delete",
            {"template_id": copy["id"],
             "expected_template_revision": 1})
    assert [t["name"] for t in _list(client, pid)] == ["T"]
    # deleting while a stale revision is pinned refuses
    bad = _commit(client, pid, "spatial.template.delete",
                  {"template_id": tid,
                   "expected_template_revision": 77}, expect=422)
    assert "revision conflict" in bad.text


def test_template_validation_refusals(client):
    pid = make_project(client)["id"]
    for tpl, frag in [
        ({"version": 2}, "version"),
        (_tpl(nodes_n=1), "nodes"),
        ({**_tpl(), "segments": []}, "segments"),
        ({**_tpl(), "defaults": {"mode": "sideways"}}, "mode"),
        ({**_tpl(), "nodes": [{"x": 5.0, "y": 0.0}, {"x": 1, "y": 1}]},
         "must be a number"),
    ]:
        r = _preview(client, pid, "spatial.template.create",
                     {"name": "bad", "template": tpl}, expect=422)
        assert frag in r.text, (tpl, r.text)


def test_template_backup_roundtrip_and_scope(client):
    """Project-scoped templates ride the v11 backup package with fresh
    identities; shared-scope rows are global and never packaged."""
    pid = make_project(client)["id"]
    _create(client, pid, "carried")
    _create(client, pid, "global", scope="shared")
    tid = _tid(client, pid, "carried")
    from tests.test_a6_assembly import _export_import
    pid2 = _export_import(client, pid)
    names = {t["name"]: t for t in _list(client, pid2)}
    assert "carried" in names
    assert names["carried"]["id"] != tid          # fresh identity
    assert names["carried"]["scope"] == "project"
    # the shared row is also visible (global), still shared-scoped
    assert names["global"]["scope"] == "shared"


def test_template_project_duplicate(client):
    pid = make_project(client)["id"]
    _create(client, pid, "T")
    tid = _tid(client, pid, "T")
    _commit(client, pid, "project.duplicate", {"name": "P2"})
    r = client.get("/api/projects")
    assert r.status_code == 200
    pid2 = next(p["id"] for p in r.json()
                if p.get("name") == "P2" and p["id"] != pid)
    t2 = [t for t in _list(client, pid2) if t["name"] == "T"]
    assert len(t2) == 1 and t2[0]["id"] != tid
    assert t2[0]["provenance"]["duplicated_from"] == tid


def test_v10_application_refuses_current_package(client):
    """A v10 reader refuses a current-format package at the manifest
    gate — no silent entity-data loss on downgrade-incompatible
    packages (v11 at AVEP-3-I2; v12 at AVEP-3-I3; v13 at AVEP-3-I4;
    v15 at AVEP-4-I2; v16 at AVEP-4-I3)."""
    from app.domain import backup
    pid = make_project(client)["id"]
    _create(client, pid, "T")
    _commit(client, pid, "backup.export", {"kind": "backup"})
    job = client.get(f"/api/projects/{pid}/jobs").json()[0]
    done = wait_for_job(client, pid, job["id"], timeout=120)
    assert done["status"] == "succeeded", done.get("error")
    pkg = done["result_json"]["package_path"]
    assert backup.FORMAT_VERSION == 16
    # a v10 reader refuses the current manifest synchronously
    from unittest.mock import patch
    with patch.object(backup, "FORMAT_VERSION", 10):
        bad = client.post("/api/packages/import",
                          json={"package_path": str(pkg)})
    assert bad.status_code == 422 and "format_version 16" in bad.text


def test_current_reader_accepts_v10_package(client, tmp_path):
    """A current reader accepts a valid v10 package with legacy
    defaults — the newer entity tables (spatial_templates, cameras,
    camera_assignments) simply have no rows to restore
    (import reads entities.get(key, [])). The current→v10 direction
    stays refused; only forward reading is supported."""
    pid = make_project(client)["id"]
    _create(client, pid, "T")
    _commit(client, pid, "backup.export", {"kind": "backup"})
    job = client.get(f"/api/projects/{pid}/jobs").json()[0]
    done = wait_for_job(client, pid, job["id"], timeout=120)
    pkg = Path(done["result_json"]["package_path"])
    with zipfile.ZipFile(pkg) as zf:
        manifest = json.loads(zf.read("manifest.json"))

    # Synthesize the package a v10 exporter would have produced: same
    # entities minus the (then nonexistent) newer sections.
    v10 = tmp_path / "v10-pkg.atomicpkg"
    manifest["format_version"] = 10
    for k in ("spatial_templates", "cameras", "camera_assignments"):
        manifest["entities"].pop(k, None)
    with zipfile.ZipFile(pkg) as zin, \
            zipfile.ZipFile(v10, "w", zipfile.ZIP_DEFLATED) as zout:
        zout.writestr("manifest.json", json.dumps(manifest))
        for n in zin.namelist():
            if n.startswith("files/"):
                zout.writestr(n, zin.read(n))

    r = client.post("/api/packages/import", json={"package_path": str(v10)})
    assert r.status_code == 200, r.text
    done = wait_for_job(client, r.json()["project_id"], r.json()["job_id"],
                        timeout=120)
    assert done["status"] == "succeeded", done.get("error") or done
    # everything except the absent table restored; templates default empty
    assert _list(client, r.json()["project_id"]) == []
