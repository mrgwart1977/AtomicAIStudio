/** AVEP-4-I2 — masking inspector tests.
 *
 * The panel rides the governed mask.* path only: commits carry
 * expected_mask_revision pinned to the row's CURRENT revision — so
 * after every commit the stack must be refetched before the next
 * edit pins (the R4 stale-pin regression class). Create/delete
 * preview first; simple ops commit on one explicit action.
 */
import { beforeEach, describe, expect, it, vi } from "vitest";
import {
  cleanup, fireEvent, render, screen, waitFor,
} from "@testing-library/react";
import { createElement } from "react";
import type {
  MaskRow, TimelineClip, TimelineDetail, TrackingTrackRow,
} from "../../../api/types";

/* ── mutable rows the "server" owns — refresh() refetches them ──── */

const RECT_SHAPE = { kind: "rect",
  rect: { cx: 320, cy: 180, w: 160, h: 90, rotation_deg: 0 } };

const rows: MaskRow[] = [
  { id: "msk-1", clip_id: "clip-1", position: 0, name: "face",
    enabled: true,
    doc: { contract: "maskshape/v1", shape: RECT_SHAPE,
           opacity: 1, feather: 0, expansion: 0, inverted: false,
           op: "add", animation: {}, binding: null },
    revision: 3, created_at: "t", updated_at: "t" },
  { id: "msk-2", clip_id: "clip-1", position: 1, name: "bg",
    enabled: false,
    doc: { contract: "maskshape/v1",
           shape: { kind: "ellipse",
                    ellipse: { cx: 200, cy: 100, rx: 60, ry: 40,
                               rotation_deg: 0 } },
           opacity: 0.8, feather: 4, expansion: 0, inverted: false,
           op: "subtract", animation: {}, binding: null },
    revision: 1, created_at: "t", updated_at: "t" },
];

const TRACKS: TrackingTrackRow[] = [
  { id: "trk-1", contract: "atomic-track/v1", kind: "point",
    name: "hero", enabled: true, timeline_id: null, clip_id: null,
    source_asset_id: "a", doc: {} as never, revision: 2,
    created_at: "t", updated_at: "t" },
  /* different source — must never appear as a bind target */
  { id: "trk-9", contract: "atomic-track/v1", kind: "point",
    name: "other", enabled: true, timeline_id: null, clip_id: null,
    source_asset_id: "zz", doc: {} as never, revision: 0,
    created_at: "t", updated_at: "t" },
];

const commitMask = vi.fn(
  (_pid: string, type: string, p: Record<string, unknown>) => {
    if (type === "mask.ops") {
      const r = rows.find((x) => x.id === p.mask_id);
      if (r) {
        r.revision += 1;
        for (const o of p.operations as Record<string, unknown>[]) {
          if (o.op === "enable") r.enabled = o.value as boolean;
          if (o.op === "props.set") {
            if (o.inverted !== undefined)
              r.doc.inverted = o.inverted as boolean;
            if (o.feather !== undefined)
              r.doc.feather = o.feather as number;
            if (o.opacity !== undefined)
              r.doc.opacity = o.opacity as number;
          }
        }
      }
    }
    if (type === "mask.reorder") {
      (p.mask_ids as string[]).forEach((id, i) => {
        const r = rows.find((x) => x.id === id);
        if (r) { r.position = i; r.revision += 1; }
      });
    }
    if (type === "mask.create") {
      rows.push({ id: "msk-new", clip_id: "clip-1",
        position: rows.length, name: (p.name as string) ?? "",
        enabled: (p.enabled as boolean) ?? true,
        doc: { contract: "maskshape/v1",
               shape: p.shape as never,
               opacity: 1, feather: 0, expansion: 0,
               inverted: false, op: "add", animation: {},
               binding: null },
        revision: 0, created_at: "t", updated_at: "t" });
    }
    if (type === "mask.delete") {
      const i = rows.findIndex((x) => x.id === p.mask_id);
      if (i >= 0) rows.splice(i, 1);
    }
    return Promise.resolve({});
  });
const previewMask = vi.fn(
  (_pid: string, _type: string, _p: Record<string, unknown>) =>
    Promise.resolve({ command_id: "c", summary: "preview summary",
                      warnings: [] }));
vi.mock("./maskBridge", async (importActual) => {
  const real = await importActual<typeof import("./maskBridge")>();
  return {
    ...real,
    commitMask: (...a: unknown[]) =>
      commitMask(a[0] as string, a[1] as string,
        a[2] as Record<string, unknown>),
    previewMask: (...a: unknown[]) => previewMask(...a),
  };
});

const journal: { id: string; project_id: string; origin: string;
  command_type: string; scope: string; status: string;
  payload_json: Record<string, unknown>; created_at: string }[] = [];
const undoCommand = vi.fn((_pid: string, cid: string) => {
  const c = journal.find((x) => x.id === cid);
  if (c) c.status = "undone";
  return Promise.resolve(c);
});
const redoCommand = vi.fn((_pid: string, cid: string) => {
  const c = journal.find((x) => x.id === cid);
  if (c) c.status = "committed";
  return Promise.resolve(c);
});

vi.mock("../../../api/client", async (importActual) => {
  const real = await importActual<typeof import("../../../api/client")>();
  return {
    ...real,
    listProjectCommands: () => Promise.resolve([...journal]),
    undoCommand: (...a: unknown[]) =>
      undoCommand(a[0] as string, a[1] as string),
    redoCommand: (...a: unknown[]) =>
      redoCommand(a[0] as string, a[1] as string),
    listClipMasks: () =>
      Promise.resolve({ clip_id: "clip-1",
        masks: [...rows].sort((a, b) => a.position - b.position),
        stack: { contract: "maskstack/v1", masks: [] } }),
    listTracks: () => Promise.resolve(TRACKS),
    listAssetVersions: () => Promise.resolve([
      { id: "v", asset_id: "a", media_json: {
        probe: { width: 640, height: 360, frames: 96 } } }]),
    maskEvalAt: (_p: string, mid: string, f: number) =>
      Promise.resolve({ mask_id: mid, frame: f,
        shape: rows.find((r) => r.id === mid)?.doc.shape,
        binding: null,
        coverage: { inside: 1, edge: 0, alpha_mean: 0.9 } }),
  };
});

let editMaskId: string | null = null;
vi.mock("../../../stores/appStore", () => ({
  useApp: (sel: (s: unknown) => unknown) => sel({
    currentProjectId: "p1",
    currentProject: () => ({
      id: "p1", revision: 7, width: 1920, height: 1080 }),
    editMaskId,
    selectEditMask: (id: string | null) => { editMaskId = id; },
    pendingEdit: null,
  }),
}));
import { useApp } from "../../../stores/appStore";
(useApp as unknown as { getState: () => unknown }).getState = () => ({
  currentProject: () => ({ id: "p1", revision: 7 }),
});

import { MaskPanel } from "./MaskPanel";

const CLIP = {
  id: "clip-1", project_id: "p1", timeline_id: "t1",
  track_id: "tr1", start_frames: 0, position: 0,
  source_asset_id: "a", source_version_id: "v", source_sha256: "s",
  in_frame: 0, out_frame: 96, src_frames: 96,
  src_fps_num: 24, src_fps_den: 1, src_duration_s: 4,
  src_has_audio: false, gain_db: 0,
  fade_in_units: 0, fade_in_curve: "linear",
  fade_out_units: 0, fade_out_curve: "linear",
  automation_json: "[]", automation_interp: "linear",
  spatial: { version: 1, binding: null },
} as TimelineClip;

const DETAIL = {
  id: "t1", project_id: "p1", name: "tl", description: "",
  fps_num: 24, fps_den: 1, status: "active", revision: 5,
  clips: [CLIP], tracks: [], crossfades: [],
  total_duration_s: 4, undo_label: null, redo_label: null,
  created_at: "t", updated_at: "t",
} as unknown as TimelineDetail;

function resetRows() {
  rows.length = 0;
  rows.push(
    { id: "msk-1", clip_id: "clip-1", position: 0, name: "face",
      enabled: true,
      doc: { contract: "maskshape/v1", shape: RECT_SHAPE,
             opacity: 1, feather: 0, expansion: 0, inverted: false,
             op: "add", animation: {}, binding: null },
      revision: 3, created_at: "t", updated_at: "t" },
    { id: "msk-2", clip_id: "clip-1", position: 1, name: "bg",
      enabled: false,
      doc: { contract: "maskshape/v1",
             shape: { kind: "ellipse",
                      ellipse: { cx: 200, cy: 100, rx: 60, ry: 40,
                                 rotation_deg: 0 } },
             opacity: 0.8, feather: 4, expansion: 0,
             inverted: false, op: "subtract", animation: {},
             binding: null },
      revision: 1, created_at: "t", updated_at: "t" });
}

beforeEach(() => {
  commitMask.mockClear();
  previewMask.mockClear();
  undoCommand.mockClear();
  redoCommand.mockClear();
  journal.length = 0;
  editMaskId = null;
  resetRows();
});

const panel = () => render(createElement(MaskPanel, {
  clip: CLIP, detail: DETAIL, clipLocal: 12,
  busy: false, onChanged: () => Promise.resolve() }));

describe("MaskPanel — stack + governed ops", () => {
  it("renders the clip's ordered stack", async () => {
    panel();
    await screen.findByTestId("mask-stack");
    expect(screen.getByTestId("mask-count").textContent)
      .toContain("2/64");
    expect(screen.getByTestId("mask-row-0").textContent)
      .toContain("face");
    expect(screen.getByTestId("mask-row-1").textContent)
      .toContain("disabled");
    cleanup();
  });

  it("enable toggle commits mask.ops pinned by the row revision",
    async () => {
      panel();
      const btn = await screen.findByTestId("mask-enable");
      fireEvent.click(btn);
      await waitFor(() => expect(commitMask).toHaveBeenCalled());
      const [type, p] = [commitMask.mock.calls[0][1],
                         commitMask.mock.calls[0][2]];
      expect(type).toBe("mask.ops");
      expect(p.mask_id).toBe("msk-1");
      expect(p.expected_mask_revision).toBe(3);
      expect(p.operations).toEqual([{ op: "enable", value: false }]);
      cleanup();
    });

  it("successive governed edits pin the bumped revision (R4 class)",
    async () => {
      panel();
      await screen.findByTestId("mask-enable");
      /* msk-1 revision starts 3 → server bumps to 4 on commit */
      fireEvent.click(screen.getByTestId("mask-invert"));
      await waitFor(() => expect(commitMask).toHaveBeenCalledTimes(1));
      expect(commitMask.mock.calls[0][2].expected_mask_revision)
        .toBe(3);
      /* the refetched row must pin 4 — a stale pin is refused */
      await waitFor(() =>
        expect(screen.getByTestId("mask-invert")).toBeTruthy());
      fireEvent.click(screen.getByTestId("mask-invert"));
      await waitFor(() => expect(commitMask).toHaveBeenCalledTimes(2));
      expect(commitMask.mock.calls[1][2].expected_mask_revision)
        .toBe(4);
      cleanup();
    });

  it("reorder commits the full new membership via mask.reorder",
    async () => {
      panel();
      await screen.findByTestId("mask-stack");
      fireEvent.click(screen.getByTestId("mask-up-1"));
      await waitFor(() => expect(commitMask).toHaveBeenCalled());
      const [type, p] = [commitMask.mock.calls[0][1],
                         commitMask.mock.calls[0][2]];
      expect(type).toBe("mask.reorder");
      expect(p.clip_id).toBe("clip-1");
      expect(p.mask_ids).toEqual(["msk-2", "msk-1"]);
      cleanup();
    });

  it("create previews first, then commits on Apply", async () => {
    panel();
    await screen.findByTestId("mask-create");
    fireEvent.click(screen.getByTestId("mask-create-btn"));
    await waitFor(() => expect(previewMask).toHaveBeenCalled());
    expect(previewMask.mock.calls[0][1]).toBe("mask.create");
    expect(commitMask).not.toHaveBeenCalled();
    fireEvent.click(await screen.findByTestId("mask-create-apply"));
    await waitFor(() => expect(commitMask).toHaveBeenCalled());
    const p = commitMask.mock.calls[0][2];
    expect(p.clip_id).toBe("clip-1");
    expect((p.shape as { kind: string }).kind).toBe("rect");
    cleanup();
  });

  it("delete previews first, then commits on confirm", async () => {
    panel();
    await screen.findByTestId("mask-stack");
    fireEvent.click(screen.getByTestId("mask-del-1"));
    await waitFor(() => expect(previewMask).toHaveBeenCalled());
    expect(previewMask.mock.calls[0][1]).toBe("mask.delete");
    expect(commitMask).not.toHaveBeenCalled();
    fireEvent.click(await screen.findByTestId("mask-delete-apply"));
    await waitFor(() => expect(commitMask).toHaveBeenCalled());
    expect(commitMask.mock.calls[0][2].mask_id).toBe("msk-2");
    cleanup();
  });

  it("bind only offers same-source tracks and commits bind op",
    async () => {
      panel();
      const sel = await screen.findByTestId("mask-bind-target");
      const opts = Array.from(sel.querySelectorAll("option"))
        .map((o) => o.textContent);
      expect(opts.join()).toContain("hero");
      expect(opts.join()).not.toContain("other");
      fireEvent.change(sel, { target: { value: "trk-1" } });
      fireEvent.click(screen.getByTestId("mask-bind"));
      await waitFor(() => expect(commitMask).toHaveBeenCalled());
      const ops = commitMask.mock.calls[0][2]
        .operations as Record<string, unknown>[];
      expect(ops[0].op).toBe("bind");
      expect(ops[0].track_id).toBe("trk-1");
      expect(ops[0].ref_frame).toBe(12);
      cleanup();
    });

  it("geometry canvas drag stages a governed geometry.set", async () => {
    vi.spyOn(Element.prototype, "getBoundingClientRect")
      .mockReturnValue({
        x: 0, y: 0, left: 0, top: 0, right: 640, bottom: 360,
        width: 640, height: 360, toJSON: () => ({}),
      } as DOMRect);
    panel();
    const handle = await screen.findByTestId("mask-handle-c");
    fireEvent.pointerDown(handle,
      { clientX: 300, clientY: 210, pointerId: 1 });
    fireEvent.pointerMove(handle,
      { clientX: 340, clientY: 250, pointerId: 1 });
    fireEvent.pointerUp(handle,
      { clientX: 340, clientY: 250, pointerId: 1 });
    await waitFor(() => expect(commitMask).toHaveBeenCalled());
    const ops = commitMask.mock.calls[0][2]
      .operations as Record<string, unknown>[];
    expect(ops[0].op).toBe("geometry.set");
    const r = (ops[0].shape as { rect: { cx: number; cy: number } })
      .rect;
    expect(r.cx).not.toBe(320);
    cleanup();
    vi.restoreAllMocks();
  });

  it("mask undo/redo ride the governed command journal", async () => {
    journal.push({ id: "cmd-1", project_id: "p1", origin: "ui",
      command_type: "mask.ops", scope: "project",
      status: "committed",
      payload_json: { mask_id: "msk-1", operations: [] },
      created_at: "t" });
    journal.push({ id: "cmd-0", project_id: "p1", origin: "ui",
      command_type: "mask.update", scope: "project",
      status: "undone",
      payload_json: { mask_id: "msk-1" }, created_at: "t" });
    panel();
    await waitFor(() => expect(
      (screen.getByTestId("mask-undo") as HTMLButtonElement)
        .disabled).toBe(false));
    await waitFor(() => expect(
      (screen.getByTestId("mask-redo") as HTMLButtonElement)
        .disabled).toBe(false));
    fireEvent.click(screen.getByTestId("mask-undo"));
    await waitFor(() => expect(undoCommand).toHaveBeenCalledWith(
      "p1", "cmd-1"));
    /* the journal refresh lands after undo — undo disables (no
     * committed mask op remains) and cmd-1 becomes the newest undone
     * mask command the redo control targets. */
    await waitFor(() => expect(
      (screen.getByTestId("mask-undo") as HTMLButtonElement)
        .disabled).toBe(true));
    fireEvent.click(screen.getByTestId("mask-redo"));
    await waitFor(() => expect(redoCommand).toHaveBeenCalledWith(
      "p1", "cmd-1"));
    cleanup();
  });
});
