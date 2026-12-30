"""P6-N — native-assisted frame delivery: bounded FFmpeg decode with
explicit per-frame decoded identity.

Two delivery mechanisms share one exact-identity rule — the DECODED
frame's own pts (showinfo) establishes which source frame was delivered;
identity is never inferred from the requested timestamp:

- `decode_frame` — one-shot random access: `-copyts -ss <(n-0.5)/fps>`
  before -i gives a demuxer keyframe seek followed by decode-and-drop
  until the target pts; the first output frame's actual pts is parsed
  and verified against the requested source frame.
- `DecodeSession` — a bounded persistent stream: one ffmpeg process
  emits rawvideo frames on stdout while a stderr pump pairs each frame
  with its showinfo pts line, so every delivered frame carries verified
  identity (sequential decode order is not trusted — it is checked).

All invocations run under proc_guard's Windows Job Object supervision —
cancellation, bounded runtime and kill-on-close cleanup are the same
contracts the render workers run under. Raw RGBA transport stays on the
local request/response path — no frame files are persisted.
"""
from __future__ import annotations

import queue
import re
import subprocess
import threading
import time
import uuid
from fractions import Fraction
from pathlib import Path
from typing import Any

from app.domain import proc_guard
from app.domain.media import binaries

CONTRACT = "native-frame/v1"

# ---- binding §10 resource limits (mechanical) --------------------
MAX_ACTIVE_SESSIONS = 4
MAX_RETAINED_SESSIONS = 4
MAX_PENDING_REQUESTS = 16          # in-flight decode calls (semaphore)
MAX_FRAMES_PER_REQUEST = 1         # one-shot endpoint
MAX_FRAME_W = 1920
MAX_FRAME_H = 1080
MAX_FRAME_BYTES = MAX_FRAME_W * MAX_FRAME_H * 4
MAX_SESSION_BUFFER_FRAMES = 8      # per-session read-ahead queue
MAX_SESSION_FORWARD_SKIP = 900     # bounded forward re-anchoring walk
SESSION_IDLE_S = 45.0
SESSION_MAX_LIFE_S = 600.0
CANCEL_DEADLINE_S = 2.0            # terminate_tree grace
DECODE_TIMEOUT_S = 25.0            # one-shot bound (worst GOP walk)
SESSION_START_TIMEOUT_S = 15.0
FRAME_READ_TIMEOUT_S = 20.0
MIN_FREE_BYTES = 256 * 1024 * 1024  # declared reserve — no temp files
MAX_DECODE_ATTEMPTS = 1            # no silent retry — honest failure

_PTS_RE = re.compile(rb"pts_time:([-\d.]+)")


class NativeDecodeError(RuntimeError):
    """Decode/admission refusal — honest failure, never substituted."""


def _ffmpeg() -> str:
    info = binaries.ffmpeg()
    if not info:
        raise NativeDecodeError("ffmpeg binary unavailable")
    return str(info["path"])


def _ffprobe() -> str:
    info = binaries.ffprobe()
    if not info:
        raise NativeDecodeError("ffprobe binary unavailable")
    return str(info["path"])


# ---- deterministic source admission -------------------------------

class SourceProbe:
    """Probed stream facts for one admitted representation file.
    Cached per (path, sha) — a stale sha never reuses the entry."""

    __slots__ = ("path", "sha", "fps", "start_s", "w", "h", "nb_frames",
                 "cfr", "probed_at")

    def __init__(self, path: Path, sha: str, fps: Fraction,
                 start_s: float, w: int, h: int, nb_frames: int | None,
                 cfr: bool):
        self.path = path
        self.sha = sha
        self.fps = fps
        self.start_s = start_s
        self.w = w
        self.h = h
        self.nb_frames = nb_frames
        self.cfr = cfr
        self.probed_at = time.time()


_PROBE_MAX = 24
_probes: dict[tuple[str, str], SourceProbe] = {}
_probe_lock = threading.Lock()


def probe_source(path: Path, sha: str) -> SourceProbe:
    """ffprobe once per (path, sha); admits CFR and VFR sources alike —
    index mapping requires CFR, so non-CFR callers get an honest
    refusal at request time (exact mapping unestablished)."""
    key = (str(path), sha)
    with _probe_lock:
        hit = _probes.get(key)
        if hit:
            return hit
    argv = [_ffprobe(), "-v", "error", "-select_streams", "v:0",
            "-show_entries",
            "stream=avg_frame_rate,r_frame_rate,nb_frames,start_time,"
            "width,height",
            "-of", "json", str(path)]
    try:
        out = subprocess.run(argv, capture_output=True, timeout=15)
    except Exception as e:
        raise NativeDecodeError(f"ffprobe spawn failed: {e}") from e
    if out.returncode != 0:
        raise NativeDecodeError(
            f"ffprobe refused the source: {out.stderr[-200:]!r}")
    import json
    try:
        st = json.loads(out.stdout)["streams"][0]
    except Exception as e:
        raise NativeDecodeError(f"probe parse failed: {e}") from e
    def _frac(v: str | None) -> Fraction:
        try:
            return Fraction(v) if v else Fraction(0)
        except (ValueError, ZeroDivisionError):
            return Fraction(0)
    avg, r = _frac(st.get("avg_frame_rate")), _frac(st.get("r_frame_rate"))
    fps = avg if avg > 0 else r
    if fps <= 0:
        raise NativeDecodeError("source reports no usable frame rate")
    nb = st.get("nb_frames")
    probe = SourceProbe(
        path=path, sha=sha, fps=fps,
        start_s=float(st.get("start_time") or 0.0),
        w=int(st.get("width") or 0), h=int(st.get("height") or 0),
        nb_frames=int(nb) if nb and str(nb).isdigit() else None,
        cfr=(r == avg))
    with _probe_lock:
        if len(_probes) >= _PROBE_MAX:
            _probes.pop(next(iter(_probes)))
        _probes[key] = probe
    return probe


def _seek_arg(probe: SourceProbe, n: int) -> str:
    """Input-seek target for frame n: half a frame EARLY so accurate
    seeking's pts>=t drop boundary lands exactly on n."""
    t = probe.start_s + (n - 0.5) * float(Fraction(1, 1) / probe.fps)
    return f"{max(0.0, t):.6f}"


def _index_of_pts(probe: SourceProbe, pts_s: float) -> int:
    """Frame index a decoded pts belongs to — half-frame rounding."""
    return int((pts_s - probe.start_s) * float(probe.fps) + 0.5)


def _argv_frame(path: Path, probe: SourceProbe, n: int,
                w: int, h: int) -> list[str]:
    return [_ffmpeg(), "-nostdin", "-v", "info",
            "-copyts", "-ss", _seek_arg(probe, n),
            "-i", str(path), "-map", "0:v:0",
            "-vf", "showinfo", "-fps_mode", "passthrough",
            "-frames:v", "1",
            "-f", "rawvideo", "-pix_fmt", "rgba",
            "-s", f"{w}x{h}", "-"]


def _argv_stream(path: Path, probe: SourceProbe, start: int,
                 w: int, h: int) -> list[str]:
    return [_ffmpeg(), "-nostdin", "-v", "info",
            "-copyts", "-ss", _seek_arg(probe, start),
            "-i", str(path), "-map", "0:v:0",
            "-vf", "showinfo", "-fps_mode", "passthrough",
            "-f", "rawvideo", "-pix_fmt", "rgba",
            "-s", f"{w}x{h}", "-"]


# ---- one-shot decode ----------------------------------------------

def decode_frame(path: Path, probe: SourceProbe, n: int,
                 w: int, h: int,
                 cancel: threading.Event | None = None,
                 timeout_s: float = DECODE_TIMEOUT_S) -> dict[str, Any]:
    """Exact one-frame delivery. Returns the RGBA payload plus the
    VERIFIED decoded source frame (from its own pts, never the request).
    Raises NativeDecodeError on any failure — no silent substitution."""
    if w <= 0 or h <= 0 or w > MAX_FRAME_W or h > MAX_FRAME_H:
        raise NativeDecodeError(
            f"requested dims {w}x{h} outside the "
            f"{MAX_FRAME_W}x{MAX_FRAME_H} bound")
    want_bytes = w * h * 4
    argv = _argv_frame(path, probe, n, w, h)
    t0 = time.monotonic()
    try:
        proc = proc_guard.spawn_supervised(
            argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            stdin=subprocess.DEVNULL)
    except Exception as e:
        raise NativeDecodeError(f"supervised spawn failed: {e}") from e
    try:
        deadline = t0 + timeout_s
        while True:
            try:
                out, err = proc.communicate(timeout=0.25)
                break
            except subprocess.TimeoutExpired:
                if cancel is not None and cancel.is_set():
                    proc_guard.terminate_tree(proc.pid,
                                              grace_s=CANCEL_DEADLINE_S)
                    proc.communicate()
                    raise NativeDecodeError("decode cancelled")
                if time.monotonic() >= deadline:
                    proc_guard.terminate_tree(proc.pid,
                                              grace_s=CANCEL_DEADLINE_S)
                    proc.communicate()
                    raise NativeDecodeError(
                        f"decode exceeded the {timeout_s}s bound")
        if proc.returncode != 0 or len(out) != want_bytes:
            raise NativeDecodeError(
                f"decoder returned no verified frame "
                f"(exit={proc.returncode} bytes={len(out)}/"
                f"{want_bytes} tail={err[-160:]!r})")
        m = _PTS_RE.search(err or b"")
        if not m:
            raise NativeDecodeError(
                "decoded frame carried no pts identity — refusing")
        decoded = _index_of_pts(probe, float(m.group(1)))
        if decoded != n:
            raise NativeDecodeError(
                f"decoded frame identity mismatch: requested source "
                f"frame {n}, delivered {decoded} — refusing")
        return {"frame": decoded, "rgba": out, "w": w, "h": h,
                "elapsed_ms": int((time.monotonic() - t0) * 1000)}
    finally:
        proc_guard.unsupervise(proc.pid)


# ---- bounded persistent decode session ----------------------------

class DecodeSession:
    """One supervised ffmpeg process streaming rawvideo frames from a
    fixed anchor. A reader thread moves exactly frame_bytes per frame
    into a bounded queue; a stderr pump parses the showinfo line of
    each emitted frame, so queue items carry VERIFIED source indices —
    a skipped/corrupt decode shows up as an index gap, never a silent
    substitution."""

    def __init__(self, path: Path, probe: SourceProbe, start: int,
                 w: int, h: int):
        self.id = "ds" + uuid.uuid4().hex[:12]
        self.path = path
        self.probe = probe
        self.anchor = start
        self.w, self.h = w, h
        self.frame_bytes = w * h * 4
        self.q: queue.Queue = queue.Queue(MAX_SESSION_BUFFER_FRAMES)
        self.proc: subprocess.Popen | None = None
        self.started_at = time.monotonic()
        self.last_used = self.started_at
        self.closed = False
        self.next_expected = start
        self.decoded_count = 0
        self.delivered = 0
        self.error: str | None = None
        self._lines: queue.Queue = queue.Queue()
        self._threads: list[threading.Thread] = []

    def start(self) -> None:
        argv = _argv_stream(self.path, self.probe, self.anchor,
                            self.w, self.h)
        try:
            self.proc = proc_guard.spawn_supervised(
                argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                stdin=subprocess.DEVNULL)
        except Exception as e:
            raise NativeDecodeError(f"session spawn failed: {e}") from e
        self._threads = [
            threading.Thread(target=self._pump_stderr, daemon=True),
            threading.Thread(target=self._pump_stdout, daemon=True)]
        for t in self._threads:
            t.start()

    def _pump_stderr(self) -> None:
        try:
            for line in iter(self.proc.stderr.readline, b""):
                m = _PTS_RE.search(line)
                if m:
                    self._lines.put(float(m.group(1)), timeout=5)
        except Exception:
            pass
        self._lines.put(None)  # sentinel

    def _pump_stdout(self) -> None:
        try:
            while not self.closed:
                chunk = self.proc.stdout.read(self.frame_bytes)
                if not chunk or len(chunk) < self.frame_bytes:
                    break
                try:
                    pts = self._lines.get(timeout=FRAME_READ_TIMEOUT_S)
                except queue.Empty:
                    self.error = "frame identity line timed out"
                    break
                if pts is None:
                    self.error = "frame identity stream ended early"
                    break
                idx = _index_of_pts(self.probe, pts)
                self.q.put((idx, chunk))
                self.decoded_count += 1
        except Exception as e:
            self.error = f"frame pump failed: {e}"
        finally:
            try:
                self.proc.stdout.close()
            except Exception:
                pass

    def read(self, n: int,
             timeout_s: float = FRAME_READ_TIMEOUT_S,
             cancel: threading.Event | None = None) -> dict[str, Any]:
        """Deliver the verified frame n, skipping forward over queued
        intermediates. A backward target or an exhausted walk is an
        honest refusal — the caller re-anchors, we never substitute.
        A superseded read aborts inside the poll bound via `cancel`."""
        if self.closed:
            raise NativeDecodeError("session closed")
        if self.error:
            raise NativeDecodeError(f"session decoder failed: {self.error}")
        if n < self.next_expected:
            raise NativeDecodeError(
                f"session is anchored at {self.next_expected}; frame {n} "
                "is behind — re-anchor instead of rewinding a stream")
        skipped = 0
        t0 = time.monotonic()
        while True:
            if cancel is not None and cancel.is_set():
                raise NativeDecodeError("session read cancelled")
            try:
                idx, chunk = self.q.get(timeout=max(
                    0.1, timeout_s - (time.monotonic() - t0)))
            except queue.Empty:
                raise NativeDecodeError(
                    f"session delivered no frame within {timeout_s}s "
                    f"(at {self.next_expected})")
            self.next_expected = idx + 1
            self.last_used = time.monotonic()
            if idx == n:
                self.delivered += 1
                return {"frame": idx, "rgba": chunk, "w": self.w,
                        "h": self.h, "skipped": skipped,
                        "elapsed_ms": int((time.monotonic() - t0) * 1000)}
            skipped += 1
            if skipped > MAX_SESSION_FORWARD_SKIP:
                raise NativeDecodeError(
                    f"forward walk exceeded {MAX_SESSION_FORWARD_SKIP} "
                    f"frames — re-anchor instead")
            if idx > n:
                raise NativeDecodeError(
                    f"frame {n} was never delivered (stream jumped "
                    f"to {idx}) — refusing")

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        proc = self.proc
        self.proc = None
        if proc is not None:
            try:
                if proc.poll() is None:
                    proc_guard.terminate_tree(proc.pid,
                                              grace_s=CANCEL_DEADLINE_S)
            except Exception:
                pass
            proc_guard.unsupervise(proc.pid)
        # Drain pending frames so buffers release.
        while True:
            try:
                self.q.get_nowait()
            except queue.Empty:
                break


class SessionRegistry:
    """Bounded per-process pool of DecodeSessions keyed by
    (project, sha, dims). Reaping: a session is closed when it idles
    past SESSION_IDLE_S, exceeds SESSION_MAX_LIFE_S, or is evicted —
    the kill-on-close job object is the last-resort bound."""

    def __init__(self):
        self._lock = threading.Lock()
        self._sessions: dict[str, DecodeSession] = {}
        self._reaper: threading.Thread | None = None
        self._opened = 0
        self._closed = 0

    def _reap(self) -> None:
        while True:
            time.sleep(5)
            with self._lock:
                now = time.monotonic()
                dead = [k for k, s in self._sessions.items()
                        if s.closed or s.error
                        or now - s.last_used > SESSION_IDLE_S
                        or now - s.started_at > SESSION_MAX_LIFE_S]
                for k in dead:
                    self._sessions.pop(k).close()

    def _ensure_reaper(self) -> None:
        if self._reaper is None or not self._reaper.is_alive():
            self._reaper = threading.Thread(target=self._reap,
                                            daemon=True)
            self._reaper.start()

    def open(self, project_id: str, path: Path, probe: SourceProbe,
             start: int, w: int, h: int) -> DecodeSession:
        if w * h * 4 > MAX_FRAME_BYTES:
            raise NativeDecodeError("session dims exceed the frame bound")
        key = f"{project_id}:{sha_key(probe)}:{w}x{h}"
        with self._lock:
            live = [s for s in self._sessions.values() if not s.closed]
            if len(live) >= MAX_ACTIVE_SESSIONS + MAX_RETAINED_SESSIONS:
                # Evict the least-recently-used closed-or-idle session
                # first; refuse only when every slot is truly live.
                idle = sorted(live, key=lambda s: s.last_used)[0]
                idle.close()
                self._sessions.pop(idle.id, None)
                live = [s for s in live if s is not idle]
            if len(live) >= MAX_ACTIVE_SESSIONS:
                raise NativeDecodeError(
                    f"active decoder sessions at the "
                    f"{MAX_ACTIVE_SESSIONS}-session bound")
            s = DecodeSession(path, probe, start, w, h)
            self._sessions[s.id] = s
            self._opened += 1
            self._ensure_reaper()
        s.start()
        return s

    def get(self, session_id: str) -> DecodeSession | None:
        with self._lock:
            return self._sessions.get(session_id)

    def close(self, session_id: str) -> bool:
        with self._lock:
            s = self._sessions.pop(session_id, None)
            if s:
                self._closed += 1
        if s:
            s.close()
            return True
        return False

    def stats(self) -> dict[str, Any]:
        with self._lock:
            ss = list(self._sessions.values())
            return {
                "sessions": len(ss),
                "active": sum(1 for s in ss if not s.closed),
                "opened": self._opened,
                "closed": self._closed,
                "frames_delivered": sum(s.delivered for s in ss),
                "buffered_frames": sum(s.q.qsize() for s in ss),
                "buffered_bytes": sum(s.q.qsize() * s.frame_bytes
                                      for s in ss),
                "limits": {
                    "max_active_sessions": MAX_ACTIVE_SESSIONS,
                    "max_retained_sessions": MAX_RETAINED_SESSIONS,
                    "max_pending_requests": MAX_PENDING_REQUESTS,
                    "max_frame_bytes": MAX_FRAME_BYTES,
                    "max_session_buffer_frames":
                        MAX_SESSION_BUFFER_FRAMES,
                    "session_idle_s": SESSION_IDLE_S,
                    "cancel_deadline_s": CANCEL_DEADLINE_S,
                    "decode_timeout_s": DECODE_TIMEOUT_S,
                    "min_free_bytes": MIN_FREE_BYTES,
                },
            }


def sha_key(probe: SourceProbe) -> str:
    return probe.sha[:16]


REGISTRY = SessionRegistry()

# ---- bounded pending-request admission ----------------------------

_pending = threading.BoundedSemaphore(MAX_PENDING_REQUESTS)


class _Admitted:
    def __enter__(self):
        if not _pending.acquire(timeout=5):
            raise NativeDecodeError(
                f"pending decode requests at the "
                f"{MAX_PENDING_REQUESTS} bound")
        return self

    def __exit__(self, *a):
        _pending.release()
        return False


def admitted() -> _Admitted:
    return _Admitted()


# ---- per-request cancellation registry ----------------------------

_cancels: dict[str, threading.Event] = {}
_cancels_lock = threading.Lock()


def register_cancel(token: str) -> threading.Event:
    ev = threading.Event()
    with _cancels_lock:
        _cancels[token] = ev
    return ev


def cancel(token: str) -> bool:
    with _cancels_lock:
        ev = _cancels.get(token)
    if ev:
        ev.set()
        return True
    return False


def release_cancel(token: str) -> None:
    with _cancels_lock:
        _cancels.pop(token, None)


def free_space_ok(path: Path) -> bool:
    """The pipeline never writes frames to disk, so the declared
    reserve applies to the storage volume's headroom only."""
    import shutil
    try:
        return shutil.disk_usage(path.anchor or ".").free \
            >= MIN_FREE_BYTES
    except OSError:
        return True
