"""Project backup / export / import as .atomicpkg packages.

Format (zip):
    manifest.json   — format_version, project row, all owned entity rows,
                      prompt draft, asset+version rows, per-file sha256/size
    files/<sha256>  — deduplicated immutable blobs, one per asset_file

Guarantees:
- Export streams files in 8 MiB chunks; nothing scales with project size.
- Import validates the manifest + verifies every blob's sha256 while it
  streams into staging, then commits all DB rows in ONE transaction —
  a failed or interrupted import leaves no half-project, only a
  `<name>.partial` staging dir the startup sweep removes.
- Zip entries are whitelisted; no path traversal (extract() is never used).
- Every imported entity id is remapped through a fresh map; embedded id
  references inside JSON blobs are rewritten by walking the structure.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import time
import zipfile
from pathlib import Path
from typing import Any, Callable, Iterator

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import (
    AnimChannel,
    AnimPreset,
    AssemblyItem,
    AssemblyPlan,
    Asset,
    AssetFile,
    AssetVersion,
    Camera,
    CameraAssignment,
    CameraFollow,
    Character,
    CompositeLayer,
    DialogueSegment,
    EntityAssetLink,
    Keyframe,
    Location,
    Mask,
    MotionClip,
    Project,
    PromptDraft,
    Scene,
    SceneCharacter,
    Screenplay,
    ScreenplayElement,
    ScreenplayScene,
    Shot,
    ShotCharacter,
    SpatialBinding,
    SpatialPath,
    SpatialTemplate,
    Timeline,
    TimelineClip,
    TimelineCrossfade,
    TimelineTrack,
    TrackingCameraBinding,
    TrackingObservation,
    TrackingTrack,
    World,
    new_id,
    utcnow,
)
from app.domain.storage import iter_chunks

# v2 adds scenes/shots/cast/entity-asset sections; v3 adds screenplay
# sections (A1); v4 adds keyframes (A3); v5 adds motion clips (A4);
# v6 adds dialogue segments (A5); v7 adds the timeline EDL
# (timelines/tracks/clips/crossfades) and A6 assembly plans/items —
# an applied first cut round-trips with the project. v8 adds
# anim_channels (I2 — per-clip animation state round-trips). v9 adds
# anim_presets (I4 — project-scoped user preset definitions
# round-trip; shared presets are global, never packaged; built-ins
# are a code registry, never rows). v10 adds spatial_paths +
# spatial_bindings (AVEP-3-I1 — authoritative spatial path geometry
# and per-clip motion bindings round-trip with identity remapping;
# spatial data is never silently omitted from packages). v11 adds
# spatial_templates (AVEP-3-I2 — durable user spatial-template
# definitions round-trip with identity remapping; shared templates
# are global, never packaged; built-in recipes are frontend code).
# v12 adds cameras + camera_assignments (AVEP-3-I3 — canonical camera
# definitions and shot-level activations round-trip with identity
# remapping; camera data is never silently omitted from packages).
# v13 adds camera_follows (AVEP-3-I4 — camera-follow configurations
# round-trip with identity remapping of their camera binding, target
# clip refs and path refs inside spec_json; follow data is never
# silently omitted from packages).
# v14 adds tracking_tracks + tracking_observations (AVEP-4-I1 —
# tracked targets and their per-frame observations round-trip with
# identity remapping of the source asset + clip/timeline bindings;
# spec-embedded source.asset_id remaps below; job refs in provenance
# are historical attribution, not live FKs).
# v15 adds mask_masks (AVEP-4-I2 — clip-scoped ordered mask stacks
# round-trip with identity remapping of the clip ref (column) and
# the spec-embedded binding.track_id below; mask data is never
# silently omitted from packages).
# v16 adds tracking_camera_bindings (AVEP-4-I3 — camera-bound
# tracking-camera configurations round-trip with identity remapping
# of the camera/timeline column refs and the spec-embedded
# targets[].track_id / targets[].clip_id refs below; binding data is
# never silently omitted from packages).
# v17 adds composite_layers (AVEP-4-I5 — clip-scoped composite/v1
# layer state round-trips with identity remapping of the clip ref
# (column) and the embedded matte.source_clip_id below; compositing
# data is never silently omitted from packages).
# Older packages still import — missing sections restore as empty.
FORMAT_VERSION = 17
# Iteration order is the restore order — dependencies come first
# (assets are restored separately BEFORE this loop because
# shots.thumbnail_asset_id and entity_assets.asset_id point at them).
ENTITY_TABLES = {
    "characters": Character,
    "worlds": World,
    "locations": Location,
    "scenes": Scene,
    "scene_characters": SceneCharacter,
    "shots": Shot,
    "shot_characters": ShotCharacter,
    # A3 — keyframes depend on shots (+ restored assets for results);
    # entity_assets stays last among shot children.
    "keyframes": Keyframe,
    # A4 — motion clips depend on shots + keyframes (start/end refs).
    "motion_clips": MotionClip,
    "entity_assets": EntityAssetLink,
    # A1 — screenplay documents reference scenes/locations/characters
    # above, so they restore last.
    "screenplays": Screenplay,
    "screenplay_scenes": ScreenplayScene,
    "screenplay_elements": ScreenplayElement,
    # A5 — dialogue segments reference screenplay elements/scenes,
    # storyboard scenes/shots, characters, and result assets — all
    # restored above.
    "dialogue_segments": DialogueSegment,
    # N/A6 — the timeline EDL: timelines depend only on the project;
    # tracks on their timeline; clips on tracks + restored assets/
    # versions/shots/scenes; crossfades on their clips.
    "timelines": Timeline,
    "timeline_tracks": TimelineTrack,
    "timeline_clips": TimelineClip,
    "timeline_crossfades": TimelineCrossfade,
    # I2 — clip animation channels bind their clip (restored above);
    # keyframe state is opaque JSON on the row and rides untouched.
    "anim_channels": AnimChannel,
    # AVEP-3-I1 — spatial paths are project entities (restore before
    # the bindings that reference them via the RESTRICT path_id FK);
    # bindings bind their clip (restored above) + their path. Both
    # remap ids like every other packaged row.
    "spatial_paths": SpatialPath,
    "spatial_bindings": SpatialBinding,
    # AVEP-3-I2 — durable user spatial templates are project entities;
    # shared templates (project_id NULL) are global and never packaged;
    # provenance path refs are historical attribution, not live FKs.
    "spatial_templates": SpatialTemplate,
    # AVEP-3-I3 — cameras are project entities whose specs may embed a
    # spatial-path reference (remapped on import); assignments bind
    # timeline + shot + camera — all restored above.
    "cameras": Camera,
    "camera_assignments": CameraAssignment,
    # AVEP-3-I4 — follow configurations bind their camera (restored
    # above); spec-embedded clip/path refs remap below.
    "camera_follows": CameraFollow,
    # I4 — project-scoped preset definitions. The template is opaque
    # validated JSON; provenance clip/entity refs are historical
    # attribution, not live FKs. Shared presets (project_id NULL) are
    # global and never packaged; built-ins are code, not rows.
    "anim_presets": AnimPreset,
    # A6 — assembly plans bind a timeline; items bind the plan plus
    # shots/scenes/dialogue/motion clips/assets/tracks/clips — every
    # dependency restores above.
    "assembly_plans": AssemblyPlan,
    "assembly_items": AssemblyItem,
    # AVEP-4-I1 — tracks bind a restored source asset (+ optional
    # timeline/clip, restored above); observations bind their track.
    "tracking_tracks": TrackingTrack,
    "tracking_observations": TrackingObservation,
    # AVEP-4-I2 — mask rows bind their clip (restored above);
    # spec-embedded binding.track_id remaps below like every other
    # document reference.
    "mask_masks": Mask,
    # AVEP-4-I3 — tracking-camera bindings bind their camera +
    # timeline (restored above); spec-embedded track/clip refs remap
    # below like every other document reference.
    "tracking_camera_bindings": TrackingCameraBinding,
    # AVEP-4-I5 — composite layer rows bind their clip (restored
    # above); the matte.source_clip_id ref inside matte_json remaps
    # below like every other embedded reference.
    "composite_layers": CompositeLayer,
}


class PackageError(Exception):
    """Raised for invalid/corrupt/incomplete packages."""


# Settings keys carrying authorization or machine-bound state — they
# must never cross a package boundary into an imported project:
#   providers — per-project provider overrides merge {enabled,
#               settings, region} (registry.effective_for_project);
#               enablement is an authorization decision the user makes
#               per project, and endpoint/region settings are machine
#               config. An imported project re-derives providers from
#               app config + explicit approval, never from a file.
_IMPORT_STRIP_KEYS = frozenset({"providers"})
# Defensive: no secret-shaped key ever crosses — credentials live in
# the DPAPI vault by contract, but a hand-built package is untrusted
# input and must not be able to smuggle them into project settings.
_IMPORT_STRIP_KEY_PARTS = ("credential", "secret", "token", "password",
                           "api_key", "apikey", "private_key")


def _import_settings(src: dict | None) -> dict:
    """Project settings allowed to cross a package boundary: user
    preferences and workflow progress (wizard, first_film,
    import_behavior, format picks) only."""
    out: dict = {}
    for k, v in (src or {}).items():
        kl = str(k).lower()
        if k in _IMPORT_STRIP_KEYS:
            continue
        if any(part in kl for part in _IMPORT_STRIP_KEY_PARTS):
            continue
        out[k] = v
    return out


class ProgressReporter:
    """Byte-level progress for a streaming file operation.

    The adapter calls `tick(n)` after every chunk; the reporter emits a
    throttled detail dict (bytes_done, bytes_total, current_file,
    rate_bps, eta_seconds, elapsed_seconds) at most every `interval`
    seconds — plus a final forced emit at 100%. ETA is only reported
    once enough bytes have flowed to make the rate meaningful."""

    def __init__(self, total_bytes: int, cb: Callable[[dict], None] | None = None,
                 interval: float = 0.25):
        self.total = max(int(total_bytes), 1)
        self.done = 0
        self.current_file = ""
        self._cb = cb
        self._interval = interval
        self._start = time.monotonic()
        self._last_emit = 0.0

    def set_file(self, name: str) -> None:
        self.current_file = name

    def snapshot(self) -> dict:
        """Current progress detail — safe to call from any thread."""
        elapsed = max(time.monotonic() - self._start, 1e-6)
        rate = self.done / elapsed
        remaining = max(self.total - self.done, 0)
        eta = remaining / rate if (rate > 0 and self.done > 1_000_000) else None
        return {
            "bytes_done": self.done,
            "bytes_total": self.total,
            "current_file": self.current_file,
            "rate_bps": round(rate),
            "eta_seconds": round(eta, 1) if eta is not None else None,
            "elapsed_seconds": round(elapsed, 1),
        }

    def tick(self, n: int = 0, *, force: bool = False) -> None:
        self.done += n
        if self._cb is None:
            return
        now = time.monotonic()
        if not force and now - self._last_emit < self._interval:
            return
        self._last_emit = now
        self._cb(self.snapshot())


# ---------- serialization ----------

def _row_dict(row) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for col in row.__table__.columns:
        val = getattr(row, col.name)
        if hasattr(val, "isoformat"):
            val = val.isoformat()
        out[col.name] = val
    return out


def project_manifest(session: Session, project) -> tuple[dict, list[AssetFile]]:
    """Serialize the whole project. Returns (manifest, files-to-include)."""
    entities: dict[str, list[dict]] = {}
    for key, model in ENTITY_TABLES.items():
        entities[key] = [
            _row_dict(r)
            for r in session.execute(
                select(model).where(model.project_id == project.id)
            ).scalars()
        ]
    draft = session.execute(
        select(PromptDraft).where(PromptDraft.project_id == project.id)
    ).scalar_one_or_none()

    assets = session.execute(
        select(Asset).where(Asset.project_id == project.id, Asset.status != "deleted")
    ).scalars().all()
    versions = session.execute(
        select(AssetVersion)
        .join(Asset, AssetVersion.asset_id == Asset.id)
        .where(Asset.project_id == project.id)
    ).scalars().all()

    files: dict[str, AssetFile] = {}
    for v in versions:
        af = session.get(AssetFile, v.sha256)
        if af is not None and af.status == "ready":
            files[af.sha256] = af

    manifest = {
        "format_version": FORMAT_VERSION,
        "app": "atomic-dream-engine",
        "created_at": utcnow().isoformat(),
        "project": _row_dict(project),
        "prompt_draft": _row_dict(draft) if draft else None,
        "entities": entities,
        "assets": [_row_dict(a) for a in assets],
        "asset_versions": [_row_dict(v) for v in versions],
        "files": [
            {"sha256": af.sha256, "byte_size": af.byte_size, "arcname": f"files/{af.sha256}"}
            for af in files.values()
        ],
    }
    return manifest, list(files.values())


def export_package(
    session_factory, project_id: str, dest: Path, storage,
    progress: Callable[[float, str], None] | None = None,
    cancel_check: Callable[[], None] | None = None,
    reporter: ProgressReporter | None = None,
) -> tuple[dict, str, int]:
    """Stream a .atomicpkg to `dest` atomically (tmp → replace).
    Returns (manifest, package_sha256, byte_size).
    cancel_check() is invoked between chunks — raising aborts cleanly."""
    with session_factory() as session:
        project = session.get(Project, project_id)
        manifest, files = project_manifest(session, project)
        file_paths = {af.sha256: storage.file_path(session, af) for af in files}

    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".partial")
    total = sum(af.byte_size for af in files) or 1
    done = 0
    h = hashlib.sha256()
    try:
        with open(tmp, "wb") as raw:

            class _Tee:
                def write(self, b):
                    raw.write(b)
                    h.update(b)
                    return len(b)

                def flush(self):
                    raw.flush()

            with zipfile.ZipFile(_Tee(), "w", compression=zipfile.ZIP_DEFLATED, allowZip64=True) as zf:
                zf.writestr("manifest.json", json.dumps(manifest, indent=1, default=str))
                for af in files:
                    if cancel_check:
                        cancel_check()
                    src = file_paths[af.sha256]
                    if progress:
                        progress(done / total, f"Packing {af.sha256[:8]}…")
                    if reporter:
                        reporter.set_file(af.sha256[:12])
                    with zf.open(f"files/{af.sha256}", "w") as out, open(src, "rb") as srcf:
                        for chunk in iter_chunks(srcf):
                            if cancel_check:
                                cancel_check()
                            out.write(chunk)
                            done += len(chunk)
                            if reporter:
                                reporter.tick(len(chunk))
            raw.flush()
            try:
                os.fsync(raw.fileno())
            except OSError:
                pass
        tmp.replace(dest)
        if reporter:
            reporter.tick(0, force=True)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return manifest, h.hexdigest(), dest.stat().st_size


# ---------- import ----------

def read_manifest(pkg: Path) -> dict:
    try:
        with zipfile.ZipFile(pkg) as zf:
            if "manifest.json" not in zf.namelist():
                raise PackageError("not an Atomic package (missing manifest.json)")
            data = json.loads(zf.read("manifest.json"))
    except zipfile.BadZipFile:
        raise PackageError("not a zip package") from None
    except (KeyError, json.JSONDecodeError):
        raise PackageError("corrupt manifest.json") from None
    fv = data.get("format_version")
    if not isinstance(fv, int) or fv < 1 or fv > FORMAT_VERSION:
        raise PackageError(f"unsupported format_version {data.get('format_version')}")
    if not data.get("project"):
        raise PackageError("manifest has no project section")
    return data


MAX_MANIFEST_FILES = 200_000      # generous ceiling; real packages are far smaller
MAX_PACKAGE_TOTAL_BYTES = 1 << 40  # 1 TiB declared-total ceiling


def _unsafe_member_name(entry: str) -> bool:
    """True for any traversal or absolute anchor in a zip member name.

    Checked on both separators — zip names are posix-typed but Windows
    extractors also honor ``\\`` — and on string form so drive-less
    roots (``/x``, ``\\\\host``, ``C:\\x``) can't slip past pathlib's
    platform-relative ``is_absolute``.
    """
    if not entry or entry != entry.strip():
        return True
    parts = [p for p in entry.replace("\\", "/").split("/") if p]
    if ".." in parts:
        return True
    if entry.startswith(("/", "\\")):
        return True
    if len(entry) >= 2 and entry[1] == ":":
        return True
    return False


def _validate_manifest_files(manifest: dict) -> None:
    """Strict manifest field checks — refusal happens BEFORE any blob is
    extracted or any row is written. Enforces: each files[] entry carries
    a 64-hex sha256, a non-negative int byte_size, and the canonical
    ``files/<sha256>`` arcname (so the manifest can only reference
    whitelisted members); no duplicate arcnames; bounded count and
    declared total (a lying manifest can't size a disk-fill)."""
    files = manifest.get("files", [])
    if not isinstance(files, list) or len(files) > MAX_MANIFEST_FILES:
        raise PackageError("manifest files list missing or oversized")
    seen_arcs: set[str] = set()
    total = 0
    for f in files:
        if not isinstance(f, dict):
            raise PackageError("manifest file entry malformed")
        sha = f.get("sha256")
        if not isinstance(sha, str) or len(sha) != 64 or \
                any(c not in "0123456789abcdef" for c in sha):
            raise PackageError("manifest file entry has invalid sha256")
        size = f.get("byte_size")
        if not isinstance(size, int) or isinstance(size, bool) or size < 0:
            raise PackageError("manifest file entry has invalid byte_size")
        arc = f.get("arcname")
        if arc != f"files/{sha}":
            raise PackageError(
                "manifest file entry has non-canonical arcname — "
                "only files/<sha256> members may be referenced")
        if arc in seen_arcs:
            raise PackageError("manifest has duplicate arcname")
        seen_arcs.add(arc)
        total += size
        if total > MAX_PACKAGE_TOTAL_BYTES:
            raise PackageError("package declared size exceeds ceiling")


def _remap_ids(obj: Any, id_map: dict[str, str]) -> Any:
    """Walk JSON-like structure; replace any string equal to a mapped id."""
    if isinstance(obj, dict):
        return {k: _remap_ids(v, id_map) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_remap_ids(v, id_map) for v in obj]
    if isinstance(obj, str):
        return id_map.get(obj, obj)
    return obj


def import_package(
    session_factory, pkg: Path, storage, *,
    project_id_override: str | None = None,
    name_suffix: str = "",
    progress: Callable[[float, str], None] | None = None,
    cancel_check: Callable[[], None] | None = None,
    reporter: ProgressReporter | None = None,
) -> dict:
    """Import a package into a NEW project (or into `project_id_override`
    for restore). Returns stats + new project id.
    cancel_check() between chunks — a cancel leaves the staging dir
    removed and no partial project committed."""
    manifest = read_manifest(pkg)
    files_meta = {f["sha256"]: f for f in manifest.get("files", [])}
    _validate_manifest_files(manifest)

    staging = pkg.parent / (pkg.name + ".staging")
    staging.mkdir(parents=True, exist_ok=True)
    try:
        extracted: dict[str, Path] = {}
        total = sum(f["byte_size"] for f in manifest.get("files", [])) or 1
        done = 0
        with zipfile.ZipFile(pkg) as zf:
            namelist = zf.namelist()
            if len(namelist) != len(set(namelist)):
                raise PackageError("package contains duplicate members")
            if len(namelist) > MAX_MANIFEST_FILES + 8:
                raise PackageError(
                    f"package has {len(namelist)} members — "
                    f"limit is {MAX_MANIFEST_FILES}")
            names = set(namelist)
            for entry in names:
                # Traversal/absolute names are refused for EVERY member —
                # a hostile name is never silently ignored. Checked on
                # BOTH separators: zip names are posix-typed but '\'
                # slips past posix parsing on Windows, and pathlib's
                # is_absolute misses drive-less roots.
                if _unsafe_member_name(entry):
                    raise PackageError(f"unsafe archive member: {entry}")
                if entry != "manifest.json" and not entry.startswith("files/"):
                    continue  # whitelist — ignore unexpected members
            for sha, meta in files_meta.items():
                if cancel_check:
                    cancel_check()
                arc = meta["arcname"]
                if arc not in names:
                    raise PackageError(f"package is missing blob {sha[:8]}")
                out_path = staging / sha
                h = hashlib.sha256()
                size = 0
                if reporter:
                    reporter.set_file(sha[:12])
                try:
                    with zf.open(arc) as src, open(out_path, "wb") as out:
                        for chunk in iter_chunks(src):
                            if cancel_check:
                                cancel_check()
                            h.update(chunk)
                            size += len(chunk)
                            # Bomb discipline: refuse the instant the stream
                            # exceeds the DECLARED size — a corrupted/lying
                            # manifest can't fill the disk while hashing.
                            if size > meta["byte_size"]:
                                raise PackageError(
                                    f"blob {sha[:8]} exceeds declared size "
                                    "(package corrupt or hostile)")
                            out.write(chunk)
                            if reporter:
                                reporter.tick(len(chunk))
                except zipfile.BadZipFile as e:
                    raise PackageError(
                        f"corrupt member {arc}: {e}") from None
                if size != meta["byte_size"]:
                    raise PackageError(
                        f"blob {sha[:8]} size mismatch: declared "
                        f"{meta['byte_size']}, got {size}")
                if h.hexdigest() != sha:
                    raise PackageError(f"hash mismatch on blob {sha[:8]} (corrupt package)")
                extracted[sha] = out_path
                done += meta["byte_size"]
                if progress:
                    progress(min(done / total, 0.9), f"Verified {sha[:8]}…")

        with session_factory() as session:
            src_project = manifest["project"]
            id_map: dict[str, str] = {}

            def map_id(old: str | None) -> str | None:
                if old is None:
                    return None
                return id_map.setdefault(old, new_id())

            if project_id_override:
                new_project = session.get(Project, project_id_override)
                if new_project is None:
                    raise PackageError("target project for restore not found")
                # Fill the stub with the packaged project's fields.
                for f in ("name", "template", "kind", "aspect_ratio", "width",
                          "height", "fps_num", "fps_den", "style"):
                    setattr(new_project, f, src_project.get(f) or getattr(new_project, f))
                # Restore packaged settings (wizard progress, format
                # prefs, …) without losing the stub's import_source
                # provenance — authorization/machine-bound keys are
                # stripped by _import_settings; user data is never
                # silently dropped.
                new_project.settings_json = {
                    **_import_settings(src_project.get("settings_json")),
                    **(new_project.settings_json or {}),
                    "imported_from": src_project.get("id"),
                }
            else:
                new_project = Project(
                    id=new_id(),
                    name=(src_project["name"] + name_suffix)[:200],
                    status="active",
                    template=src_project.get("template", "blank"),
                    kind=src_project.get("kind", "movie"),
                    aspect_ratio=src_project.get("aspect_ratio", "16:9"),
                    width=src_project.get("width", 1920),
                    height=src_project.get("height", 1080),
                    fps_num=src_project.get("fps_num", 24),
                    fps_den=src_project.get("fps_den", 1),
                    style=src_project.get("style", "none"),
                    settings_json={**_import_settings(src_project.get("settings_json")),
                                   "imported_from": src_project.get("id")},
                    revision=1,
                )
                session.add(new_project)
            session.flush()

            # Files → CAS FIRST (dedupe: existing shas are reused without
            # copy), then asset rows/versions — entity tables restored later
            # reference them (shots.thumbnail_asset_id, entity_assets).
            default_loc = storage.get_location(session, None)
            asset_id_map: dict[str, str] = {}
            version_id_map: dict[str, str] = {}
            for v in manifest.get("asset_versions", []):
                sha = v["sha256"]
                if sha in extracted and session.get(AssetFile, sha) is None:
                    storage.ingest(session, extracted[sha], location=default_loc)
            for a in manifest.get("assets", []):
                a = dict(a)
                old_id = a.pop("id")
                a["id"] = map_id(old_id)
                asset_id_map[old_id] = a["id"]
                a["project_id"] = new_project.id
                cur = a.pop("current_version_id", None)
                a.pop("created_at", None)
                a = _remap_ids(a, id_map)
                if not a.get("sha256") or (a["sha256"] not in extracted and session.get(AssetFile, a["sha256"]) is None):
                    a["status"] = "missing"
                session.add(Asset(**a))
                session.flush()
                versions = [v for v in manifest["asset_versions"] if v["asset_id"] == old_id]
                for v in versions:
                    v = dict(v)
                    old_vid = v.pop("id")
                    v["id"] = map_id(old_vid)
                    version_id_map[old_vid] = v["id"]
                    v["asset_id"] = a["id"]
                    v.pop("created_at", None)
                    session.add(AssetVersion(**v))
                session.flush()
                if cur and cur in version_id_map:
                    session.get(Asset, a["id"]).current_version_id = version_id_map[cur]

            # Entity rows — remap every id, then rewrite embedded refs.
            # ENTITY_TABLES order is FK-dependency order; flush per table
            # so parents exist before children insert.
            item_key_remap: dict[str, str] = {}
            for key, model in ENTITY_TABLES.items():
                for row in manifest["entities"].get(key, []):
                    row = dict(row)
                    old_id = row.pop("id")
                    row["id"] = map_id(old_id)
                    row["project_id"] = new_project.id
                    for col in ("created_at", "updated_at"):
                        row.pop(col, None)
                    row = _remap_ids(row, id_map)
                    if key in ("keyframes", "motion_clips",
                               "dialogue_segments"):
                        # Job rows are not packaged; the result asset
                        # link (remapped above) is the durable record.
                        row["generate_job_id"] = None
                    if key == "timelines":
                        # Undo/redo stacks point at entity_revisions,
                        # which are never packaged — reset them.
                        row["undo_stack_json"] = []
                        row["redo_stack_json"] = []
                    if key == "timeline_clips":
                        # provenance refs may dangle if the shot/scene
                        # was archived after apply — SET NULL keeps the
                        # clip usable in the restored project.
                        pass
                    if key == "cameras":
                        # AVEP-3-I3 — the embedded path-binding ref
                        # inside spec_json must remap like the column
                        # refs _remap_ids already rewrote. A dangling
                        # ref survives as-is (resolution treats it
                        # as inert — never silently fabricated).
                        try:
                            spec = json.loads(row.get("spec_json") or "{}")
                        except (TypeError, ValueError):
                            spec = {}
                        pb = spec.get("path")
                        if isinstance(pb, dict) and pb.get("path_id") in id_map:
                            pb["path_id"] = id_map[pb["path_id"]]
                            row["spec_json"] = json.dumps(spec, sort_keys=True)
                    if key == "camera_follows":
                        # AVEP-3-I4 — target clip refs and the path
                        # constraint ref inside spec_json remap to the
                        # restored identities (camera_id is a column
                        # ref — _remap_ids already rewrote it).
                        try:
                            spec = json.loads(row.get("spec_json") or "{}")
                        except (TypeError, ValueError):
                            spec = {}
                        changed = False
                        for t in spec.get("targets") or []:
                            if (isinstance(t, dict)
                                    and t.get("clip_id") in id_map):
                                t["clip_id"] = id_map[t["clip_id"]]
                                changed = True
                        pth = spec.get("path")
                        if (isinstance(pth, dict)
                                and pth.get("path_id") in id_map):
                            pth["path_id"] = id_map[pth["path_id"]]
                            changed = True
                        if changed:
                            row["spec_json"] = json.dumps(
                                spec, sort_keys=True)
                    if key == "tracking_tracks":
                        # AVEP-4-I1 — the embedded source asset ref
                        # inside spec_json remaps like the column
                        # refs _remap_ids already rewrote.
                        try:
                            spec = json.loads(row.get("spec_json") or "{}")
                        except (TypeError, ValueError):
                            spec = {}
                        src = spec.get("source")
                        if (isinstance(src, dict)
                                and src.get("asset_id") in id_map):
                            src["asset_id"] = id_map[src["asset_id"]]
                            row["spec_json"] = json.dumps(
                                spec, sort_keys=True)
                    if key == "mask_masks":
                        # AVEP-4-I2 — the spec-embedded tracking
                        # binding (binding.track_id) remaps like the
                        # column refs _remap_ids already rewrote; a
                        # track the package never carried leaves the
                        # binding declared-but-unresolvable, the same
                        # honest state a live deletion produces.
                        try:
                            spec = json.loads(row.get("spec_json") or "{}")
                        except (TypeError, ValueError):
                            spec = {}
                        bnd = spec.get("binding")
                        if (isinstance(bnd, dict)
                                and bnd.get("track_id") in id_map):
                            bnd["track_id"] = id_map[bnd["track_id"]]
                            row["spec_json"] = json.dumps(
                                spec, sort_keys=True)
                    if key == "tracking_camera_bindings":
                        # AVEP-4-I3 — spec-embedded target refs
                        # (track_id required, clip_id optional) remap
                        # to the restored identities; a track the
                        # package never carried leaves the target
                        # declared-but-unresolvable, the same honest
                        # state a live deletion produces.
                        try:
                            spec = json.loads(row.get("spec_json") or "{}")
                        except (TypeError, ValueError):
                            spec = {}
                        changed = False
                        for t in spec.get("targets") or []:
                            if isinstance(t, dict):
                                if t.get("track_id") in id_map:
                                    t["track_id"] = id_map[t["track_id"]]
                                    changed = True
                                if (t.get("clip_id") is not None
                                        and t.get("clip_id") in id_map):
                                    t["clip_id"] = id_map[t["clip_id"]]
                                    changed = True
                        if changed:
                            row["spec_json"] = json.dumps(
                                spec, sort_keys=True)
                    if key == "composite_layers":
                        # AVEP-4-I5 — the matte source ref inside
                        # matte_json remaps like the column refs
                        # _remap_ids already rewrote; a source clip
                        # the package never carried leaves the matte
                        # declared-but-unresolvable, the same honest
                        # state a live deletion produces.
                        try:
                            mt = json.loads(
                                row.get("matte_json") or "{}")
                        except (TypeError, ValueError):
                            mt = {}
                        if (isinstance(mt, dict)
                                and mt.get("source_clip_id") in id_map):
                            mt["source_clip_id"] = id_map[
                                mt["source_clip_id"]]
                            row["matte_json"] = json.dumps(
                                mt, sort_keys=True)
                    if key == "tracking_observations":
                        # Job ids are not packaged (job rows are local
                        # execution records) — strip them from
                        # provenance; they were historical attribution,
                        # not live FKs.
                        try:
                            prov = json.loads(
                                row.get("provenance_json") or "{}")
                        except (TypeError, ValueError):
                            prov = {}
                        if isinstance(prov, dict) and "job_id" in prov:
                            prov.pop("job_id", None)
                            row["provenance_json"] = json.dumps(
                                prov, sort_keys=True)
                    if key == "assembly_items":
                        # item_key is a composite 'kind:source_id' —
                        # _remap_ids can't rewrite it, so rebuild from
                        # the row's remapped refs. The source ref is
                        # kind-specific: shot-bound dialogue rows also
                        # carry shot_id, so order matters.
                        src = row.get("source_json") or {}
                        kind = row.get("kind")
                        key_id = (
                            row.get("shot_id") if kind == "shot"
                            else row.get("dialogue_id")
                            if kind == "dialogue"
                            else src.get("link_id"))
                        if key_id:
                            new_key = f"{kind}:{key_id}"
                            if row.get("item_key") != new_key:
                                item_key_remap[row["item_key"]] = new_key
                                row["item_key"] = new_key
                    session.add(model(**row))
                session.flush()

            if item_key_remap:
                # Composite item keys inside plan_json/applied_json —
                # rekey them to the remapped ids.
                for plan in session.execute(
                        select(AssemblyPlan).where(
                            AssemblyPlan.project_id == new_project.id)
                ).scalars().all():
                    pj = dict(plan.plan_json or {})
                    for section in ("items", "removed"):
                        for it in pj.get(section) or []:
                            if it.get("key") in item_key_remap:
                                it["key"] = item_key_remap[it["key"]]
                    plan.plan_json = pj
                    aj = dict(plan.applied_json or {})
                    aj["items"] = {
                        item_key_remap.get(k, k): v
                        for k, v in (aj.get("items") or {}).items()}
                    plan.applied_json = aj
                    session.add(plan)
                session.flush()

            if manifest.get("prompt_draft") and not project_id_override:
                d = dict(manifest["prompt_draft"])
                session.add(PromptDraft(
                    id=new_id(), project_id=new_project.id,
                    text=d.get("text", ""), scope=d.get("scope", "this_take"),
                ))

            if cancel_check:
                cancel_check()
            session.commit()
            stats = {
                "project_id": new_project.id,
                "characters": len(manifest["entities"].get("characters", [])),
                "worlds": len(manifest["entities"].get("worlds", [])),
                "locations": len(manifest["entities"].get("locations", [])),
                "scenes": len(manifest["entities"].get("scenes", [])),
                "shots": len(manifest["entities"].get("shots", [])),
                "assets": len(manifest.get("assets", [])),
                "files_verified": len(extracted),
            }
        return stats
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def _sweep_dir(base: Path) -> int:
    """Remove *.staging / *.partial leftovers directly inside `base`."""
    removed = 0
    for pattern in ("*.staging", "*.partial"):
        for p in base.glob(pattern):
            try:
                if p.is_dir():
                    shutil.rmtree(p, ignore_errors=True)
                else:
                    p.unlink()
                removed += 1
            except OSError:
                pass
    return removed


def sweep_staging(base: Path) -> int:
    """Remove *.staging / *.partial leftovers anywhere under `base`."""
    removed = _sweep_dir(base)
    for pattern in ("*.staging", "*.partial"):
        for p in base.rglob(pattern):
            try:
                if p.is_dir():
                    shutil.rmtree(p, ignore_errors=True)
                else:
                    p.unlink()
                removed += 1
            except OSError:
                pass
    return removed


def sweep_backup_destinations(session, settings) -> int:
    """Crash-recovery sweep over every directory a backup op could have
    left temp artifacts in: the built-in dir, the app-default override,
    every per-project override, and the data dir. Never touches files
    that don't match the *.staging / *.partial patterns."""
    from app.domain.backup_dest import _app_default
    dirs: set[Path] = {Path(settings.backups_dir), Path(settings.data_dir)}
    app_dir = _app_default(session)
    if app_dir:
        dirs.add(Path(app_dir))
    for (bd,) in session.execute(
        select(Project.backup_dir).where(Project.backup_dir.is_not(None))
    ).all():
        dirs.add(Path(bd))
    removed = 0
    for d in dirs:
        try:
            if d.is_dir():
                removed += _sweep_dir(d)
        except OSError:
            continue
    return removed
