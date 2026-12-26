/** AVEP-2-I4 — preset library bridge.
 *
 * Read path: GET /anim-presets (bounded, deterministic) + per-id GET.
 * Write path: the governed anim.preset.* commands through the same
 * UCC commit surface as every other mutation — revision-pinned, so a
 * stale library view refuses rather than overwriting. Application
 * itself stages an `anim.preset_apply` op (animBridge.opPresetApply)
 * → preview → approval → commit — never a direct write.
 *
 * `schematic` builds an HONEST preview of a preset template: sampled
 * points of each template channel's declared key values (linearly
 * interpolated, no evaluator semantics), labeled schematic — never
 * presented as rendered video. */

import { apiFetch } from "../../../api/client";
import { commitCommand } from "../../../api/commands";
import type {
  AnimPreset, AnimPresetList,
} from "../../../api/types";
import { useApp } from "../../../stores/appStore";

export interface PresetFilters {
  q?: string;
  category?: string;
  scope?: "builtin" | "project" | "shared";
  favorite?: boolean;
  limit?: number;
  offset?: number;
}

export async function fetchPresets(
  projectId: string, f: PresetFilters = {},
): Promise<AnimPresetList> {
  const qs = new URLSearchParams();
  if (f.q) qs.set("q", f.q);
  if (f.category) qs.set("category", f.category);
  if (f.scope) qs.set("scope", f.scope);
  if (f.favorite !== undefined) qs.set("favorite", String(f.favorite));
  qs.set("limit", String(f.limit ?? 100));
  if (f.offset) qs.set("offset", String(f.offset));
  return apiFetch<AnimPresetList>(
    `/api/projects/${projectId}/anim-presets?${qs.toString()}`);
}

export async function fetchPreset(
  projectId: string, presetId: string,
): Promise<AnimPreset> {
  return apiFetch<AnimPreset>(
    `/api/projects/${projectId}/anim-presets/${presetId}`);
}

/* ── governed library mutations ─────────────────────────────────── */

export type PresetCommandType =
  | "anim.preset.create" | "anim.preset.update"
  | "anim.preset.duplicate" | "anim.preset.favorite"
  | "anim.preset.delete";

export async function presetCommand(
  projectId: string, type: PresetCommandType,
  payload: Record<string, unknown>,
) {
  const rev = useApp.getState().currentProject()?.revision ?? 0;
  return commitCommand(projectId, rev, type, payload, "ui");
}

/* ── schematic preview ──────────────────────────────────────────── */

export interface SchematicChannel {
  param: string;
  /** sampled (u in [0,1], value) points — declaration-level polyline. */
  points: { u: number; v: number }[];
}

/** Value a template key resolves to under the given bound params —
 * literal `value` or the bound declared parameter's effective value. */
function keyValue(
  k: { value?: number; value_param?: string },
  params: Record<string, number>, declared: Map<string, number>,
): number {
  if (k.value_param) {
    return params[k.value_param] ?? declared.get(k.value_param) ?? 0;
  }
  return k.value ?? 0;
}

/** Schematic sample of a preset template — linear joins between
 * declared key values at normalized u. This is a DECLARATION sketch:
 * easing/tangent shapes are not evaluated, intensity is not applied.
 * Callers label it "schematic" — never rendered output. */
export function schematic(
  preset: AnimPreset, params: Record<string, number> = {},
  samples = 33,
): SchematicChannel[] {
  const dur = Math.max(1, preset.template.duration.frames);
  const declared = new Map(
    preset.template.params.map((p) => [p.name, p.default]));
  return preset.template.channels.map((ch) => {
    const keys = [...ch.keys].sort((a, b) => a.dt - b.dt);
    const points: { u: number; v: number }[] = [];
    for (let i = 0; i < samples; i++) {
      const u = i / (samples - 1);
      const t = u * dur;
      let lo = keys[0], hi = keys[keys.length - 1];
      for (let j = 0; j < keys.length; j++) {
        if (keys[j].dt <= t) lo = keys[j];
        if (keys[j].dt >= t) { hi = keys[j]; break; }
      }
      const lv = keyValue(lo, params, declared);
      const hv = keyValue(hi, params, declared);
      const span = hi.dt - lo.dt;
      const f = span > 0 ? (t - lo.dt) / span : 0;
      points.push({ u, v: lv + (hv - lv) * Math.min(1, Math.max(0, f)) });
    }
    return { param: ch.param, points };
  });
}
