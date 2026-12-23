"""Model↔hardware compatibility engine.

Classifies each catalog model against the measured hardware probe:
compatible | limited | unsupported | unknown | restricted | unavailable.
Every classification carries human-readable reasons plus honest estimates
(clearly marked "estimate", never presented as guaranteed). Suggestions
point at safer settings or lighter models rather than silently lowering
quality.
"""

from __future__ import annotations

from typing import Any

from app.domain.model_catalog import MODELS, ModelSpec, get

GIB = 1024 * 1024 * 1024

# Fraction of measured total VRAM treated as usable when free VRAM cannot
# be measured — the OS, display, and other apps need their share.
_USABLE_VRAM_FRACTION = 0.85
# Extra headroom kept free during inference for stability.
_HEADROOM_BYTES = int(0.7 * GIB)


def _fmt_gb(b: int | float | None) -> str:
    if b is None:
        return "unknown"
    return f"{b / GIB:.1f} GB"


# ---------------------------------------------------------------- profile

def classify_profile(hw: dict) -> dict:
    """E.1.5 hardware profile from measured capabilities — never from GPU
    names alone. Returns profile key + human label + what it implies."""
    gpus = hw.get("gpus") or []
    measured = [g for g in gpus if g.get("vram_bytes")]
    max_vram = max((g["vram_bytes"] for g in measured), default=0)
    n_gpu = len(gpus)
    if not gpus:
        key, label = "cpu_only", "CPU only"
        detail = "No GPU detected — generation runs on CPU (slow) or not at all."
    elif n_gpu > 1:
        key, label = "workstation_multi", "Multi-GPU workstation"
        detail = f"{n_gpu} GPUs — independent jobs can run on separate GPUs."
    elif max_vram < 6 * GIB:
        key, label = "entry", "Entry-level GPU"
        detail = "Smaller models and resolutions recommended."
    elif max_vram < 12 * GIB:
        key, label = "mid", "Mid-range GPU"
        detail = "Comfortable with SD 1.5-class models at standard sizes."
    elif max_vram < 24 * GIB:
        key, label = "high", "High-end GPU"
        detail = "SDXL-class models run well."
    else:
        key, label = "pro", "Professional GPU"
        detail = "Largest models and highest resolutions supported."
    return {"key": key, "label": label, "detail": detail,
            "gpu_count": n_gpu, "max_vram_bytes": max_vram or None}


# ------------------------------------------------------------- estimation

# Largest px_ratio with real peak-VRAM capture backing (H1 — sd15.fp16
# measured 512²–1024² on an RTX 3060 Ti; issue #26). The measured growth
# exponent was ~0.95 — essentially linear in pixel count (feature-map
# scaling), NOT the sqrt the heuristic assumed: the sqrt curve stayed
# conservative at every measured size but its safety margin collapsed
# monotonically (~700 → ~100 MiB) and crosses into UNDER-estimate just
# past r=4. Beyond the calibrated point the estimate switches to a
# conservative linear bound — continuous at r=4, never below the sqrt
# value — so admission sizing can no longer trend unsafe on larger
# hardware. Saturating at 32× act_base keeps estimates honest-but-finite
# for absurd sizes instead of producing unusable messaging.
_CALIBRATED_PX_RATIO = 4.0
_ACT_LINEAR_CAP = 32.0


def _act_scale(px_ratio: float) -> float:
    """Activation scale factor: sqrt(px_ratio) within the measured range
    (px_ratio ≤ 4 → SD ≤1024², SDXL ≤2048²); a conservative linear bound
    beyond it (slope act_base/2 anchored at the calibrated point),
    saturated so extreme sizes stay finite."""
    linear_bound = min(px_ratio / 2.0, _ACT_LINEAR_CAP)
    return max(px_ratio ** 0.5, linear_bound)


def estimate_vram(spec: ModelSpec, width: int = 512, height: int = 512,
                  batch: int = 1, residency_mode: str | None = None) -> int | None:
    """Estimated peak VRAM for one generation — ESTIMATE, not a guarantee.

    Model: resident weights (catalog anchor) + activation scaled against
    each model's native baseline. Within the measured range (px_ratio ≤
    _CALIBRATED_PX_RATIO) the scaling is sqrt(px_ratio) — sd.cpp streams
    VAE decode in tiles and most UNet activations are reused. Past that
    point real measurements (issue #26) show growth is closer to linear
    in pixels, so a conservative linear bound takes over — see
    _act_scale. Batch scales activation further (weights load once).

    residency_mode: 'cpu_offload' (weights stream from RAM → activations +
    ~30% weight buffer), 'gpu' (all component bytes resident on device),
    'te_cpu' (text encoder on host, other components on device), 'disk'
    (params streamed from disk → activation + segment buffer only)."""
    if not spec.vram_baseline_bytes or not spec.vram_weight_bytes:
        return None
    native_px = 1024 * 1024 if spec.family == "sdxl" else 512 * 512
    act_base = spec.vram_baseline_bytes - spec.vram_weight_bytes
    px_ratio = (width * height) / native_px
    act = act_base * _act_scale(px_ratio) * max(1, batch)
    mode = residency_mode or (
        "cpu_offload" if spec.capabilities.get("weight_offload_cpu") else "gpu")
    # real component bytes when files exist (anchors underestimate for
    # multi-component models); fall back to the catalog anchor otherwise
    by_role: dict[str, int] = {}
    for f in spec.files:
        by_role[f.role or "diffusion"] = by_role.get(f.role or "diffusion", 0) + f.size_bytes
    weights_total = sum(by_role.values()) or spec.vram_weight_bytes
    weights_gpu = (weights_total - by_role.get("text_encoder", 0)
                   if by_role else spec.vram_weight_bytes)
    if mode == "cpu_offload":
        return int(act + weights_total * 0.3)
    if mode == "te_cpu":
        return int(weights_gpu + act)
    if mode == "disk":
        return int(act + weights_total * 0.15)
    return int(weights_total + act)  # gpu: everything resident


def usable_vram(gpu: dict) -> int | None:
    """Best honest usable-VRAM figure for a GPU: measured free memory if
    the driver reports it, else 85% of measured total, else None."""
    free = gpu.get("vram_free_bytes")
    if free is not None:
        # A measured 0 is a real measurement — never fall back to the
        # 85%-of-total estimate for a genuinely exhausted device.
        return free
    total = gpu.get("vram_bytes")
    if total:
        return int(total * _USABLE_VRAM_FRACTION)
    return None


# --------------------------------------------------------- classification

def _suggested(spec: ModelSpec, gpus: list[dict], cpu_ok: bool) -> dict:
    out: dict[str, Any] = {}
    caps = spec.capabilities or {}
    sizes = caps.get("sizes") or {}
    if sizes.get("min"):
        out["reduce_size_to"] = sizes["min"]
    if caps.get("cpu_fallback") or cpu_ok:
        out["cpu_fallback"] = True
    lighter = [k for k, s in MODELS.items()
               if s.family == spec.family
               and (s.requirements.get("min_vram_bytes") or 0) < (spec.requirements.get("min_vram_bytes") or 0)]
    if lighter:
        out["lighter_models"] = lighter
    if gpus:
        out["close_gpu_apps"] = True
    return out


def classify_model(spec: ModelSpec, hw: dict, install: dict | None = None) -> dict:
    """Classify one model against the probe. install (model_installs row as
    dict) adds installed-state info to the same answer shape."""
    reasons: list[str] = []
    warnings: list[str] = []
    req = spec.requirements or {}
    lic = spec.license or {}
    backends_needed = set(req.get("backends") or ["cpu"])
    hw_backends = {k for k, v in (hw.get("backends") or {}).items() if v.get("available")}
    gpus = hw.get("gpus") or []

    base = {"support": spec.support, "modality": spec.modality, "modes": list(spec.modes)}
    if spec.support == "planned":
        return {
            **base, "status": "planned",
            "reasons": [f"{spec.modality} model targeted for a future milestone — catalog-visible only, "
                        "no local inference support yet"],
            "warnings": [], "suggested": {},
            "estimate": {"vram_bytes": estimate_vram(spec), "basis": "estimate"},
        }
    if not lic.get("commercial_ok", True):
        return {
            **base, "status": "restricted",
            "reasons": [f"{lic.get('name', 'license')} does not allow production/commercial use."],
            "warnings": [], "suggested": {},
            "estimate": {"vram_bytes": estimate_vram(spec), "basis": "estimate"},
        }
    if not spec.files:
        return {
            **base, "status": "unavailable",
            "reasons": ["no verified downloadable artifact on a supported runtime in this build"],
            "warnings": [], "suggested": {},
            "estimate": {"vram_bytes": estimate_vram(spec), "basis": "estimate"},
        }
    if not backends_needed & hw_backends:
        return {
            **base, "status": "unsupported",
            "reasons": ["no usable inference backend detected "
                        f"(model needs one of: {', '.join(sorted(backends_needed))})"],
            "warnings": [], "suggested": _suggested(spec, gpus, cpu_ok=False),
            "estimate": {"vram_bytes": estimate_vram(spec), "basis": "estimate"},
        }

    est = estimate_vram(spec)
    any_vram_measured = any(g.get("vram_bytes") for g in gpus)
    fitting_gpus: list[dict] = []
    tight_gpus: list[dict] = []
    for g in gpus:
        usable = usable_vram(g)
        if usable is None or est is None:
            continue
        if est + _HEADROOM_BYTES <= usable:
            fitting_gpus.append(g)
        elif est <= usable:
            tight_gpus.append(g)

    status = "compatible"
    cpu_only = not gpus
    if cpu_only:
        if "cpu" in backends_needed:
            status = "limited"
            reasons.append("no GPU detected — model can run on CPU but will be slow")
        else:
            status = "unsupported"
            reasons.append("no GPU detected and this model has no CPU path")
    elif not fitting_gpus and not tight_gpus:
        if not any_vram_measured:
            status = "unknown"
            reasons.append("GPU present but VRAM could not be measured — "
                           "compatibility cannot be established")
        else:
            min_vram = req.get("min_vram_bytes")
            best = max((usable_vram(g) or 0) for g in gpus)
            if min_vram and best < min_vram:
                status = "unsupported"
                reasons.append(f"needs ~{_fmt_gb(min_vram)} VRAM; "
                               f"best usable device has ~{_fmt_gb(best)}")
            elif est and best < est:
                status = "limited"
                reasons.append("estimated memory need exceeds usable VRAM at default settings")
            else:
                status = "limited"
                reasons.append("may fit only with reduced settings")
    elif tight_gpus and not fitting_gpus:
        status = "limited"
        warnings.append("fits, but with little headroom — reduce size or close other GPU apps")

    ram = (hw.get("memory") or {}).get("total_bytes")
    min_ram = req.get("min_ram_bytes")
    if min_ram and ram and ram < min_ram:
        if status == "compatible":
            status = "limited"
        warnings.append(f"system RAM {_fmt_gb(ram)} is below the recommended {_fmt_gb(min_ram)}")

    # RAM-aware gate (issue #28): VRAM fit is not sufficient — CPU-offloaded
    # weights and runtime overhead live in physical RAM. Check against
    # *available* RAM, not just the total.
    avail_ram = (hw.get("memory") or {}).get("available_bytes")
    if avail_ram and spec.files:
        from app.domain import resources
        weights = sum(f.size_bytes for f in spec.files)
        caps = spec.capabilities or {}
        est_ram = (weights if caps.get("weight_offload_cpu")
                   else int(weights * 0.30)) + int(2 * resources.GIB)
        after = avail_ram - est_ram
        margins = resources.safety_margins()
        if after < margins["critical_avail_phys_bytes"]:
            status = "unsupported"
            reasons.append(
                f"insufficient available system RAM: ~{_fmt_gb(est_ram)} "
                f"needed at runtime, {_fmt_gb(avail_ram)} free")
        elif after < margins["os_headroom_bytes"]:
            if status == "compatible":
                status = "limited"
            warnings.append(
                f"would leave ~{_fmt_gb(max(after, 0))} system RAM free — "
                "close other apps or use smaller settings")

    disk_hint = None
    install_disk = (install or {}).get("disk_free_bytes")
    need = req.get("min_disk_bytes") or spec.total_bytes
    if install_disk is not None and need and install_disk < need:
        disk_hint = f"install drive has {_fmt_gb(install_disk)} free; needs ~{_fmt_gb(need)}"
        warnings.append(disk_hint)

    if status == "compatible" and not reasons:
        gpu_names = ", ".join(g["name"] or "GPU" for g in (fitting_gpus or tight_gpus))
        reasons.append(f"fits within measured resources{f' on {gpu_names}' if gpu_names else ''}")

    return {
        **base,
        "status": status,
        "reasons": reasons,
        "warnings": warnings,
        "suggested": _suggested(spec, gpus, cpu_ok="cpu" in backends_needed)
        if status in ("limited", "unsupported", "unknown") else {},
        "estimate": {"vram_bytes": est, "basis": "estimate"},
        "install": install or None,
    }


def classify_all(hw: dict, installs: dict[str, dict]) -> dict[str, dict]:
    return {key: classify_model(spec, hw, installs.get(key)) for key, spec in MODELS.items()}
