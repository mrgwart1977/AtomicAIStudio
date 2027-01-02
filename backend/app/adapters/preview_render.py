"""P-4 — rendered preview-segment adapter (durable job, FFmpeg).

Consumes the pinned EDL document + half-open global-frame interval +
versioned contract embedded in the job request by `timeline.preview.render`
commit. Renders the interval through the canonical `i5render/v1`
composite path — `tx.stage_subplan(plan, F, M)` windows evaluate
animation, spatial and camera/follow state on the ABSOLUTE timeline
domain (`tl_frame_origin`), so history-dependent behavior never resets
at a segment boundary.

Output is a video-only H.264/MP4: timeline audio keeps its existing
authoritative transport path — no secondary playback clock, no double
playback. The produced bytes publish atomically into CAS as derived
media (never `asset_versions`, never authoritative project content).

Scheduling: dedicated `preview` lane (one concurrent job), so preview
rendering can neither starve nor be starved by final-export jobs.
"""
from __future__ import annotations

import asyncio
import os
import shutil
from fractions import Fraction
from pathlib import Path
from typing import Any, AsyncIterator

from app.adapters.base import CapabilityProfile, JobCancelled, JobHandle
from app.db.models import AssetFile, PreviewSegment, Project, new_id
from app.domain.media import binaries, engine, supervise
from app.domain import motion_render as mr
from app.domain import preview as pvd
from app.domain import timeline_export as tx
from sqlalchemy import select


def _ordinary(msg: str) -> ValueError:
    exc = ValueError(msg)
    exc.ordinary_failure = True
    return exc


def _integrity(msg: str) -> ValueError:
    exc = ValueError(msg)
    exc.integrity_failure = True
    return exc


class PreviewRenderAdapter:
    # Same opt-in terminal-arbitration contract as timeline export —
    # a validly accepted cancellation preempts a masked natural exit.
    cancel_preempts_at_commit = True
    profile = CapabilityProfile(
        adapter_id="ops.preview.render",
        display_name="Render preview segment",
        adapter_kind="local",
        tasks=("preview",),
        supports={"profiles": tuple(pvd.PROFILES)},
        limits={"max_segment_frames": pvd.MAX_SEGMENT_FRAMES},
        lane="preview",
        resumable=True,
        requires_cloud=False,
        cost_model="free",
        notes="P-4 — bounded rendered preview segment of a pinned EDL "
              "interval through the canonical i5render/v1 engine. "
              "Video-only derived media in CAS — not a project asset, "
              "never referenced by exports or backups' file payloads.",
    )

    def __init__(self, session_factory, storage, settings):
        self._sf = session_factory
        self._storage = storage
        self._settings = settings

    async def validate(self, request: dict[str, Any]) -> list[str]:
        errs: list[str] = []
        edl = request.get("edl") or {}
        if request.get("profile") not in pvd.PROFILES:
            errs.append("profile must be one of "
                        + ", ".join(sorted(pvd.PROFILES)))
        fmt = edl.get("format")
        if fmt not in ("ade-edl/1", "ade-edl/2"):
            errs.append("edl must be an ade-edl/1 or ade-edl/2 document")
        s, e = request.get("start_frame"), request.get("end_frame")
        errs += pvd.admission(
            edl, s if isinstance(s, int) else -1,
            e if isinstance(e, int) else -1)
        if not request.get("fingerprint") or not request.get("contract"):
            errs.append("fingerprint and contract are required")
        return errs

    def _source_path(self, session, sha: str, clip_id: str) -> Path:
        af = session.get(AssetFile, sha)
        if af is None:
            raise _integrity(f"source bytes for clip {clip_id} are missing")
        p = self._storage.file_path(session, af)
        if not p.is_file():
            raise _integrity(
                f"source file for clip {clip_id} is unavailable ({p.name})")
        return p

    @staticmethod
    def _verify_bytes(p: Path, sha: str, clip_id: str) -> None:
        from app.domain.storage import hash_file
        actual, _ = hash_file(p)
        if actual != sha:
            raise _integrity(
                f"source bytes for clip {clip_id} do not match the "
                "pinned sha256 — refusing to render")

    @staticmethod
    def _cancel_preempts(r: dict[str, Any], handle: JobHandle,
                         *, cleanup=None) -> None:
        if r["cancelled"]:
            if cleanup is not None:
                cleanup()
            raise JobCancelled()
        if handle.cancel_event is not None \
                and handle.cancel_event.is_set():
            if cleanup is not None:
                cleanup()
            exc = JobCancelled()
            exc.diagnostics = {
                "superseded_natural_exit": r["exit"],
                "timed_out": r["timed_out"],
                "output_tail": (r["output_tail"] or "")[-300:],
            }
            raise exc

    async def _run_supervised(self, argv, *, handle: JobHandle,
                              timeout_s: float, cleanup=None) -> dict:
        r = await asyncio.to_thread(
            supervise.run, argv, timeout_s=timeout_s,
            cancel=handle.cancel_event)
        self._cancel_preempts(r, handle, cleanup=cleanup)
        return r

    def _mark_row(self, project_id: str, request: dict, status: str,
                  reason: str) -> None:
        with self._sf() as session:
            row = pvd.lookup(
                session, project_id,
                request.get("timeline_id") or "",
                request.get("fingerprint") or "")
            if row is not None:
                row.status = status
                row.error = reason[:400]
                session.commit()

    async def run(self, handle: JobHandle) -> AsyncIterator[dict[str, Any]]:
        req = handle.request
        edl: dict[str, Any] = req["edl"]
        clips = edl["clips"]
        start = int(req["start_frame"])
        end = int(req["end_frame"])
        profile_name = req["profile"]
        fp = req["fingerprint"]
        contract = req["contract"]
        work = Path(handle.work_dir)
        work.mkdir(parents=True, exist_ok=True)
        out_path = work / f"{handle.job_id}-segment.mp4"
        tl_fps = Fraction(int(edl.get("timebase", {}).get("num") or 24),
                          int(edl.get("timebase", {}).get("den") or 1))

        # Lifecycle row upsert (status=generating) — before any render,
        # so every accepted request leaves an honest row even when the
        # job refuses early.
        row_id = ""
        with self._sf() as session:
            row = pvd.lookup(session, handle.project_id,
                             req["timeline_id"], fp)
            if row is None:
                row = PreviewSegment(
                    id=new_id(), project_id=handle.project_id,
                    timeline_id=req["timeline_id"],
                    timeline_revision=int(
                        req.get("timeline_revision") or 0),
                    edl_sha256=req["edl_sha256"],
                    start_frame=start, end_frame=end,
                    fps_num=int(tl_fps.numerator),
                    fps_den=int(tl_fps.denominator),
                    profile=profile_name, fingerprint=fp,
                    contract_json=contract)
                session.add(row)
            row.status = "generating"
            row.error = None
            row.job_id = handle.job_id
            row_id = row.id
            session.commit()

        # Stale-at-execution: the pinned EDL sha is rechecked against the
        # committed timeline — a preview requested before an edit is
        # obsolete work; it must not burn a render or publish a
        # not-current segment.
        with self._sf() as session:
            from app.domain import timeline as tld
            try:
                tl = tld.get_timeline(
                    session, handle.project_id,
                    req.get("timeline_id") or "")
                cur_sha = pvd.edl_sha(session, tl)
            except Exception:
                cur_sha = None
            if cur_sha is not None and cur_sha != req["edl_sha256"]:
                self._mark_row(handle.project_id, req, "stale",
                               "timeline changed before render — "
                               "superseded by newer committed state")
                raise _ordinary(
                    "timeline changed since commit — the pinned EDL "
                    "sha no longer matches; re-request the preview")

        try:
            yield {"progress": 0.05, "stage": "resolving sources"}
            with self._sf() as s:
                paths = [self._source_path(s, c["sha256"], c["clip_id"])
                         for c in clips]
            seen: set[str] = set()
            for p, c in zip(paths, clips):
                if c["sha256"] not in seen:
                    await asyncio.to_thread(
                        self._verify_bytes, p, c["sha256"], c["clip_id"])
                    seen.add(c["sha256"])
            handle.check_cancel()

            yield {"progress": 0.12, "stage": "probing sources"}
            track_kind = {t["id"]: t.get("kind")
                          for t in edl.get("tracks") or []}
            sem = asyncio.Semaphore(8)

            async def _probe_one(c, p):
                prober = (engine.probe_audio
                          if track_kind.get(c.get("track_id")) == "audio"
                          else engine.probe)
                async with sem:
                    return await asyncio.to_thread(
                        prober, p, cancel=handle.cancel_event)

            probes = await asyncio.gather(
                *[_probe_one(c, p) for c, p in zip(clips, paths)])
            handle.check_cancel()
            for c, p, meta in zip(clips, paths, probes):
                if not meta.get("ok"):
                    raise ValueError(
                        f"probe failed for {p.name}: {meta.get('reason')}")
            probe_by_clip = {c["clip_id"]: m
                             for c, m in zip(clips, probes)}
            handle.check_cancel()

            yield {"progress": 0.2, "stage": "planning composite"}
            plan = tx.composite_plan(edl, probe_by_clip)
            for c in plan["clips"]:
                if not (probe_by_clip.get(c["clip_id"]) or {}).get("codec"):
                    raise _ordinary(
                        f"clip {c['clip_id']} has no decodable video "
                        "stream — cannot composite")
            if not plan["clips"]:
                raise _ordinary(
                    "no visible lane holds clips — nothing to composite")

            # Preview canvas: the authoritative 'source' export geometry
            # fitted inside the profile box — aspect preserved, never
            # upscaled. Normalized composition means reduced resolution
            # cannot alter framing, motion timing or canonical order.
            base = tx.composite_canvas(plan, "source", probe_by_clip)
            w, h = pvd.target_dims(base["width"], base["height"], profile_name)
            if w * h > pvd.MAX_PIXELS or w > pvd.MAX_WIDTH \
                    or h > pvd.MAX_HEIGHT:
                raise _ordinary(
                    f"preview dims {w}×{h} exceed the "
                    f"{pvd.MAX_WIDTH}×{pvd.MAX_HEIGHT} bound")
            canvas = {"width": w, "height": h,
                      "fps_num": base["fps_num"], "fps_den": base["fps_den"],
                      "profile": profile_name}
            if (w, h) != (int(contract.get("target_w") or 0),
                          int(contract.get("target_h") or 0)):
                raise _integrity(
                    f"computed preview dims {w}×{h} differ from the "
                    "contract's — refusing to render off-contract output")

            # I5 — full camera/follow evaluation at plan time on the
            # declared preview canvas; 'refuse' fallbacks, singular views
            # and the aggregate work bound surface here, before ffmpeg.
            plan["camera_eval"] = mr.program_camera(
                plan, plan["camera_ctx"], canvas, tl_fps)

            # Interval windows over [start, end): absolute-domain subplans.
            # An active camera forces the I5 expression bound per window.
            cam_eval = plan["camera_eval"]
            win_frames = (mr.CAMERA_STAGE_MAX_FRAMES
                          if cam_eval and cam_eval.get("active")
                          else pvd.MAX_SEGMENT_FRAMES)
            windows: list[tuple[int, int]] = []
            f = start
            while f < end:
                m = min(end, f + win_frames)
                windows.append((f, m))
                f = m

            # Source-overlap capacity per window — the same unique-source
            # bound `stage_windows` enforces (each overlapping source
            # costs one -i in the stage argv).
            path_of = {c["clip_id"]: c["sha256"] for c in clips}
            events: list[tuple[int, int, str]] = []
            for c in (plan["clips"]
                      + (plan.get("matte_clips") or [])):
                s0, e0 = c["start_frame"], c["occ_end_frame"]
                if s0 < end and e0 > start:
                    events.append((s0, e0, path_of[c["clip_id"]]))
            for F, M in windows:
                active = {p for s0, e0, p in events
                          if s0 < M and e0 > F}
                if len(active) > tx.STAGE_MAX_INPUTS:
                    raise _ordinary(
                        f"{len(active)} unique sources overlap inside "
                        f"[{F}, {M}) — exceeds the "
                        f"{tx.STAGE_MAX_INPUTS}-input stage capacity; "
                        "split the preview request")

            free = shutil.disk_usage(work).free
            est = int(req.get("est_output_bytes") or 0) or (
                8_000_000 // 8 * int((end - start) / float(tl_fps) + 1))
            if free < est + pvd.RESERVE_BYTES:
                raise _ordinary(
                    f"insufficient disk: need ~{(est + pvd.RESERVE_BYTES) // 1024 // 1024} MiB "
                    f"free, have {free // 1024 // 1024} MiB")

            dur_s = float(Fraction(end - start) / tl_fps)
            timeout_s = max(pvd.TIMEOUT_MIN_S, dur_s * 8.0)
            ffmpeg = binaries.ffmpeg()
            if ffmpeg is None:
                raise ValueError("ffmpeg is not resolvable")
            enc = await asyncio.to_thread(
                tx.h264_encoder, ffmpeg["path"], supervise.run)
            crf = int(pvd.PROFILES[profile_name]["crf"])

            yield {"progress": 0.3, "stage": "rendering"}
            clip_paths = {c["clip_id"]: str(p)
                          for c, p in zip(clips, paths)}
            script_path = work / f"{handle.job_id}-filter.txt"
            if len(windows) == 1:
                sub = tx.stage_subplan(plan, windows[0][0], windows[0][1])
                # Video-only: timeline audio keeps its authoritative
                # transport path; the segment must not carry audio.
                sub["audio_clips"] = []
                argv, graph = tx.build_composite_argv(
                    ffmpeg["path"], sub, clip_paths, canvas, crf,
                    str(out_path), encoder=enc,
                    script_path=str(script_path))
                script_path.write_text(graph, encoding="utf-8")
                r = await self._run_supervised(
                    argv, handle=handle, timeout_s=timeout_s,
                    cleanup=lambda: out_path.unlink(missing_ok=True))
                if r["exit"] != 0 or not out_path.is_file():
                    tail = (r["output_tail"] or "ffmpeg failed") \
                        .strip()[-300:]
                    out_path.unlink(missing_ok=True)
                    raise _ordinary(f"segment render failed: {tail}")
            else:
                interm: list[Path] = []
                list_path = work / f"{handle.job_id}-concat.txt"
                try:
                    for si, (F, M) in enumerate(windows):
                        handle.check_cancel()
                        sub = tx.stage_subplan(plan, F, M)
                        sub["audio_clips"] = []
                        ipath = (work /
                                 f"{handle.job_id}-stage{si}.mkv")
                        gpath = work / f"{handle.job_id}-g{si}.txt"
                        sargv, sgraph = tx.build_stage_argv(
                            ffmpeg["path"], sub, clip_paths,
                            canvas, str(ipath), str(gpath))
                        gpath.write_text(sgraph, encoding="utf-8")
                        r = await self._run_supervised(
                            sargv, handle=handle, timeout_s=timeout_s,
                            cleanup=lambda: ipath.unlink(missing_ok=True))
                        gpath.unlink(missing_ok=True)
                        if r["exit"] != 0 or not ipath.is_file():
                            ipath.unlink(missing_ok=True)
                            tail = (r["output_tail"] or
                                    "ffmpeg failed").strip()[-300:]
                            raise _ordinary(
                                f"stage {si} render failed: {tail}")
                        interm.append(ipath)
                        yield {"progress":
                               0.3 + 0.4 * (si + 1) / len(windows),
                               "stage": f"window {si + 1}/{len(windows)}"}
                    list_path.write_text(
                        tx.concat_list([str(p) for p in interm]),
                        encoding="utf-8")
                    argv = tx.build_final_argv(
                        ffmpeg["path"], str(list_path), dur_s,
                        str(out_path), encoder=enc, crf=crf,
                        has_audio=False, limiter=False)
                    r = await self._run_supervised(
                        argv, handle=handle, timeout_s=timeout_s,
                        cleanup=lambda: out_path.unlink(missing_ok=True))
                    if r["exit"] != 0 or not out_path.is_file():
                        out_path.unlink(missing_ok=True)
                        tail = (r["output_tail"] or
                                "final encode failed").strip()[-300:]
                        raise _ordinary(f"segment concat failed: {tail}")
                finally:
                    for p in interm:
                        p.unlink(missing_ok=True)
                    list_path.unlink(missing_ok=True)
            script_path.unlink(missing_ok=True)

            yield {"progress": 0.75, "stage": "validating segment"}
            handle.check_cancel()
            problems = await asyncio.to_thread(
                _validate_segment_bytes, out_path, contract,
                end - start, handle.cancel_event)
            if problems:
                out_path.unlink(missing_ok=True)
                raise ValueError("; ".join(problems))
            size = out_path.stat().st_size
            if size > pvd.MAX_JOB_BYTES:
                out_path.unlink(missing_ok=True)
                raise _ordinary(
                    f"segment {size} bytes exceeds the "
                    f"{pvd.MAX_JOB_BYTES}-byte job bound")

            yield {"progress": 0.9, "stage": "publishing segment"}
            pmeta = await asyncio.to_thread(engine.probe, out_path)
            with self._sf() as session:
                project = session.get(Project, handle.project_id)
                loc = self._storage.get_location(
                    session,
                    project.storage_location_id if project else None)
                if loc is None:
                    raise ValueError("no storage location configured")
                af = self._storage.ingest(
                    session, out_path, location=loc,
                    cancel_check=handle.check_cancel)
                row = session.get(PreviewSegment, row_id)
                row.segment_sha256 = af.sha256
                row.byte_size = af.byte_size
                row.media_json = pmeta
                row.status = "ready"
                row.error = None
                session.commit()
                # Aggregate cap — evict LRU AFTER the new segment lands
                # (never the row just published; oldest first).
                used = pvd.aggregate_bytes(session, handle.project_id)
                quota = pvd.project_quota(session, project)
                if used > quota:
                    rows = session.execute(
                        select(PreviewSegment).where(
                            PreviewSegment.project_id
                            == handle.project_id,
                            PreviewSegment.status == "ready",
                            PreviewSegment.id != row.id)).scalars().all()
                    over = used - quota
                    rows.sort(
                        key=lambda r2: (r2.last_used_at
                                        or r2.created_at))
                    for old in rows:
                        if over <= 0:
                            break
                        over -= old.byte_size or 0
                        pvd.delete_row(session, self._storage, old)
                    session.commit()
        except JobCancelled:
            self._mark_row(handle.project_id, req, "stale", "cancelled")
            out_path.unlink(missing_ok=True)
            raise
        except Exception as exc:
            self._mark_row(handle.project_id, req, "failed", str(exc))
            out_path.unlink(missing_ok=True)
            raise

        yield {"done": True, "output": {
            "no_asset": True,
            "result": {"segment_id": row_id,
                       "fingerprint": fp,
                       "sha256": af.sha256,
                       "byte_size": af.byte_size,
                       "start_frame": start, "end_frame": end,
                       "width": w, "height": h,
                       "profile": profile_name}}}


def _validate_segment_bytes(out: Path, contract: dict,
                            expected_frames: int,
                            cancel) -> list[str]:
    """Verify the produced file BEFORE publication: decodable, the
    contract's exact dims/rate, and exactly the requested frame count
    (decoded count, not a container hint)."""
    problems: list[str] = []
    meta = engine.probe(out)
    if not meta.get("ok"):
        return [f"produced segment fails probe: {meta.get('reason')}"]
    if (meta.get("width"), meta.get("height")) != (
            contract["target_w"], contract["target_h"]):
        problems.append(
            f"produced dims {meta.get('width')}×{meta.get('height')} "
            f"≠ contract {contract['target_w']}×{contract['target_h']}")
    want_fps = contract["fps_num"] / contract["fps_den"]
    got_fps = float(meta.get("fps") or 0)
    if abs(got_fps - want_fps) > want_fps * 0.001:
        problems.append(
            f"produced rate {got_fps} fps ≠ contract {want_fps} fps")
    cnt = engine.count_decoded_frames(out, timeout_s=120.0, cancel=cancel)
    if not cnt.get("ok"):
        problems.append(
            f"decoded frame count failed: {cnt.get('reason')}")
    elif int(cnt["frames"]) != expected_frames:
        problems.append(
            f"decoded {cnt['frames']} frames ≠ requested "
            f"{expected_frames}")
    return problems
