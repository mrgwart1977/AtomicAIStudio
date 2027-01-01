/** AVEP-4-I4 — TrackNav filter tests (jsdom).
 *
 * The state filter is a real predicate over canonical observation
 * kinds (a target matches "state: X" when its doc carries ≥1 row of
 * that kind — the same granularity the strips dim and the health
 * summary counts), and the name search is substring-only. Neither is
 * decoration: the select must actually narrow the listed targets.
 */
import { beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen }
  from "@testing-library/react";
import { createElement } from "react";
import type { TrackingObservation, TrackingTrackRow,
              TrackObsKind } from "../../../api/types";
import { TrackNav } from "./TrackNav";

const OBS = (frame: number, kind: TrackingObservation["kind"]):
  TrackingObservation => ({
    frame, kind, visible: true, confidence: 0.9,
    provenance: {}, point: [10, 10] });

const ROW = (id: string, name: string,
             obs: TrackingObservation[]): TrackingTrackRow =>
  ({ id, contract: "atomic-track/v1", kind: "point", name,
     enabled: true, timeline_id: "tl1", clip_id: "c1",
     source_asset_id: "a1", revision: 1, created_at: "",
     updated_at: "",
     doc: { schema: "atomic-track/v1", track_id: id, kind: "point",
            name, enabled: true,
            method: { name: "ncc-template", template_px: 16,
              search_radius_px: 24, min_confidence: 0.55,
              occlude_confidence: 0.25, ambiguity_margin: 0.08,
              reacquire_frames: 8, interp: "linear",
              bridge_lost: false },
            source: { asset_id: "a1", sha256: "x", width: 160,
              height: 90, frames: 48, fps_num: 24, fps_den: 1 },
            clip_id: "c1", timeline_id: "tl1",
            anchor: { frame: 0, point: [10, 10] },
            observations: obs, revision: 1, extension: {} } });

const DETAIL = { id: "tl1", name: "Cut 1", fps_num: 24, fps_den: 1,
  camera_assignments: [], spatial_path_id: null,
  tracks: [{ id: "lane-v1", kind: "video", name: "V1",
    visible: true }],
  clips: [{
    id: "c1", project_id: "p1", timeline_id: "tl1",
    track_id: "lane-v1", start_frames: 0, position: 0,
    source_asset_id: "a1", source_version_id: "v1",
    source_sha256: "x", in_frame: 0, out_frame: 48,
    src_frames: 48, src_fps_num: 24, src_fps_den: 1,
    src_duration_s: 2, src_has_audio: false, gain_db: 0,
    fade_in_units: 0, fade_in_curve: "linear", fade_out_units: 0,
    fade_out_curve: "linear", automation_json: "[]",
    automation_interp: "linear", animation: null }] };

const TRACKS = [
  ROW("trk-hero", "hero",
    [OBS(0, "corrected"), OBS(30, "lost"), OBS(31, "lost")]),
  ROW("trk-vil", "villain", [OBS(0, "corrected"), OBS(12, "corrected")]),
  ROW("trk-reg", "region", [OBS(0, "corrected")]),
];

const renderNav = (stateFilter: TrackObsKind | null = null) =>
  render(createElement(TrackNav, {
    detail: DETAIL as never, clip: DETAIL.clips[0] as never,
    onSelectClip: vi.fn(), tracks: TRACKS,
    selectedTrackId: null, onSelectTrack: vi.fn(),
    overlayOn: () => true, onToggleOverlay: vi.fn(),
    stateFilter, onStateFilter: vi.fn(),
    reviewFilter: null, onRequestCreate: vi.fn() }));

beforeEach(cleanup);

describe("TrackNav — state filter is a real predicate", () => {
  it("narrows to targets carrying ≥1 canonical row of that kind",
    async () => {
      renderNav("lost");
      /* hero is the only target with lost rows (@30–31) */
      expect(screen.getByTestId("nav-target-k-hero")).toBeTruthy();
      expect(screen.queryByTestId("nav-target-rk-vil")).toBeNull();
      expect(screen.queryByTestId("nav-target-rk-reg")).toBeNull();
    });
  it("'corrected' matches every target (anchors are corrections)",
    async () => {
      renderNav("corrected");
      expect(screen.getByTestId("nav-target-k-hero")).toBeTruthy();
      expect(screen.getByTestId("nav-target-rk-vil")).toBeTruthy();
      expect(screen.getByTestId("nav-target-rk-reg")).toBeTruthy();
    });
  it("no filter lists every target in scope", async () => {
    renderNav(null);
    expect(screen.getAllByTestId(/^nav-target-/)).toHaveLength(3);
  });
  it("an impossible kind shows the empty-state message", async () => {
    renderNav("occluded");
    expect(screen.queryAllByTestId(/^nav-target-/)).toHaveLength(0);
    expect(screen.getByText(/no targets in scope/)).toBeTruthy();
  });
});
