"""OD221 — ops.model.adopt: adopt an already-on-disk catalog model copy.

The offline sibling of ops.model.download: identical verify-before-
publish and install-row finalization, zero network. The adapter is a
thin job wrapper — all custody logic lives in domain model_adopt so the
route, the job, and tests share one contract.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from typing import Any

from app.adapters.base import CapabilityProfile, JobCancelled, JobHandle
from app.domain import model_adopt, model_catalog

log = logging.getLogger(__name__)


class ModelAdoptAdapter:
    """Register a catalog model from verified on-disk bytes as a durable
    app-level job. project_id is None — installs are not project-scoped."""

    profile = CapabilityProfile(
        adapter_id="ops.model.adopt",
        display_name="Adopt local model copy",
        adapter_kind="local",
        tasks=("model_adopt",),
        supports={"verify": True, "resume": False},
        limits={},
        requires_cloud=False,
        cost_model="free",
        lane="ops",
        needs_gpu=False,
        notes="Registers user-supplied catalog model files after "
              "verification — never downloads, never overwrites "
              "divergent canonical files.",
    )

    def __init__(self, session_factory, settings) -> None:
        self._sf = session_factory
        self._settings = settings

    async def validate(self, request: dict[str, Any]) -> list[str]:
        spec = model_catalog.get(request.get("model_key") or "")
        if spec is None:
            return ["unknown model_key"]
        if not spec.license.get("commercial_ok", True):
            return [f"{spec.display_name} has a restricted license and cannot be installed"]
        if not spec.files:
            return [f"{spec.display_name} has no adoptable artifact in this build"]
        mode = request.get("mode", "managed")
        if mode not in ("managed", "path"):
            return [f"unknown adoption mode {mode!r}"]
        if mode == "path" and not request.get("source_path"):
            return ["path adoption requires source_path"]
        return []

    def _adopt_sync(self, spec, mode: str, source: str | None,
                    handle: JobHandle,
                    progress) -> dict[str, Any]:
        with self._sf() as s:
            try:
                out = model_adopt.adopt(
                    s, self._settings, spec, mode=mode,
                    source_path=source,
                    cancel_check=handle.check_cancel,
                    progress=progress, job_id=handle.job_id)
            except Exception:
                # adopt() flushed the honest failed state — persist it
                # before the job lands terminal.
                s.commit()
                raise
            s.commit()
            return out

    async def run(self, handle: JobHandle) -> AsyncIterator[dict[str, Any]]:
        req = handle.request
        spec = model_catalog.get(req["model_key"])
        if spec is None:
            raise ValueError("unknown model_key")
        mode = req.get("mode", "managed")
        source = req.get("source_path")

        state = {"p": 0.02, "m": "preparing adoption"}

        def progress(frac: float, msg: str) -> None:
            state["p"], state["m"] = frac, msg

        task = asyncio.create_task(asyncio.to_thread(
            self._adopt_sync, spec, mode, source, handle, progress))
        try:
            while not task.done():
                yield {"progress": state["p"], "message": state["m"],
                       "detail": {"stage": "adopt", "mode": mode}}
                await asyncio.sleep(0.3)
            result = await task
        except JobCancelled:
            raise
        except model_adopt.AdoptRefused:
            raise
        except Exception as exc:
            raise ValueError(f"adoption failed: {exc}") from exc

        yield {
            "done": True, "progress": 1.0,
            "output": {"no_asset": True, "result": result},
        }
