"""AVEP-4-I2 — offline mask alpha stream generation.

For each mask-enabled composite clip the canonical evaluator
(``mask.py``) produces one 8-bit alpha plane per SOURCE frame across
the clip's used span [in_frame, out_frame); the planes are piped to
ffmpeg as rawvideo gray and encoded lossless ffv1 into the job work
dir. ``build_composite_argv`` then merges the stream into the clip's
alpha clip-locally before placement transforms.

Frame identity: mask stream frame i evaluates the stack at source
frame ``in_frame + i`` — the same absolute source-frame domain
maskanim/v1 keys and atomic-track/v1 observations use, so bindings
and keyframes stay aligned across direct and staged renders (the
graph rebases the stream by the same in_s offset the clip stream
gets).

Bounded deterministic workload: per-frame evaluation runs inside a
declared eval budget (aggregate pixels per stream and per-plane
window caps from ``mask.py``) — an over-budget clip refuses with a
deterministic error rather than degrading silently.
"""
from __future__ import annotations

import subprocess
from fractions import Fraction
from pathlib import Path
from typing import Any

from app.domain import mask as M

#: Aggregate per-clip evaluation bound — frames × source pixels.
#: ~6 min of 1080p or ~35 s of 4K per clip; deterministic refusal
#: keeps unbounded roto workloads out of the render admission.
MAX_STREAM_EVAL_PIXELS = 512_000_000


def enabled_masks(stack: dict | None) -> list[dict]:
    return [m for m in ((stack or {}).get("masks") or [])
            if m.get("enabled", True)]


def generate_stream(ffmpeg: str, clip_entry: dict,
                    track_docs: dict | None, out_path: Path,
                    check_cancel=None) -> dict[str, Any] | None:
    """Render the clip's mask stack to ``out_path`` (lossless ffv1
    gray). Returns the stream descriptor or None when the clip has
    no enabled masks (neutral — the caller keeps the legacy graph)."""
    stack = clip_entry.get("masks") or {}
    masks = enabled_masks(stack)
    if not masks:
        return None
    w = int(clip_entry.get("src_w") or 0)
    h = int(clip_entry.get("src_h") or 0)
    in_f = clip_entry["in_frame"]
    src_fps = Fraction(int(clip_entry["src_fps_num"]),
                       int(clip_entry["src_fps_den"]))
    n_frames = round(float(clip_entry["dur_s"] * src_fps))
    if w <= 0 or h <= 0 or n_frames <= 0:
        raise ValueError(
            f"clip {clip_entry['clip_id']} has mask state but no "
            "source geometry — cannot evaluate masks")
    if n_frames * w * h > MAX_STREAM_EVAL_PIXELS:
        raise ValueError(
            f"clip {clip_entry['clip_id']} mask workload "
            f"{n_frames}×{w}×{h} exceeds the "
            f"{MAX_STREAM_EVAL_PIXELS} pixel eval bound")
    cmd = [ffmpeg, "-y", "-hide_banner", "-v", "error",
           "-f", "rawvideo", "-pix_fmt", "gray",
           "-s", f"{w}x{h}",
           "-framerate", f"{src_fps.numerator}/{src_fps.denominator}",
           "-i", "pipe:0",
           "-frames:v", str(n_frames),
           "-c:v", "ffv1", "-level", "3",
           str(out_path)]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE,
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.PIPE)
    stderr = b""
    try:
        for i in range(n_frames):
            if check_cancel is not None:
                check_cancel()
            alpha, _st = M.stack_alpha(
                {"contract": M.STACK_CONTRACT, "masks": masks},
                in_f + i, w, h, track_docs)
            proc.stdin.write(alpha if alpha is not None
                             else bytes(w * h))
        proc.stdin.close()
        stderr = proc.stderr.read()
        rc = proc.wait()
    except BaseException:
        try:
            proc.stdin.close()
        except OSError:
            pass
        proc.kill()
        proc.wait()
        out_path.unlink(missing_ok=True)
        raise
    if rc != 0 or not out_path.is_file():
        out_path.unlink(missing_ok=True)
        tail = stderr.decode("utf-8", "replace").strip()[-300:]
        raise ValueError(f"mask stream encode failed: {tail}")
    return {"path": str(out_path), "frames": n_frames, "w": w,
            "h": h}
